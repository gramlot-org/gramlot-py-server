"""The same Gramlot channel contract through Kajenn's native WebSocket."""
import asyncio
import base64
from contextlib import AsyncExitStack
from functools import partial
import httpx
import pytest
import pytest_asyncio
from rpc_checks import server_message
from kajenn import AsgiServer, AuthApplicationBase
from kajenn_support import auth_site, running_kajenn
from kajenn.config.templates import DefaultConfiguration
from kajenn.middleware.session import SessionMiddleware
from gramlot_py_server.kajenn import Application
from page_store_checks import PageStoreChecks, PAGES, channel, open_page, rpc


class _Site:
    def __init__(self, pages, *, lifespans, mount_path="", **options):
        class Configuration(DefaultConfiguration):
            def applications_section(self, cfg):
                applications = cfg.applications()
                applications.application(
                    code="pages", mount=mount_path.strip("/"),
                    app_class=Application, pages=pages, **options,
                ).request(body="raw")
        self._lifespans = lifespans
        self._startup = asyncio.Lock()
        self.server = AsgiServer(config=Configuration)
        self.application = self.server.applications["pages"]
        self.gramlot_server = self.application.gramlot_server
        self._store_channel = self.application._store_channel

    async def __call__(self, scope, receive, send):
        # The shared adapter checks construct sites synchronously.
        async with self._startup:
            if not self.server.lifespan.started:
                await self._lifespans.enter_async_context(running_kajenn(self.server))
        await self.server(scope, receive, send)


class KajennChannelSites:
    @pytest_asyncio.fixture(autouse=True)
    async def channel_sites(self):
        async with AsyncExitStack() as lifespans:
            self.create_application = partial(_Site, lifespans=lifespans)
            yield


class TestPageStore(KajennChannelSites, PageStoreChecks):
    retains_pages = True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("ack", [True, False])
    async def test_soft_pause_is_local_and_preserves_owned_store(self, ack):
        class Site(DefaultConfiguration):
            def applications_section(self, cfg):
                apps = cfg.applications()
                for code in ("first", "second"):
                    apps.application(code=code, mount=code, app_class=Application,
                                     pages=PAGES, websocket=True).request(body="raw")

        server = AsgiServer(config=Site)
        app = server.applications["first"]
        async with running_kajenn(server), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=server), base_url="http://test") as client:
            page_id, cookie = await open_page(client, "/first")
            assert "pageStoreReconnect" in app.gramlot_server.capabilities
            owner = client.cookies["gramlot_owner"]
            store = app.gramlot_server.page_store(page_id, owner=owner)
            async with channel(server, cookie, page_id, prefix="/first") as (opened, send, receive):
                assert opened["type"] == "websocket.accept"
                await send(dict(op="subscribe", binderId="a", path="order"))
                assert server_message((await receive())["text"])["value"].get_item("quantity") == "2"
                pause = asyncio.create_task(app.soft_pause(timeout=5 if ack else 0.1))
                assert server_message((await receive())["text"]) == dict(op="prepare_suspend", pageId=page_id)
                assert not pause.done()
                if ack:
                    await send(dict(op="ready_to_suspend"))
                await asyncio.wait_for(pause, 1)
                assert (await receive())["code"] == 1013
            assert (await client.get("/first/")).status_code == 503
            assert (await client.get("/second/")).status_code == 200
            assert not app._store_sockets
            assert not app.gramlot_server._page_channels
            store.data.set_item("order.quantity", "4")
            app.soft_resume()
            async with channel(server, "gramlot_owner=other", page_id, prefix="/first") as (opened, *_):
                assert opened["type"] == "websocket.close"
            async with channel(server, cookie, page_id, prefix="/first") as (opened, send, receive):
                assert opened["type"] == "websocket.accept"
                assert app.gramlot_server.page_store(page_id, owner=owner) is store
                await send(dict(op="subscribe", binderId="a", path="order"))
                assert server_message((await receive())["text"])["value"].get_item("quantity") == "4"


@pytest.mark.asyncio
@pytest.mark.parametrize("credentials,outcome", [
    (None, "not_authenticated"), ("bob:bob-secret", "not_authorized"),
    ("ada:ada-secret", "allowed"),
])
async def test_native_authentication_and_socket_registry(tmp_path, tmp_path_factory, credentials, outcome):
    (tmp_path / "index.py").write_text("""from gramlot import Page as BasePage, endpoint
class Page(BasePage):
    def main(self, root): root.h1('Auth')
    @endpoint(auth='admin')
    def restricted(self): return 'allowed'
""")
    app = auth_site(tmp_path, tmp_path_factory.mktemp("auth"), mount="", websocket=True)
    headers = () if credentials is None else (
        (b"authorization", b"Basic " + base64.b64encode(credentials.encode())),
    )
    async with running_kajenn(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        page_id, cookie = await open_page(client)
        async with channel(app, cookie, page_id, headers=headers) as (opened, send, receive):
            assert opened["type"] == "websocket.accept"
            assert len(app.websockets.snapshot()) == 1
            await send(rpc("restricted", "restricted"))
            result = server_message((await receive())["text"])
            assert (result["value"] if "value" in result else result["error"]["code"]) == outcome
        assert app.websockets.snapshot() == []


@pytest.mark.asyncio
async def test_native_channel_disabled_by_default():
    async with AsyncExitStack() as lifespans:
        app = _Site(PAGES, lifespans=lifespans)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            page_id, cookie = await open_page(client)
            async with channel(app, cookie, page_id) as (opened, _, _):
                assert opened["type"] == "websocket.close" and opened["code"] == 1008
            assert app.server.websockets.snapshot() == []


SESSION_PAGE = """from gramlot import Page as BasePage, endpoint
class Page(BasePage):
    def main(self, root): root.h1('Auth')
    @endpoint(auth='admin')
    def restricted(self): return 'allowed'
"""


async def socket_outcome(send, receive, call_id):
    await send(rpc(call_id, "restricted"))
    result = server_message((await receive())["text"])
    return result["value"] if "value" in result else result["error"]["code"]


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{}, {"spawner": "subprocess"}], ids=["local", "remote"])
@pytest.mark.parametrize("end", ["logout", "expiry"])
async def test_open_socket_follows_the_session(tmp_path, tmp_path_factory, options, end):
    """Each RPC on an open socket reads the session again: logout and tag changes apply at once."""
    (tmp_path / "index.py").write_text(SESSION_PAGE)
    app = auth_site(tmp_path, tmp_path_factory.mktemp("auth"), mount="a2", websocket=True, **options)
    async with running_kajenn(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test:8000") as client:
        signed = await client.post("/_auth/login", json={"identity": "ada", "password": "ada-secret"})
        assert signed.status_code == 200
        page_id, cookie = await open_page(client, "/a2")
        async with channel(app, cookie, page_id, prefix="/a2") as (opened, send, receive):
            assert opened["type"] == "websocket.accept"
            assert await socket_outcome(send, receive, "before") == "allowed"
            store = app.applications["_auth"].store
            store.save_user({**store.get_user("ada"), "tags": ["staff"]})
            await app.forget_credentials_everywhere()
            assert await socket_outcome(send, receive, "demoted") == "not_authorized"
            store.save_user({**store.get_user("ada"), "tags": ["admin"]})
            await app.forget_credentials_everywhere()
            assert await socket_outcome(send, receive, "restored") == "allowed"
            if end == "logout":
                assert (await client.post("/_auth/logout")).status_code == 200
            else:
                layer = app.get_middleware(SessionMiddleware)
                session = layer.get_session({"headers": [(b"cookie", cookie.encode())]})
                session.meta["last_access"] -= session.meta["ttl"] + 1
                assert session.is_expired()
            assert await socket_outcome(send, receive, "after") == "not_authenticated"


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{}, {"spawner": "subprocess"}], ids=["local", "remote"])
async def test_socket_credentials_take_precedence_over_the_session(tmp_path, tmp_path_factory, options):
    """Two live sockets for the same browser must resolve their own credentials."""
    (tmp_path / "index.py").write_text(SESSION_PAGE)
    site = auth_site(tmp_path, tmp_path_factory.mktemp("auth"), mount="a2", websocket=True, **options)
    async with running_kajenn(site), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=site), base_url="http://test:8000") as client:
        signed = await client.post("/_auth/login", json={"identity": "ada", "password": "ada-secret"})
        assert signed.status_code == 200
        first, cookie = await open_page(client, "/a2")
        second, _ = await open_page(client, "/a2")
        headers = ((b"authorization", b"Basic " + base64.b64encode(b"bob:bob-secret")),)
        async with channel(site, cookie, first, prefix="/a2") as (opened, send, receive), \
                channel(site, cookie, second, prefix="/a2", headers=headers) as (other, send_b, receive_b):
            assert opened["type"] == other["type"] == "websocket.accept"
            assert await socket_outcome(send, receive, "ada") == "allowed"
            assert await socket_outcome(send_b, receive_b, "bob") == "not_authorized"
            assert (await client.post("/_auth/logout")).status_code == 200
            assert await socket_outcome(send, receive, "logged_out") == "not_authenticated"
            assert await socket_outcome(send_b, receive_b, "still_bob") == "not_authorized"


@pytest.mark.asyncio
async def test_no_login_module_without_a_dialog(tmp_path, tmp_path_factory):
    """An auth application without a login dialog adds no server adapter to the bootstrap."""
    (tmp_path / "index.py").write_text(SESSION_PAGE)
    app = auth_site(tmp_path, tmp_path_factory.mktemp("auth"), mount="", websocket=True)
    async with running_kajenn(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        page = await client.get("/")
        assert "serverAdapter" not in page.text
        assert (await client.get("/gramlot/kajenn-login.js")).status_code == 404


@pytest.mark.asyncio
async def test_login_dialog_on_mounted_page(tmp_path, tmp_path_factory, monkeypatch):
    monkeypatch.setattr(AuthApplicationBase, "login_dialog_url", "/_auth/ui/login", raising=False)
    (tmp_path / "hello.py").write_text(SESSION_PAGE)
    site = auth_site(tmp_path, tmp_path_factory.mktemp("auth"), mount="a2")
    async with running_kajenn(site), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=site), base_url="http://test") as client:
        page = await client.get("/a2/hello")
        assert page.status_code == 200
        assert "serverAdapter" in page.text
        module = await client.get("/a2/gramlot/kajenn-login.js")
        assert module.status_code == 200
        assert '"dialogUrl": "/_auth/ui/login"' in module.text
        assert '"logoutUrl": "/_auth/logout"' in module.text
