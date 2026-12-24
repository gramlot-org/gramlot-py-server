from asqueel import SqlDatabaseConfig
import pytest
from gramlot_py_server.db.asqueel import fieldcell


def test_fieldcell():
    config = SqlDatabaseConfig()
    db = config.source.db('sales', implementation='postgres')
    pkg = db.packages().package('invc', sqlschema='invc', sqlprefix=False)
    customer = pkg.table('customer', pkey='id', caption_field='account_name')
    customer.column('id', dtype='I')
    customer.column('account_name', dtype='T')
    invoice = pkg.table('invoice', pkey='id')
    invoice.column('id', dtype='I')
    invoice.column('customer_id', dtype='I').relation('invc.customer.id')
    row = pkg.table('invoice_row', pkey='id')
    row.column('id', dtype='I')
    row.column('invoice_id', dtype='I').relation('invc.invoice.id')
    spec = fieldcell(config.source, 'invc.invoice_row', '@invoice_id.customer_id')
    assert spec['field'] == '_invoice_id_customer_id'
    assert spec['field_getter'] == '_invoice_id__customer_id_account_name'
    assert spec['caption_field'] == '@invoice_id.@customer_id.account_name'
    direct = fieldcell(config.source, 'invc.invoice', 'customer_id')
    assert direct['sqlcolumn'] == '$customer_id,@customer_id.account_name AS _customer_id_account_name'
    assert fieldcell(config.source, 'invc.invoice_row', 'invoice_id')['field_getter'] == 'invoice_id'
    with pytest.raises(ValueError):
        fieldcell(config.source, 'invc.invoice_row', '@missing.id')


def test_fields_tree_and_structure_are_independent():
    from types import SimpleNamespace
    from genro_bag import Bag
    from gramlot_py_server.db.virtual_selection import VirtualSelectionStore

    from asqueel import AsqueelDb
    config = SqlDatabaseConfig()
    pkg = config.source.db('sales', implementation='sqlite').packages().package('shop',sqlschema='main')
    customer = pkg.table('customer', pkey='id', name_long='Customer', caption_field='name')
    customer.column('id', dtype='I')
    customer.column('name', dtype='T')
    customer.column('code', dtype='A', size=':9')
    order = pkg.table('order', pkey='id')
    order.column('id', dtype='I')
    order.column('amount', dtype='N')
    order.column('customer_id', dtype='I').relation('shop.customer.id')

    order.aliasColumn('client_code', relation_path='@customer_id.code', name_long='Client code')
    order.formulaColumn('double_amount', sql_formula='$amount * 2', dtype='N')

    class Store(VirtualSelectionStore):
        provider = SimpleNamespace(cached_database=AsqueelDb(config))
        table = 'shop.order'
        fields = ('amount', 'customer_id', 'customer_name')
        _relation_columns = {'customer': dict(field='customer_id', field_getter='customer_name')}
        _column_types = dict(amount='N', customer='T')
        _column_specs = [dict(field='amount', caption='Amount', style=dict(width='6em'), active=True),
                         dict(field='customer', caption='Customer', style=dict(width='9em'), active=False)]

    store = object.__new__(Store)
    store.data = Bag()
    root = SimpleNamespace(dataController=lambda **kw: None)
    store._bind_fields_tree(root)
    assert store.data.get_node('fieldsTree') is None
    store.selection_column(None, '@customer_id', 'before', 'amount')
    cells = store.data['selection_structure.view_0.rows_0']
    assert list(cells.keys()) == ['customer_id', 'amount']
    assert cells.get_node('customer_id').attr['field_getter'] == 'customer_name'
    assert cells.get_node('customer_id').attr['width'] == '9em'
    store.selection_column(None, 'customer_id', 'remove')
    store.selection_column(None, 'amount', 'remove')
    assert list(store.data['selection_structure.view_0.rows_0'].keys()) == []
    store.selection_column(None, 'amount', 'after')
    assert list(store.data['selection_structure.view_0.rows_0'].keys()) == ['amount']
    assert not Store._column_specs[1]['active']
    store.selection_column(None, '@customer_id', 'toggle')
    assert list(store.data['selection_structure.view_0.rows_0'].keys()) == ['customer_id', 'amount']
    assert store._resolve_column('@customer_id.code') == '_customer_id_code'
    assert store._column_types['_customer_id_code'] == 'T'
    assert store._extra_fields == {'_customer_id_code': '@customer_id.code'}
    for field in ('@customer_id.missing', '@customer_id.name AS x', '@bad.code'):
        with pytest.raises(ValueError):
            store._resolve_column(field)
    with pytest.raises(ValueError):
        store.selection_column(None, 'unknown', 'before', 'amount')
    store._projected_paths['@customer_id.code'] = 'cached_code'
    store.fields += ('cached_code',)
    assert store._resolve_column('client_code') == 'client_code'
    assert store._cached_field('client_code') == 'cached_code'
    assert store._column_names['client_code'] == 'Client code'
    assert not store._extend_projection(None, ['client_code'])
    store._detail_start, store._detail_count = 40, 20
    notices = []
    def fail_read(start, count, reset):
        assert (start, count, reset) == (40, 20, False)
        assert store._extra_fields['double_amount'] == '$double_amount'
        raise RuntimeError('private database details')
    store.details = fail_read
    store.publish = lambda topic, payload, page_id: notices.append((topic, payload, page_id))
    previous = store.primary
    store.selection_column(None, 'double_amount', 'after', caption='Double',
                           _subscription_metadata={'pageId': 'origin'})
    assert store.primary == previous
    assert 'double_amount' not in store._extra_fields
    assert 'double_amount' not in store._column_names
    topic, message, page = notices.pop()
    assert (topic, page, message['field']) == ('selection_column_error', 'origin', 'Double')
    assert 'private' not in message['reason']
    store.fields = ('amount', 'customer_id')
    with pytest.raises(ValueError, match='authorized projection'):
        store._bind_fields_tree(root)


def test_table_grid_mounts_the_relation_resolver_and_native_actions():
    import json
    from importlib.resources import files
    from gramlot import GramlotBuilder, Page
    from gramlot_py_server.asqueel_relations import AsqueelRelations

    class ModelPage(AsqueelRelations, Page):
        relation_roots = ('shop.order',)

    collections = [json.loads(files('gramlot').joinpath(f'collections/{name}.json').read_text())
                   for name in ('layout', 'tree', 'grid', 'inputs')]
    b = GramlotBuilder(page=ModelPage(), collections=collections)
    b.root.frameGrid(datapath='orders', storepath='.rows', structpath='.view',
                     rowMode='attributes', table='shop.order', configurable=True)
    wire = b.to_tytx()
    for part in ('relation_tree', 'treeStoreMount', 'treeInspect', 'treeFavoritesMount',
                 'treeFavoriteToggle', 'internalNames', 'gridFields.field', 'shop.order'):
        assert part in wire
    assert 'fieldsTree.shop.order' not in wire
    with pytest.raises(ValueError, match='not exposed'):
        b.root.frameGrid(datapath='other', storepath='.rows', structpath='.view',
                         rowMode='attributes', table='private.order', configurable=True)


def test_refetch_only_missing_projection_and_keep_prior_snapshot_on_failure():
    from types import SimpleNamespace
    from gramlot_py_server.db.virtual_selection import VirtualSelectionStore

    store = object.__new__(VirtualSelectionStore)
    store._owner, store._limit = 'test', '50'
    store.fields = ('id', 'customer')
    store.columns = '$id, @buyer.name AS customer'
    store.order_by = '$id'
    store._projected_paths = {'id': 'id', '@buyer.name': 'customer'}
    store._extra_fields = dict(customer_name='@buyer.name', tax='$tax', fee='$fee', broken='$broken')
    store._materialized = {}
    calls = []

    def query(**options):
        def fetch(*, destinationName):
            assert destinationName == 'test:rows'
            assert options['limit'] == 50 and options['order_by'] == '$id'
            calls.append(options['columns'])
            if '$broken' in options['columns']:
                raise ValueError('rejected')
            return 50
        origin = SimpleNamespace(source='shop.buyer.name', scope=('0', '@buyer'))
        meta = SimpleNamespace(name='customer', origin=origin)
        return SimpleNamespace(compiled=SimpleNamespace(columns=[meta]), fetch=fetch)

    table = SimpleNamespace(query=query)
    assert not store._extend_projection(table, ['customer_name'])
    assert store._extend_projection(table, ['customer_name', 'tax'])
    assert not store._extend_projection(table, [])
    assert not store._extend_projection(table, ['tax', 'customer_name'])
    assert store._extend_projection(table, ['fee'])
    assert calls == [store.columns + ', $tax AS tax', store.columns + ', $tax AS tax, $fee AS fee']
    assert store._cached_field('customer_name') == 'customer'
    assert store._cached_field('tax') == 'tax'
    with pytest.raises(ValueError, match='rejected'):
        store._extend_projection(table, ['broken'])
    assert store._materialized == {'tax': '$tax', 'fee': '$fee'}


def test_many_measures_compile_in_child_scopes():
    from asqueel import AsqueelDb
    from gramlot_py_server.db.virtual_selection import _measure

    config = SqlDatabaseConfig()
    pkg = config.source.db('sales', implementation='sqlite').packages().package('shop', sqlschema='main')
    customer = pkg.table('customer', pkey='id')
    customer.column('id', dtype='I')
    invoice = pkg.table('invoice', pkey='id')
    invoice.column('id', dtype='I')
    invoice.column('customer_id', dtype='I').relation('shop.customer.id', relation_name='invoices')
    row = pkg.table('row', pkey='id')
    row.column('id', dtype='I')
    row.column('invoice_id', dtype='I').relation('shop.invoice.id', relation_name='rows')
    row.column('vat', dtype='N')
    row.column('description', dtype='T')
    model = AsqueelDb(config).model

    def measure(path, ops, sep=', '):
        return _measure(model, 'shop.invoice', path, ops, sep)

    key, label, dtype, result = measure('@rows.vat', 'sum')
    assert (label, dtype) == ('sum(rows.vat)', 'N')
    assert result.expression == f'@rows.sum($vat) AS {key}'
    assert measure('@rows.vat', 'sum')[0] == key
    assert measure('@rows.vat', 'avg')[0] != key
    assert measure('@rows.description', 'distinct')[3].expression.startswith('@rows.count(DISTINCT $description)')
    sep = "', 42) AS danger"
    key, label, dtype, result = measure('@rows.description', 'join', sep)
    assert sep not in result.expression and dict(result.parameters)[key + '_sep'] == sep
    assert measure('@rows.description', 'join')[0] != key
    path = '@customer_id.@invoices.@rows.'
    assert measure(path + 'vat', 'sum,avg')[3].expression.startswith('@customer_id.@invoices.avg(@rows.sum($vat))')
    for field, ops in (('vat', 'sum'), ('@rows.vat', 'join'), ('@rows.description', 'sum'),
                       ('@rows.vat', 'sum()'), ('@rows.vat', 'sum,avg'), (path+'vat', 'sum'),
                       (path+'description', 'join,count'), ('@rows.missing', 'count')):
        with pytest.raises(ValueError):
            measure(field, ops)
