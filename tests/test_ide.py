"""The IDE uses ordinary authenticated page RPC across all Python hosts."""
import json
import re
from http.cookiejar import CookieJar
from urllib.request import HTTPCookieProcessor, Request, build_opener

import pytest
from rpc_checks import server_message
from gramlot.server import GramlotFileServer
from gramlot_py_server.ide import stage_ide
from conformance_checks import served
from rpc_checks import envelope


@pytest.mark.parametrize("framework", ["uvicorn", "django", "flask", "fastapi", "kajenn"])
@pytest.mark.parametrize("remote_edit", [False, True])
def test_document_rpc_enforces_root_and_remote_edit(tmp_path, framework, remote_edit):
    pages = tmp_path / "pages"
    documents = tmp_path / "documents"
    documents.mkdir()
    sample = documents / "sample.py"
    sample.write_text("value = 1\n")
    stage_ide(pages, roots=[documents], remote_edit=remote_edit)
    with served(framework, pages, "/demo", None) as url:
        client = build_opener(HTTPCookieProcessor(CookieJar()))
        html = client.open(url + "/").read().decode()
        bootstrap = json.loads(re.search(r"new PageBootstrap\((.+)\)\.run", html)[1])
        page_id = bootstrap["config"]["pageId"]
        def call(method, **params):
            request = Request(url + "/gramlot/rpc", data=envelope(page_id, method, params, "data").encode(),
                              headers={"Content-Type": "application/json"})
            return server_message(client.open(request).read().decode())
        document = call("document_read", root=str(documents), path="sample.py")["value"]
        assert document["writable"] is remote_edit
        assert call("workspace_open", root=str(tmp_path))["error"]["name"] == "PermissionError"
        assert "error" in call("document_read", root=str(documents), path="../outside.py")
        result = call("document_save", root=str(documents), path="sample.py",
                      content="value = 2\n", revision=document["revision"])
        if remote_edit:
            assert "error" not in result
            assert sample.read_text() == "value = 2\n"
            assert "error" in call("document_save", root=str(documents), path="sample.py",
                                   content="value = 3\n", revision=document["revision"])
        else:
            assert result["error"]["name"] == "PermissionError"
            assert sample.read_text() == "value = 1\n"
            assert call("document_create", root=str(documents), path="new.txt", content="draft")["error"]["name"] == "PermissionError"
        assert "error" in call("document_render_typst", content="raise RuntimeError('must not execute')")


def test_ide_staging_rejects_invalid_roots_and_existing_pages(tmp_path):
    pages = tmp_path / "pages"
    with pytest.raises(ValueError, match="at least one"):
        stage_ide(pages, roots=[])
    documents = tmp_path / "docs"
    documents.mkdir()
    stage_ide(pages, roots=[documents])
    with pytest.raises(FileExistsError):
        stage_ide(pages, roots=[documents])
    (pages / "index.py").unlink()
    with pytest.raises(FileExistsError):
        stage_ide(pages, roots=[documents])


def test_ide_logic_is_the_automatic_file_of_the_page(tmp_path):
    """The core loads the file of ``Page.js_auto_requires`` as the page Logic: ``index.js``."""
    documents = tmp_path / "docs"
    documents.mkdir()
    pages = tmp_path / "pages"
    stage_ide(pages, roots=[documents])
    assert (pages / "index.js").read_text() == 'export {IdeLogic as Logic} from "@gramlot/gramlot";\n'
    assert not (pages / "index_aux.js").exists()
    server = GramlotFileServer(pages)
    resources = server.resolve_resources("index", server.resolve_page("index"))
    assert resources["js"] == [{"url": "/index.js", "group": None}]
