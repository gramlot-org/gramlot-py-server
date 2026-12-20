# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""Shared Gramlot channel rules; each adapter owns its native socket."""

import asyncio
import json
import logging
import threading
from contextlib import nullcontext
from urllib.parse import parse_qs, urlsplit

from genro_tytx import from_tytx, to_tytx
from gramlot.documents import ENVELOPE_KEY, is_answer
from gramlot.server import PageExpired


def same_origin(scope, headers):
    """Whether the ``origin`` header names the host of the WebSocket request, with the matching scheme."""
    origin = urlsplit(headers.get(b"origin", b"").decode("ascii"))
    scheme = "https" if scope["scheme"] == "wss" else "http"
    return origin.scheme == scheme and origin.netloc == headers.get(b"host", b"").decode("ascii")


def with_page_id(wire, target):
    """The server text ``wire`` with ``pageId`` set to ``target``.

    An RPC answer (GC-230 §020) changes only its envelope line: its Bag blocks stay byte for
    byte. Any other message (a push of the PageStore) is one TYTX value. The answers of
    ``GramlotServer.call`` and ``prepare_publish`` start with the envelope line.
    """
    # The core has no function that replaces the envelope line of an answer: a core candidate.
    envelope_line, newline, blocks = wire.partition("\n")
    if not is_answer(envelope_line):
        return to_tytx(dict(from_tytx(wire), pageId=target))
    header = json.loads(envelope_line)
    header[ENVELOPE_KEY]["pageId"] = target
    return json.dumps(header, ensure_ascii=False, separators=(",", ":")) + newline + blocks


class _StoreChannel:
    def __init__(self, server, invoke, request_context=nullcontext, *, keep_pages_on_disconnect=False):
        self.gramlot_server = server
        self.request_context = request_context
        self.keep_pages_on_disconnect = keep_pages_on_disconnect
        self.invoke = invoke
        self._store_channels = {}

    async def _invoke_locked(self, store, function, *args):
        """Wait without occupying a worker, then lend ownership to that one invocation."""
        async with store.lock:
            return await self.invoke(store.lock.delegate(function), *args)

    async def serve(self, socket, scope, *, owner, path, disconnect_error, identity=None, resolve_identity=None, pause=None):
        """One primary socket multiplexes owned page stores and asynchronous RPC.

        ``identity`` is the trusted identity of the socket. Each attached store gives it as
        ``request_identity`` while the socket serves it, and every RPC call receives it. A host that
        gives ``resolve_identity``, an async callable with no argument, has it called for each RPC call
        instead: the call runs with its answer.
        """
        async with self.request_context():
            headers = {key.lower(): value for key, value in scope.get("headers", [])}
            try:
                if self.gramlot_server.websocket_url is None or scope["path"] != path:
                    raise ValueError("Unknown WebSocket route")
                if not same_origin(scope, headers):
                    raise ValueError("Origin does not match")
                query = parse_qs(scope.get("query_string", b"").decode("ascii"), strict_parsing=True)
                if set(query) != {"pageId"} or len(query["pageId"]) != 1:
                    raise ValueError("Expected a page ID")
                page_id = query["pageId"][0]
                store = self.gramlot_server.page_store(page_id, owner=owner)
                if page_id in self._store_channels:
                    raise ValueError("Page already has a store channel")
            except (ValueError, KeyError, PageExpired, UnicodeError):
                await socket.refuse(1008)
                return
        outgoing = asyncio.Queue(maxsize=256)
        loop = asyncio.get_running_loop()
        loop_thread = threading.get_ident()
        pages = {page_id: (store, set())}
        calls = {}
        self._store_channels[page_id] = pages

        async def detach(target, *, disconnect=False):
            for (call_page, _), task in calls.items():
                if call_page == target:
                    task.cancel()
            target_store, binders = pages.pop(target)
            def close():
                for binder in binders:
                    target_store.unsubscribe(binder)
                if disconnect and self.keep_pages_on_disconnect:
                    self.gramlot_server.disconnect_page_channel(target, owner=owner)
                else:
                    self.gramlot_server.close_page(target, owner=owner)
            await self._invoke_locked(target_store, close)
            self._store_channels.pop(target, None)

        async def enqueue(message):
            outgoing.put_nowait(message)

        def deliver(wire, target):
            # Freeze Data in its execution thread before scheduling delivery.
            message = (target, with_page_id(wire, target))
            if threading.get_ident() == loop_thread:
                outgoing.put_nowait(message)
            else:
                asyncio.run_coroutine_threadsafe(enqueue(message), loop).result()

        def live_store(target):
            try:
                return self.gramlot_server.page_store(target, owner=owner)
            except PageExpired:
                if target == page_id:
                    raise
                # An HTTP close beacon may arrive before the parent's detach.
                outgoing.put_nowait((target, to_tytx(dict(op="closed", pageId=target))))
                return None

        send_lock = asyncio.Lock()

        async def send_text(wire):
            async with send_lock:
                await socket.send_text(wire)

        async def write_updates():
            # Drain frozen deltas while the reader awaits application processing.
            while True:
                target, wire = await outgoing.get()
                if target in pages:
                    await send_text(wire)

        incoming = writer = None
        try:
            async with self.request_context():
                self.gramlot_server.connect_page_channel(
                    page_id, lambda wire: deliver(wire, page_id), owner=owner, identity=identity)
                await socket.accept()
            incoming = asyncio.create_task(socket.receive_text())
            writer = asyncio.create_task(write_updates())
            signals = () if pause is None else (pause.prepare, pause.stop)
            while True:
                completed, _ = await asyncio.wait(
                    (incoming, writer, *calls.values(), *signals), timeout=self.gramlot_server.page_ttl,
                    return_when=asyncio.FIRST_COMPLETED)
                if pause is not None and pause.stop in completed:
                    writer.cancel()
                    await asyncio.gather(writer, return_exceptions=True)
                    await socket.close(1013, "Server temporarily unavailable")
                    return
                if pause is not None and pause.prepare in completed:
                    signals = (pause.stop,)
                    outgoing.put_nowait((page_id, to_tytx(dict(op="prepare_suspend", pageId=page_id))))
                if not completed:
                    async with self.request_context():
                        for target in pages:
                            live_store(target)
                    continue
                for key, task in list(calls.items()):
                    if task not in completed:
                        continue
                    del calls[key]
                    if not task.cancelled():
                        wire = task.result()
                        if key[0] in pages:
                            deliver(wire, key[0])
                if writer in completed:
                    writer.result()
                if incoming not in completed:
                    continue
                text = incoming.result()
                async with self.request_context():
                    self.gramlot_server.page_store(page_id, owner=owner)
                    message = from_tytx(text)
                    if not isinstance(message, dict) or not isinstance(message.get("pageId"), str):
                        raise ValueError("Invalid page identity")
                    target = message["pageId"]
                    operation = message.get("op")
                    if operation == "resume":
                        if pause is None or target != page_id:
                            raise ValueError("Unexpected resume request")
                        await send_text(to_tytx(dict(op="resumed", pageId=page_id)))
                        incoming = asyncio.create_task(socket.receive_text())
                        continue
                    if operation == "ready_to_suspend":
                        if pause is None or not pause.prepare.done() or target != page_id or pause.ready.done():
                            raise ValueError("Unexpected suspension acknowledgement")
                        pause.ready.set_result(None)
                        incoming = asyncio.create_task(socket.receive_text())
                        continue
                    if operation == "attach":
                        if target in self._store_channels:
                            raise ValueError("Page already has a store channel")
                        target_store = self.gramlot_server.page_store(target, owner=owner)
                        self.gramlot_server.connect_page_channel(
                            target, lambda wire, target=target: deliver(wire, target), owner=owner, identity=identity)
                        pages[target] = (target_store, set())
                        self._store_channels[target] = pages
                        incoming = asyncio.create_task(socket.receive_text())
                        continue
                    if target not in pages:
                        raise ValueError("Page is not attached to this channel")
                    if operation == "detach":
                        if target == page_id:
                            raise ValueError("Cannot detach the primary page")
                        await detach(target)
                        incoming = asyncio.create_task(socket.receive_text())
                        continue
                    store = live_store(target)
                    if store is None:
                        incoming = asyncio.create_task(socket.receive_text())
                        continue
                    if operation == "publish":
                        call_id = message.get("id")
                        if not isinstance(call_id, str) or not call_id or (target, call_id) in calls:
                            raise ValueError("Invalid or duplicate publication ID")
                        wire, dispatch = self.gramlot_server.prepare_publish(text, owner=owner)
                        # Send acceptance before entering application code, not merely enqueue it.
                        await send_text(with_page_id(wire, target))
                        if dispatch is not None:
                            try:
                                await self._invoke_locked(dispatch.store, dispatch)
                            except asyncio.QueueFull:
                                raise
                            except Exception:
                                logging.getLogger(__name__).exception("PageStore publication subscriber failed")
                        incoming = asyncio.create_task(socket.receive_text())
                        continue
                    if operation is None or operation == "cancel":
                        call_id = message.get("id")
                        if not isinstance(call_id, str) or not call_id:
                            raise ValueError("Missing RPC ID")
                        key = (target, call_id)
                        if operation == "cancel":
                            if key in calls:
                                calls[key].cancel()
                        else:
                            if "op" in message:
                                raise ValueError("RPC envelope cannot declare an operation")
                            if key in calls:
                                raise ValueError("Duplicate RPC ID")
                            if len(calls) >= 256:
                                raise ValueError("Too many concurrent RPC calls")
                            calls[key] = asyncio.create_task(self._call(
                                text, owner=owner, identity=identity, resolve_identity=resolve_identity))
                        incoming = asyncio.create_task(socket.receive_text())
                        continue
                    binders = pages[target][1]
                    binder_id = message.get("binderId")
                    if not isinstance(binder_id, str) or not binder_id:
                        raise ValueError("Missing binder ID")
                    if operation == "subscribe":
                        await self._invoke_locked(
                            store, store.subscribe, binder_id, message["path"],
                            lambda wire, target=target: deliver(wire, target),
                        )
                        binders.add(binder_id)
                    elif binder_id not in binders:
                        raise ValueError("Unknown subscription")
                    elif operation == "unsubscribe":
                        await self._invoke_locked(store, store.unsubscribe, binder_id)
                        binders.remove(binder_id)
                    elif operation == "change":
                        await self._invoke_locked(store, store.change, binder_id, message)
                    else:
                        raise ValueError("Unknown store operation")
                    incoming = asyncio.create_task(socket.receive_text())
        except disconnect_error:
            return
        except (ValueError, KeyError, TypeError, PageExpired):
            await socket.close(1008)
        except Exception:
            await socket.close(1011)
            raise
        finally:
            tasks = [task for task in (incoming, writer, *calls.values()) if task is not None]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            calls.clear()
            # Each adapter chooses the lifetime of a page after transport loss.
            async with self.request_context():
                for target in list(pages):
                    await detach(target, disconnect=True)

    async def _call(self, text, *, owner, identity, resolve_identity=None):
        async with self.request_context():
            if resolve_identity is not None:
                identity = await resolve_identity()
            return await self.gramlot_server.call(text, owner=owner, identity=identity)
