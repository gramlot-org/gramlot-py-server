"""Operations for a form editing a collection of GenRoBag XML documents."""
import hashlib
from pathlib import PurePosixPath

from genro_bag import Bag
from gramlot import endpoint

from .filesystem import FileSystemPageMixin, _WRITE_LOCK


class DocumentStore:
    """One host-authorized folder. A row is identified by its relative filename."""

    def __init__(self, workspace: FileSystemPageMixin, root: str):
        self.workspace = workspace
        self.root = str(workspace._root(root))

    @staticmethod
    def _name(path):
        if not isinstance(path, str) or PurePosixPath(path).name != path or not path.endswith('.xml'):
            raise ValueError('Expected an XML file in the document folder')
        return path

    def selection(self, columns):
        """Project the requested top-level fields, keeping the path as the row key."""
        rows = Bag()
        for node in self.workspace.directory_tree(self.root).get_nodes():
            path = node.attr['path']
            if node.attr['is_directory'] or not path.endswith('.xml'):
                continue
            data, revision = self.read(path)
            fields = {name: data[name] for name in columns}
            fields.update(_pkey=path, revision=revision,
                          _protect_write=not self.workspace.remote_edit,
                          _protect_delete=not self.workspace.remote_edit)
            rows.set_item(node.label, None, _attributes=fields)
        return rows

    def read(self, path):
        document = self.workspace.document_read(self.root, self._name(path))
        data = Bag.from_xml(document['content'], legacy_mode=True, raise_on_error=True)
        return data, document['revision']

    def save(self, path, data, revision):
        path = self._name(path)
        if not self.workspace.remote_edit:
            raise PermissionError('Remote editing is disabled by the host')
        if not isinstance(data, Bag):
            raise TypeError('An XML document requires a Bag')
        content = data.to_xml(legacy_mode=True)
        if revision is None:
            result = self.workspace.document_create(self.root, path, content)
        else:
            result = self.workspace.document_save(self.root, path, content, revision)
        return result['revision']

    def delete(self, path, revision):
        if not self.workspace.remote_edit:
            raise PermissionError('Remote editing is disabled by the host')
        with _WRITE_LOCK:
            file = self.workspace._path(self.root, self._name(path))
            current, _ = self.workspace._read(file)
            if hashlib.sha256(current).hexdigest() != revision:
                raise ValueError('File changed on disk. Reopen the document before deleting it.')
            file.unlink()


class DocumentStorePageMixin:
    """Expose one XML folder selected by the page, without exposing arbitrary file operations."""

    document_store: DocumentStore
    document_folder: str

    @endpoint
    def getFileSystemSelection(self, folders, columns=None, include='*.xml', reload=None):
        if folders != self.document_folder:
            raise PermissionError('This document folder is not available')
        if include != '*.xml':
            raise ValueError('The document store serves XML documents')
        names = [] if columns is None else columns.split(',')
        if not all(name.isidentifier() and not name.startswith('_') for name in names):
            raise ValueError('Expected top-level document fields')
        return self.document_store.selection(names)

    @endpoint
    def getSiteDocument(self, path):
        data, revision = self.document_store.read(path)
        result = Bag()
        result.set_item('content', data)
        result.set_item('revision', revision)
        result.set_item('writable', self.document_store.workspace.remote_edit)
        return result

    @endpoint
    def saveSiteDocument(self, path, data, revision):
        saved = self.document_store.save(path, data, revision)
        return dict(path=path, savedPkey=path, revision=saved)

    @endpoint
    def deleteFileRows(self, files, revision):
        """Delete only the opened document at the revision the user saw."""
        self.document_store.delete(files, revision)
        return dict(deleted=files)
