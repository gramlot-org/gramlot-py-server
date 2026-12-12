"""The storage test of every adapter: a page reads and writes a file with ``self.storage``."""

from rpc_checks import rpc_value

STORAGE_PAGE = """from gramlot import Page as BasePage, endpoint
class Page(BasePage):
    def main(self, root): root.h1('Storage')
    @endpoint
    def note(self, **kwargs):
        return self.storage.node('lessons:notes/first.md').read_text()
    @endpoint
    def save(self, text=None, **kwargs):
        self.storage.node('lessons:notes/first.md').write_text(text)
        return self.storage.node('lessons:notes/first.md').exists()
    @endpoint
    def is_application(self, **kwargs):
        return type(self.application).__name__
"""


def storage_folders(tmp_path):
    """Write the page and the file of the test; return the pages folder and the folder of the mount."""
    pages, lessons = tmp_path / "pages", tmp_path / "lessons"
    (lessons / "notes").mkdir(parents=True)
    pages.mkdir()
    (pages / "index.py").write_text(STORAGE_PAGE)
    (lessons / "notes" / "first.md").write_text("first note")
    return pages, lessons


def add_lessons(adapter, lessons):
    """Give the name ``lessons`` to the folder ``lessons`` in the storage of ``adapter``."""
    adapter.storage.add_mount({"name": "lessons", "protocol": "local", "base_path": str(lessons)})


# The endpoints that the test calls, in order: the name and the parameters of each call.
STORAGE_CALLS = (("is_application", {}), ("note", {}), ("save", {"text": "second note"}), ("note", {}))


def check_storage(answers, lessons, application):
    """Check ``answers``: the text of the answer to each call of ``STORAGE_CALLS``, in order."""
    values = [rpc_value(answer) for answer in answers]
    assert values == [application, "first note", True, "second note"]
    assert (lessons / "notes" / "first.md").read_text() == "second note"
