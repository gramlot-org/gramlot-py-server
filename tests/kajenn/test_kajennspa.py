"""Gramlot's browser protocol against the opt-in Kajenn SPA server."""

import asyncio
import threading
from uuid import uuid4
from contextlib import asynccontextmanager

import httpx
import pytest
from cryptography.fernet import Fernet
from genro_tytx import to_tytx
from rpc_checks import server_message
import kajenn
from gramlot.server import GramlotServer
from kajenn import AsgiServer, BaseServer, DbHandlerBase
from kajenn_support import running_kajenn
from gramlot_py_server.kajennspa import Application, Page, PageStore
from page_store_checks import channel, open_page

pytestmark = pytest.mark.skipif(
    not hasattr(kajenn, "SpaApplicationBase") or not hasattr(GramlotServer, "register_page"),
    reason="kajennspa requires Kajenn SPA and Gramlot lifecycle hooks",
)

SITE_MODULE = """
from genro_routes import route
from gramlot_py_server.kajennspa import Application


class SiteApp(Application):
    def __init__(self, *, pages, **kwargs):
        super().__init__(pages=pages, **kwargs)
        self.add_pages("second", pages)

    @route()
    def total(self, n: int):
        return {"answer": n + 1}
"""

RECIPE = """
from pathlib import Path
from genro_storage import StorageManager
from kajenn import AuthApplicationBase
from kajenn.config.templates import DefaultConfiguration
from SITE_MODULE import SiteApp

class Site(DefaultConfiguration):
    def storage_section(self, cfg):
        storage = cfg.storage(app=StorageManager, storage_key=STORAGE_KEY)
        for mount in ("site", "home"):
            storage.local(name=mount, base_path=str(Path(__file__).parent))
    def applications_section(self, cfg):
        apps = cfg.applications()
        apps.application(code="_auth", app_class=AuthApplicationBase).store(mount="home")
        apps.application(code="demo", app_class=SiteApp, pages=PAGES, **OPTIONS)
"""

PAGE = """
from gramlot import endpoint, PageStore as Shared
from gramlot_py_server.kajennspa import Page as BasePage, PageStore as BaseStore

class PageStore(BaseStore):
    def main(self, root):
        self.bind_owner(self.owner())

    def owner(self):
        return self.application.registry.page_state(self.page_id, connection_id=self.connection_id).user

    def bind_owner(self, user):
        shared = self.shared_store(("test", user), Shared)
        self.bind_path("editor", shared, "text", writable=True, authorize=lambda: self.owner() == user)

    def on_user_changed(self, previous, current):
        self.data.set_item("signed_in_as", current.user)
        self.bind_owner(current.user)

class Page(BasePage):
    calls = 0
    def main(self, root):
        pane = root.div(datapath="view")
        pane.div("Live SPA", id="live-spa")
        pane.dataBinder(".editor", "editor")
        pane.input(id="editor", value="^.editor")
        pane.span("^.editor", id="mirror")

    @endpoint
    def details(self):
        self.calls += 1
        return {"app": self.application.code, "count": self.calls,
                "text": self.store.data.get_item("editor"), "user": self.state.user,
                "rebound": self.store.data.get_item("signed_in_as")}
"""


@asynccontextmanager
async def running(tmp_path, *, page_source=PAGE, **options):
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "index.py").write_text(page_source)
    # Each site has its own importable application class, also in a spawned worker.
    module = f"site_{uuid4().hex}"
    (tmp_path / f"{module}.py").write_text(SITE_MODULE)
    config = tmp_path / "config.py"
    config.write_text(
        RECIPE.replace("SITE_MODULE", module).replace("PAGES", repr(str(pages)))
        .replace("OPTIONS", repr(options))
        .replace("STORAGE_KEY", repr(Fernet.generate_key().decode()))
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(tmp_path))
        server = AsgiServer(config=str(config))
        async with running_kajenn(server):
            yield server


async def details(client, pid, branch="pages"):
    envelope = {"pageId": pid, "id": "test", "name": "details", "contentType": "data", "params": {}}
    response = await client.post(
        f"/demo/{branch}/gramlot/rpc",
        content=to_tytx(envelope),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200, response.text
    return server_message(response.text)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "options",
    [{}, {"persistent": False}, {"spawner": "subprocess"}],
    ids=["local", "per-request", "subprocess"],
)
async def test_pages_and_shared_store(tmp_path, options):
    async with running(tmp_path, **options) as server:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://test:8000"
        ) as client:
            assert (await client.post("/demo/total", json={"n": 2})).json() == {"answer": 3}
            prefix = "/demo/pages"
            first, cookie = await open_page(client, prefix)
            second, _ = await open_page(client, prefix)
            assert first != second
            a = (await details(client, first))["value"]
            assert a["count"] == 1 and a["app"] == "demo"
            assert (await details(client, first))["value"]["count"] == (
                1 if options.get("persistent") is False else 2
            )
            assert "error" in await details(client, first, "second")
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=server), base_url="http://test:8000"
            ) as outsider:
                assert "error" in await details(outsider, first)
            async with channel(server, cookie, first, prefix=prefix) as (opened, send, recv):
                assert opened["type"] == "websocket.accept", opened
                await send({"op": "subscribe", "binderId": "a", "path": "editor"})
                assert server_message((await recv())["text"])["op"] == "snapshot"
                async with channel(server, cookie, second, prefix=prefix) as (
                    other,
                    send_b,
                    recv_b,
                ):
                    assert other["type"] == "websocket.accept"
                    await send_b({"op": "subscribe", "binderId": "b", "path": "editor"})
                    await recv_b()
                    await send(
                        {
                            "op": "change",
                            "binderId": "a",
                            "path": "",
                            "evt": "upd_value",
                            "value": "saved",
                            "attr": {},
                        }
                    )
                    assert server_message((await recv_b())["text"])["value"] == "saved"
                assert (await details(client, second))["value"]["text"] == "saved"
            if "spawner" not in options:
                registry = server.applications["demo"].registry
                registry.release_page_instance(
                    second, connection_id=a["user"].removeprefix("guest_")
                )
                restored = (await details(client, second))["value"]
                assert restored["count"] == 1 and restored["text"] == "saved"
            async with channel(server, cookie, second, prefix=prefix) as (again, send, recv):
                assert again["type"] == "websocket.accept"
                auth = server.applications["_auth"].store
                auth.save_user(
                    {
                        "identity": "mario",
                        "password_hash": auth.hash_password("pw"),
                        "groups": [],
                        "tags": [],
                        "status": "confirmed",
                    }
                )
                login = await client.post(
                    "/_auth/login", json={"identity": "mario", "password": "pw"}
                )
                assert login.status_code == 200, login.text
                for pid in (first, second):
                    result = (await details(client, pid))["value"]
                    assert result["user"] == result["rebound"] == "mario"
                    assert result["text"] is None
                await send({"op": "subscribe", "binderId": "old", "path": "editor"})
                assert (await recv())["code"] == 1008
            cookie = "; ".join(f"{key}={value}" for key, value in client.cookies.items())
            async with channel(server, cookie, second, prefix=prefix) as (fresh, send, recv):
                assert fresh["type"] == "websocket.accept", fresh
                logout = await client.post("/_auth/logout")
                assert logout.status_code == 200, logout.text
                await send({"op": "subscribe", "binderId": "x", "path": "editor"})
                assert (await recv())["code"] == 1008


SCOPED_PAGE = """
from gramlot import endpoint
from gramlot_py_server.kajennspa import Page as BasePage

class Page(BasePage):
    def main(self, root):
        root.div("Concurrency")

    @endpoint
    def meet(self):
        return self.application.rendezvous.wait(timeout=4)

    @endpoint
    def visit(self, target=None, write=None):
        with self.page_store(target, path="record") as branch:
            if write is not None:
                branch.set_item("value", write)
            return branch.get_item("value")

    @endpoint
    async def scopes(self, value=None):
        result = []
        for access in (self.page_store, self.connection_store, self.user_store):
            async with access(path="preferences") as branch:
                if value is not None:
                    branch.set_item("name", value)
                result.append(branch.get_item("name"))
        return result

    @endpoint
    def hold(self):
        with self.page_store(path="record") as data:
            data.set_item("value", "inside")
            self.application.entered.set()
            assert self.application.release.wait(5)
        return True

    @endpoint
    def other_branch(self):
        self.application.waiting.set()
        with self.page_store(path="other") as data:
            self.application.acquired.set()
            data.set_item("flag", True)
        return True
"""


async def scoped_rpc(client, page_id, name, branch="pages", **params):
    envelope = dict(pageId=page_id, id=name, name=name, contentType="data", params=params)
    response = await client.post(
        f"/demo/{branch}/gramlot/rpc", content=to_tytx(envelope),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200, response.text
    return server_message(response.text)


@pytest.mark.asyncio
async def test_independent_sync_requests_can_meet_in_the_pool(tmp_path):
    async with running(tmp_path, page_source=SCOPED_PAGE) as server:
        app = server.applications["demo"]
        app.rendezvous = threading.Barrier(2)
        transport = httpx.ASGITransport(app=server)
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test:8000") as first,
            httpx.AsyncClient(transport=transport, base_url="http://test:8000") as second,
        ):
            a, _ = await open_page(first, "/demo/pages")
            b, _ = await open_page(second, "/demo/pages")
            for client, pid in ((second, b), (first, a)):
                result = await asyncio.gather(
                    scoped_rpc(first, a, "meet"), scoped_rpc(client, pid, "meet")
                )
                assert {r.get("value") for r in result} == {0, 1}, result


@pytest.mark.asyncio
@pytest.mark.parametrize("persistent", [True, False])
async def test_store_scope_is_per_page_visit_and_user(tmp_path, persistent):
    async with running(tmp_path, page_source=SCOPED_PAGE, persistent=persistent) as server:
        transport = httpx.ASGITransport(app=server)
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test:8000") as client,
            httpx.AsyncClient(transport=transport, base_url="http://test:8000") as other,
        ):
            a, _ = await open_page(client, "/demo/pages")
            b, _ = await open_page(client, "/demo/second")
            c, _ = await open_page(other, "/demo/pages")
            assert (await scoped_rpc(client, a, "scopes", value="A"))["value"] == ["A"] * 3
            assert (await scoped_rpc(client, a, "scopes"))["value"] == ["A"] * 3
            assert (await scoped_rpc(client, b, "scopes", branch="second"))["value"] == [None, "A", "A"]
            assert (await scoped_rpc(other, c, "scopes"))["value"] == [None] * 3
            assert (await scoped_rpc(client, a, "visit", target=b, write="B"))["value"] == "B"
            assert (await scoped_rpc(client, b, "visit", branch="second"))["value"] == "B"
            assert "error" in await scoped_rpc(other, c, "visit", target=b, write="denied")
            assert (await scoped_rpc(client, b, "visit", branch="second"))["value"] == "B"


@pytest.mark.asyncio
async def test_store_excludes_other_branches_but_not_other_pages(tmp_path):
    async with running(tmp_path, page_source=SCOPED_PAGE) as server:
        app = server.applications["demo"]
        app.entered, app.release = threading.Event(), threading.Event()
        app.waiting, app.acquired = threading.Event(), threading.Event()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://test:8000"
        ) as client:
            a, _ = await open_page(client, "/demo/pages")
            b, _ = await open_page(client, "/demo/pages")
            tasks = [asyncio.create_task(scoped_rpc(client, a, "hold"))]
            try:
                assert await asyncio.to_thread(app.entered.wait, 2)
                tasks.append(asyncio.create_task(scoped_rpc(client, a, "other_branch")))
                assert await asyncio.to_thread(app.waiting.wait, 2)
                reply = await asyncio.wait_for(scoped_rpc(client, b, "visit", write="free"), 2)
                assert reply["value"] == "free"
                assert not app.acquired.is_set()
            finally:
                app.release.set()
                results = await asyncio.gather(*tasks)
            assert all(r["value"] for r in results), results
            assert app.acquired.is_set()

@pytest.mark.asyncio
async def test_websocket_change_waits_for_rpc_store_access(tmp_path):
    async with running(tmp_path, page_source=SCOPED_PAGE) as server:
        app = server.applications["demo"]
        app.entered, app.release = threading.Event(), threading.Event()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://test:8000"
        ) as client:
            pid, cookie = await open_page(client, "/demo/pages")
            await scoped_rpc(client, pid, "visit", write="start")
            async with channel(server, cookie, pid, prefix="/demo/pages") as (_, send, recv):
                await send(dict(op="subscribe", binderId="a", path="record"))
                assert server_message((await recv())["text"])["op"] == "snapshot"
                task = asyncio.create_task(scoped_rpc(client, pid, "hold"))
                try:
                    assert await asyncio.to_thread(app.entered.wait, 2)
                    assert server_message((await recv())["text"])["value"] == "inside"
                    await send(dict(op="change", binderId="a", path="value",
                                    evt="upd_value", value="socket", attr={}))
                    await send(dict(op="subscribe", binderId="b", path="record"))
                    snapshot = asyncio.create_task(recv())
                    assert not (await asyncio.wait([snapshot], timeout=.05))[0]
                finally:
                    app.release.set()
                    await task
                assert server_message((await snapshot)["text"])["op"] == "snapshot"
                assert (await scoped_rpc(client, pid, "visit"))["value"] == "socket"


class _NamedSession:
    """The object a test database gives a call: it returns its database name."""

    def __init__(self, name):
        self.name = name

    def fetch(self):
        return self.name


class _NamedHandler(DbHandlerBase):
    def page_db(self, native):
        return native

    def async_page_db(self, native):
        return self.async_view(native)


    """A Kajenn database handler that gives each call a ``_NamedSession``."""

    terminals = ("fetch",)

    def add_database(self, name, params):
        pass

    def take(self, name, call):
        return _NamedSession(name)

    def release(self, call):
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("with_default", [True, False])
async def test_page_and_store_select_kajenn_databases_by_name(tmp_path, with_default):
    app = Application(mount="")
    dispatcher = app.add_pages("pages", tmp_path)
    server = BaseServer(applications=[app])
    if with_default:
        server.add_database("default", {}, _NamedHandler)
    server.add_database("reports", {}, _NamedHandler)
    call = server.requests.register({"type": "http", "path": "/pages"})
    try:
        page = Page(application=app)
        store = PageStore()
        store._application = lambda: dispatcher.gramlot_server.application
        names = [None, "reports"] if with_default else ["reports"]
        for host in (page, store):
            for name in names:
                assert host.get_db(name).fetch() == (name or "default")
                assert await host.get_async_db(name).fetch() == (name or "default")
    finally:
        await call.run_cleanups()
        server.requests.unregister(call)


@pytest.mark.asyncio
async def test_soft_pause_waits_for_both_spa_tabs(tmp_path):
    async with running(tmp_path) as server, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=server), base_url="http://test:8000"
    ) as client:
        app = server.applications["demo"]
        prefix = "/demo/pages"
        first, cookie = await open_page(client, prefix)
        second, _ = await open_page(client, prefix)
        async with (
            channel(server, cookie, first, prefix=prefix) as (_, send, recv),
            channel(server, cookie, second, prefix=prefix) as (_, send_b, recv_b),
        ):
            pause = asyncio.create_task(app.soft_pause())
            for receive, page in [(recv, first), (recv_b, second)]:
                assert server_message((await receive())["text"]) == dict(op="prepare_suspend", pageId=page)
            await send({"op": "ready_to_suspend"})
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(pause), 0.05)
            await send_b({"op": "ready_to_suspend"})
            await asyncio.wait_for(pause, 1)
            assert (await recv())["code"] == (await recv_b())["code"] == 1013
        app.soft_resume()
        for pid in (first, second):
            async with channel(server, cookie, pid, prefix=prefix) as (opened, send, recv):
                assert opened["type"] == "websocket.accept"
                await send({"op": "resume"})
                assert server_message((await recv())["text"]) == dict(op="resumed", pageId=pid)
                await send({"op": "subscribe", "binderId": "a", "path": "editor"})
                assert server_message((await recv())["text"])["op"] == "snapshot"
