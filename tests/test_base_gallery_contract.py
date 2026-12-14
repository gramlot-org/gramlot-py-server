"""Safety boundaries and portable prefix/containment contract."""
import pytest
from gramlot_py_server.gallery.base.copy_dataset import database_name, specification


def test_copy_destinations_cannot_name_the_source():
    for name in ('test_invoice_pg','test_invoice_pg_xl','postgres','other',None):
        with pytest.raises(ValueError):
            database_name(name)


def test_minimum_spec_has_no_outside_relations_or_virtual_columns():
    spec=specification()
    assert spec['source_database'] == 'test_invoice_pg_xl'
    assert set(spec['tables'])=={'state','customer','invoice','product','invoice_row'}
    assert sum(len(t['columns']) for t in spec['tables'].values())==21
    physical={t['physical'] for t in spec['tables'].values()}
    for table in spec['tables'].values():
        fields={c['name'] for c in table['columns']}
        for c in table['constraints']:
            assert set(c['columns'])<=fields
            if c['type']=='f':
                assert c['related_table'] in physical
    assert spec['tables']['invoice_row']['physical']=='invc_invoice_row'


def test_local_candidate_excludes_application_launcher_and_model():
    from importlib.resources import files
    assert not (files('gramlot_py_server') / 'gallery' / 'application').is_dir()
