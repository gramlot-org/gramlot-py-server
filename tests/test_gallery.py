"""The adapter serves a real lesson file, without generating a wrapper."""


async def test_folder_page_keeps_its_server_recipe(tmp_path):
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
    from gramlot_py_server.base import Adapter
    server = Adapter(pages).gramlot_server
    try:
        opened = await server.open_page("/stores/01_example", owner="alice")
        store = server.page_store(opened.page_id, owner="alice")
        assert store.data.get_item("record") == "initial"
        store.publish("load", {"value": "loaded"})
        assert store.data.get_item("record") == "loaded"
    finally:
        server.close_all()
