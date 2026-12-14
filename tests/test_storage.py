"""The storage of an adapter that has no Kajenn server."""
from pathlib import Path

import pytest

from gramlot_py_server.storage import Storage


@pytest.fixture
def storage(tmp_path):
    (tmp_path / "lessons" / "notes").mkdir(parents=True)
    (tmp_path / "lessons" / "notes" / "first.md").write_text("first note")
    (tmp_path / "outside.md").write_text("outside")
    storage = Storage()
    storage.add_mount({"name": "lessons", "protocol": "local", "base_path": str(tmp_path / "lessons")})
    return storage


def test_a_mount_gives_a_name_to_a_folder(storage, tmp_path):
    assert storage.has_mount("lessons")
    assert not storage.has_mount("notes")
    assert storage.mounts == {"lessons": (tmp_path / "lessons").resolve()}


def test_node_gives_the_path_of_a_file_that_reads_and_writes(storage, tmp_path):
    node = storage.node("lessons:notes/first.md")
    assert isinstance(node, Path)
    assert node.exists() and node.read_text() == "first note"
    node.write_text("second note")
    assert (tmp_path / "lessons" / "notes" / "first.md").read_text() == "second note"
    with node.open("a") as stream:
        stream.write("!")
    assert node.read_bytes() == b"second note!"
    assert not storage.node("lessons:notes/missing.md").exists()
    assert storage.node("lessons:") == (tmp_path / "lessons").resolve()


def test_node_refuses_a_path_outside_the_folder_of_the_mount(storage, tmp_path):
    (tmp_path / "lessons" / "link.md").symlink_to(tmp_path / "outside.md")
    for path in ("../outside.md", "notes/../../outside.md", str(tmp_path / "outside.md"), "link.md"):
        with pytest.raises(ValueError, match="outside the mount 'lessons'"):
            storage.node(f"lessons:{path}")


def test_node_refuses_a_mount_that_the_storage_does_not_have(storage):
    with pytest.raises(LookupError, match="no mount 'notes'"):
        storage.node("notes:first.md")


def test_add_mount_refuses_a_protocol_that_is_not_local(storage):
    with pytest.raises(ValueError, match="only local mounts: 's3'"):
        storage.add_mount({"name": "remote", "protocol": "s3", "base_path": "bucket"})
    assert not storage.has_mount("remote")


def test_add_mount_replaces_a_mount_with_the_same_name(storage, tmp_path):
    storage.add_mount({"name": "lessons", "protocol": "local", "base_path": str(tmp_path)})
    assert storage.node("lessons:outside.md").read_text() == "outside"


@pytest.mark.parametrize("site", [False, True])
def test_node_async_open(storage, site):
    import asyncio
    if site:
        from genro_storage import StorageManager
        from gramlot_py_server.storage import SiteStorage
        root = str(storage.mounts["lessons"])
        storage = SiteStorage(StorageManager())
        storage.add_mount({"name": "lessons", "protocol": "local", "base_path": root})
    assert all(storage.capabilities["base"].values())
    assert storage.capabilities["extended"]["versions"] is site

    async def copy():
        node = storage.node("lessons:notes/first.md")
        source = await node.async_open("rb")
        try:
            data = await source.read(5)
            assert data == b"first"
        finally:
            await source.close()
        target = await node.async_open("wb")
        try:
            await target.write(data)
        finally:
            await target.close()

    asyncio.run(copy())
    assert storage.node("lessons:notes/first.md").read_bytes() == b"first"
