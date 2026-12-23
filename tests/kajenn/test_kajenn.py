import asyncio
import subprocess
import threading
import datetime
import json
import re
from contextlib import asynccontextmanager
from importlib.resources import files

import httpx
import pytest
from kajenn import AsgiServer
from kajenn.config.templates import DefaultConfiguration
from kajenn_support import auth_site, running_kajenn

from conformance_checks import conformance_pages
from http_rules import (NO_STORE_URLS, REFUSED_ON_A_PAGE, RUNTIME_URL, THEME_URL, check_no_cache, check_no_store,
                        check_owner_cookie, check_refusal, rules_pages, standard_css)
from index_html_checks import INDEX_HTML_MISSING, INDEX_HTML_PATHS, title_of, titled_pages
from gramlot_py_server.kajenn import Application
from rpc_checks import RPC_HEADERS, envelope, rpc_outcome, rpc_source, rpc_value, server_message


def test_public_api_excludes_the_generic_asgi_factory():
    from gramlot_py_server import kajenn

    assert kajenn.__all__ == ["Application"]
    assert not hasattr(kajenn, "create_application")


PAGE = """from gramlot import Page as BasePage, source
class Page(BasePage):
    title = 'Test page'
    def main(self, root): root.h1('Hello')
    @source
    def details(self, root, name='Ada'): root.p(name)
    @source
    def kind(self, root, value): root.p(type(value).__name__)
    @source
    def fail_lookup(self, root): raise LookupError('application lookup')
    @source
    def fail_runtime(self, root): raise RuntimeError('application runtime')
"""

NESTED_PAGE = """from gramlot import Page as BasePage
class Page(BasePage):
    title = 'Nested'
    def main(self, root): root.h1('Nested')
"""


def site(pages, *, raw=True):
    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            application = cfg.applications().application(
                code="pages", mount="page", app_class=Application, pages=pages
            )
            if raw:
                application.request(body="raw")

    return AsgiServer(config=Site)


@asynccontextmanager
async def client_for(server, *, base_url="http://test/page", raise_app_exceptions=False, **options):
    transport = httpx.ASGITransport(app=server, raise_app_exceptions=raise_app_exceptions)
    async with running_kajenn(server), httpx.AsyncClient(transport=transport, base_url=base_url, **options) as client:
        yield client


def page_id_of(document):
    return re.search(r'"pageId":"([^"]+)"', document.text).group(1)


@pytest.mark.asyncio
async def test_protocol_owner_limits_asset_and_close(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)
    server = site(tmp_path)
    async with client_for(server) as client:
        document = await client.get("/")
        assert document.status_code == 200
        assert document.headers["content-type"].startswith("text/html")
        assert document.headers["cache-control"] == "no-store"
        assert "httponly" in document.headers["set-cookie"].lower()
        page_id = page_id_of(document)
        expected_close = "/page/gramlot/close"
        assert f'"closeUrl":"{expected_close}"' in document.text
        asset = await client.get("/assets/gramlot.js")
        assert asset.status_code == 200
        assert asset.headers["content-type"].startswith("text/javascript")
        assert '"rpcUrl":"/page/gramlot/rpc"' in document.text

        async def rpc(sender, *args, **kwargs):
            return await sender.post("/gramlot/rpc", content=envelope(page_id, *args, **kwargs),
                                     headers=RPC_HEADERS)

        main = await rpc(client)
        assert main.status_code == 200
        assert main.headers["content-type"].startswith("application/jsonl")
        assert main.headers["x-tytx-transport"] == "jsonl"
        assert main.headers["cache-control"] == "no-store"
        assert rpc_source(main.text).nodes[0].value == "Hello"
        remote = await rpc(client, "details", {"name": "Grace"})
        assert rpc_source(remote.text).nodes[0].value == "Grace"
        # The raw body reaches call as TYTX text: the date arrives typed, decoded once by the core.
        typed = await rpc(client, "kind", {"value": datetime.date(2020, 1, 1)})
        assert rpc_source(typed.text).nodes[0].value == "date"
        assert rpc_outcome((await rpc(client, "missing")).text) == "not_found"
        for method in ("fail_lookup", "fail_runtime"):
            response = await rpc(client, method)
            assert response.status_code == 200
            assert rpc_outcome(response.text) == "application_error"
        assert (await client.post("/gramlot/rpc", content="{}",
                                  headers={"content-type": "text/plain"})).status_code == 415
        assert (await client.post("/gramlot/rpc", content="broken", headers=RPC_HEADERS)).status_code == 400
        assert (await client.post("/gramlot/rpc", content=b"\xff", headers=RPC_HEADERS)).status_code == 400
        assert (await client.post("/gramlot/close", content="{}", headers=RPC_HEADERS)).status_code == 400
        transport = httpx.ASGITransport(app=server)
        async with httpx.AsyncClient(transport=transport, base_url="http://test/page") as outsider:
            assert rpc_outcome((await rpc(outsider)).text) == "page_expired"
            assert (await outsider.post("/gramlot/close", json={"pageId": page_id})).status_code == 200
            assert (await rpc(client)).status_code == 200
        assert (await client.post("/gramlot/close", json={"pageId": page_id})).json() == {"ok": True}
        assert rpc_outcome((await rpc(client)).text) == "page_expired"


@pytest.mark.asyncio
async def test_multi_segment_page_paths(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)
    (tmp_path / "admin" / "users").mkdir(parents=True)
    (tmp_path / "admin" / "users" / "detail.py").write_text(NESTED_PAGE)
    async with client_for(site(tmp_path)) as client:
        nested = await client.get("/admin/users/detail")
        assert nested.status_code == 200
        assert "<title>Nested</title>" in nested.text
        main = await client.post("/gramlot/rpc", content=envelope(page_id_of(nested)), headers=RPC_HEADERS)
        assert rpc_source(main.text).nodes[0].value == "Nested"
        assert (await client.get("/admin/users/missing")).status_code == 404
        assert (await client.get("/admin/_private")).status_code == 404


@pytest.mark.asyncio
async def test_http_method_filter(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)
    async with client_for(site(tmp_path)) as client:
        assert (await client.post("/", json={})).status_code == 405
        assert (await client.get("/gramlot/rpc")).status_code == 405
        assert (await client.put("/assets/gramlot.js")).status_code == 405
        head = await client.head("/assets/gramlot.js")
        assert head.status_code == 200
        assert head.content == b""


@pytest.mark.asyncio
async def test_requires_raw_body(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)
    async with client_for(site(tmp_path, raw=False)) as client:
        page_id = page_id_of(await client.get("/"))
        main = await client.post("/gramlot/rpc", content=envelope(page_id), headers=RPC_HEADERS)
        assert main.status_code == 500


STRICT_CSP = "script-src 'nonce-{nonce}'; object-src 'none'; base-uri 'none'"
# The policy sent with the default library source "cdn": the core adds the jsDelivr origin to script-src.
SENT_CSP = "script-src 'nonce-{nonce}' https://cdn.jsdelivr.net; object-src 'none'; base-uri 'none'"
BOOTSTRAP = re.compile(
    r'<script type="module" nonce="([^"]+)">import \{PageBootstrap\} from ("[^"]+");'
    r"await new PageBootstrap\((.+)\)\.run\(\);</script>"
)


@pytest.mark.asyncio
async def test_the_site_recipe_passes_the_library_source(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)

    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            cfg.applications().application(
                code="pages", mount="page", app_class=Application, pages=tmp_path,
                content_security_policy=STRICT_CSP, library_source="local",
            ).request(body="raw")

    async with client_for(AsgiServer(config=Site)) as client:
        document = await client.get("/")
        nonce = BOOTSTRAP.search(document.text).group(1)
        assert document.headers["content-security-policy"] == STRICT_CSP.replace("{nonce}", nonce)
        html_tag = re.search(r'<html\b[^>]*>', document.text).group(0)
        assert 'data-gramlot-library-source="local"' in html_tag
        assert 'data-gramlot-theme-root="/page/themes/"' in html_tag


@pytest.mark.asyncio
async def test_mount_companions_and_content_security_policy(tmp_path):
    pages = tmp_path / "pages"
    (pages / "themes").mkdir(parents=True)
    (pages / "index.py").write_text(
        "from gramlot import Page as Base\n"
        "class Page(Base):\n"
        "    css = ['/themes/theme.css', 'local.css']\n"
        "    def main(self, root): root.h1('Styled')\n"
    )
    (pages / "index.css").write_text("h1 { color: red; }")
    (pages / "index.js").write_text("export class Logic {}")
    (pages / "index.md").write_text("# Readme")
    (pages / "themes" / "theme.css").write_text("body { margin: 0; }")
    (tmp_path / "outside.css").write_text("secret")
    (pages / "escape.css").symlink_to(tmp_path / "outside.css")

    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            cfg.applications().application(
                code="pages", mount="page", app_class=Application, pages=pages,
                content_security_policy=STRICT_CSP,
            ).request(body="raw")

    async with client_for(AsgiServer(config=Site)) as client:
        document = await client.get("/")
        nonce, runtime, argument = BOOTSTRAP.search(document.text).groups()
        assert document.headers["content-security-policy"] == SENT_CSP.replace("{nonce}", nonce)
        assert json.loads(runtime) == "/page/assets/gramlot.js"
        resources = json.loads(argument)["resources"]
        assert resources["css"] == [
            *standard_css("/page"), "/page/themes/theme.css", "local.css", "/page/index.css"
        ]
        assert resources["js"] == [{"url": "/page/index.js?v=2baf5d2a9360d106", "group": None}]
        for url, media_type in (("/themes/theme.css", "text/css"),
                                ("/index.css", "text/css"),
                                ("/index.js", "text/javascript")):
            response = await client.get(url)
            assert response.status_code == 200
            assert response.headers["content-type"].startswith(media_type)
            head = await client.head(url)
            assert head.status_code == 200 and head.content == b""
        for url in ("/index.py", "/index.md", "/missing.css", "/escape.css"):
            assert (await client.get(url)).status_code == 404
        assert (await client.post("/index.css")).status_code == 405


PAGE_MODULE = """import {Page as BasePage} from '@gramlot/gramlot/page';
export class Page extends BasePage { main(root) { root.h1('JavaScript version'); } }
export class Logic { greet() { return 'Hello'; } }
"""


@pytest.mark.asyncio
async def test_page_module_is_served_for_its_logic(tmp_path):
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "foo.py").write_text(
        "from gramlot import Page as Base\n"
        "class Page(Base):\n"
        "    def main(self, root): root.h1('Module')\n"
    )
    (pages / "foo.js").write_text(PAGE_MODULE)
    async with client_for(site(pages)) as client:
        argument = json.loads(BOOTSTRAP.search((await client.get("/foo")).text).group(3))
        assert argument["resources"]["js"] == [{"url": "/page/foo.js?v=321c65323877c09d", "group": None}]
        response = await client.get("/foo.js")
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/javascript; charset=utf-8"
        assert response.text == PAGE_MODULE
        head = await client.head("/foo.js")
        assert head.status_code == 200 and head.content == b""
        assert (await client.get("/foo.py")).status_code == 404


@pytest.mark.asyncio
async def test_assets_and_redirect_of_the_bare_mount_path(tmp_path):
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "index.py").write_text(
        "from gramlot import Page as Base\n"
        "class Page(Base):\n"
        "    def main(self, root): root.h1('Index')\n"
    )
    (tmp_path / "logo.svg").write_text("<svg/>")
    (tmp_path / "notices.json").write_text("[]")
    assets = {
        "/assets/branding/logo.svg": {"file": tmp_path / "logo.svg", "type": "image/svg+xml"},
        "/gallery/dist/notices.json": {"file": str(tmp_path / "notices.json"), "type": "application/json"},
    }

    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            cfg.applications().application(
                code="pages", mount="page", app_class=Application, pages=pages, assets=assets,
            ).request(body="raw")

    async with client_for(AsgiServer(config=Site), base_url="http://test") as client:
        for url, media_type, body in (("/page/assets/branding/logo.svg", "image/svg+xml", b"<svg/>"),
                                      ("/page/gallery/dist/notices.json", "application/json", b"[]")):
            response = await client.get(url)
            assert response.status_code == 200
            assert response.headers["content-type"] == media_type
            assert response.content == body
            head = await client.head(url)
            assert head.status_code == 200 and head.content == b""
        assert (await client.post("/page/assets/branding/logo.svg")).status_code == 405
        for url in ("/page/assets/branding/other.svg", "/assets/branding/logo.svg"):
            assert (await client.get(url)).status_code == 404
        response = await client.get("/page")
        assert response.status_code == 301 and response.headers["location"] == "/page/"
        response = await client.get("/page?a=1")
        assert response.status_code == 301 and response.headers["location"] == "/page/?a=1"
        assert (await client.get("/page/")).status_code == 200


CORE_THEME = files("gramlot").joinpath("resources", "themes", "gramlot-base", "theme.css").read_bytes()


@pytest.mark.asyncio
async def test_core_themes_below_the_mount_path(tmp_path):
    pages = tmp_path / "pages"
    (pages / "themes").mkdir(parents=True)
    (pages / "index.py").write_text(
        "from gramlot import Page as Base\n"
        "class Page(Base):\n"
        "    css = ['/themes/gramlot-base/theme.css']\n"
        "    def main(self, root): root.h1('Themed')\n"
    )
    (pages / "themes" / "own.css").write_text("h1 { color: red; }")
    async with client_for(site(pages), base_url="http://test") as client:
        response = await client.get("/page/themes/gramlot-base/theme.css")
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/css; charset=utf-8"
        assert response.content == CORE_THEME
        head = await client.head("/page/themes/gramlot-base/theme.css")
        assert head.status_code == 200 and head.content == b""
        readme = await client.get("/page/themes/gramlot-base/README.md")
        assert readme.headers["content-type"] == "text/markdown; charset=utf-8"
        assert (await client.post("/page/themes/gramlot-base/theme.css")).status_code == 405
        assert (await client.get("/page/themes/gramlot-base/missing.css")).status_code == 404
        assert (await client.get("/page/themes/own.css")).content == b"h1 { color: red; }"


@pytest.mark.asyncio
async def test_empty_mount_serves_the_pages_at_the_site_root(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)

    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            cfg.applications().application(
                code="pages", mount="", app_class=Application, pages=tmp_path,
            ).request(body="raw")

    async with client_for(AsgiServer(config=Site), base_url="http://test") as client:
        document = await client.get("/")
        assert document.status_code == 200
        assert '"rpcUrl":"/gramlot/rpc"' in document.text
        assert "Path=/;" in document.headers["set-cookie"]
        main = await client.post("/gramlot/rpc", content=envelope(page_id_of(document)), headers=RPC_HEADERS)
        assert main.status_code == 200
        assert (await client.get("/assets/gramlot.js")).status_code == 200


@pytest.mark.asyncio
async def test_index_html_opens_the_page_of_its_folder(tmp_path):
    async with client_for(site(titled_pages(tmp_path))) as client:
        for path, title in INDEX_HTML_PATHS:
            response = await client.get(path)
            assert response.status_code == 200, path
            assert title_of(response.text) == title, path
        for path in INDEX_HTML_MISSING:
            assert (await client.get(path)).status_code == 404, path


@pytest.mark.asyncio
async def test_shutdown_forgets_every_page(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)
    server = site(tmp_path)
    async with client_for(server) as client:
        page_id = page_id_of(await client.get("/"))
        main = await client.post("/gramlot/rpc", content=envelope(page_id), headers=RPC_HEADERS)
        assert main.status_code == 200
        await server.applications["pages"].on_shutdown()
        expired = await client.post("/gramlot/rpc", content=envelope(page_id), headers=RPC_HEADERS)
        assert rpc_outcome(expired.text) == "page_expired"


@pytest.mark.asyncio
async def test_auth_capability_evaluates_the_avatar_tags(tmp_path, tmp_path_factory):
    conformance_pages(tmp_path)
    async with client_for(auth_site(tmp_path, tmp_path_factory.mktemp("auth"))) as client:
        document = await client.get("/")
        assert '"capabilities":["auth","upload"]' in document.text
        page_id = page_id_of(document)

        async def check_endpoint_auth(auth=None):
            response = await client.post(
                "/gramlot/rpc", content=envelope(page_id, "check_endpoint_auth", content_type="data"),
                headers=RPC_HEADERS, auth=auth)
            assert response.status_code == 200
            return server_message(response.text)

        assert (await check_endpoint_auth())["error"]["code"] == "not_authenticated"
        assert (await check_endpoint_auth(("bob", "bob-secret")))["error"]["code"] == "not_authorized"
        assert (await check_endpoint_auth(("ada", "ada-secret")))["value"] == "allowed"
        # Basic credentials authorize one call. The next anonymous call stays anonymous.
        assert (await check_endpoint_auth())["error"]["code"] == "not_authenticated"
        # An endpoint without a rule runs for anyone.
        anonymous = await client.post(
            "/gramlot/rpc", content=envelope(page_id, "check_endpoint", {"value": 3}, content_type="data"),
            headers=RPC_HEADERS)
        assert rpc_value(anonymous.text) == 3

@pytest.mark.asyncio
async def test_source_auth_filters_each_request_avatar(tmp_path, tmp_path_factory):
    conformance_pages(tmp_path)
    async with client_for(auth_site(tmp_path, tmp_path_factory.mktemp("auth"))) as client:
        page_id = page_id_of(await client.get("/"))
        for identity, allowed in [
            (None, False),
            (("bob", "bob-secret"), False),
            (("ada", "ada-secret"), True),
            (None, False),
        ]:
            response = await client.post(
                "/gramlot/rpc", content=envelope(page_id, "check_fragment_auth"),
                headers=RPC_HEADERS, auth=identity,
            )
            assert response.status_code == 200
            tree = rpc_source(response.text)
            assert tree.nodes[0].value == "check-public"
            assert len(tree.nodes) == (2 if allowed else 1)
            if allowed:
                assert tree.nodes[1].value.nodes[0].value == "check-refused"


@pytest.mark.asyncio
@pytest.mark.parametrize("mount", ["", "ui"])
@pytest.mark.parametrize("folder", ["index", "other", "assets/index", "assets/other"])
async def test_folder_page_companions_preserve_index_segments(tmp_path, mount, folder):
    pages = tmp_path / "pages"
    directory = pages / folder
    directory.mkdir(parents=True)
    name = directory.name
    (directory / f"{name}.py").write_text(PAGE)
    (directory / f"{name}.js").write_text("export class Logic {}")
    (directory / f"{name}.css").write_text("h1 { color: red; }")
    (tmp_path / "outside.js").write_text("secret")
    (directory / "escape.js").symlink_to(tmp_path / "outside.js")

    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            cfg.applications().application(
                code="pages", mount=mount, app_class=Application, pages=pages,
            ).request(body="raw")

    prefix = f"/{mount}" if mount else ""
    async with client_for(AsgiServer(config=Site), base_url="http://test", raise_app_exceptions=True) as client:
        paths = [f"/{folder}", f"/{folder}/index.html"]
        if folder == "index":
            paths.extend(["/", "/index.html"])
        for path in paths:
            document = await client.get(prefix + path)
            assert document.status_code == 200, path
            resources = json.loads(BOOTSTRAP.search(document.text).group(3))["resources"]
            assert resources["js"] == [{"url": f"{prefix}/{folder}/{name}.js?v=2baf5d2a9360d106", "group": None}]
            assert f"{prefix}/{folder}/{name}.css" in resources["css"]
        for suffix, media_type, body in (("js", "text/javascript", "export class Logic {}"),
                                         ("css", "text/css", "h1 { color: red; }")):
            url = f"{prefix}/{folder}/{name}.{suffix}"
            response = await client.get(url)
            assert response.status_code == 200, url
            assert response.text == body
            assert response.headers["content-type"] == f"{media_type}; charset=utf-8"
            head = await client.head(url)
            assert head.status_code == 200 and head.content == b""
            assert (await client.post(url)).status_code == 405
        for filename in (f"{name}.py", "missing.js", "escape.js"):
            url = f"{prefix}/{folder}/{filename}"
            assert (await client.get(url)).status_code == 404, url
            if filename.endswith(".js"):
                assert (await client.head(url)).status_code == 404, url
        if mount:
            assert (await client.get(f"/{folder}/{name}.js")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("mount", ["", "ui"])
async def test_configured_assets_preserve_index_segments(tmp_path, mount):
    pages = tmp_path / "pages"
    pages.mkdir()
    asset = tmp_path / "logo.svg"
    asset.write_text("<svg/>")
    assets = {path: {"file": asset, "type": "image/svg+xml"}
              for path in ("/index/logo.svg", "/assets/index/logo.svg")}

    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            cfg.applications().application(
                code="pages", mount=mount, app_class=Application, pages=pages, assets=assets,
            ).request(body="raw")

    prefix = f"/{mount}" if mount else ""
    async with client_for(AsgiServer(config=Site), base_url="http://test", raise_app_exceptions=True) as client:
        for path in assets:
            url = prefix + path
            response = await client.get(url)
            assert response.status_code == 200, url
            assert response.text == "<svg/>"
            assert response.headers["content-type"] == "image/svg+xml"
            head = await client.head(url)
            assert head.status_code == 200 and head.content == b""
            assert (await client.post(url)).status_code == 405
        for path in ("/logo.svg", "/assets/logo.svg", "/assets/index/missing.svg"):
            assert (await client.get(prefix + path)).status_code == 404, path


@pytest.mark.asyncio
async def test_http_rules_of_the_shared_base(tmp_path):
    folder, assets = rules_pages(tmp_path)

    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            cfg.applications().application(
                code="pages", mount="page", app_class=Application, pages=folder, assets=assets,
            ).request(body="raw")

    async with client_for(AsgiServer(config=Site)) as client:
        for method in REFUSED_ON_A_PAGE:
            response = await client.request(method, "/")
            check_refusal(method, response.status_code, response.headers)
        for url in NO_STORE_URLS:
            check_no_store(url, (await client.get(url)).headers)
        check_no_cache(RUNTIME_URL, (await client.get(RUNTIME_URL)).headers)
        check_no_cache(THEME_URL, (await client.get(THEME_URL)).headers)
        check_no_cache(RUNTIME_URL, (await client.head(RUNTIME_URL)).headers)
        check_no_cache(THEME_URL, (await client.head(THEME_URL)).headers)
        for url in ("/gramlot/rpc", "/gramlot/close"):
            response = await client.get(url)
            check_refusal("GET", response.status_code, response.headers, "POST")
        for url in ("/assets/gramlot.js", "/themes/gramlot-base/theme.css", "/index.css", "/extra/logo.svg"):
            response = await client.post(url)
            check_refusal("POST", response.status_code, response.headers, "GET, HEAD")
            check_no_store(url, response.headers)
        first = await client.get("/")
        owner = check_owner_cookie(first.headers["set-cookie"], "/page")
        assert check_owner_cookie((await client.get("/")).headers["set-cookie"], "/page") == owner
        redirect = await client.get("http://test/page", follow_redirects=False)
        assert redirect.status_code == 301
        check_no_store("/page", redirect.headers)


class Avatar:
    """What the application needs of a Kajenn avatar: its tags."""

    def __init__(self, *tags):
        self.tags = list(tags)


def test_auth_rules_are_evaluated_against_the_identity_of_the_call(tmp_path):
    server = Application(tmp_path, code="pages", mount="page").gramlot_server
    assert server.evaluate_auth(None, owner="a", identity=None) is None
    assert server.evaluate_auth("admin", owner="a", identity=None) == "not_authenticated"
    assert server.evaluate_auth("admin", owner="a", identity=Avatar("staff")) == "not_authorized"
    assert server.evaluate_auth("admin", owner="a", identity=Avatar("admin", "staff")) is None
    # Nothing is kept between calls: the same owner with another identity is judged on that identity.
    assert server.evaluate_auth("admin", owner="a", identity=Avatar("staff")) == "not_authorized"
    assert not hasattr(server, "owner_tags") and not hasattr(server, "record_avatar")


def test_mount_path_is_the_kajenn_mount(tmp_path):
    assert Application(tmp_path, code="pages", mount="page").mount_path == "/page"
    assert Application(tmp_path, code="pages", mount="").mount_path == ""
    with pytest.raises(TypeError, match="mount_path"):
        Application(tmp_path, code="pages", mount="page", mount_path="/other")


STORAGE_PAGE = """from gramlot import Page as BasePage, endpoint
class Page(BasePage):
    def main(self, root): root.h1('Storage')
    @endpoint
    def note(self, **kwargs):
        return self.storage.node('lessons:notes/first.md').read_text()
    @endpoint
    def is_application(self, **kwargs):
        return type(self.application).__name__
"""


@pytest.mark.asyncio
async def test_page_storage_is_the_storage_of_the_kajenn_server(tmp_path):
    pages, lessons = tmp_path / "pages", tmp_path / "lessons"
    (lessons / "notes").mkdir(parents=True)
    pages.mkdir()
    (pages / "index.py").write_text(STORAGE_PAGE)
    (lessons / "notes" / "first.md").write_text("first note")

    class Site(DefaultConfiguration):
        def storage_mounts(self, section):
            super().storage_mounts(section)
            section.local(name="lessons", base_path=str(lessons))

        def applications_section(self, cfg):
            cfg.applications().application(
                code="pages", mount="page", app_class=Application, pages=pages).request(body="raw")

    async with client_for(AsgiServer(config=Site)) as client:
        opened = page_id_of(await client.get("/"))
        for name, value in (("note", "first note"), ("is_application", "Application")):
            response = await client.post("/gramlot/rpc", content=envelope(opened, name, content_type="data"),
                                         headers=RPC_HEADERS)
            assert rpc_value(response.text) == value

@pytest.mark.asyncio
async def test_independent_sync_requests_can_meet_in_the_pool(tmp_path):
    (tmp_path / "index.py").write_text("""from gramlot import Page as BasePage, endpoint
class Page(BasePage):
    def main(self, root): root.div()
    @endpoint
    def meet(self):
        return self.application.rendezvous.wait(timeout=4)
""")
    server = site(tmp_path)
    async with client_for(server) as client:
        server.applications["pages"].rendezvous = threading.Barrier(2)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://test/page"
        ) as other:
            async def visit(sender):
                pid = page_id_of(await sender.get("/"))
                response = await sender.post("/gramlot/rpc", headers=RPC_HEADERS,
                    content=envelope(pid, "meet", content_type="data"))
                return server_message(response.text)["value"]

            assert sorted(await asyncio.gather(visit(client), visit(other))) == [0, 1]


@pytest.mark.asyncio
async def test_login_recognises_only_refusals_of_main(tmp_path, tmp_path_factory):
    (tmp_path / 'index.py').write_text("""from gramlot import Page as BasePage
class Page(BasePage):
    def pageAuthTags(self): return 'admin'
    def main(self, root): root.div('Welcome')
""")
    cases = []
    async with client_for(auth_site(tmp_path, tmp_path_factory.mktemp("auth"))) as client:
        page_id = page_id_of(await client.get("/"))
        request = envelope(page_id)
        for auth, expected in [(None, "not_authenticated"), (("bob", "bob-secret"), "not_authorized"),
                               (("ada", "ada-secret"), None)]:
            answer = await client.post("/gramlot/rpc", content=request, headers=RPC_HEADERS, auth=auth)
            assert answer.status_code == 200
            if expected is None:
                assert rpc_source(answer.text).nodes[0].value == "Welcome"
            else:
                assert rpc_outcome(answer.text) == expected
            cases.append([request, answer.text, expected])
            cases.append([envelope(page_id, "fragment"), answer.text, None])

    adapter = files('gramlot_py_server').joinpath('kajenn_login.js').read_text()
    # Execute the adapter's decision without starting a browser or showing a dialog.
    script = adapter[adapter.index('function refusal('):adapter.index('function panel(')] + """
const assert = require('node:assert/strict');
for (const [request, answer, expected] of JSON.parse(require('node:fs').readFileSync(0, 'utf8'))) {
    assert.equal(refusal(request, answer), expected);
}
"""
    subprocess.run(['node', '-e', script], input=json.dumps(cases), text=True, check=True)
