"""Model caption defaults and explicit overrides over actual Asqueel queries."""
from contextlib import contextmanager

import pytest
from asqueel import AsqueelDb, SqlDatabaseConfig
from kajenn_db.page import AsqueelPageDatabase


@contextmanager
def caption_database(caption_field=None):
    config = SqlDatabaseConfig()
    db = config.source.db('captions', implementation='sqlite')
    db.connection('main', database=':memory:')
    table = db.packages().package('demo', sqlschema='main', sqlprefix=False).table(
        'customer', pkey='id', caption_field=caption_field, rowcaption='$code')
    table.column('id', dtype='L')
    table.column('name', dtype='T', name_long='Customer')
    table.column('code', dtype='T', name_long='Code')
    table.formulaColumn('display', sql_formula="$name || ' (' || $code || ')'", dtype='T')
    shared = AsqueelDb(config)
    try:
        with shared.open() as mydb:
            mydb.execute('CREATE TABLE customer (id INTEGER PRIMARY KEY, name TEXT, code TEXT)').close()
            mydb.table('demo.customer').sql_insert([
                {'id':0, 'name':'Zoe', 'code':'A01'},
                {'id':1, 'name':'Ada', 'code':'Z02'}])
            mydb.commit()
            yield AsqueelPageDatabase(mydb)
    finally:
        shared.close()


@pytest.mark.parametrize("caption", ["name", "code", "display"])
def test_model_caption(caption):
    with caption_database(caption) as db:
        assert db.caption_field("demo.customer") == caption
        rows = db.query("demo.customer", [caption], [["id", "exact", 0]], ["id"], 1).fetch()
        assert rows == [{caption: {"name":"Zoe", "code":"A01", "display":"Zoe (A01)"}[caption]}]


def test_missing_caption_is_not_a_rowcaption_fallback():
    with caption_database() as db:
        with pytest.raises(ValueError, match="caption_field"):
            db.caption_field("demo.customer")
