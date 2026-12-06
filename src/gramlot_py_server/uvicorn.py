# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""ASGI application for Uvicorn or another ASGI server serving Gramlot pages."""

from __future__ import annotations

import asyncio
import inspect
from functools import partial
from pathlib import Path
from typing import Any

from gramlot_py_server import base
from gramlot_py_server.asgi_upload import _AsgiUploadAdapter
from gramlot_py_server.collection_resources import _CollectionFileServer
from gramlot_py_server.store_channel import _StoreChannel
from gramlot_py_server.terminal_channel import _TerminalChannel
from gramlot_py_server.gallery import add_gallery
from gramlot_py_server.scaffold import add_new


class _Disconnected(Exception):
    """The ASGI peer disconnected."""


class _AsgiWebSocket:
    """The small socket interface used by the channel, backed by raw ASGI."""

    def __init__(self, receive, send):
        self.receive, self.send = receive, send

    async def accept(self):
        if (await self.receive())["type"] != "websocket.connect":
            raise _Disconnected()
        await self.send({"type": "websocket.accept"})

    async def refuse(self, code):
        await self.receive()
        await self.close(code)

    async def close(self, code):
        await self.send({"type": "websocket.close", "code": code})

    async def receive_text(self):
        event = await self.receive()
        if event["type"] == "websocket.disconnect":
            raise _Disconnected()
        if event["type"] != "websocket.receive" or not isinstance(event.get("text"), str):
            raise ValueError("Expected TYTX text")
        return event["text"]

    async def send_text(self, text):
        await self.send({"type": "websocket.send", "text": text})

    async def receive_bytes(self):
        event = await self.receive()
        if event["type"] == "websocket.disconnect":
            raise _Disconnected()
        if event["type"] != "websocket.receive" or not isinstance(event.get("bytes"), bytes):
            raise ValueError("Expected a binary frame")
        return event["bytes"]

    async def send_bytes(self, data):
        await self.send({"type": "websocket.send", "bytes": data})


class _UvicornFileServer(_CollectionFileServer):
    """Store code runs on worker threads, one function at a time across the sockets."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._store_mutations = asyncio.Lock()

    async def _invoke_store(self, function, *args, **kwargs):
        """Run synchronous store recipes off-loop, serially across this host's sockets."""
        async with self._store_mutations:
            worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
            try:
                return await asyncio.shield(worker)
            except asyncio.CancelledError:
                # Drain a non-interruptible Python worker before closing its Bags.
                while not worker.done():
                    try:
                        await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if not worker.cancelled():
                    worker.exception()
                raise


class Application(_AsgiUploadAdapter):
    """Serve a trusted page directory through Gramlot's ``GramlotFileServer``.

    ``mount_path`` is the prefix of the request paths and is passed to
    ``open_page`` as the mount prefix of browser URLs. With ``mount_path="/py"``
    the application answers ``/py/…`` with the prefix removed and 404 to every
    other path, as the Django, Flask and FastAPI adapters do. ``/py`` without the
    final slash answers 301 to ``/py/``: pages link each other with relative URLs.
    The path is the ASGI ``scope["path"]``, which the server has already decoded.

    The HTTP rules, the same in every adapter, are those of ``gramlot_py_server.base``.
    """

    server_class = _UvicornFileServer

    def __init__(self, pages: str | Path, *, code: str | None = None, websocket: bool = False,
                 identity_provider=None, **options: Any) -> None:
        if identity_provider is not None and not callable(identity_provider):
            raise TypeError("identity_provider must be callable or None")
        self.identity_provider = identity_provider
        super().__init__(pages, **options)
        self.code = code
        self._init_uploads()
        self._store_channel = _StoreChannel(self.gramlot_server, self.gramlot_server._invoke_store)
        self._terminal_channel = _TerminalChannel(self.gramlot_server)
        self.gramlot_server.websocket_url = "/gramlot/store" if websocket else None

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") == "websocket":
            await self._websocket(scope, receive, send)
            return
        if scope.get("type") == "lifespan":
            await self._lifespan(receive, send)
            return
        if scope.get("type") != "http":
            raise ValueError("Application supports HTTP only")
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        path, query = scope.get("path", "/"), scope.get("query_string", b"").decode("latin-1")
        if self.mount_path and path == self.mount_path:
            reply = self.redirect(query)
        elif self.mount_path and not path.startswith(self.mount_path + "/"):
            reply = self.reply(404, "Not found")
        else:
            relative = path[len(self.mount_path):]
            method = scope.get("method", "GET").upper()
            owner = self.owner_of(headers.get(b"cookie", b"").decode("latin-1"))
            if relative == "/gramlot/upload":
                reply = await self._upload(scope, headers, receive, owner) if method == "POST" else self.refuse("POST")
            else:
                identity = await self._identity(scope) if relative == self.gramlot_server.rpc_url and method == "POST" else None
                body = partial(self._body, receive)
                reply = await self.handle(base.Request(
                    method=method, path=relative, body=body, query=query,
                    content_type=headers.get(b"content-type", b"").decode("latin-1"),
                    owner=owner, identity=identity,
                    if_none_match=headers.get(b"if-none-match", b"").decode("latin-1"),
                    if_modified_since=headers.get(b"if-modified-since", b"").decode("latin-1"),
                ))
        await self._send(send, reply)

    async def _websocket(self, scope, receive, send):
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        if scope["path"] == self.mount_path + "/gramlot/terminal":
            await self._terminal_channel.serve(
                _AsgiWebSocket(receive, send), scope,
                owner=self.owner_of(headers.get(b"cookie", b"").decode("latin-1")),
                path=self.mount_path + "/gramlot/terminal", disconnect_error=_Disconnected,
                identity=await self._identity(scope),
            )
            return
        await self._store_channel.serve(
            _AsgiWebSocket(receive, send), scope,
            owner=self.owner_of(headers.get(b"cookie", b"").decode("latin-1")),
            path=self.mount_path + "/gramlot/store", disconnect_error=_Disconnected,
        )

    async def _lifespan(self, receive, send) -> None:
        while True:
            event = await receive()
            if event["type"] == "lifespan.startup":
                self._lifespan_startup()
                await send({"type": "lifespan.startup.complete"})
            elif event["type"] == "lifespan.shutdown":
                await self._lifespan_shutdown()
                await send({"type": "lifespan.shutdown.complete"})
                return

    def _lifespan_startup(self) -> None:
        self._start_uploads()

    async def _lifespan_shutdown(self) -> None:
        await self._stop_uploads()
        self.shutdown()

    async def _identity(self, scope):
        if self.identity_provider is None:
            return None
        value = self.identity_provider(scope)
        return await value if inspect.isawaitable(value) else value

    @staticmethod
    async def _body(receive) -> bytes:
        body = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                raise ValueError("Disconnected")
            body.extend(event.get("body", b""))
            if not event.get("more_body", False):
                return bytes(body)


class Site:
    """An ASGI application that serves several ``Application``, each below its ``mount_path``.

    ``applications`` are in the order of ``base.site_applications``: the longest mount first. A request
    goes to the first application whose mount is the start of its path. A path below no mount goes to
    the last application, which answers 404. The ``lifespan`` events reach every application.
    """

    def __init__(self, applications) -> None:
        self.applications = list(applications)

    def application_of(self, path: str) -> Application:
        """The application that serves the request path ``path``."""
        for application in self.applications:
            mount = application.mount_path
            if not mount or path == mount or path.startswith(mount + "/"):
                return application
        return self.applications[-1]

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") == "lifespan":
            await self._lifespan(receive, send)
            return
        await self.application_of(scope.get("path", "/"))(scope, receive, send)

    async def _lifespan(self, receive, send) -> None:
        while True:
            event = await receive()
            if event["type"] == "lifespan.startup":
                for application in self.applications:
                    application._lifespan_startup()
                await send({"type": "lifespan.startup.complete"})
            elif event["type"] == "lifespan.shutdown":
                for application in self.applications:
                    await application._lifespan_shutdown()
                await send({"type": "lifespan.shutdown.complete"})
                return


def create_application(pages: str | Path, **options: Any) -> Application:
    """Create a generic ASGI application for Uvicorn or another ASGI server."""

    return Application(pages, **options)


def serve(pages: str | Path, *, host: str = "127.0.0.1", port: int = 8000, **options: Any) -> None:
    """Serve ``pages`` with Uvicorn until it stops; ``options`` are those of ``Application``."""
    import uvicorn

    uvicorn.run(create_application(pages, **options), host=host, port=port)


def create_site(applications) -> Site:
    """Create the ASGI application of a site: several applications in one process.

    ``applications`` are the declarations of ``base.site_applications``. ``app_class`` is a subclass of
    ``Application``."""
    return Site(base.site_applications(applications, Application))


def serve_site(applications, *, host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve the site of ``applications`` with Uvicorn until it stops. See ``create_site``."""
    import uvicorn

    uvicorn.run(create_site(applications), host=host, port=port)


def commands(verbs) -> None:
    """The verbs of ``gramlot uvicorn``: an entry point of ``gramlot_py_server.commands``."""
    add_new(verbs, "uvicorn", start="uvicorn app:application", url="http://127.0.0.1:8000/")
    add_gallery(verbs, "uvicorn", serve)


__all__ = ["Application", "Site", "create_application", "create_site", "serve_site"]
