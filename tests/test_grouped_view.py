"""Adapter contract tests. SQLite executes the projected SQL, without an Asqueel server."""
import re
import sqlite3

import pytest

from gramlot_py_server.db.grouped_view import _GroupedSelection


class Cache:
    metadata = [dict(name=f, dtype=d, kind=k) for f, d, k in (
        ('state', 'T', 'column'), ('year', 'L', 'column'), ('price', 'N', 'expression'),
        ('hidden', 'N', 'column'), ('idx', 'L', 'technical'))]

    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('create table rows(state text, year integer, price real)')
        self.db.executemany('insert into rows values(?,?,?)', [
            ('A', 1, 10), ('A', 1, None), ('A', 2, 20), (None, 2, 30),
            ("O'Brien", 1, 40), ('A', 1, -1)])

    def query(self, *, columns, where, limit=-1, offset=0, sqlparams, group_by=None, order_by=None, having=None):
        self.sql = f'SELECT {columns} FROM rows WHERE {where or "1"}'
        if group_by:
            self.sql += f' GROUP BY {group_by}'
        if having:
            self.sql += f' HAVING {having}'
        if order_by:
            self.sql += f' ORDER BY {order_by}'
        self.params = sqlparams
        self.page = f' LIMIT {limit} OFFSET {offset}'
        return self

    def execute(self, sql, params):
        return self.db.execute(re.sub(r'\$(\w+)', r'\1', sql), params)

    def count(self):
        return self.execute(f'SELECT COUNT(*) FROM ({self.sql})', self.params).fetchone()[0]

    def fetch(self, *, row_factory):
        return [row_factory(r) for r in self.execute(self.sql + self.page, self.params)]


@pytest.fixture
def view():
    return _GroupedSelection(['year', 'state', 'price', 'idx'])


def test_group_paging_and_count(view):
    cache = Cache()
    rows, total = view.groups(cache, 1, ['state'], operation='avg', measure='price', offset=1,
                              limit=1, where='$price IS NULL OR $price > :low', sqlparams={'low': 0})
    assert total == 3
    assert [n.attr for n in rows] == [dict(dim0='A', nrows=3, amount=15)]


def test_filter_exact_tuples_and_nulls(view):
    cache = Cache()
    criteria = dict(where='$price IS NULL OR $price > :low', sqlparams={'low': 0})
    rows, _ = view.groups(cache, 1, ['state', 'year'], **criteria)
    labels = [n.label for n in rows if (n.attr.get('dim0'), n.attr['dim1']) != ('A', 2)]
    where, params = view.detail_filter(1, labels, **criteria)
    assert "O'Brien" not in where
    assert [r[0] for r in cache.execute('SELECT price FROM rows WHERE ' + where, params)] == [10, None, 30, 40]
    assert view.detail_filter(1, [], **criteria) == (criteria['where'], criteria['sqlparams'])
    with pytest.raises(ValueError):
        view.detail_filter(2, labels)
    view.groups(cache, 1, ['state', 'year'])
    with pytest.raises(ValueError):
        view.detail_filter(1, labels)
    view.clear()
    with pytest.raises(ValueError):
        view.detail_filter(1, labels)


@pytest.mark.parametrize('bad', [
    dict(dimensions=['state, 1']), dict(dimensions=['hidden']), dict(dimensions=['idx']),
    dict(dimensions=[]), dict(dimensions=['state', 'state']), dict(limit=True), dict(offset=-1),
    dict(operation='sum', measure='hidden'), dict(operation='sum', measure='state'),
    dict(operation='max) FROM rows', measure='year')])
def test_reject_invalid_request(view, bad):
    with pytest.raises(ValueError):
        view.groups(Cache(), 1, **{'dimensions': ['state'], **bad})


def test_close_restores_filtered_selection():
    cache = Cache()
    view = _GroupedSelection(['year', 'state', 'price'])
    criteria = dict(where='$price > :low', sqlparams={'low': 0})
    rows, _ = view.groups(cache, 1, ['state'], **criteria)
    labels = [n.label for n in rows if n.attr.get('dim0') == 'A']
    detail, count = view.details(cache, 1, labels, limit=1, **criteria)
    assert count == 2 and list(detail) == [dict(year=1, state='A', price=10)]
    view.clear()
    detail, count = view.details(cache, 1, [], **criteria)
    assert count == 4
    assert [r['price'] for r in detail] == [10, 20, 30, 40]


def test_panel_request_cycle():
    view = _GroupedSelection(['state', 'price'])
    cache = Cache()
    request = dict(opened=True, dimension='state', metric='sum:price', offset=0,
                   selected=[], where='$price > :low', sqlparams={'low': 0})
    result = view.window(cache, 1, **request)
    assert result['total'] == 3 and result['count'] == 4
    request['selected'] = [n.label for n in result['rows'] if n.attr.get('dim0') == 'A']
    assert len(request['selected']) == 1
    assert next(n.attr['amount'] for n in result['rows'] if n.label in request['selected']) == 30
    selected = view.window(cache, 1, **request)
    assert selected['count'] == 2 and 'rows' not in selected
    assert [n.attr['price'] for n in selected['details']] == [10, 20]
    request['opened'] = False
    assert view.window(cache, 1, **request)['count'] == 4
    request.update(opened=True, sqlparams={'low': 20})
    result = view.window(cache, 2, **request)
    assert result['count'] == 2 and result['total'] == 2


def test_page_store_selection_and_reset():
    from genro_bag import Bag
    from gramlot import PageStore

    class InvoiceStore(PageStore):
        def main(self, root):
            self.groups = _GroupedSelection(['state', 'price'])
            self.data.set_item('invoice', Bag())
            root.dataController(func='group_request', subscribe_group_request=True)

        def group_request(self, node, opened, dimension, metric, offset, selected):
            self.groups.update_store(self.data['invoice'], cache, 1, opened=opened,
                                     dimension=dimension, metric=metric, offset=offset,
                                     selected=selected, where='$price > :low', sqlparams={'low': 0})

    cache = Cache()
    store = InvoiceStore()
    try:
        store.start()
        request = dict(opened=True, dimension='state', metric='sum:price', offset=0, selected=[])
        store.publish('group_request', request)
        data = store.data['invoice']
        assert data['total'] == 3 and data['count'] == 4
        request['selected'] = [n.label for n in data['rows'] if n.attr.get('dim0') is None]
        store.publish('group_request', request)
        assert data['count'] == 1 and [n.attr['price'] for n in data['details']] == [30]
        request['opened'] = False
        store.publish('group_request', request)
        assert data['count'] == 4 and len(data['rows']) == 0 and data['total'] == 0
    finally:
        store.close()
        cache.db.close()


def test_primary_sort_before_pagination():
    view = _GroupedSelection(['state', 'price'])
    cache = Cache()
    rows, count = view.details(cache, 1, [], limit=2, offset=1, sort=[('price', 'DESC')])
    assert count == 6 and [row['price'] for row in rows] == [30, 20]
    for invalid in [('idx', 'ASC'), ('hidden', 'DESC'), ('price', 'wrong')]:
        with pytest.raises(ValueError, match='ordering'):
            view.details(cache, 1, [], sort=[invalid])


def test_report_branches_reuse_the_projection_and_preserve_null():
    from gramlot_py_server.db.group_report import _Report

    cache = Cache()
    report = _Report([('state', 'State', 'T'), ('year', 'Year', 'L'), ('price', 'Price', 'N')])
    plan = [dict(field='state', caption='State', mode='break'),
            dict(field='year', caption='Year', mode='break'),
            dict(field='price', caption='Price', mode='sum')]
    report.render(cache, None, plan, True)
    null_key = next(k for k, v in report.branches.items() if v[0][1] is None)
    where, params = report.branch_filter([null_key])
    assert cache.query(columns='*', where=where, sqlparams=params).count() == 1
    key = next(k for k, v in report.branches.items() if v[0][1] == 'A')
    path = next(p for p, (token, _) in report.paths.items() if token == key)
    report.render(cache, None, plan, True, parent_path=path)
    child = next(k for k, v in report.branches.items() if len(v) == 2 and v[1][1] == 1)
    where, params = report.branch_filter([child])
    assert cache.query(columns='*', where=where, sqlparams=params).count() == 3
    report.render(cache, None, plan, False)
    assert report.total == 4
    with pytest.raises(ValueError, match='expired'):
        report.branch_filter([child])
