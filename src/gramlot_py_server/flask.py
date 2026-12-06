# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""Flask integration for the Gramlot server protocol."""

from __future__ import annotations

import asyncio
from pathlib import Path

from flask import Blueprint, Flask, Response, request

from gramlot_py_server import base
from gramlot_py_server.collection_resources import _CollectionFileServer
from gramlot_py_server.gallery import add_gallery
from gramlot_py_server.scaffold import add_new


class _FlaskFileServer(_CollectionFileServer):
    """Each request runs in its own event loop: a PageStore with ``on_startup`` is refused."""

    def resolve_page_store(self, page_class):
        store_class = super().resolve_page_store(page_class)
        base.require_lasting_loop(store_class, "Flask")
        return store_class


class Pages(base.Adapter):
    """Own a Gramlot ``GramlotFileServer`` and its WSGI route translations.

    The blueprint is registered at ``mount_path``, which is also passed to
    ``open_page`` as the mount prefix of browser URLs. The prefix without the
    final slash (``/py``) answers 301 to ``/py/``: pages link each other with
    relative URLs.

    WSGI has no shutdown signal: the registered pages are forgotten when the
    interpreter exits or the ``Pages`` is collected (``close_at_exit``).
    Each request runs in its own event loop, so a PageStore with ``on_startup`` is refused.
    The HTTP rules, the same in every adapter, are those of ``gramlot_py_server.base``.
    """

    server_class = _FlaskFileServer

    def __init__(self, pages: str | Path, *, code: str | None = None, **options) -> None:
        super().__init__(pages, **options)
        self.code = code
        self.finalizer = self.close_at_exit()

    def blueprint(self) -> Blueprint:
        """The blueprint of the pages: every method of every URL reaches ``view``, which answers 405."""
        name = "gramlot_pages_" + (self.mount_path.strip("/") or "root").replace("/", "_")
        blueprint = Blueprint(name, __name__, url_prefix=self.mount_path or None)
        methods = list(self.METHODS)
        if self.mount_path:
            blueprint.add_url_rule("", "mount", self.mount_view, methods=methods,
                                   provide_automatic_options=False, strict_slashes=False)
        blueprint.add_url_rule("/", "index", self.view, methods=methods,
                               provide_automatic_options=False, defaults={"page_path": ""})
        blueprint.add_url_rule("/<path:page_path>", "page", self.view, methods=methods,
                               provide_automatic_options=False)
        return blueprint

    def mount_view(self) -> Response:
        """The bare mount prefix."""
        return self.response(self.redirect(request.query_string.decode("latin-1")))

    def view(self, page_path: str = "") -> Response:
        """Every URL below the mount prefix."""
        return self.response(asyncio.run(self.handle(base.Request(
            method=request.method,
            path="/" + page_path,
            body=base.stored(request.get_data(cache=False)),
            query=request.query_string.decode("latin-1"),
            content_type=request.headers.get("Content-Type", ""),
            owner=request.cookies.get(self.OWNER_COOKIE),
            if_none_match=request.headers.get("If-None-Match", ""),
            if_modified_since=request.headers.get("If-Modified-Since", ""),
        ))))

    @staticmethod
    def response(reply: base.Reply) -> Response:
        """The Flask response of a ``Reply``."""
        response = Response(reply.body, status=reply.status, content_type=reply.content_type)
        response.headers.update(reply.headers)
        return response


def mount_pages(app, pages: str | Path, **options) -> Pages:
    """Mount the bounded Gramlot page protocol on an existing Flask app."""

    return _mount(app, Pages(pages, **options))


def _mount(app, integration: Pages) -> Pages:
    app.register_blueprint(integration.blueprint())
    app.extensions.setdefault("gramlot_pages", {})[integration.mount_path] = integration
    return integration


def serve(pages: str | Path, *, host: str = "127.0.0.1", port: int = 8000, **options) -> None:
    """Serve ``pages`` in a Flask app with the Flask development server until it stops."""
    app = Flask(__name__)
    mount_pages(app, pages, **options)
    app.run(host=host, port=port)


def create_site(applications) -> Flask:
    """Create the Flask app of a site: several applications in one process.

    ``applications`` are the declarations of ``base.site_applications``. ``app_class`` is a subclass of
    ``Pages``. ``app.extensions["gramlot_pages"]`` gives the ``Pages`` of each mount path."""
    app = Flask(__name__)
    for integration in base.site_applications(applications, Pages):
        _mount(app, integration)
    return app


def serve_site(applications, *, host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve the site of ``applications`` with the Flask development server until it stops."""
    create_site(applications).run(host=host, port=port)


def commands(verbs) -> None:
    """The verbs of ``gramlot flask``: an entry point of ``gramlot_py_server.commands``."""
    add_new(verbs, "flask", start="flask --app app run --port 8000", url="http://127.0.0.1:8000/")
    add_gallery(verbs, "flask", serve)


__all__ = ["Pages", "create_site", "mount_pages", "serve_site"]
