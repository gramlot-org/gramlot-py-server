"""The staging of the gallery."""
import json
import shutil
import subprocess
import sys

import pytest
from gramlot_examples import build_gallery

from gramlot_py_server.gallery import examples_package, stage


def logic_catalog(tmp_path):
    """A catalogue of two examples: ``extra-01`` with a JS module without ``Logic``, ``extra-02`` with one."""
    folder = tmp_path / "pages" / "logic"
    folder.mkdir(parents=True)
    for name in ("01_plain", "02_logic"):
        (folder / f"{name}.py").write_text("from gramlot import Page as BasePage\n\n\nclass Page(BasePage):\n    pass\n")
    (folder / "01_plain.js").write_text("export const note = 'a page module without Logic';\n")
    (folder / "02_logic.js").write_text("export class Logic {\n    twice(value) { return value * 2; }\n}\n")
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"environment": "extra", "families": [{"key": "logic", "folder": "logic", "title": "Logic", "examples": [
        {"key": f"extra-0{number}", "title": name, "folder": name, "description": name, "explanation": name}
        for number, name in ((1, "01_plain"), (2, "02_logic"))]}]}))
    return [(catalog, tmp_path / "pages")]


def test_stage_accepts_logic_modules_with_and_without_logic(tmp_path):
    """gramlot-examples 0.5 takes a page module as logic only when it exports ``Logic``."""
    pages = tmp_path / "staged"
    pages.mkdir()
    assets = stage(pages, logic_catalog(tmp_path), "/py")
    assert not (pages / "pages/logic/01_plain.js").exists()
    assert assets["/pages/logic/01_plain.js"]["type"] != "text/javascript; charset=utf-8"
    assert (pages / "pages/logic/02_logic.js").read_text() == 'export * from "/py/pages/logic/02_logic.js";\n'
    assert assets["/pages/logic/02_logic.js"]["type"] == "text/javascript; charset=utf-8"
    from gramlot.server import GramlotFileServer
    server = GramlotFileServer(pages)
    for name, js in (("01_plain", []), ("02_logic", [{"url": "/pages/logic/02_logic.js", "group": None}])):
        page = f"pages/logic/{name}"
        assert server.resolve_resources(page, server.resolve_page(page))["js"] == js


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to import the staged modules")
def test_staged_companions_import_with_and_without_logic(tmp_path):
    (tmp_path / "package.json").write_text('{"type": "module"}')
    pages = tmp_path / "staged"
    pages.mkdir()
    stage(pages, logic_catalog(tmp_path), tmp_path.as_uri())
    assert not (pages / "pages/logic/01_plain.js").exists()
    script = (
        f"const logic = await import({(pages / 'pages/logic/02_logic.js').as_uri()!r});\n"
        "console.log(JSON.stringify([typeof logic.Logic, new logic.Logic().twice(4)]));\n"
    )
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ["function", 8]


def test_gallery_without_gramlot_examples_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "gramlot_examples", None)
    with pytest.raises(SystemExit) as raised:
        examples_package()
    assert str(raised.value) == (
        'The gallery needs gramlot-examples: python -m pip install "gramlot-py-server[gallery]"')


def test_tools_navigation_keeps_playground_and_ide_together(tmp_path):
    from gramlot_examples import navigation_directory
    from gramlot_py_server.gallery import stage_tools
    catalog = stage_tools(tmp_path)
    group = navigation_directory("editors-tools", catalogs=[catalog])
    assert [n.attr["directory"] for n in group.nodes].count("07-tools") == 1
    tools = navigation_directory("07-tools", catalogs=[catalog])
    assert tools.get_node("e13").attr["url"] == "pages/07-tools/01-live_source"
    assert tools.get_node("02-directory_tree").attr["title"] == "Browse a directory on disk"
    assert tools.get_node("index").attr["title"] == "IDE: edit sample documents"
    assert navigation_directory("00-html_svg", catalogs=[catalog]).get_node("e13") is None
    routes = build_gallery([catalog])["routes"]
    assert routes["e13"]["url"] == tools.get_node("e13").attr["url"]


def test_directory_tool_is_read_only_and_bounded_to_samples(tmp_path):
    from gramlot.server import GramlotFileServer
    from gramlot_py_server.gallery import stage_tools
    _, source = stage_tools(tmp_path, remote_edit=True)
    page = GramlotFileServer(source / "07-tools").resolve_page("02-directory_tree")()
    root = str(tmp_path / ".gallery-documents")
    assert not page.remote_edit
    assert any(n.attr["caption"] == "guides" for n in page.directory_tree(root).nodes)
    assert [n.attr["caption"] for n in page.directory_tree(root, "guides").nodes] == ["README.md"]
    with pytest.raises(PermissionError):
        page.directory_tree(str(tmp_path))
    with pytest.raises(PermissionError):
        page.document_create(root, "unwanted.txt", "no")


def test_gallery_content_frame_owns_the_example_layout(tmp_path):
    from gramlot.server import GramlotFileServer
    from gramlot.collection import grammar_document
    from gramlot_examples.gallery.collections import collections

    stage(tmp_path, [], "")
    page = GramlotFileServer(tmp_path).resolve_page("pages/00-html_svg/01-html_basics/01-hello_world")()
    grammars = [grammar_document(item.verify()[item.grammar]) for item in collections()]
    builder = page.source_builder("main", collections=grammars)
    page.main(builder.root)
    container = builder.source.nodes[0]
    assert container.node_tag == "main"
    assert container.attr["class_"] == "example-page stack"
    assert [child.node_tag for child in container.value.nodes] == ["h1", "p"]


@pytest.mark.asyncio
async def test_staged_page_keeps_its_server_recipe(tmp_path):
    catalog = tmp_path / "catalog.json"
    pages = tmp_path / "original"
    (pages / "stores").mkdir(parents=True)
    (pages / "stores/01_example.py").write_text('''from gramlot import Page as BasePage, PageStore as BaseStore
class Page(BasePage):
    def main(self, root):
        root.div().dataBinder("client", "record")
class PageStore(BaseStore):
    def main(self, root):
        self.data.set_item("record", "initial")
        root.dataController(func="receive", subscribe_load=True)
    def receive(self, node, value):
        self.data.set_item("record", value)
''')
    catalog.write_text(json.dumps({"environment": "stores", "families": [{
        "key": "stores-family", "folder": "stores", "title": "Stores", "examples": [{
            "key": "stores-01", "folder": "01_example", "title": "Example",
            "description": "Example", "explanation": "Example"}]}]}))
    staged = tmp_path / "staged"
    staged.mkdir()
    stage(staged, [(catalog, pages)], "")
    from gramlot_py_server.base import Adapter
    server = Adapter(staged).gramlot_server
    try:
        opened = await server.open_page("/pages/stores/01_example", owner="alice")
        store = server.page_store(opened.page_id, owner="alice")
        assert store.data.get_item("record") == "initial"
        store.publish("load", {"value": "loaded"})
        assert store.data.get_item("record") == "loaded"
    finally:
        server.close_all()

