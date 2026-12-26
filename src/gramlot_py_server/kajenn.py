# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""Kajenn integration for the Gramlot server protocol."""

from __future__ import annotations

import asyncio
import inspect
import json
import re
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path

from genro_routes import route
from genro_toolbox import tags_match
from .collection_resources import _CollectionFileServer
from kajenn import RoutedApplication
from kajenn.exceptions import HTTPException, WebSocketDisconnect
from kajenn.middleware.session import SessionMiddleware
from kajenn.streaming import StreamingResponse
from kajenn.websocket import WebSocket

from gramlot.page import UnsupportedDb
from gramlot_py_server.storage import SiteStorage
from gramlot_py_server import base
from gramlot_py_server.asgi_upload import _AsgiUploadAdapter
from gramlot_py_server.store_channel import _StoreChannel
from gramlot_py_server.terminal_channel import _TerminalChannel
from gramlot_py_server.scaffold import add_new

#: The URL, below the mount, of the ServerAdapter module that opens the site's login dialog.
LOGIN_MODULE = "/gramlot/kajenn-login.js"


class _KajennDatabases:
    """A page view of the current Kajenn call. The native handler owns its transaction."""

    @property
    def db(self):
        return self.get_db()

    @property
    def async_db(self):
        return self.get_async_db()

    @property
    def storage(self):
        """The storage of the Kajenn server: the mounts of the ``storage`` section of the site recipe.

        A page reaches it as ``self.storage``: ``self.storage.node("lessons:notes.md").read_text()``.
        """
        return SiteStorage(self.server.storage)

    @property
    def db_capabilities(self):
        """Check page eligibility without starting a transaction."""
        if self.server is None:
            return UnsupportedDb().capabilities
        name = self.database_name()
        handler = self.server.databases.get(name)
        return handler.page_capabilities(name) if handler is not None else UnsupportedDb().capabilities

    def get_db(self, name=None):
        return self._page_database(name, asynchronous=False)

    def get_async_db(self, name=None):
        return self._page_database(name, asynchronous=True)

    def _page_database(self, name, *, asynchronous):
        resolved = self.database_name(name)
        handler = self.server.databases.get(resolved)
        if handler is None:
            if name is None:
                return UnsupportedDb()
            raise LookupError(f"Unknown database {resolved!r}")
        native = self.server.take_database(resolved)
        return handler.async_page_db(native) if asynchronous else handler.page_db(native)


class _KajennFileServer(_CollectionFileServer):
    """The core ``GramlotFileServer`` with the capability ``auth``.

    ``evaluate_auth`` evaluates a rule with ``genro_toolbox.tags_match`` against
    the tags of the Kajenn avatar that the adapter passes with each call
    (``identity``), as the genro-routes ``AuthPlugin`` does for route entries. The
    server keeps no identity: HTTP supplies it per request, WebSocket at handshake.
    """

    async def _run(self, request, owner, identity, response):
        execution = self._kajenn_operations._execution
        token = execution.set((owner, request["pageId"]))
        try:
            return await super()._run(request, owner, identity, response)
        finally:
            execution.reset(token)

    async def _invoke(self, function, *args, **kwargs):
        return await self._kajenn_operations._invoke_page(function, *args, **kwargs)

    async def _invoke_store(self, function, *args, **kwargs):
        """``PageStore.run_sync`` from the page's task: a registered Kajenn operation, as
        for the store channel, then ``_invoke_page`` (pool and database release)."""
        async with self._kajenn_operations._store_request():
            return await self._invoke(function, *args, **kwargs)

    @property
    def capabilities(self) -> list[str]:
        """Announce auth alongside the capabilities installed by this host."""
        return ["auth", *super().capabilities]

    @property
    def server_adapter(self):
        """``LOGIN_MODULE`` when the site serves a login dialog (``Application.login_settings``), else None."""
        return LOGIN_MODULE if self._kajenn_operations.login_settings is not None else None

    def evaluate_auth(self, rule, *, owner, identity):
        """``None`` when the tags of the avatar ``identity`` satisfy ``rule``, else
        ``"not_authenticated"`` (no avatar) or ``"not_authorized"``."""
        if rule is None:
            return None
        if identity is None:
            return "not_authenticated"
        return None if tags_match(rule, set(identity.tags)) else "not_authorized"


class _KajennOperations:
    """Bind the execution to its request. Live Bags are guarded by their stores."""

    def _init_operations(self):
        self._execution = ContextVar("gramlot_kajenn_execution", default=None)
        self._page_workers = {}

    async def _close_page(self, page_id, owner):
        """Drain this page's pool jobs without serializing independent requests."""
        key = (owner, page_id)
        server = self.gramlot_server
        while True:
            if workers := self._page_workers.get(key):
                await asyncio.wait(tuple(workers))
                continue
            record = server._pages.get(page_id)
            if record is None or record[2] != owner:
                return
            store = server._page_stores.get(page_id)
            if store is None:
                return await super()._close_page(page_id, owner)
            async with store.lock:
                if key not in self._page_workers:
                    return await super()._close_page(page_id, owner)

    @asynccontextmanager
    async def _operation(self, *, register=False):
        token = self._execution.set(True)
        call = self.server.requests.register({
            "type": "websocket", "path": self.mount_path + "/gramlot/store",
        }) if register else None
        try:
            yield
        finally:
            try:
                if call is not None:
                    try:
                        await call.run_cleanups()
                    finally:
                        self.server.requests.unregister(call)
            finally:
                self._execution.reset(token)

    def _store_request(self):
        return self._operation(register=True)

    async def _invoke_page(self, function, *args, **kwargs):
        """Use Kajenn's pool and release sync databases on their owning thread."""
        if self._execution.get() is None:
            raise RuntimeError("Page execution requires a Kajenn operation")
        if inspect.iscoroutinefunction(function):
            result = function(*args, **kwargs)
        else:
            def run():
                try:
                    return function(*args, **kwargs)
                finally:
                    self.server.release_databases(self.server.requests.current)
            worker = asyncio.create_task(self.server.run_sync(run))
            key = self._execution.get()
            if isinstance(key, tuple):
                self._page_workers.setdefault(key, set()).add(worker)
            try:
                result = await asyncio.shield(worker)
            except asyncio.CancelledError:
                # A Python worker cannot be interrupted; drain it before releasing
                # its request resources or a delegated store lock.
                await self._drain(asyncio.gather(worker, return_exceptions=True))
                raise
            finally:
                if isinstance(key, tuple):
                    workers = self._page_workers[key]
                    workers.remove(worker)
                    if not workers:
                        del self._page_workers[key]
        return await result if inspect.isawaitable(result) else result

    @staticmethod
    async def _drain(task):
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
        return task.result()


class _SocketPause:
    def __init__(self):
        loop = asyncio.get_running_loop()
        self.prepare = loop.create_future()
        self.ready = loop.create_future()
        self.stop = loop.create_future()
        self.closed = asyncio.Event()


class _KajennPause:
    """One bounded preparation barrier across all PageStore branches of this mount."""

    async def soft_pause(self, *, timeout=5.0):
        if self._pausing:
            raise RuntimeError("Soft pause already in progress")
        self._pausing = True
        pending = tuple(self._store_sockets)
        try:
            for pause in pending:
                pause.prepare.set_result(None)
            if pending:
                await asyncio.wait([pause.ready for pause in pending], timeout=timeout)
            self.server.disable_application(self.code)
        finally:
            for pause in pending:
                pause.stop.set_result(None)
            try:
                await asyncio.gather(*(pause.closed.wait() for pause in pending))
            finally:
                self._pausing = False

    def soft_resume(self):
        if self._pausing:
            raise RuntimeError("Soft pause still in progress")
        self.server.enable_application(self.code)

    async def _serve_store(self, channel, socket, scope, **options):
        if self._pausing or self.server.refusal(self) is not None:
            await socket.refuse(1013)
            return
        pause = _SocketPause()
        self._store_sockets.add(pause)
        try:
            await channel.serve(socket, scope, path="/gramlot/store",
                                disconnect_error=WebSocketDisconnect, pause=pause, **options)
        finally:
            self._store_sockets.remove(pause)
            if not pause.ready.done():
                pause.ready.set_result(None)
            pause.closed.set()


class Application(_KajennPause, _KajennDatabases, _KajennOperations, _AsgiUploadAdapter, RoutedApplication):
    """A Kajenn routed application backed by ``gramlot.server.GramlotFileServer``.

    The application builds ``_KajennFileServer``, a ``GramlotFileServer`` with the
    capability ``auth``: an ``auth`` rule is evaluated with ``tags_match`` against
    the tags of the Kajenn avatar of the request (``request.avatar()``), which the
    application passes to ``GramlotServer.call`` with each rpc request.

    Declare it in the site recipe with ``request(body="raw")``: the request
    envelope reaches ``GramlotServer.call`` as the TYTX text the browser sent,
    without Kajenn's TYTX hydration. The application's
    Kajenn ``mount`` is passed to ``open_page`` as the mount prefix of browser
    URLs. The mount without the final slash (``/py``) answers 301 to ``/py/``:
    pages link each other with relative URLs. Kajenn routes ``/py`` and ``/py/``
    alike; the application tells them apart by the ASGI ``raw_path``.
    An empty ``mount`` puts the application at the site root, without prefix.

    The application is the ``application`` of its pages: ``Page.storage`` gives ``storage``.

    The HTTP rules, the same in every adapter, are those of ``gramlot_py_server.base``.
    """

    server_class = _KajennFileServer

    def __init__(self, pages: str | Path, *, mount_path: None = None, websocket: bool = False, **options) -> None:
        if mount_path is not None:
            raise TypeError("mount_path is the mount of the Kajenn application: declare mount in the site recipe")
        super().__init__(pages, **options)
        self.gramlot_server._kajenn_operations = self
        self._init_operations()
        self._init_uploads()
        self.gramlot_server.keep_pages_on_disconnect = websocket
        self._store_sockets = set()
        self._pausing = False
        self._store_channel = _StoreChannel(
            self.gramlot_server, self.gramlot_server._invoke, self._store_request,
            keep_pages_on_disconnect=websocket,
        )
        self._terminal_channel = _TerminalChannel(self.gramlot_server, self._operation)
        self.gramlot_server.websocket_url = "/gramlot/store" if websocket else None
        if self.mount != "" and not re.fullmatch(r"[a-z][a-z0-9_-]*", self.mount or ""):
            raise ValueError("mount must be a single lowercase URL segment or empty")

    @property
    def mount_path(self) -> str:
        """The mount prefix of the browser URLs: ``/<mount>``, or ``""`` at the site root."""
        return f"/{self.mount}" if self.mount else ""

    async def __call__(self, scope, receive, send):
        # Kajenn removes the mount before dispatch. Its routed request would
        # buffer the body, so receive the binary channel directly from ASGI.
        if scope["type"] == "http" and scope["path"].startswith("/gramlot/attachment/"):
            headers = {key.lower(): value for key, value in scope["headers"]}
            owner = self.owner_of(headers.get(b"cookie", b"").decode("latin-1"))
            return await self._attachment(scope["path"], scope["method"], owner, send)
        if scope["type"] != "http" or scope["path"] != "/gramlot/upload":
            return await super().__call__(scope, receive, send)
        if scope["method"] == "POST":
            headers = {key.lower(): value for key, value in scope["headers"]}
            owner = self.owner_of(headers.get(b"cookie", b"").decode("latin-1"))
            reply = await self._upload(scope, headers, receive, owner)
        else:
            reply = self.refuse("POST")
        await self._send(send, reply)

    async def _identity(self, scope):
        await self.authenticate_scope(scope)
        return scope["auth"]

    @property
    def login_settings(self) -> dict | None:
        """``{dialogUrl, logoutUrl}`` when the site's ``_auth`` application serves a login dialog, else None.

        The ``_auth`` application names its dialog in ``login_dialog_url``. An ``_auth`` application
        without that attribute (Kajenn before 0.10.2), or with the value None, serves no dialog.
        """
        auth = self.server.applications.get("_auth") if self.server is not None else None
        url = getattr(auth, "login_dialog_url", None)
        if url is None:
            return None
        return {"dialogUrl": url, "logoutUrl": f"/{auth.mount}/logout"}

    def login_module(self) -> str:
        """The text of ``kajenn_login.js`` with the login settings of the site."""
        text = (Path(__file__).parent / "kajenn_login.js").read_text()
        return text.replace("__KAJENN_LOGIN_SETTINGS__", json.dumps(self.login_settings))

    @route(media_type="text/html")
    async def index(self, *segments, _request, body_raw=None, **_query):
        """Every URL below the mount.

        Kajenn has already removed the mount from request.path. Route arguments
        omit an explicit "index" selector, so they cannot identify the file path.
        """
        query = _request.scope.get("query_string", b"").decode("latin-1")
        if _request.path == LOGIN_MODULE and self.login_settings is not None:
            reply = self.page_module(_request.method)
        elif self.mount and _request.scope.get("raw_path") == f"/{self.mount}".encode():
            reply = self.redirect(query)
        else:
            async with self._operation():
                reply = await self.handle(base.Request(
                    method=_request.method,
                    path=_request.path,
                    body=lambda: self.read_body(body_raw),
                    query=query,
                    content_type=str(_request.content_type or ""),
                    owner=_request.cookies.get(self.OWNER_COOKIE),
                    identity=_request.avatar(),
                    if_none_match=self.raw_header(_request, b"if-none-match"),
                    if_modified_since=self.raw_header(_request, b"if-modified-since"),
                ))
        if reply.asset is not None:
            return StreamingResponse(reply.asset.async_chunks(), status_code=reply.status,
                                     headers={"Content-Type": reply.content_type, **dict(reply.headers)})
        for name, value in reply.headers:
            _request.response.set_header(name, value)
        _request.response.status_code = reply.status
        return self.result_wrapper(reply.body, media_type=reply.content_type)

    def page_module(self, method: str):
        """The reply of ``LOGIN_MODULE``: GET only, never stored."""
        if method != "GET":
            return self.refuse("GET")
        return self.reply(200, self.login_module(), "text/javascript; charset=utf-8", cache_control="no-cache")

    @staticmethod
    def raw_header(request, name: bytes) -> str:
        """The header ``name`` as sent, or ``""``.

        ``request.headers`` holds TYTX-hydrated values: a quoted ``ETag`` loses its quotes there.
        """
        for key, value in request.scope.get("headers", []):
            if key.lower() == name:
                return value.decode("latin-1")
        return ""

    async def serve_websocket(self, scope, receive, send):
        """Kajenn demux passes its native socket seam with the mount removed."""
        socket = WebSocket(scope, receive, send)
        cookie = self.handshake_cookie
        if cookie is not None and cookie not in socket.cookies:
            await socket.refuse(1008, "connection cookie required")
            return
        try:
            identity = await self.socket_identity(scope)
        except HTTPException:
            await socket.refuse(1008, "unauthorized")
            return
        self.server.websockets.register(socket)
        try:
            if scope["path"] == "/gramlot/terminal":
                await self._terminal_channel.serve(
                    socket, scope, owner=socket.cookies.get(self.OWNER_COOKIE),
                    path="/gramlot/terminal", disconnect_error=WebSocketDisconnect,
                    identity=identity,
                )
                return
            await self._serve_store(
                self._store_channel, socket, scope, owner=socket.cookies.get(self.OWNER_COOKIE),
                identity=identity, resolve_identity=lambda: self.call_identity(scope),
            )
        finally:
            self.server.websockets.unregister(socket)

    async def socket_identity(self, scope):
        """The identity of a socket scope now: its credential, else the session of its cookie token.

        The session middleware never sees a socket scope: the session is read from that middleware for
        the cookie token the handshake sent. A login renews the token and a logout deletes the session,
        so after either the token of the handshake leads to no session.
        """
        layer = self.server.get_middleware(SessionMiddleware)
        scope["session"] = layer.get_session(scope) if layer is not None else None
        return await self.server.authenticate(scope)

    async def call_identity(self, scope):
        """The identity of one call on the socket ``scope``: ``socket_identity``, None when refused.

        Each RPC call on the store channel reads it again, so a logout, a revoked credential or a
        changed permission applies to an open socket from its next call.
        """
        try:
            return await self.socket_identity(scope)
        except HTTPException:
            return None

    async def read_body(self, body_raw: bytes | None) -> bytes:
        """The raw request body, which the site recipe must declare with ``request(body="raw")``."""
        if not self.raw_body:
            raise RuntimeError("Application requires request(body='raw')")
        return body_raw or b""

    async def on_startup(self) -> None:
        self._start_uploads()

    async def on_remove(self) -> None:
        await self.on_shutdown()

    async def on_shutdown(self) -> None:
        await self._stop_uploads()
        self.shutdown()


def serve(pages: str | Path, *, host: str = "127.0.0.1", port: int = 8000, mount_path: str = "",
          **options) -> None:
    """Serve ``pages`` in a Kajenn site until it stops; ``mount_path`` is the Kajenn mount."""
    from kajenn import AsgiServer
    from kajenn.config.templates import DefaultConfiguration

    class Site(DefaultConfiguration):
        def applications_section(self, cfg):
            cfg.applications().application(
                code="pages", mount=mount_path.strip("/"), app_class=Application, pages=pages, **options,
            ).request(body="raw")

    AsgiServer(config=Site).serve(host=host, port=port)


def commands(verbs) -> None:
    """The verbs of ``gramlot kajenn``: an entry point of ``gramlot_py_server.commands``."""
    add_new(verbs, "kajenn", start="kajenn serve config.py --port 8000", url="http://127.0.0.1:8000/pages/")


__all__ = ["Application"]
