"""Form document lifecycle over an isolated folder."""
from datetime import date

import pytest
from genro_bag import Bag

from gramlot_py_server.document_store import DocumentStore
from gramlot_py_server.filesystem import FileSystemPageMixin


@pytest.fixture
def store(tmp_path):
    workspace = FileSystemPageMixin()
    workspace.filesystem_roots = (str(tmp_path),)
    workspace.remote_edit = True
    return DocumentStore(workspace, str(tmp_path))


def test_document_round_trip_and_conflicts(store, tmp_path):
    row = Bag(dict(name='First', description='A & B', date=date(2012, 12, 19)))
    revision = store.save('one.xml', row, None)
    data, loaded = store.read('one.xml')
    assert revision == loaded
    assert data['date'] == row['date'] and data['description'] == 'A & B'
    data['name'] = 'Second'
    assert store.read('one.xml')[0]['name'] == 'First'
    saved = store.save('one.xml', data, revision)
    assert saved != revision
    with pytest.raises(ValueError, match='already exists'):
        store.save('one.xml', row, None)
    with pytest.raises(ValueError, match='changed on disk'):
        store.save('one.xml', row, revision)
    with pytest.raises(ValueError, match='changed on disk'):
        store.delete('one.xml', revision)
    assert store.read('one.xml')[0]['name'] == 'Second'
    store.delete('one.xml', saved)
    assert not list(tmp_path.iterdir())


def test_read_only_and_folder_boundaries(store, tmp_path):
    revision = store.save('one.xml', Bag(dict(name='First')), None)
    store.workspace.remote_edit = False
    data, _ = store.read('one.xml')
    with pytest.raises(PermissionError):
        store.save('one.xml', data, revision)
    with pytest.raises(PermissionError):
        store.save('new.xml', data, None)
    with pytest.raises(PermissionError):
        store.delete('one.xml', revision)
    store.workspace.remote_edit = True
    (tmp_path / 'link.xml').symlink_to(tmp_path / 'one.xml')
    with pytest.raises(PermissionError):
        store.delete('link.xml', revision)
    for path in ('../one.xml', '/tmp/one.xml', 'source.py', 'x/one.xml'):
        with pytest.raises(ValueError):
            store.delete(path, revision)
        with pytest.raises(ValueError):
            store.save(path, data, None)
    assert store.read('one.xml')[0]['name'] == 'First'


def test_selection_follows_the_document_not_the_row_position(store, tmp_path):
    (tmp_path / 'other.txt').write_text('not a document')
    (tmp_path / 'subdir.xml').mkdir()
    first = Bag(dict(name='First', description='A', date=date(2014, 5, 18)))
    rev = store.save('z.xml', first, None)
    fields = ['name', 'description', 'date']
    row = store.selection(fields).get_nodes()[0]
    assert row.attr['_pkey'] == 'z.xml'
    assert row.attr['date'] == first['date']
    assert row.attr['revision'] == rev
    store.save('a.xml', first, None)
    first['name'] = 'Edited'
    store.save('z.xml', first, rev)
    rows = store.selection(fields).get_nodes()
    assert [r.attr['_pkey'] for r in rows] == ['a.xml', 'z.xml']
    assert rows[1].label == row.label and rows[1].attr['name'] == 'Edited'


def test_page_document_endpoints(store):
    from gramlot_py_server.document_store import DocumentStorePageMixin
    from genro_tytx import from_tytx, to_tytx

    page = DocumentStorePageMixin()
    page.document_store = store
    page.document_folder = 'pkg:test/testdata/docstore'
    name = 'doc1.xml'
    data = Bag(dict(name='First', description='A', date=date(2014, 5, 18)))
    created = page.saveSiteDocument(name, data, None)
    with pytest.raises(PermissionError):
        page.getFileSystemSelection('elsewhere', 'name')
    with pytest.raises(ValueError):
        page.getFileSystemSelection(page.document_folder, '_pkey')
    rows = page.getFileSystemSelection(page.document_folder, 'name,description,date')
    assert rows.get_nodes()[0].attr['_pkey'] == name
    result = from_tytx(to_tytx(page.getSiteDocument(name)))
    assert result['revision'] == created['revision']
    edited = result['content']
    edited['description'] = 'edited'
    updated = page.saveSiteDocument(name, edited, result['revision'])
    assert page.getSiteDocument(name)['content.description'] == 'edited'
    with pytest.raises(ValueError, match='changed on disk'):
        page.deleteFileRows(name, created['revision'])
    page.deleteFileRows(name, updated['revision'])
    assert not page.getFileSystemSelection(page.document_folder, 'name')
