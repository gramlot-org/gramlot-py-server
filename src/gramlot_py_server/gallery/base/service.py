"""Read-only Invoice model and lazy services of the folder galleries."""
from contextlib import ExitStack
from functools import cached_property
import json
import os
from pathlib import Path
from threading import RLock

from asqueel import AsqueelDb, SqlDatabaseConfig

from .sales_charts import SalesCharts
from .sales_geography import SalesGeography

MODEL = Path(__file__).parent / 'asqueel_model' / 'invc'


def invoice_model(*, cached=False, catalog_only=False):
    """Use libpq's database and credentials. Only the cache role needs write access."""
    database = os.environ['PGDATABASE']

    class Configuration(SqlDatabaseConfig):
        def main(self, root):
            options = '-c statement_timeout=120000'
            if not cached:
                options += ' -c default_transaction_read_only=on'
            db = root.db(database, implementation='postgres', conninfo=f"options='{options}'")
            if cached:
                db.options().cachedFetch()
            if not catalog_only:
                db.packages().package('invc', path=str(MODEL), sqlschema='invc', sqlprefix=False)
    return Configuration


def create_database(*, cached=False, catalog_only=False):
    return AsqueelDb(invoice_model(cached=cached, catalog_only=catalog_only))


class InvoiceServices:
    """One application owns the report and cache connections and closes them on removal."""

    cache_threshold = 100

    def __init__(self, chart_data):
        self.chart_data = Path(chart_data)
        self._databases = {}
        self._lock = RLock()

    def _database(self, cached=False):
        with self._lock:
            if cached not in self._databases:
                self._databases[cached] = create_database(cached=cached)
            return self._databases[cached]

    @property
    def cached_database(self):
        return self._database(cached=True)

    @cached_property
    def report_geojson(self):
        return json.loads((self.chart_data / "states.geojson").read_text(encoding="utf-8"))

    @cached_property
    def sales_charts(self):
        return SalesCharts(self._database())

    @cached_property
    def geography(self):
        return SalesGeography(self._database(), self.report_geojson, self.chart_data / "sal")

    def close(self):
        with self._lock, ExitStack() as cleanup:
            for database in self._databases.values():
                cleanup.callback(database.close)
            self._databases.clear()
