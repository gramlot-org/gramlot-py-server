# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""The pages of the gallery of ``gramlot-examples`` for an adapter.

A host serves the gallery with an adapter (GE-010 section 025 of
``gramlot-examples``). ``stage`` writes a pages folder with one page per route:
``index.py``, the gallery page with the catalogues and its URLs under the mount
path, and for each example ``<key>.py``, which appends ``frame.js``, its
stylesheet ``<key>.css`` and ``<key>.js``, which re-exports every name of the
logic module from its URL (``export *``): ``Logic`` when the module exports it, nothing
when it does not, as the core allows. The adapter serves the ``assets`` of
``build_gallery`` under the same mount path, each logic module as JavaScript.

The catalogues that the caller gives extend the common examples.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

JAVASCRIPT = "text/javascript; charset=utf-8"


def examples_package():
    """The ``gramlot_examples`` module, or the error that names the extra ``gallery``."""
    try:
        import gramlot_examples
    except ModuleNotFoundError as error:
        if error.name != "gramlot_examples":
            raise
        raise SystemExit(
            "The gallery needs gramlot-examples: "
            'python -m pip install "gramlot-py-server[gallery]"'
        ) from error
    return gramlot_examples


def subclass_module(original: Path, name: str, body: str) -> str:
    """The source of a page module that loads ``original`` and subclasses its ``Page``."""
    return (
        "import importlib.util\n"
        "from gramlot import Page as GramlotPage\n"
        "from gramlot_examples.gallery.collections import collections\n\n"
        f"spec = importlib.util.spec_from_file_location({name!r}, {str(original)!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "exec(compile(spec.loader.get_source(spec.name), spec.origin, 'exec'), module.__dict__)\n"
        "if 'PageStore' in vars(module):\n"
        "    PageStore = module.PageStore\n\n\n"
        "class EnvironmentPage(GramlotPage):\n"
        "    gramlots = collections()\n\n"
        f"class Page(module.Page, EnvironmentPage):\n{body}"
    )


def stage_tools(folder, *, remote_edit=False):
    """Expose only a disposable sample workspace through the Python IDE."""
    from gramlot_py_server.ide import stage_ide
    examples = examples_package()
    documents = folder / ".gallery-documents"
    shutil.copytree(Path(examples.__file__).parent / "documents", documents,
                    ignore=shutil.ignore_patterns("__pycache__", ".*", "*.pyc", "*.pyo"))
    source = folder / ".gallery-tools"
    tools = source / "07-tools"
    stage_ide(tools, roots=[documents], remote_edit=remote_edit)
    page = tools / "index.py"
    page.write_text(page.read_text(encoding="utf-8") + f'''    title = "IDE: edit sample documents"
    def top(self, pane):
        pane.set_attr(dict(height="80px", padding="8px 12px"))
        pane.h2(self.title, margin="0 0 4px")
        pane.p("Open a file, edit its draft and try Undo or Revert. "
               "Save requires Remote Edit on the host. The gallery restores these samples on restart.", margin="0")
    def behavior(self, shell):
        super().behavior(shell)
        shell.dataController("this.SET('.browser.requestedRoot', root)",
                             root={str(documents)!r}, _onStart=True)
''', encoding="utf-8")
    (tools / "02-directory_tree.py").write_text(
        'from gramlot import Page as BasePage\n'
        'from gramlot.page import file_system_tree\n'
        'from gramlot_py_server.filesystem import FileSystemPageMixin\n\n'
        'class Page(FileSystemPageMixin, BasePage):\n'
        '    title = "Browse a directory on disk"\n'
        f'    filesystem_roots = ({str(documents)!r},)\n'
        '    def main(self, root):\n'
        '        pane = root.main(padding="16px", datapath="filesDemo")\n'
        '        pane.h2(self.title)\n'
        '        pane.p("These are real files in the gallery sample directory on the server. "\n'
        '               "Expand a folder to load its contents on demand. This view does not modify files.")\n'
        '        file_system_tree(pane, datapath=".browser")\n'
        '        pane.dataController("this.SET(\'.browser.requestedRoot\', root)",\n'
        f'                            root={str(documents)!r}, _onStart=True)\n', encoding="utf-8")
    (tools / "02-directory_tree.js").write_text(
        'export {FileSystemLogic as Logic} from "@gramlot/gramlot";\n', encoding="utf-8")
    introduction = (
        "# Tools and IDE\n\n"
        "Open **Live Source playground** to create, update and remove Source nodes.\n\n"
        "Open **Browse a directory on disk** to expand real folders on demand.\n\n"
        "Open **IDE: edit sample documents** to browse a small document workspace. "
        "Edit drafts, compare previews, undo changes or revert to the saved text. "
        "Saving is disabled unless the host enables Remote Edit.\n\n"
        "The Inspector is available from the gallery rail: inspect the Source and Data "
        "of the current lesson without leaving it.\n"
    )
    for name in ("00-index.md", "README.md", "index.md"):
        (tools / name).write_text(introduction, encoding="utf-8")
    catalog = source / "catalog.json"
    catalog.write_text(json.dumps({"environment": "python", "families": [{
        "key": "python_tools", "title": "Tools and IDE", "folder": "07-tools",
        "examples": []
    }]}), encoding="utf-8")
    return catalog, source


def stage(folder: Path, catalogs: list[tuple[Path, Path]], prefix: str, serverless_download_url: str | None = None, *, remote_edit=False, modules=(), editor_python=None) -> dict:
    """Write the pages of the gallery into ``folder``; return the assets to serve."""
    examples = examples_package()
    catalogs = [*catalogs, stage_tools(folder, remote_edit=remote_edit)]
    from gramlot_examples.gallery.modules import registered_modules
    registered_modules(modules)  # Fail before creating a partially configured gallery.
    gallery = examples.build_gallery(catalogs)
    routes = gallery["routes"]
    assets: dict = gallery["assets"]
    # Tools open as workspace pages, without the lesson's explanation/code split.
    for name in ("index", "02-directory_tree"):
        tool = routes[f"pages/07-tools/{name}"]
        tool["logic"] = tool["page"].with_name(f"{name}.js")
        assets[f"/pages/07-tools/{name}.js"] = {"file": tool["logic"], "type": JAVASCRIPT}
    url_of = {Path(asset["file"]).resolve(): url for url, asset in assets.items()}
    gallery_page = Path(examples.__file__).resolve().parent / "gallery" / "page.py"
    listed = [(str(catalog), str(pages)) for catalog, pages in catalogs]
    (folder / "index.py").write_text(subclass_module(gallery_page, "gramlot_gallery_index", (
        f"    catalogs = {listed!r}\n"
        f"    gallery_modules = {modules!r}\n"
        f"    serverless_download_url = {serverless_download_url!r}\n"
        f"    logoUrl = {prefix + '/assets/branding/svg/gramlot-horizontal-primary.svg'!r}\n"
    )))
    with (folder / "index.py").open("a", encoding="utf-8") as stream:
        stream.write("\nfrom gramlot_py_server.gallery.source_editing import GallerySourceEditing\n")
        stream.write("\nclass Page(GallerySourceEditing, Page):\n")
        stream.write(f"    remote_edit = {remote_edit!r}\n")
    (folder / "index.js").write_text(f"export {{Logic}} from {json.dumps(prefix + '/gallery/dist/gallery.js')};\n")
    gallery_urls = {key: prefix + "/" + route["url"] for key, route in routes.items() if key != "index"}
    for key, route in routes.items():
        if key == "index":
            continue
        editor_config = key == "visual_source"
        key = route["url"]
        (folder / f"{key}.py").parent.mkdir(parents=True, exist_ok=True)
        (folder / f"{key}.py").write_text(subclass_module(route["page"], f"gramlot_gallery_{key}", (
            f"    gallery_urls = {gallery_urls!r}\n"
            "    def main(self, root):\n"
            + ("        super().main(root.main(class_='example-page stack'))\n" if route.get("presentation") == "content" else "        super().main(root)\n")
            + f"        root.script(src={prefix + '/gallery/dist/frame.js'!r})\n"
        )))
        if editor_config and editor_python is not None:
            page_file = folder / f"{key}.py"
            with page_file.open('a') as stream:
                stream.write("\nfrom gramlot_py_server.visual_editor import VisualEditorPageMixin\n")
                stream.write("\nclass Page(VisualEditorPageMixin, Page):\n")
                stream.write(f"    remote_edit = {remote_edit!r}\n")
                target = str(Path(editor_python).resolve(strict=True))
                stream.write(f"    editor_python = 'page'\n    editor_source_files = {{'page': {target!r}}}\n")
        if route["data"] is not None:
            shutil.copyfile(route["data"], folder / f"{key}_data.tytx")
        if route["stylesheet"] is not None:
            shutil.copyfile(route["stylesheet"], folder / f"{key}.css")
        if route["logic"] is not None:
            url = url_of.get(Path(route["logic"]).resolve())
            if url is None:
                raise ValueError(f"The logic module of {key} is not a gallery asset: {route['logic']}")
            assets[url] = {**assets[url], "type": JAVASCRIPT}
            # The core loads ``<key>.js`` as the automatic file of the page. When its URL is
            # the URL of the logic asset, the adapter serves the asset: assets come before companions.
            (folder / f"{key}.js").write_text(f"export * from {json.dumps(prefix + url)};\n")
    return assets


__all__ = ["stage"]
