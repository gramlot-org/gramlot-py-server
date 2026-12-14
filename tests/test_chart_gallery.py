"""Invoice services have application lifetime and never open a database for fixture pages."""
import json
from gramlot_py_server.gallery.base.sales_geography import STATES
from unittest.mock import Mock, call

from gramlot_py_server.gallery.base import service


def test_invoice_services_are_lazy_and_close_both_databases(tmp_path, monkeypatch):
    states = {"features": [{"properties": {"name": name}} for name in STATES.values()]}
    (tmp_path / "states.geojson").write_text(json.dumps(states))
    create = Mock(side_effect=[Mock(), Mock()])
    monkeypatch.setattr(service, "create_database", create)
    services = service.InvoiceServices(tmp_path)
    assert services.report_geojson == states
    create.assert_not_called()
    report = services.sales_charts.database
    assert services.geography.database is report
    cache = services.cached_database
    assert services.cached_database is cache
    assert create.call_args_list == [call(cached=False), call(cached=True)]
    services.close()
    services.close()
    report.close.assert_called_once()
    cache.close.assert_called_once()
