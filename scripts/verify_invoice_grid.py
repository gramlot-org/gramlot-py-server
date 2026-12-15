"""Check the invoice Grid against real read-only SQL, including related products."""
import importlib.util
from importlib.resources import files

from gramlot_py_server.gallery.base.service import create_database


def main():
    path = files('gramlot_examples') / 'asqueel_gallery/pages/82-grid-database/02-invoice_rows.py'
    spec = importlib.util.spec_from_file_location('invoice_grid', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from types import SimpleNamespace
    service = create_database()
    page = module.Page()
    fields = ('id', 'customer_name', 'state', 'invoice_number', 'invoice_date', 'product_code', 'description',
              'quantity', 'unit_price', 'tot_price')
    try:
        with service.open() as mydb:
            assert mydb.execute('SHOW transaction_read_only').fetchone()[0] == 'on'
            available = mydb.execute('SELECT count(*) FROM invc.invc_invoice_row').fetchone()[0]
            expected = mydb.execute('''SELECT r.id, c.account_name, c.state, i.inv_number, i.date, p.code, p.description,
                r.quantity, r.unit_price, r.tot_price FROM invc.invc_invoice_row r
                LEFT JOIN invc.invc_invoice i ON i.id=r.invoice_id
                LEFT JOIN invc.invc_customer c ON c.id=i.customer_id
                LEFT JOIN invc.invc_product p ON p.id=r.product_id
                ORDER BY r.id LIMIT 100000''').fetchall()
            page.application = SimpleNamespace(db=mydb)
            for limit in module.ROW_LIMITS:
                result = page.load_rows(str(limit))
                rows = [node.attr for node in result['rows'].nodes]
                actual = [tuple(row[field] for field in fields) for row in rows]
                assert actual == [tuple(row) for row in expected[:limit]]
                assert len(rows) == min(limit, available)
                assert result['requested'] == limit
                print(dict(requested=limit, available=available, loaded=len(rows)), flush=True)
            for invalid in ('0', '101', '100001', '1000;DROP TABLE invoice_row', 1000, None):
                try:
                    page.load_rows(invalid)
                except ValueError:
                    pass
                else:
                    raise AssertionError('Undeclared record limit accepted')
    finally:
        service.close()


if __name__ == '__main__':
    main()
