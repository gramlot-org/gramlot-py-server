# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""The HTTP rules that every adapter shares, written once.

The core ``GramlotServer`` and ``GramlotFileServer`` carry every rule that does not
depend on the transport (GC-101 Part A): the request body decoding, the envelopes,
the close message, the companion and theme files, the index mapping. This module
carries what the core leaves to the adapter of an HTTP framework (GC-101 Part B):
the method each URL accepts and the ``Allow`` header of a 405, the ``Cache-Control``
of every response, the owner cookie (section 135), the media types of the served
files, the status codes of the page, rpc and close requests, and the shutdown.

An adapter translates the request of its framework into a ``Request``, awaits
``Adapter.handle`` and translates the ``Reply`` into a response of its framework.
It adds only its routing, its way to read cookies and bodies and its way to
write responses.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import weakref
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from email.utils import formatdate, parsedate_to_datetime
from http.cookies import CookieError, SimpleCookie
from mimetypes import MimeTypes
from pathlib import Path, PurePosixPath
from secrets import token_urlsafe
from types import MappingProxyType
from typing import Any

from gramlot import PageStore
from gramlot.server import (
    GramlotFileServer,
    InvalidRequest,
    PageNotFound,
    ServerCapacity,
    runtime_asset,
)

from .collection_resources import GramlotCollectionResources, _Asset, _CollectionFileServer
from gramlot.page import UnsupportedDb
from .storage import Storage

TEXT = "text/plain; charset=utf-8"
JSON = "application/json"
# The RPC answer is one JSONL document (GC-230 §020).
JSONL = "application/jsonl"
JAVASCRIPT = "text/javascript; charset=utf-8"
NO_STORE = "no-store"
# The runtime and the core themes: the browser may keep them but must revalidate them with ETag.
NO_CACHE = "no-cache"


def require_lasting_loop(store_class: Any, framework: str) -> None:
    """Refuse a PageStore with ``on_startup`` under ``framework``, whose event loop ends
    with the request: the task of ``on_startup`` needs a loop that outlives it."""
    if (isinstance(store_class, type) and issubclass(store_class, PageStore)
            and store_class.on_startup is not PageStore.on_startup):
        raise RuntimeError(f"PageStore.on_startup needs an event loop that outlives the request: "
                           f"serve the page with Uvicorn or Kajenn, not {framework}")


@dataclass(frozen=True)
class Request:
    """One HTTP request in the terms the adapters share.

    ``path`` is the URL path below the mount prefix, percent-decoded once, starting
    with ``/``. ``query`` is the raw query string. ``content_type`` is the
    ``Content-Type`` header as sent. ``owner`` is the value of the owner cookie, or
    ``None``. ``identity`` is the identity of the request that the adapter hands to
    ``GramlotServer.call``, or ``None`` for an adapter without an identity system.
    ``body`` reads the request body; the adapter reads it only when it is asked for.
    ``if_none_match`` and ``if_modified_since`` are the headers of the same name as
    sent, or ``""``: the conditions of a revalidated file.
    """

    method: str
    path: str
    body: Callable[[], Awaitable[bytes]]
    query: str = ""
    content_type: str = ""
    owner: str | None = None
    identity: Any = None
    if_none_match: str = ""
    if_modified_since: str = ""


@dataclass(frozen=True)
class Reply:
    """One HTTP response in the terms the adapters share.

    ``content_type`` is the whole ``Content-Type`` value. ``headers`` are the other
    headers, ``Cache-Control`` included, each name once.
    """

    status: int
    body: bytes
    content_type: str
    headers: tuple[tuple[str, str], ...]
    asset: _Asset | None = None


def site_applications(applications: Any, adapter_class: type) -> list[Any]:
    """Build the applications of a site from their declarations; return them, the longest mount first.

    A site is several applications in one process, each with its pages folder and its mount. A
    declaration is a mapping with the keys of an application of a Kajenn site recipe:

    - ``code``: the name of the application in the site;
    - ``pages``: the pages folder;
    - ``mount``: the prefix of the URLs of the application. ``""`` is the site root. Without ``mount``
      the prefix is the ``code``;
    - ``app_class``: a subclass of ``adapter_class``. Without it the application is an ``adapter_class``.

    Each other key is an option of the adapter. ``adapter_class`` takes ``code``: the adapters of
    Uvicorn, Django, Flask and FastAPI do. The longest mount comes first: a framework that tries
    its routes in order finds ``/gallery/…`` before the application of the site root.
    """
    built = []
    for declaration in applications:
        options = dict(declaration)
        code = options.pop("code")
        mount = options.pop("mount", None)
        app_class = options.pop("app_class", adapter_class)
        if not issubclass(app_class, adapter_class):
            raise TypeError(f"The app_class of {code!r} must be a subclass of {adapter_class.__name__}")
        built.append(app_class(options.pop("pages"), code=code,
                               mount_path=code if mount is None else mount, **options))
    mounts = [application.mount_path for application in built]
    for mount in mounts:
        if mounts.count(mount) > 1:
            raise ValueError(f"More than one application has the mount {mount or '/'!r}")
    return sorted(built, key=lambda application: len(application.mount_path), reverse=True)


def stored(data: bytes) -> Callable[[], Awaitable[bytes]]:
    """The ``Request.body`` of a framework that has already read the body as ``data``."""

    async def read() -> bytes:
        return data

    return read


class Adapter:
    """The server of one pages folder and the HTTP rules of GC-101 Part B.

    A concrete adapter inherits from this class: it builds its routes, turns its
    framework request into a ``Request``, awaits ``handle`` and turns the ``Reply``
    into its framework response.

    ``mount_path`` is the prefix of the request paths and the mount prefix passed to
    ``open_page`` to prefix the root-relative URLs of the browser. The prefix without
    its final slash (``/py``) answers 301 to ``/py/``: pages link each other with
    relative URLs.

    GET and HEAD serve a ``.css`` or ``.js`` file whose real path is below the
    pages folder: the companions of ``GramlotFileServer`` (stylesheet, page module, or the
    automatic JavaScript file that ``Page.js_auto_requires`` names, ``foo.js`` by default)
    and ``Page.css`` files placed there.
    Every other file of the folder is not served.

    ``<path>/index.html`` opens the page ``<path>`` and ``/index.html`` the index,
    as a static host does.

    GET and HEAD serve every file below the themes folder of the core at
    ``/themes/…``, with the media type of its extension; a path the core does
    not have goes on to ``assets``, the companions and the pages.

    ``assets`` maps URLs below the mount path to files served by GET and HEAD,
    each ``{"file": path, "type": media type}``, as ``build_gallery`` of
    ``gramlot-examples`` returns them.

    ``content_security_policy`` is the application's policy, sent as the
    ``Content-Security-Policy`` header of each HTML page. The core composes it
    with ``GramlotServer.content_security_policy``: ``{nonce}`` in it is replaced
    by the nonce that ``open_page`` puts on the bootstrap script, and the origins
    of the third-party libraries are added to the directives of scripts and
    connections.

    ``library_source`` is passed to ``GramlotServer``: ``"cdn"`` (the default)
    loads the third-party libraries of the components from jsDelivr, ``"local"``
    from the copies served with the collections.

    The resolution order of a path is: the web manifest, the runtime, the core themes,
    ``assets``, the companion files, the rpc and close URLs, the pages. A page path
    accepts GET only; every other method, HEAD included, answers 405 with ``Allow: GET``.
    The cookie ``gramlot_owner`` associates a browser with its pages; it is not
    authentication. Every response, errors and redirects included, carries
    ``Cache-Control: no-store``, except the revalidated files and the collection files.

    The revalidated files are the runtime, the Markdown runtime and the core themes:
    they carry ``Cache-Control: no-cache``, a strong ``ETag`` (the SHA-256 of the
    content) and ``Last-Modified`` (the modification time of the file), as the
    JavaScript servers do. A ``GET`` or ``HEAD`` whose ``If-None-Match`` matches the
    ``ETag``, or without ``If-None-Match`` whose ``If-Modified-Since`` is not older
    than the file, answers 304 with no body. The ``ETag`` is computed once for each
    path, modification time and size. The collection files carry a content hash in
    their URL and are served with ``Cache-Control: public, max-age=31536000, immutable``.

    The adapter is the ``application`` of its pages: ``Page.application`` gives the adapter and
    ``Page.storage`` gives ``storage``. Each adapter has ``code``: the name of the application in its
    site, or ``None`` for an application with no site. See ``site_applications``.
    """

    METHODS = ("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS")
    OWNER_COOKIE = "gramlot_owner"
    # The URL suffixes of the companion files and their media types (GC-101 section 145).
    COMPANION_MEDIA_TYPES = MappingProxyType({".css": "text/css; charset=utf-8", ".js": JAVASCRIPT})
    # The built-in table of MimeTypes() ignores the system files. These are the types it
    # lacks in some Python version: fonts and WebP in every one, Markdown before 3.12.
    THEME_MEDIA_TYPES = MappingProxyType({
        ".woff2": "font/woff2",
        ".woff": "font/woff",
        ".ttf": "font/ttf",
        ".otf": "font/otf",
        ".webp": "image/webp",
        ".md": "text/markdown",
    })
    server_class: type[GramlotFileServer] = _CollectionFileServer

    def __init__(
        self,
        pages: str | Path,
        *,
        mount_path: str = "",
        page_ttl: float = 1800,
        max_pages: int = 1000,
        content_security_policy: str | None = None,
        library_source: str = "cdn",
        assets: dict[str, dict[str, Any]] | None = None,
        site_icons: dict | None = None,
        site_icon_directory: str | Path | None = None,
        collections: Any = (),
        reload: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._mount_path = "/" + mount_path.strip("/") if mount_path.strip("/") else ""
        self.content_security_policy = content_security_policy
        self.assets = dict(assets or {})
        if any(url == "/gramlot/collections" or url.startswith("/gramlot/collections/") for url in self.assets):
            raise ValueError("The collection resource route is reserved")
        self.collection_resources = GramlotCollectionResources(base_url="/gramlot/collections")
        self.mime_types = MimeTypes()
        # The validators of the revalidated files: path -> ((mtime_ns, size), ETag, Last-Modified).
        self._validators: dict[str, tuple[tuple[int, int], str, str]] = {}
        self.gramlot_server = self.server_class(
            pages, page_ttl=page_ttl, max_pages=max_pages, collections=collections,
            reload=reload, collection_resources=self.collection_resources, library_source=library_source,
            **({"site_icon_directory": site_icon_directory} if site_icon_directory is not None else {}),
            **({"site_icons": site_icons} if site_icons is not None else {}),
        )
        self.gramlot_server.initialize_collections()
        self.gramlot_server.application = self

    @property
    def mount_path(self) -> str:
        """The mount prefix: ``/<segments>``, or ``""`` at the root."""
        return self._mount_path

    @property
    def db(self):
        return self.get_db()

    @property
    def async_db(self):
        return self.get_async_db()

    @property
    def db_capabilities(self):
        return self.db.capabilities

    def get_db(self, name=None):
        return UnsupportedDb()

    def get_async_db(self, name=None):
        return UnsupportedDb()

    @functools.cached_property
    def storage(self) -> Storage:
        """The storage of the adapter: local folders with a name, added with ``add_mount``.

        A page reaches it as ``self.storage``: ``self.storage.node("lessons:notes.md").read_text()``.
        The Kajenn adapter gives the storage of the Kajenn server in its place.
        """
        return Storage()

    def shutdown(self) -> None:
        """Forget every registered page: the adapter calls it when its framework stops."""
        self.gramlot_server.close_all()

    def close_at_exit(self) -> weakref.finalize:
        """Forget every registered page when the interpreter exits or the adapter is
        collected. For a framework with no shutdown hook."""
        return weakref.finalize(self, self.gramlot_server.close_all)

    def reply(
        self,
        status: int,
        body: str | bytes = b"",
        content_type: str = TEXT,
        headers: tuple[tuple[str, str], ...] = (),
        cache_control: str = NO_STORE,
    ) -> Reply:
        """A reply with the headers that every response carries."""
        data = body.encode() if isinstance(body, str) else body
        return Reply(status, data, content_type, (("Cache-Control", cache_control), *headers))

    def refuse(self, *allowed: str) -> Reply:
        """The 405 of a URL that accepts only the ``allowed`` methods."""
        return self.reply(405, "Method not allowed", headers=(("Allow", ", ".join(allowed)),))

    def redirect(self, query: str = "") -> Reply:
        """The 301 of the mount prefix without its final slash, the query string kept."""
        location = self.mount_path + "/" + (f"?{query}" if query else "")
        return self.reply(301, headers=(("Location", location),))

    def owner_cookie(self, owner: str) -> str:
        """The ``Set-Cookie`` value of the owner (GC-101 section 135): a session cookie."""
        cookie: SimpleCookie = SimpleCookie()
        cookie[self.OWNER_COOKIE] = owner
        morsel = cookie[self.OWNER_COOKIE]
        morsel["path"] = self.mount_path or "/"
        morsel["httponly"] = True
        morsel["samesite"] = "Lax"
        return cookie.output(header="").strip()

    def owner_of(self, cookie_header: str) -> str | None:
        """The owner in the value of a ``Cookie`` header, or ``None``."""
        cookie: SimpleCookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except CookieError:
            return None
        morsel = cookie.get(self.OWNER_COOKIE)
        return morsel.value if morsel else None

    def media_type(self, file: Path) -> str:
        """The media type of a core theme file, by its extension; ``charset`` is added to text."""
        media_type = self.THEME_MEDIA_TYPES.get(file.suffix) or self.mime_types.guess_type(file.name)[0]
        media_type = media_type or "application/octet-stream"
        return f"{media_type}; charset=utf-8" if media_type.startswith("text/") else media_type

    async def handle(self, request: Request) -> Reply:
        """Answer one request below the mount prefix."""
        path, server = request.path, self.gramlot_server
        if path == "/gramlot/collections" or path.startswith("/gramlot/collections/"):
            if request.method not in ("GET", "HEAD"):
                return self.refuse("GET", "HEAD")
            parts = path.removeprefix("/gramlot/collections/").split("/", 2)
            resource = self.collection_resources.asset(parts[0], "sha256:" + parts[1], parts[2]) if len(parts) == 3 else None
            if resource is None:
                return self.reply(404, "Not found")
            asset = _Asset(resource, request.method == "HEAD")
            try:
                length = await asyncio.to_thread(asset.length)
            except FileNotFoundError:
                return self.reply(404, "Not found")
            headers = (("Cache-Control", "public, max-age=31536000, immutable"),)
            if length is not None:
                headers += (("Content-Length", str(length)),)
            return Reply(200, b"", self.media_type(Path(parts[2])), headers, asset)
        if path == "/app.webmanifest":
            return await self.manifest(request)
        if path == server.markdown_url:
            return await self.send_revalidated(request, runtime_asset("gramlot-markdown.js"), JAVASCRIPT)
        if path == server.inspector_url:
            return await self.send_revalidated(request, runtime_asset("gramlot-tools-inspector.js"), JAVASCRIPT)
        if path == server.runtime_url:
            return await self.send_revalidated(request, runtime_asset(), JAVASCRIPT)
        theme = server.theme_file(path)
        if theme is not None:
            return await self.send_revalidated(request, theme, self.media_type(theme))
        asset = self.assets.get(path)
        if asset is not None:
            return await self.send_file(request, Path(asset["file"]), asset["type"])
        suffix = PurePosixPath(path).suffix
        if suffix in self.COMPANION_MEDIA_TYPES:
            companion = server.companion_file(path)
            if companion is None:
                return self.reply(404, "Not found")
            return await self.send_file(request, companion, self.COMPANION_MEDIA_TYPES[suffix])
        if path in (server.rpc_url, server.close_url):
            return await self.operate(request)
        return await self.page(request)

    async def send_file(self, request: Request, source: Any, media_type: str, cache_control: str = NO_STORE) -> Reply:
        """The file ``source`` for ``GET`` and ``HEAD``."""
        if request.method not in ("GET", "HEAD"):
            return self.refuse("GET", "HEAD")
        content = await asyncio.to_thread(source.read_bytes)
        body = b"" if request.method == "HEAD" else content
        return self.reply(200, body, media_type, headers=(("Content-Length", str(len(content))),), cache_control=cache_control)

    def validators(self, source: Path) -> tuple[str, str, bytes | None]:
        """The ``ETag`` and the ``Last-Modified`` of the file ``source``, and its content
        when it was read to compute them, else ``None``.

        The ``ETag`` is the SHA-256 of the content; it is computed again only when the
        modification time or the size of the file changes.
        """
        status = source.stat()
        stamp = (status.st_mtime_ns, status.st_size)
        known = self._validators.get(str(source))
        if known is not None and known[0] == stamp:
            return known[1], known[2], None
        content = source.read_bytes()
        etag = '"' + hashlib.sha256(content).hexdigest() + '"'
        modified = formatdate(status.st_mtime_ns // 1_000_000_000, usegmt=True)
        self._validators[str(source)] = (stamp, etag, modified)
        return etag, modified, content

    @staticmethod
    def not_modified(request: Request, etag: str, modified: str) -> bool:
        """Whether the conditions of ``request`` select the copy the browser already has.

        ``If-None-Match`` uses the weak comparison; ``If-Modified-Since`` counts only
        without ``If-None-Match``, and a date that cannot be parsed is ignored.
        """
        if request.if_none_match:
            tags = [tag.strip().removeprefix("W/") for tag in request.if_none_match.split(",")]
            return "*" in tags or etag in tags
        if request.if_modified_since:
            try:
                since = parsedate_to_datetime(request.if_modified_since)
            except (TypeError, ValueError):
                return False
            return since.tzinfo is not None and parsedate_to_datetime(modified) <= since
        return False

    async def send_revalidated(self, request: Request, source: Path, media_type: str) -> Reply:
        """The revalidated file ``source`` for ``GET`` and ``HEAD``: 200 with ``ETag`` and
        ``Last-Modified``, or 304 with no body when the browser copy is current."""
        if request.method not in ("GET", "HEAD"):
            return self.refuse("GET", "HEAD")
        etag, modified, content = await asyncio.to_thread(self.validators, source)
        headers = (("ETag", etag), ("Last-Modified", modified))
        if self.not_modified(request, etag, modified):
            return self.reply(304, b"", media_type, headers, cache_control=NO_CACHE)
        if content is None:
            content = await asyncio.to_thread(source.read_bytes)
        body = b"" if request.method == "HEAD" else content
        return self.reply(200, body, media_type, (("Content-Length", str(len(content))), *headers),
                          cache_control=NO_CACHE)

    async def manifest(self, request: Request) -> Reply:
        """The web manifest of the installable root page, for ``GET`` and ``HEAD``."""
        if request.method not in ("GET", "HEAD"):
            return self.refuse("GET", "HEAD")
        try:
            manifest = await self.gramlot_server.page_manifest(prefix=self.mount_path)
        except PageNotFound:
            return self.reply(404, "Not found")
        body = b"" if request.method == "HEAD" else json.dumps(manifest).encode()
        return self.reply(200, body, "application/manifest+json")

    async def _close_page(self, page_id, owner):
        self.gramlot_server.close_page(page_id, owner=owner)

    async def operate(self, request: Request) -> Reply:
        """The rpc and close requests: ``POST`` of ``application/json`` only."""
        if request.method != "POST":
            return self.refuse("POST")
        if request.content_type.split(";", 1)[0].strip().lower() != JSON:
            return self.reply(415, "Expected application/json")
        server = self.gramlot_server
        try:
            text = server.decode_body(await request.body())
        except InvalidRequest as error:
            return self.reply(400, str(error))
        if request.path == server.rpc_url:
            try:
                result = await server.call(text, owner=request.owner, identity=request.identity)
            except InvalidRequest:
                return self.reply(400, "Invalid envelope")
            return self.reply(200, result, JSONL, headers=(("X-TYTX-Transport", "jsonl"),))
        try:
            page_id = server.close_page_id(text)
            await self._close_page(page_id, request.owner)
        except InvalidRequest:
            return self.reply(400, "Invalid JSON request")
        if server._uploads is not None:
            await server._uploads.close_page(page_id, request.owner)
        return self.reply(200, json.dumps({"ok": True}), JSON)

    async def page(self, request: Request) -> Reply:
        """The bootstrap document of the page at the path, for ``GET`` only."""
        if request.method != "GET":
            return self.refuse("GET")
        owner = request.owner or token_urlsafe(24)
        try:
            opened = await self.gramlot_server.open_page(request.path, owner=owner, prefix=self.mount_path)
        except PageNotFound:
            return self.reply(404, "Page not found")
        except ServerCapacity:
            return self.reply(503, "Page capacity reached")
        headers = [("Set-Cookie", self.owner_cookie(owner))]
        if self.content_security_policy is not None:
            policy = self.gramlot_server.content_security_policy(self.content_security_policy, opened.nonce)
            headers.append(("Content-Security-Policy", policy))
        return self.reply(200, opened.html, "text/html; charset=utf-8", tuple(headers))
