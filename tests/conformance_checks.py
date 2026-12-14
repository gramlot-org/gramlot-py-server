"""Run the core conformance check of the server protocol GC-230 against one adapter.

The adapter runs with the ``serve`` of its module in a child process, on a free
port, and ``check_protocol`` of ``gramlot.server`` talks to it over HTTP.
"""
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

from gramlot.server import check_protocol

STRICT_CSP = "script-src 'nonce-{nonce}'; object-src 'none'; base-uri 'none'"
# The fragment and the endpoints that check_protocol calls, as in the core fixture page.
PAGE = """from gramlot import Page as BasePage, endpoint, source
from genro_bag import Bag
from genro_bag.resolver import BagSyncResolver

class CheckResolver(BagSyncResolver):
    class_kwargs = {{"cache_time": 0, "read_only": True, "depth": 0}}
    class_args = ["depth"]

    def load(self):
        level = Bag()
        level["depth"] = self.depth
        level["next"] = CheckResolver(self.depth + 1)
        return level

class Page(BasePage):
    title = '{title}'
    def main(self, root): root.h1('{title}')
    @source
    def check_fragment(self, root, text='check'): root.span(text)
    @source
    def check_fragment_auth(self, root):
        root.span('check-public')
        root.div(auth='admin').span('check-refused')
    @endpoint
    def check_endpoint(self, value): return value
    @endpoint(auth='admin')
    def check_endpoint_auth(self): return 'allowed'
    @endpoint
    def check_endpoint_raise(self): raise ValueError('check')
    @endpoint
    def check_resolver(self):
        root = Bag()
        root["level"] = CheckResolver(1)
        return root
"""
SERVE = """import sys
from importlib import import_module
framework, pages, port, mount_path, policy, page_ttl = sys.argv[1:]
import_module('gramlot_py_server.' + framework).serve(
    pages, host='127.0.0.1', port=int(port), mount_path=mount_path,
    content_security_policy=policy or None, **({'page_ttl': float(page_ttl)} if page_ttl else {}))
"""
# The conformance cases: no mount prefix, no policy and a short page_ttl for the check of the expiry
# (GC-230 item 18, which takes about 2.5 times page_ttl), a mount prefix and the strict policy.
PAGE_TTL = 3
CASES = [("", None, PAGE_TTL), ("/py", STRICT_CSP, None)]
CASE_IDS = ["root-and-page-ttl", "mount-and-policy"]


def conformance_pages(folder):
    """Write the index page with its companion stylesheet and logic, and the page ``orders``."""
    (folder / "index.py").write_text(PAGE.format(title="Index"))
    (folder / "index.css").write_text("h1 { color: teal; }\n")
    (folder / "index_aux.js").write_text("export class Logic {}\n")
    (folder / "orders.py").write_text(PAGE.format(title="Orders"))
    return folder


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextmanager
def served(framework, pages, mount_path, policy, page_ttl=None, timeout=30):
    """Run ``serve`` of the adapter module until the block ends; yield the base URL."""
    port = free_port()
    process = subprocess.Popen(
        [sys.executable, "-c", SERVE, framework, str(pages), str(port), mount_path, policy or "",
         "" if page_ttl is None else str(page_ttl)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + timeout
        while True:
            if process.poll() is not None:
                raise RuntimeError(f"The {framework} server exited with {process.returncode}:\n"
                                   f"{process.stderr.read()}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"The {framework} server did not listen on {port}")
                time.sleep(0.1)
        yield f"http://127.0.0.1:{port}{mount_path}"
    finally:
        process.terminate()
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()


def check_adapter(framework, tmp_path, mount_path, policy, page_ttl):
    """Check the index page (``/``) and the page ``/orders`` of one running adapter.

    With ``page_ttl`` the adapter runs with that page lifetime and the check of ``/orders`` includes
    the renewal and the expiry of a page.
    """
    pages = conformance_pages(tmp_path)
    with served(framework, pages, mount_path, policy, page_ttl) as base_url:
        check_protocol(base_url, "/")
        check_protocol(base_url, "/orders", page_ttl=page_ttl)


def check_revalidation(framework, tmp_path, mount_path=""):
    """Over HTTP: the runtime and a core theme answer 200 with ``ETag`` and ``Cache-Control:
    no-cache``, then 304 with no body to the same ``ETag`` and to ``Last-Modified``."""
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    def get(url, **headers):
        try:
            with urlopen(Request(url, headers=headers), timeout=10) as response:
                return response.status, dict(response.headers), response.read()
        except HTTPError as error:
            return error.code, dict(error.headers), error.read()

    pages = conformance_pages(tmp_path)
    with served(framework, pages, mount_path, None) as base_url:
        for path in ("/assets/gramlot.js", "/themes/gramlot-base/theme.css"):
            status, headers, body = get(base_url + path)
            headers = {name.lower(): value for name, value in headers.items()}
            assert status == 200 and body, path
            assert headers["cache-control"] == "no-cache", path
            etag = headers["etag"]
            assert etag.startswith('"') and etag.endswith('"'), path
            for condition in ({"If-None-Match": etag}, {"If-Modified-Since": headers["last-modified"]}):
                status, revalidated, body = get(base_url + path, **condition)
                revalidated = {name.lower(): value for name, value in revalidated.items()}
                assert status == 304 and body == b"", (path, condition)
                assert revalidated["etag"] == etag, (path, condition)
                assert revalidated["cache-control"] == "no-cache", (path, condition)
            status, _, body = get(base_url + path, **{"If-None-Match": '"other"'})
            assert status == 200 and body, path
