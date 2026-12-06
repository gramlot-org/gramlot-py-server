"""The site test of every adapter: several applications in one process."""
import json
import re

from rpc_checks import envelope

SITE_PAGE = """from gramlot import Page as BasePage, endpoint
class Page(BasePage):
    title = {title!r}
    def main(self, root): root.h1({title!r})
    @endpoint
    def application_code(self, **kwargs):
        return self.application.code
    @endpoint
    def note(self, **kwargs):
        return self.storage.node('notes:note.md').read_text()
"""

# The URLs that the test reads, in order, and the answer to each: the status and the title or the redirect.
SITE_GETS = (
    ("/", 200, "start"), ("/other", 200, "start other"),
    ("/gallery/", 200, "gallery"), ("/gallery/other", 200, "gallery other"),
    ("/gallery/tutorial/", 200, "tutorial"), ("/gallery/tutorial/other", 200, "tutorial other"),
    ("/gallery", 301, "/gallery/"), ("/gallery/tutorial", 301, "/gallery/tutorial/"),
    ("/missing", 404, None), ("/gallery/missing", 404, None), ("/gallery/tutorial/missing", 404, None),
)
SITE_URLS = tuple(url for url, _, _ in SITE_GETS)
# The index page of each application: the URL and the code of the application.
SITE_INDEXES = (("/", "start"), ("/gallery/", "gallery"), ("/gallery/tutorial/", "tutorial"))


def site_declarations(tmp_path, adapter_class):
    """Write the pages of a site of three applications; return their declarations.

    The application of the site root comes first: the site puts the longest mount first. ``gallery`` has no
    ``mount``: its mount is its ``code``. ``tutorial`` has a mount below the mount of ``gallery``, a class
    of its own and an option of that class.
    """
    for code in ("start", "gallery", "tutorial"):
        folder = tmp_path / code
        folder.mkdir()
        (folder / "index.py").write_text(SITE_PAGE.format(title=code))
        (folder / "other.py").write_text(SITE_PAGE.format(title=f"{code} other"))

    class Labelled(adapter_class):
        def __init__(self, pages, *, label, **options):
            super().__init__(pages, **options)
            self.label = label

    return [
        {"code": "start", "mount": "", "pages": tmp_path / "start"},
        {"code": "gallery", "pages": tmp_path / "gallery"},
        {"code": "tutorial", "mount": "gallery/tutorial", "pages": tmp_path / "tutorial",
         "app_class": Labelled, "label": "first steps"},
    ]


def check_site_applications(applications, tmp_path, adapter_class):
    """Check the applications of the site; give a storage mount ``notes`` of its own to each."""
    applications = list(applications)
    assert [(application.code, application.mount_path) for application in applications] == [
        ("tutorial", "/gallery/tutorial"), ("gallery", "/gallery"), ("start", "")]
    assert all(isinstance(application, adapter_class) for application in applications)
    assert applications[0].label == "first steps" and type(applications[1]) is adapter_class
    for application in applications:
        notes = tmp_path / f"notes-{application.code}"
        notes.mkdir()
        (notes / "note.md").write_text(f"note of {application.code}")
        application.storage.add_mount({"name": "notes", "protocol": "local", "base_path": str(notes)})


def check_site_pages(answers):
    """Check ``answers``: the status, the text and the ``Location`` of the answer to each URL of ``SITE_URLS``."""
    for (url, expected_status, expected), (status, text, location) in zip(SITE_GETS, answers, strict=True):
        assert status == expected_status, url
        if status == 200:
            assert re.search(r"<title>(.*?)</title>", text).group(1) == expected, url
        if status == 301:
            assert location == expected, url


def site_calls(answers):
    """The URL and the body of the calls of the test: two endpoints of the index page of each application."""
    texts = dict(zip(SITE_URLS, (text for _, text, _ in answers), strict=True))
    calls = []
    for url, _ in SITE_INDEXES:
        page_id = re.search(r'"pageId":"([^"]+)"', texts[url]).group(1)
        rpc_url = re.search(r'"rpcUrl":"([^"]+)"', texts[url]).group(1)
        assert rpc_url == url + "gramlot/rpc"
        calls += [(rpc_url, envelope(page_id, name, {}, content_type="data"))
                  for name in ("application_code", "note")]
    return calls


def check_site_calls(answers):
    """Check ``answers``: the text of the answer to each call of ``site_calls``."""
    assert [json.loads(answer)["value"] for answer in answers] == [
        value for _, code in SITE_INDEXES for value in (code, f"note of {code}")]
