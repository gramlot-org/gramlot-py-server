# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""Streaming file transfers for the ASGI adapters."""

import asyncio
import logging

from genro_tytx import to_tytx
from gramlot.server import PageExpired
from gramlot.server.upload import UPLOAD_BLOCK_SIZE, _UploadRegistry

from gramlot_py_server import base


logger = logging.getLogger(__name__)
_SWEEP_INTERVAL = 30


class _AsgiUploadAdapter(base.Adapter):
    """Own the upload registry and the ASGI binary channel for a host: uploads and chat attachments."""

    def _init_uploads(self):
        self.gramlot_server._uploads = _UploadRegistry()
        self._upload_sweeper = None

    def _start_uploads(self):
        self._upload_sweeper = asyncio.create_task(self._sweep_uploads())

    async def _stop_uploads(self):
        if self._upload_sweeper is not None:
            self._upload_sweeper.cancel()
            await asyncio.gather(self._upload_sweeper, return_exceptions=True)
            self._upload_sweeper = None
        await self.gramlot_server._uploads.close_all()

    async def _upload(self, scope, headers, receive, owner):
        media = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
        if media != b"application/octet-stream":
            return self.reply(415, "Expected application/octet-stream")
        server = self.gramlot_server
        try:
            page_id = headers[b"x-gramlot-page-id"].decode("ascii")
            transfer_id = headers[b"x-gramlot-transfer-id"].decode("ascii")
            token = headers[b"x-gramlot-upload-token"].decode("ascii")
            offset = int(headers[b"x-gramlot-upload-offset"].decode("ascii"))
            transfer = server._upload_admit(
                page_id=page_id, owner=owner, identity=await self._identity(scope),
                transfer_id=transfer_id, token=token,
            )
        except (KeyError, UnicodeError, PermissionError, LookupError, ValueError):
            return self.reply(403, "Upload admission refused")
        try:
            # One POST carries one block of at most UPLOAD_BLOCK_SIZE bytes. Keep it in memory and
            # commit it with Transfer.block(), which checks the offset and the length.
            chunks, size = [], 0
            while True:
                event = await receive()
                if event["type"] == "http.disconnect":
                    raise ConnectionError("Upload disconnected")
                chunk = event.get("body", b"")
                size += len(chunk)
                if size > UPLOAD_BLOCK_SIZE:
                    raise ValueError("Upload block is too large")
                chunks.append(chunk)
                if not event.get("more_body", False):
                    break
            result = await transfer.block(offset, b"".join(chunks))
            server._uploads.touch(transfer_id, page_id, owner)
            return self.reply(200, to_tytx(result), "application/json")
        except asyncio.CancelledError:
            try:
                await asyncio.shield(transfer.abort())
            finally:
                raise
        except Exception:
            try:
                await transfer.abort()
            except Exception:
                pass
            return self.reply(400, "Upload did not complete; query its status")

    async def _attachment(self, relative, method, owner, send):
        """Serve ``GET /gramlot/attachment/{page_id}/{ref}``: a committed chat image of a page.

        The core writes this URL in the record of each chat image. Only the owner of the live page
        receives the file. Any other request gets 404, so the reply does not tell which part is wrong.
        """
        if method != "GET":
            return await self._send(send, self.refuse("GET"))
        try:
            page_id, ref = relative.removeprefix("/gramlot/attachment/").split("/")
            opened = self.gramlot_server.open_chat_attachment(page_id, ref, owner=owner)
        except (ValueError, KeyError, PageExpired):
            opened = None
        if opened is None:
            return await self._send(send, self.reply(404, "Unknown attachment"))
        stream, media = opened
        with stream:
            await send({"type": "http.response.start", "status": 200, "headers": [
                (b"content-type", media.encode("ascii")),
                (b"cache-control", b"private, no-store"),
                (b"x-content-type-options", b"nosniff"),
                (b"content-security-policy", b"default-src 'none'; sandbox"),
            ]})
            while chunk := await asyncio.to_thread(stream.read, UPLOAD_BLOCK_SIZE):
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b""})

    async def _sweep_uploads(self):
        while True:
            await asyncio.sleep(_SWEEP_INTERVAL)
            try:
                server = self.gramlot_server
                server._prune()
                await server._uploads.expire()
                records = list(server._uploads._records.values())
                for page_id, owner in {(r["page_id"], r["owner"]) for r in records}:
                    if page_id not in server._pages:
                        await server._uploads.close_page(page_id, owner)
            except Exception:
                logger.exception("Upload cleanup failed; unresolved records are retained")

    @staticmethod
    async def _send(send, reply: base.Reply) -> None:
        headers = {
            "content-type": reply.content_type,
            # A 304 carries no Content-Length: there it would state the size of the file.
            **({} if reply.status == 304 or reply.asset is not None else {"content-length": str(len(reply.body))}),
            **{name.lower(): value for name, value in reply.headers},
        }
        headers = [(name.encode("latin-1"), value.encode("latin-1")) for name, value in headers.items()]
        await send({"type": "http.response.start", "status": reply.status, "headers": headers})
        if reply.asset is not None:
            from contextlib import aclosing
            async with aclosing(reply.asset.async_chunks()) as blocks:
                async for block in blocks:
                    await send({"type": "http.response.body", "body": block, "more_body": True})
        await send({"type": "http.response.body", "body": reply.body})
