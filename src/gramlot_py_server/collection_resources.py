"""Collection inventories shared by hosts of the same installed build."""

import asyncio
import json
from dataclasses import dataclass
from importlib.resources.abc import Traversable
from pathlib import Path
from threading import Lock
from types import MappingProxyType
from urllib.parse import quote
from weakref import WeakValueDictionary
from zipfile import Path as ZipPath

from gramlot.collection import collection_graph, _path
from gramlot.server import GramlotFileServer


@dataclass(frozen=True)
class _Inventory:
    assets: MappingProxyType
    namespaces: tuple


_inventories = WeakValueDictionary()
_inventory_lock = Lock()
_BLOCK_SIZE = 64 * 1024


def _inventory(collection):
    """Keep package paths, never the bytes or an application's URL prefix."""
    with _inventory_lock:
        current = _inventories.get(collection)
        if current is None:
            commands = json.loads(collection.resource(collection.commands).read_bytes())
            assets = {}
            for path in collection.files:
                if path.startswith("assets/"):
                    source = collection.resource(path)
                    assets[path] = source.resolve(strict=True) if isinstance(source, Path) else source
            current = _Inventory(MappingProxyType(assets), tuple(commands["groups"]))
            _inventories[collection] = current
        return current


@dataclass(frozen=True)
class _Asset:
    source: Traversable
    head: bool

    def length(self):
        if isinstance(self.source, Path):
            # A package replaced by a symlink after registration must not expose another file.
            if self.source.resolve(strict=True) != self.source:
                raise FileNotFoundError(self.source)
            return self.source.stat().st_size
        if isinstance(self.source, ZipPath):
            return self.source.root.getinfo(self.source.at).file_size
        # The Traversable protocol does not require file size metadata.
        return None

    def chunks(self):
        if not self.head:
            with self.source.open("rb") as stream:
                while block := stream.read(_BLOCK_SIZE):
                    yield block

    async def async_chunks(self):
        if not self.head:
            with await asyncio.to_thread(self.source.open, "rb") as stream:
                while block := await asyncio.to_thread(stream.read, _BLOCK_SIZE):
                    yield block


class GramlotCollectionResources:
    def __init__(self, *, base_url):
        if (
            not isinstance(base_url, str)
            or not base_url.startswith("/")
            or base_url.startswith("//")
            or base_url.endswith("/")
        ):
            raise ValueError("Collection base_url must be root-relative without a trailing slash")
        self.base_url = base_url
        self._collections = {}
        self._inventories = {}
        self._registered = False

    def register(self, collections):
        ordered = collection_graph(collections)
        incoming = {collection.name: collection for collection in ordered}
        if self._registered:
            if any(
                name not in self._collections or self._collections[name] != collection
                for name, collection in incoming.items()
            ):
                raise ValueError("Collection registry is fixed; restart to change it")
            return
        namespaces = set()
        inventories = {}
        for collection in ordered:
            inventory = _inventory(collection)
            inventories[collection.name] = inventory
            for namespace in inventory.namespaces:
                if namespace in namespaces:
                    raise ValueError(f"Duplicate command namespace: {namespace}")
                namespaces.add(namespace)
        self._inventories = inventories
        self._collections = incoming
        self._registered = True

    def url(self, collection, path):
        if self._collections.get(collection.name) != collection:
            raise ValueError(f"Unregistered collection: {collection.name}; restart the server")
        if path not in self._inventories[collection.name].assets:
            raise ValueError(f"Invalid collection browser resource: {collection.name}/{path}")
        return (
            f"{self.base_url}/{quote(collection.name, safe='')}/{collection.build_id[7:]}/"
            + "/".join(quote(p, safe="") for p in path.split("/"))
        )

    def asset(self, name, build_id, path):
        collection = self._collections.get(name)
        if collection is None or collection.build_id != build_id:
            return None
        try:
            _path(path)
        except (ValueError, TypeError):
            return None
        return self._inventories[name].assets.get(path)


class _CollectionFileServer(GramlotFileServer):
    def __init__(self, pages, *, collection_resources, **options):
        self.collection_resources = collection_resources
        super().__init__(pages, **options)

    def collection_url(self, collection, path):
        return self.collection_resources.url(collection, path)

    def initialize_collections(self):
        declarations = list(self.collections)
        for page in self.iter_page_classes():
            declarations.extend(self.page_collections(page))
        self.collection_resources.register(collection_graph(declarations))

