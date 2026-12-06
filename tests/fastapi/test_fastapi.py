import json
import re
from importlib.resources import files

from fastapi.testclient import TestClient
from genro_tytx import from_tytx

from gallery_checks import check_index_main, expected, gallery_collections, page_id, staged
from http_rules import (NO_STORE_URLS, REFUSED_ON_A_PAGE, RUNTIME_URL, THEME_URL, check_no_cache, check_no_store,
                        check_owner_cookie, check_refusal, rules_pages)
from index_html_checks import INDEX_HTML_MISSING, INDEX_HTML_PATHS, title_of, titled_pages
from fastapi import FastAPI
from gramlot_py_server.fastapi import Application, Pages, create_site
from rpc_checks import RPC_HEADERS, envelope, rpc_outcome, rpc_source
from site_checks import (SITE_URLS, check_site_applications, check_site_calls, check_site_pages,
                         site_calls, site_declarations)
from storage_checks import STORAGE_CALLS, add_lessons, check_storage, storage_folders

PAGE = """from gramlot import Page as BasePage, source
class Page(BasePage):
    title = 'Test page'
    def main(self, root): root.h1('Hello')
    @source
    def details(self, root, name='Ada'): root.p(name)
    @source
    def fail_lookup(self, root): raise LookupError('application lookup')
    @source
    def fail_runtime(self, root): raise RuntimeError('application runtime')
"""


def test_protocol_owner_limits_asset_and_close(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)
    app = Application(tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        document = client.get("/")
        assert document.status_code == 200
        page_id = re.search(r'"pageId":"([^"]+)"', document.text).group(1)
        assert '"closeUrl":"/gramlot/close"' in document.text
        asset = client.get("/assets/gramlot.js")
        assert asset.status_code == 200
        assert b"Gramlot" in asset.content
        assert '"rpcUrl":"/gramlot/rpc"' in document.text

        def rpc(sender, *args, **kwargs):
            return sender.post("/gramlot/rpc", content=envelope(page_id, *args, **kwargs), headers=RPC_HEADERS)

        main = rpc(client)
        assert main.status_code == 200
        assert main.headers["content-type"] == "application/json"
        assert from_tytx(rpc_source(main.text)).nodes[0].value == "Hello"
        remote = rpc(client, "details", {"name": "Grace"})
        assert from_tytx(rpc_source(remote.text)).nodes[0].value == "Grace"
        assert rpc_outcome(rpc(client, "missing").text) == "not_found"
        for method in ("fail_lookup", "fail_runtime"):
            response = rpc(client, method)
            assert response.status_code == 200
            assert rpc_outcome(response.text) == "application_error"
        assert client.post("/gramlot/rpc", content="{}", headers={"content-type": "text/plain"}).status_code == 415
        assert client.post("/gramlot/rpc", content=b"\xff", headers=RPC_HEADERS).status_code == 400
        assert client.post("/gramlot/rpc", content="{}", headers=RPC_HEADERS).status_code == 400
        assert client.post("/gramlot/close", content="{}", headers=RPC_HEADERS).status_code == 400
        outsider = TestClient(app)
        assert rpc_outcome(rpc(outsider).text) == "page_expired"
        assert outsider.post("/gramlot/close", json={"pageId": page_id}).status_code == 200
        assert rpc(client).status_code == 200
        assert client.post("/gramlot/close", json={"pageId": page_id}).json() == {"ok": True}
        assert rpc_outcome(rpc(client).text) == "page_expired"
    assert app.gramlot_pages.gramlot_server._pages == {}


def test_capacity_is_service_unavailable(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)
    client = TestClient(Application(tmp_path, max_pages=1))
    assert client.get("/").status_code == 200
    assert client.get("/").status_code == 503


def test_prefixed_close_url_matches_route(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)
    client = TestClient(Application(tmp_path, mount_path="/nested"))
    document = client.get("/nested/")
    assert document.status_code == 200
    assert '"closeUrl":"/nested/gramlot/close"' in document.text
    page_id = re.search(r'"pageId":"([^"]+)"', document.text).group(1)
    assert client.post("/nested/gramlot/close", json={"pageId": page_id}).status_code == 200
    closed = client.post("/nested/gramlot/rpc", content=envelope(page_id), headers=RPC_HEADERS)
    assert rpc_outcome(closed.text) == "page_expired"


STRICT_CSP = "script-src 'nonce-{nonce}'; object-src 'none'; base-uri 'none'"
# The policy sent with the default library source "cdn": the core adds the jsDelivr origin to script-src.
SENT_CSP = "script-src 'nonce-{nonce}' https://cdn.jsdelivr.net; object-src 'none'; base-uri 'none'"
BOOTSTRAP = re.compile(
    r'<script type="module" nonce="([^"]+)">import \{PageBootstrap\} from ("[^"]+");'
    r"await new PageBootstrap\((.+)\)\.run\(\);</script>"
)


def test_application_passes_the_library_source(tmp_path):
    (tmp_path / "index.py").write_text(PAGE)
    document = TestClient(Application(tmp_path, content_security_policy=STRICT_CSP, library_source="local")).get("/")
    nonce = BOOTSTRAP.search(document.text).group(1)
    assert document.headers["content-security-policy"] == STRICT_CSP.replace("{nonce}", nonce)
    html_tag = re.search(r'<html\b[^>]*>', document.text).group(0)
    assert 'data-gramlot-library-source="local"' in html_tag
    assert 'data-gramlot-theme-root="/themes/"' in html_tag


def test_mount_path_companions_and_content_security_policy(tmp_path):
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
    client = TestClient(Application(pages, mount_path="/nested", content_security_policy=STRICT_CSP))
    document = client.get("/nested/")
    nonce, runtime, argument = BOOTSTRAP.search(document.text).groups()
    assert document.headers["content-security-policy"] == SENT_CSP.replace("{nonce}", nonce)
    assert json.loads(runtime) == "/nested/assets/gramlot.js"
    resources = json.loads(argument)["resources"]
    assert resources["css"] == [
        "/nested/themes/gramlot-base/theme.css", "/nested/themes/theme.css", "local.css", "/nested/index.css"
    ]
    assert resources["js"] == [{"url": "/nested/index.js", "group": None}]
    for url, media_type in (("/nested/themes/theme.css", "text/css"),
                            ("/nested/index.css", "text/css"),
                            ("/nested/index.js", "text/javascript")):
        response = client.get(url)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith(media_type)
        head = client.head(url)
        assert head.status_code == 200 and head.content == b""
    for url in ("/nested/index.py", "/nested/index.md", "/nested/missing.css", "/nested/escape.css"):
        assert client.get(url).status_code == 404
    assert client.post("/nested/index.css").status_code == 405
    assert client.head("/nested/").status_code == 405


PAGE_MODULE = """import {Page as BasePage} from '@gramlot/gramlot/page';
export class Page extends BasePage { main(root) { root.h1('JavaScript version'); } }
export class Logic { greet() { return 'Hello'; } }
"""


def test_page_module_is_served_for_its_logic(tmp_path):
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "foo.py").write_text(
        "from gramlot import Page as Base\n"
        "class Page(Base):\n"
        "    def main(self, root): root.h1('Module')\n"
    )
    (pages / "foo.js").write_text(PAGE_MODULE)
    client = TestClient(Application(pages, mount_path="/nested"))
    argument = json.loads(BOOTSTRAP.search(client.get("/nested/foo").text).group(3))
    assert argument["resources"]["js"] == [{"url": "/nested/foo.js", "group": None}]
    response = client.get("/nested/foo.js")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/javascript; charset=utf-8"
    assert response.text == PAGE_MODULE
    head = client.head("/nested/foo.js")
    assert head.status_code == 200 and head.content == b""
    assert client.get("/nested/foo.py").status_code == 404


def test_assets_and_redirect_of_the_bare_mount_path(tmp_path):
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
    client = TestClient(Application(pages, mount_path="/nested", assets=assets),
                        follow_redirects=False)
    for url, media_type, body in (("/nested/assets/branding/logo.svg", "image/svg+xml", b"<svg/>"),
                                  ("/nested/gallery/dist/notices.json", "application/json", b"[]")):
        response = client.get(url)
        assert response.status_code == 200
        assert response.headers["Content-Type"] == media_type
        assert response.content == body
        head = client.head(url)
        assert head.status_code == 200 and head.content == b""
    assert client.post("/nested/assets/branding/logo.svg").status_code == 405
    for url in ("/nested/assets/branding/other.svg", "/assets/branding/logo.svg"):
        assert client.get(url).status_code == 404
    response = client.get("/nested")
    assert response.status_code == 301 and response.headers["Location"].endswith("/nested/")
    response = client.get("/nested?a=1")
    assert response.status_code == 301 and response.headers["Location"].endswith("/nested/?a=1")
    assert client.get("/nested/").status_code == 200


CORE_THEME = files("gramlot").joinpath("resources", "themes", "gramlot-base", "theme.css").read_bytes()


def test_core_themes_below_the_mount_path(tmp_path):
    pages = tmp_path / "pages"
    (pages / "themes").mkdir(parents=True)
    (pages / "index.py").write_text(
        "from gramlot import Page as Base\n"
        "class Page(Base):\n"
        "    css = ['/themes/gramlot-base/theme.css']\n"
        "    def main(self, root): root.h1('Themed')\n"
    )
    (pages / "themes" / "own.css").write_text("h1 { color: red; }")
    client = TestClient(Application(pages, mount_path="/nested"))
    response = client.get("/nested/themes/gramlot-base/theme.css")
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "text/css; charset=utf-8"
    assert response.content == CORE_THEME
    head = client.head("/nested/themes/gramlot-base/theme.css")
    assert head.status_code == 200 and head.content == b""
    assert client.get("/nested/themes/gramlot-base/README.md").headers["Content-Type"] == "text/markdown; charset=utf-8"
    assert client.post("/nested/themes/gramlot-base/theme.css").status_code == 405
    assert client.get("/nested/themes/gramlot-base/missing.css").status_code == 404
    assert client.get("/nested/themes/own.css").content == b"h1 { color: red; }"


def test_gallery_under_the_mount_path(tmp_path):
    folder, assets = staged(tmp_path, "fastapi")
    client = TestClient(Application(folder, mount_path="/py", assets=assets, collections=gallery_collections()))
    for url, kind in expected("fastapi"):
        response = client.get(url)
        assert response.status_code == 200, url
        assert response.headers["content-type"].startswith(kind), url
    document = client.get("/py/").text
    main = client.post("/py/gramlot/rpc", content=envelope(page_id(document)), headers=RPC_HEADERS)
    check_index_main(rpc_source(main.text))


def test_index_html_opens_the_page_of_its_folder(tmp_path):
    client = TestClient(Application(titled_pages(tmp_path), mount_path="/nested"),
                        follow_redirects=False)
    for path, title in INDEX_HTML_PATHS:
        response = client.get("/nested" + path)
        assert response.status_code == 200, path
        assert title_of(response.text) == title, path
    for path in INDEX_HTML_MISSING:
        assert client.get("/nested" + path).status_code == 404, path


def test_http_rules_of_the_shared_base(tmp_path):
    folder, assets = rules_pages(tmp_path)
    app = Application(folder, mount_path="/nested", assets=assets)
    with TestClient(app) as client:
        for method in REFUSED_ON_A_PAGE:
            response = client.request(method, "/nested/")
            check_refusal(method, response.status_code, response.headers)
        for url in NO_STORE_URLS:
            check_no_store(url, client.get("/nested" + url).headers)
        check_no_cache(RUNTIME_URL, client.get("/nested" + RUNTIME_URL).headers)
        check_no_cache(THEME_URL, client.get("/nested" + THEME_URL).headers)
        check_no_cache(RUNTIME_URL, client.head("/nested" + RUNTIME_URL).headers)
        check_no_cache(THEME_URL, client.head("/nested" + THEME_URL).headers)
        for url in ("/gramlot/rpc", "/gramlot/close"):
            response = client.get("/nested" + url)
            check_refusal("GET", response.status_code, response.headers, "POST")
        for url in ("/assets/gramlot.js", "/themes/gramlot-base/theme.css", "/index.css", "/extra/logo.svg"):
            response = client.post("/nested" + url)
            check_refusal("POST", response.status_code, response.headers, "GET, HEAD")
            check_no_store(url, response.headers)
        first = client.get("/nested/")
        owner = check_owner_cookie(first.headers["set-cookie"], "/nested")
        assert check_owner_cookie(client.get("/nested/").headers["set-cookie"], "/nested") == owner
        redirect = client.get("/nested", follow_redirects=False)
        assert redirect.status_code == 301
        check_no_store("/nested", redirect.headers)
        assert client.post("/nested", follow_redirects=False).status_code == 301
    assert app.gramlot_pages.gramlot_server._pages == {}


def test_the_routes_stay_out_of_the_openapi_schema(tmp_path):
    folder, _ = rules_pages(tmp_path)
    assert Application(folder, mount_path="/nested").openapi()["paths"] == {}


def test_page_storage_is_the_storage_of_the_adapter(tmp_path):
    pages, lessons = storage_folders(tmp_path)
    app = Application(pages, mount_path="/py")
    add_lessons(app.gramlot_pages, lessons)
    with TestClient(app, raise_server_exceptions=False) as client:
        opened = re.search(r'"pageId":"([^"]+)"', client.get("/py/").text).group(1)
        answers = [client.post("/py/gramlot/rpc", headers=RPC_HEADERS,
                               content=envelope(opened, name, params, content_type="data")).text
                   for name, params in STORAGE_CALLS]
    check_storage(answers, lessons, "Pages")


def test_a_site_serves_several_applications_in_one_process(tmp_path):
    app = create_site(site_declarations(tmp_path, Pages))
    assert isinstance(app, FastAPI)
    check_site_applications(app.state.gramlot_pages.values(), tmp_path, Pages)
    with TestClient(app, raise_server_exceptions=False, follow_redirects=False) as client:
        answers = []
        for url in SITE_URLS:
            response = client.get(url)
            answers.append((response.status_code, response.text, response.headers.get("location")))
        check_site_pages(answers)
        check_site_calls([client.post(url, headers=RPC_HEADERS, content=body).text
                          for url, body in site_calls(answers)])
