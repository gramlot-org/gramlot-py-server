"""The non-Kajenn adapters declare unavailable database operations."""
import importlib

import pytest

from gramlot.page import db_capabilities
from gramlot.server import PageNotFound


@pytest.mark.parametrize("engine", ["uvicorn", "flask", "fastapi", "django"])
async def test_no_database_neither_advertises_nor_serves_db_pages(tmp_path, engine):
    (tmp_path / "index.py").write_text(
        "from gramlot.db import DbPage\nclass Page(DbPage):\n    def main(self, root): root.h1('DB')\n"
    )
    module = importlib.import_module("gramlot_py_server." + engine)
    app = (module.Application if engine == "uvicorn" else module.Pages)(tmp_path)
    assert app.db_capabilities == app.db.capabilities == db_capabilities()
    with pytest.raises(RuntimeError, match="unsupported"):
        app.db.pkey("table")
    with pytest.raises(PageNotFound):
        await app.gramlot_server.open_page("/")
