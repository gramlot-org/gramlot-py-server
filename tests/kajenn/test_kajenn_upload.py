import asyncio
import hashlib
from unittest.mock import AsyncMock

import pytest
from genro_tytx import to_tytx
from rpc_checks import server_message
from gramlot.server.upload import UPLOAD_BLOCK_SIZE

from kajenn_support import auth_site
from test_kajenn import client_for, page_id_of, site


PAGE = '''from gramlot import Page as BasePage, upload
from gramlot.server import UploadTarget
from hashlib import sha256

class Sink(UploadTarget):
    def __init__(self):
        super().__init__(max_bytes=2 * 1024 * 1024)
        self.digest = sha256()
        self.largest = 0
        self.size = 0

    def write(self, chunk):
        self.size += len(chunk)
        self.largest = max(self.largest, len(chunk))
        self.digest.update(chunk)

    def finish(self):
        return {"state": "completed", "result": {
            "size": self.size, "largest": self.largest, "digest": self.digest.hexdigest()}}

    def abort(self): return {"state": "unsaved"}
    def status(self): return {"state": "pending"}

class Page(BasePage):
    def main(self, root): root.div("Upload")

    @upload
    def inspect_file(self, metadata): return Sink()
'''


async def prepare(client, page_id, size, **options):
    envelope = {"id": "prepare", "pageId": page_id, "contentType": "upload", "name": "prepare",
                "params": {"operation": "inspect_file", "metadata": {
                    "name": "sample.bin", "size": size, "mediaType": "application/octet-stream",
                    "fields": {}, "context": {}}}}
    reply = await client.post("/gramlot/rpc", content=to_tytx(envelope),
                              headers={"content-type": "application/json"}, **options)
    grant = server_message(reply.text)["value"]
    return {"content-type": "application/octet-stream", "x-gramlot-page-id": page_id,
            "x-gramlot-transfer-id": grant["transferId"], "x-gramlot-upload-token": grant["authorization"], "x-gramlot-upload-offset": "0"}


async def test_admit_before_read_and_stream_large_file(tmp_path):
    (tmp_path / "index.py").write_text(PAGE.replace("@upload\n", '@upload(auth="admin")\n'))
    storage = tmp_path / "storage"
    storage.mkdir()
    server = auth_site(tmp_path, storage)
    async with client_for(server) as client:
        first = page_id_of(await client.get("/"))
        second = page_id_of(await client.get("/"))
        payload = bytes(range(256)) * 6144
        ada = ("ada", "ada-secret")
        headers = await prepare(client, first, len(payload), auth=ada)

        async def unread():
            pytest.fail("read the body of a refused upload")
            yield b""

        for changes, identity in [
            ({"x-gramlot-upload-token": "invalid"}, ada),
            ({"x-gramlot-page-id": second}, ada),
            ({"cookie": "gramlot_owner=elsewhere"}, ada),
            ({}, ("bob", "bob-secret")),
        ]:
            reply = await client.post("/gramlot/upload", headers=headers | changes, auth=identity, content=unread())
            assert reply.status_code == 403
        reply = await client.put("/gramlot/upload", content=unread())
        assert reply.status_code == 405 and reply.headers["allow"] == "POST"
        reply = await client.post("/gramlot/upload", headers={"content-type": "text/plain"}, content=unread())
        assert reply.status_code == 415

        # The browser sends one POST for each block of UPLOAD_BLOCK_SIZE bytes, with its offset.
        for offset in range(0, len(payload), UPLOAD_BLOCK_SIZE):
            block = payload[offset:offset + UPLOAD_BLOCK_SIZE]

            async def body(block=block):
                for start in range(0, len(block), 100_000):
                    yield block[start:start + 100_000]

            reply = await client.post("/gramlot/upload", headers=headers | {"x-gramlot-upload-offset": str(offset)},
                                      auth=ada, content=body())
            assert reply.status_code == 200
            if offset + len(block) < len(payload):
                assert server_message(reply.text) == {"state": "pending", "offset": offset + len(block)}
        assert server_message(reply.text) == {"state": "completed", "result": {
            "size": len(payload), "largest": UPLOAD_BLOCK_SIZE, "digest": hashlib.sha256(payload).hexdigest()}}
        assert (await client.post("/gramlot/upload", headers=headers, auth=ada, content=unread())).status_code == 403


@pytest.mark.parametrize("stop", ["oversize", "disconnect", "cancel", "cancel_rpc", "close_page"])
async def test_abort_partial_transfer(tmp_path, stop):
    (tmp_path / "index.py").write_text(PAGE)
    server = site(tmp_path)
    async with client_for(server) as client:
        page_id = page_id_of(await client.get("/"))
        headers = await prepare(client, page_id, 2)
        registry = server.applications["pages"].gramlot_server._uploads
        transfer = registry._records[headers["x-gramlot-transfer-id"]]["transfer"]
        request = client.build_request("POST", "/gramlot/upload", headers=headers)
        scope = {"type": "http", "method": "POST", "path": request.url.path, "headers": request.headers.raw}
        reading_next = asyncio.Event()
        resume = asyncio.Event()
        first = True

        async def receive():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": b"a", "more_body": True}
            reading_next.set()
            if stop in {"cancel", "cancel_rpc", "close_page"}:
                await resume.wait()
                return {"type": "http.request", "body": b"b"}
            if stop == "disconnect":
                return {"type": "http.disconnect"}
            return {"type": "http.request", "body": b"bc"}

        send = AsyncMock()
        task = asyncio.create_task(server(scope, receive, send))
        if stop == "cancel":
            await asyncio.wait_for(reading_next.wait(), 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            if stop in {"cancel_rpc", "close_page"}:
                await asyncio.wait_for(reading_next.wait(), 5)
                if stop == "close_page":
                    reply = await client.post("/gramlot/close", json={"pageId": page_id})
                    assert reply.status_code == 200
                else:
                    envelope = {"id": "cancel", "pageId": page_id, "contentType": "upload",
                                "name": "cancel", "params": {"transferId": headers["x-gramlot-transfer-id"]}}
                    reply = await client.post("/gramlot/rpc", content=to_tytx(envelope),
                                              headers={"content-type": "application/json"})
                    assert server_message(reply.text)["value"] == {"state": "unsaved"}
                assert await transfer.status() == {"state": "unsaved"}
                resume.set()
            await task
            assert send.await_args_list[0].args[0]["status"] == 400
        assert await transfer.status() == {"state": "unsaved"}


@pytest.mark.parametrize("end", ["close", "expiry", "shutdown"])
async def test_lifecycle_releases_prepared_target(tmp_path, monkeypatch, end):
    from gramlot_py_server import asgi_upload

    monkeypatch.setattr(asgi_upload, "_SWEEP_INTERVAL", 0.01)
    (tmp_path / "index.py").write_text(PAGE)
    server = site(tmp_path)
    async with client_for(server) as client:
        app = server.applications["pages"]
        page_id = page_id_of(await client.get("/"))
        headers = await prepare(client, page_id, 1)
        key = headers["x-gramlot-transfer-id"]
        registry = app.gramlot_server._uploads
        record = registry._records[key]
        if end == "close":
            await client.post("/gramlot/close", json={"pageId": page_id}, headers={"cookie": "gramlot_owner=other"})
            assert key in registry._records
            await client.post("/gramlot/close", json={"pageId": page_id})
            assert key not in registry._records
        elif end == "expiry":
            record["grant_expiry"] = 0
            async with asyncio.timeout(3):
                while key in registry._records:
                    await asyncio.sleep(0.01)
    assert await record["transfer"].status() == {"state": "unsaved"}
    assert key not in registry._records
    assert app._upload_sweeper is None


CHAT_PAGE = '''from gramlot import Page as BasePage, ChatPageStore
class Page(BasePage):
    def main(self, root): root.div("Chat")
class PageStore(ChatPageStore):
    pass
'''


async def test_attachment_route_serves_committed_chat_images_only_to_the_page_owner(tmp_path):
    (tmp_path / "index.py").write_text(CHAT_PAGE)
    async with client_for(site(tmp_path)) as client:
        page_id = page_id_of(await client.get("/"))
        payload = b"\x89PNG\r\n\x1a\n" + bytes(2 * UPLOAD_BLOCK_SIZE)
        envelope = {"id": "prepare", "pageId": page_id, "contentType": "upload", "name": "prepare",
                    "params": {"operation": "chat_files.receive", "metadata": {
                        "name": "large.png", "size": len(payload), "mediaType": "image/png", "fields": {}, "context": {}}}}
        reply = await client.post("/gramlot/rpc", content=to_tytx(envelope), headers={"content-type": "application/json"})
        grant = server_message(reply.text)["value"]
        headers = {"content-type": "application/octet-stream", "x-gramlot-page-id": page_id,
                   "x-gramlot-transfer-id": grant["transferId"], "x-gramlot-upload-token": grant["authorization"]}
        for offset in range(0, len(payload), UPLOAD_BLOCK_SIZE):
            reply = await client.post("/gramlot/upload", content=payload[offset:offset + UPLOAD_BLOCK_SIZE],
                                      headers=headers | {"x-gramlot-upload-offset": str(offset)})
        image = server_message(reply.text)["result"]
        assert image["url"] == f"/page/gramlot/attachment/{page_id}/{image['ref']}"
        path = f"/gramlot/attachment/{page_id}/{image['ref']}"
        reply = await client.get(path)
        assert reply.status_code == 200 and reply.content == payload
        assert reply.headers["content-type"] == "image/png"
        assert reply.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert (await client.get(f"/gramlot/attachment/{page_id}/unknown")).status_code == 404
        assert (await client.get(path, headers={"cookie": "gramlot_owner=elsewhere"})).status_code == 404
        await client.post("/gramlot/close", json={"pageId": page_id})
        assert (await client.get(path)).status_code == 404
