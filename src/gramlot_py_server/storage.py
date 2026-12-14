# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""The storage of an adapter that has no Kajenn server: names for folders of the local file system."""

from __future__ import annotations

import asyncio
from pathlib import Path
from gramlot.page import storage_capabilities
from typing import Any


class _AsyncFile:
    """An asynchronous file handle for a synchronous storage node."""

    def __init__(self, file):
        self._file = file

    async def read(self, size=-1):
        return await asyncio.to_thread(self._file.read, size)

    async def write(self, data):
        return await asyncio.to_thread(self._file.write, data)

    async def close(self):
        await asyncio.to_thread(self._file.close)


class _LocalNode(type(Path())):
    async def async_open(self, mode):
        return _AsyncFile(await asyncio.to_thread(self.open, mode))


class _SiteNode:
    def __init__(self, node):
        self._node = node

    def __getattr__(self, key):
        return getattr(self._node, key)

    async def async_open(self, mode):
        return _AsyncFile(await asyncio.to_thread(self._node.open, mode))


class SiteStorage:
    """The Kajenn storage manager and the public capabilities of its page interface."""

    capabilities = storage_capabilities(base=True, extended=True)

    def __init__(self, manager):
        self._manager = manager

    def __getattr__(self, key):
        return getattr(self._manager, key)

    def node(self, path):
        return _SiteNode(self._manager.node(path))


class Storage:
    """Names for folders of the local file system.

    A mount gives a name to a folder. ``node("lessons:notes/first.md")`` gives the ``pathlib.Path`` of
    the file ``notes/first.md`` below the folder of the mount ``lessons``. The path reads and writes the
    file: ``exists``, ``open``, ``read_text``, ``read_bytes``, ``write_text``, ``write_bytes``.

    The storage of a Kajenn server has the same three methods. A page that calls ``self.storage`` with
    these methods works on the five adapters.
    """

    capabilities = storage_capabilities(
        base=True, extended=("is_file", "is_dir", "stem", "suffix", "parent", "mkdir")
    )

    def __init__(self) -> None:
        self._mounts: dict[str, Path] = {}

    @property
    def mounts(self) -> dict[str, Path]:
        """The folder of each mount, by name."""
        return self._mounts

    def add_mount(self, config: dict[str, Any]) -> None:
        """Add the mount ``config``: its ``name``, the ``protocol`` ``"local"`` and its ``base_path``.

        A mount with a name that the storage has replaces the old mount."""
        if config["protocol"] != "local":
            raise ValueError(f"The storage of this adapter has only local mounts: {config['protocol']!r}")
        self.mounts[config["name"]] = Path(config["base_path"]).resolve()

    def has_mount(self, name: str) -> bool:
        """``True`` when the storage has a mount ``name``."""
        return name in self.mounts

    def node(self, path: str) -> Path:
        """The ``pathlib.Path`` of ``path``, written as ``<mount>:<path below the folder of the mount>``."""
        name, _, relative = path.partition(":")
        if not self.has_mount(name):
            raise LookupError(f"The storage has no mount {name!r}")
        root = self.mounts[name]
        file = (root / relative).resolve()
        if not file.is_relative_to(root):
            raise ValueError(f"The path {relative!r} is outside the mount {name!r}")
        return _LocalNode(file)


__all__ = ["Storage"]
