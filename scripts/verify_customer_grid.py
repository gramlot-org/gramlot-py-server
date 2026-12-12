"""Verify the resident customer Grid endpoint against the read-only Base database."""
from contextlib import closing
import importlib.util
from unittest.mock import patch
from importlib.resources import files

from gramlot_py_server.gallery.base.service import create_database


def main():
    path = files('gramlot_examples') / 'base/pages/87-db-selection/01-customer_list.py'
    spec = importlib.util.spec_from_file_location('customer_grid', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    service = create_database('asqueel')
    page = module.Page()
    try:
        with closing(service.database.session()) as session, patch.object(page, "db", return_value=session):
            assert session.execute('SHOW transaction_read_only').fetchone()[0] == 'on'
            states = [row[0] for row in session.execute(
                'SELECT DISTINCT state FROM invc.invc_customer WHERE state IS NOT NULL ORDER BY state').fetchall()]
            assert states
            for state in states:
                expected = session.execute(
                    'SELECT id, account_name, suburb, state FROM invc.invc_customer '
                    'WHERE state=:state ORDER BY account_name, id LIMIT 25', {'state': state}).fetchall()
                result = page.load_customers(state)
                actual = [tuple(node.attr[field] for field in ('id', 'account_name', 'suburb', 'state'))
                          for node in result['rows'].nodes]
                assert actual == [tuple(row) for row in expected]
                assert len(actual) == result['count']
            assert page.load_customers(None)['count'] == 0
            print(f'Customer selections verified for {len(states)} states')
    finally:
        service.database.close()


if __name__ == '__main__':
    main()
