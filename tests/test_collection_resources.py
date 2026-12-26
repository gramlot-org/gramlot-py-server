"""Indexed package resources and page-specific bootstrap across all adapters."""
import re
import asyncio
from pathlib import Path
from gramlot.collection import standard_collections
from gramlot_py_server.collection_resources import GramlotCollectionResources, _BLOCK_SIZE
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

import pytest
from gramlot.collections.inputs import mygramlot as collection
from gramlot_py_server.base import Adapter, Request as HostRequest, stored
from conformance_checks import served


def pages(folder):
    (folder / 'index.py').write_text('from gramlot import Page as Base\nclass Page(Base):\n    def main(self, root): root.p("Plain")\n')
    (folder / 'input.py').write_text('from gramlot import Page as Base\nfrom gramlot.collections.inputs import mygramlot as collection\nclass Page(Base):\n    gramlots = [collection]\n    def main(self, root): root.textbox(value="^.name")\n')


def module_url(document):
    return re.search(r'"name":"inputs","url":"([^"]+/assets/index.js)"', document).group(1)


@pytest.mark.parametrize('framework', ['uvicorn', 'django', 'flask', 'fastapi', 'kajenn'])
def test_collection_resources_through_every_adapter(tmp_path, framework):
    pages(tmp_path)
    with served(framework, tmp_path, '/demo', None) as base:
        with urlopen(base + '/') as response:
            assert '"name":"inputs"' in response.read().decode()
        with urlopen(base + '/input') as response:
            module = module_url(response.read().decode())
        origin = urlsplit(base)
        url = f'{origin.scheme}://{origin.netloc}{module}'
        with urlopen(url) as response:
            content = response.read()
            assert content == collection.verify()[collection.module]
            assert response.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
            assert int(response.headers['Content-Length']) == len(content)
        with urlopen(Request(url, method='HEAD')) as response:
            assert response.read() == b''
            assert int(response.headers['Content-Length']) == len(content)
            assert response.headers['Cache-Control'].endswith('immutable')
        with pytest.raises(HTTPError) as error:
            urlopen(Request(url, method='POST'))
        assert error.value.code == 405
        with pytest.raises(HTTPError) as error:
            urlopen(url.replace(collection.build_id[7:], '0' * 64))
        assert error.value.code == 404


@pytest.mark.asyncio
async def test_registry_never_loads_asset_bodies_at_startup_or_on_head(tmp_path, monkeypatch):
    pages(tmp_path)
    calls = []
    original = Path.open

    def counted(self, *args, **kwargs):
        if 'assets' in self.parts and 'collections' in self.parts:
            calls.append(self)
        return original(self, *args, **kwargs)

    def unexpected_verification(self):
        pytest.fail('A server must not recompute the package fingerprint')

    monkeypatch.setattr(type(collection), 'verify', unexpected_verification)
    monkeypatch.setattr(Path, 'open', counted)
    adapter = Adapter(tmp_path)
    first = await adapter.gramlot_server.open_page('/input')
    second = await adapter.gramlot_server.open_page('/input')
    assert first.page_id != second.page_id
    assert calls == []
    url = unquote(module_url(first.html))
    response = await adapter.handle(HostRequest('GET', url, stored(b'')))
    assert response.status == 200 and response.body == b''
    head = await adapter.handle(HostRequest('HEAD', url, stored(b'')))
    assert dict(head.headers) == dict(response.headers)
    assert [part async for part in head.asset.async_chunks()] == []
    assert calls == []
    chunks = [part async for part in response.asset.async_chunks()]
    assert calls == [collection.resource(collection.module)]
    assert b''.join(chunks) == collection.resource(collection.module).read_bytes()
    with pytest.raises(ValueError, match='reserved'):
        Adapter(tmp_path, assets={'/gramlot/collections/x': {'file': __file__, 'type': 'text/plain'}})
    adapter.shutdown()


def test_process_index_is_shared_but_registration_and_mounts_are_local():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    ready = Barrier(4)
    def mount(i):
        registry = GramlotCollectionResources(base_url=f'/app{i}/collections')
        ready.wait(timeout=10)
        registry.register(standard_collections())
        return registry

    with ThreadPoolExecutor(4) as pool:
        registries = list(pool.map(mount, range(4)))
    assert len({id(r._inventories[collection.name]) for r in registries}) == 1
    for i, registry in enumerate(registries):
        assert registry.url(collection, collection.module).startswith(f'/app{i}/')
        assert registry.asset(collection.name, collection.build_id, collection.grammar) is None
        assert registry.asset(collection.name, collection.build_id, 'assets/../commands.json') is None
    other = GramlotCollectionResources(base_url='/empty')
    other.register(())
    assert other.asset(collection.name, collection.build_id, collection.module) is None
    with pytest.raises(ValueError, match='fixed'):
        other.register((collection,))


@pytest.mark.asyncio
async def test_parallel_asset_delivery_has_separate_bounded_readers(tmp_path):
    import hashlib
    pages(tmp_path)
    adapters = [Adapter(tmp_path) for _ in range(4)]
    charts = next(c for c in standard_collections() if c.name == 'charts')
    path = 'assets/libraries/plotly.js'
    expected = hashlib.sha256(charts.resource(path).read_bytes()).digest()

    async def download(adapter):
        url = adapter.collection_resources.url(charts, path)
        reply = await adapter.handle(HostRequest('GET', url, stored(b'')))
        digest = hashlib.sha256()
        total = 0
        async for part in reply.asset.async_chunks():
            assert 0 < len(part) <= _BLOCK_SIZE
            total += len(part)
            digest.update(part)
        assert total == int(dict(reply.headers)['Content-Length']) > _BLOCK_SIZE
        assert digest.digest() == expected

    try:
        await asyncio.gather(*(download(adapter) for adapter in adapters))
    finally:
        for adapter in adapters:
            adapter.shutdown()
