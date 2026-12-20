"""On-demand Asqueel auxiliary projections over real isolated databases."""

import pytest
from kajenn_db.page import AsqueelPageDatabase


@pytest.fixture
def relation_provider(tmp_path):
    from asqueel import AsqueelDb, SqlDatabaseConfig
    recipe = SqlDatabaseConfig()
    db = recipe.source.db('relations', implementation='sqlite')
    db.connection('main', database=str(tmp_path/'relations.sqlite'))
    package = db.packages().package('demo', sqlschema='main', sqlprefix=False)
    country = package.table('country', pkey='code')
    country.column('code', dtype='T')
    country.column('name', dtype='T', name_long='Country')
    state = package.table('state', pkey='code')
    state.column('code', dtype='T')
    state.column('name', dtype='T', name_long='State')
    state.column('country', dtype='T').relation('demo.country.code')
    customer = package.table('customer', pkey='id')
    customer.column('id', dtype='L')
    customer.column('name', dtype='T', name_long='Customer')
    customer.column('state', dtype='T').relation('demo.state.code')
    customer.column('_at_state_name', dtype='T')
    shared = AsqueelDb(recipe)
    with shared.open() as mydb:
        for sql in (
            'CREATE TABLE country (code TEXT PRIMARY KEY, name TEXT)',
            'CREATE TABLE state (code TEXT PRIMARY KEY, name TEXT, country TEXT)',
            'CREATE TABLE customer (id INTEGER PRIMARY KEY, name TEXT, state TEXT, _at_state_name TEXT)',
            "INSERT INTO country VALUES ('AU','Australia')",
            "INSERT INTO state VALUES ('TAS','Tasmania','AU')",
            "INSERT INTO customer VALUES (1,'Alpha','TAS',NULL),(2,'Beta',NULL,NULL)"):
            mydb.execute(sql).close()
        mydb.commit()
    try:
        with shared.open() as db:
            yield AsqueelPageDatabase(db)
    finally:
        shared.close()


def test_direct_auxiliary_relations_and_nulls(relation_provider):
    columns = ["id", "@state.name", "@state.@country.name"]
    query = relation_provider.query("demo.customer", columns, [], ["id"], None)
    assert [col["name"] for col in query.columns] == ["id", "_at_state_name", "_at_state_at_country_name"]
    assert query.columns[1]["source"] == "demo.state.name"
    assert query.columns[1]["name_long"] == "State"
    empty = relation_provider.query("demo.customer", columns, [["id", "exact", 99]], [], None)
    assert empty.columns == query.columns
    assert empty.fetch() == []
    rows = query.fetch()
    assert all(list(row) == ["id", "_at_state_name", "_at_state_at_country_name"] for row in rows)
    assert rows == [
        {"id":1, "_at_state_name":"Tasmania", "_at_state_at_country_name":"Australia"},
        {"id":2, "_at_state_name":None, "_at_state_at_country_name":None},
    ]


@pytest.mark.parametrize("columns", [["name;"], ["1"], ["@state.name AS city"], ["@state.name","_at_state_name"]])
def test_expressions_and_alias_collisions_are_refused(relation_provider, columns):
    with pytest.raises(ValueError):
        relation_provider.query("demo.customer", columns, [], [], None)


def test_hidden_field_reuses_only_a_preceding_compiled_relation(relation_provider):
    columns = ["id", "@state.@country.name", "state", "_at_state_at_country_name"]
    query = relation_provider.query("demo.customer", columns, [], ["id"], None)
    assert [col["name"] for col in query.columns] == ["id", "_at_state_at_country_name", "state"]
    rows = query.fetch()
    assert list(rows[0].items()) == [("id", 1), ("_at_state_at_country_name", "Australia"), ("state", "TAS")]
    assert rows[1]["_at_state_at_country_name"] is None
    with pytest.raises(ValueError, match="Unknown column"):
        relation_provider.query("demo.customer", ["_at_state_at_country_name"], [], [], None)
    with pytest.raises(ValueError, match="Unknown column"):
        relation_provider.query("demo.customer", ["@state.name", "_other"], [], [], None)


@pytest.mark.parametrize("search, ids", [("lph", [1]), ("Beta", [2]), ("missing", [])])
def test_selector_uses_compiled_names_even_without_rows(relation_provider, search, ids):
    from types import SimpleNamespace
    from gramlot.db import DbPage

    page = DbPage()
    page.application = SimpleNamespace(db=relation_provider)
    result = page.dbSelect(table="demo.customer", caption_field="name", select_qs=search,
                           auxColumns="@state.name,@state.@country.name",
                           hiddenColumns="_at_state_at_country_name")
    assert result["columns"] == ["name", "_at_state_name", "_at_state_at_country_name"]
    assert [row["id"] for row in result["rows"]] == ids
    for row in result["rows"]:
        assert row["_at_state_name"] == ("Tasmania" if row["id"] == 1 else None)
