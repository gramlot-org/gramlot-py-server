# 035 · Invoice lessons in Asqueel and Chart

Document ID: **GP-035**.

<a id="gp-035-005"></a>
## 005 · Responsibilities

Block ID: **GP-035-005**.

The examples site owns the lesson folders and menu. Asqueel contains families
81, 82, 84, 87, 88 and 89. Chart contains family 85. The adapter provides
the Invoice model and report services. Kajenn and kajenn-db manage the
database of each page call.

<a id="gp-035-010"></a>
## 010 · Install the local candidate

Block ID: **GP-035-010**.

Use matching core, examples, adapter, Kajenn and kajenn-db checkouts with
the adapter extras `gallery,kajenn-asqueel,postgresql`. Build the browser
assets before opening the site.

<a id="gp-035-015"></a>
## 015 · Prepare and verify Invoice data

Block ID: **GP-035-015**.

Set `PGDATABASE` to a prepared Invoice database and configure the remaining
libpq variables outside source control. The model uses schema `invc`.
Use a role limited to the data intended for the gallery. To verify the model,
related state names and the grid against read-only SQL, run

```sh
python -m gramlot_py_server.gallery.base.verify
python scripts/verify_invoice_grid.py
```

<a id="gp-035-020"></a>
## 020 · Open the galleries

Block ID: **GP-035-020**.

Set `GRAMLOT_GALLERY_SHARED` to the directory containing `chart-data`
and run `python -m gramlot_examples.site --server kajenn`. The host checks
page requirements before offering a lesson. Without `PGDATABASE`, the site
can still serve lessons that use fixtures.

<a id="gp-035-025"></a>
## 025 · Coverage and limits

Block ID: **GP-035-025**.

The Invoice lessons use Asqueel. SQLAlchemy and Django also support the
base selector contract through kajenn-db. Neither supplies Asqueel tables.
The host owns the model and database privileges. Keep cached selection on
a database configured for its cache writes. Ordinary Invoice queries and
sales reports use read-only transactions.

<a id="gp-035-030"></a>
## 030 · State-name projections

Block ID: **GP-035-030**.

Use `invc.state` and `invc.customer` as table names. Their default caption
fields are `name` and `account_name`. A state selector can explicitly
display `code` instead.

<a id="gp-035-035"></a>
## 035 · Auxiliary fields and templates

Block ID: **GP-035-035**.

The customer selector requests the state name with
`auxColumns="@state.name"`. Asqueel follows the model relation. The
result uses the compiled column name `_at_state_name` in projection order.
Use `selected__at_state_name` to copy its value to Data.

<a id="gp-035-060"></a>
## 060 · State-dependent selectors

Block ID: **GP-035-060**.

Family 81 binds a state to the customer filter. The portable `DbPage`
endpoint takes a search string or a selected identifier, validates the filter
and calls the database with structured conditions.

<a id="gp-035-040"></a>
## 040 · XL Base refresh — 2026-10-29

> **Historical record.** The following experiment used the former gallery runner.

Block ID: **GP-035-040**.

Owner requested switching the Base source to test_invoice_pg_xl and adding a
resident invoice-row Grid. The common specification and all three native models
retain their 21 physical columns and relations. Existing copies were backed up
outside repositories, then refreshed transactionally; counts, ordered value
digests and foreign keys matched the same read-only source snapshot before commit.
The creation command still refuses existing targets. The preserved Application
project and original source databases are unchanged.

The Asqueel gallery adds `82-grid-database/02-invoice_rows`, using native queries
across invoice, customer and product relations. All nine limits through 100,000
are checked by `scripts/verify_invoice_grid.py` against independent physical SQL,
including all projected values, ordering, actual counts and timing bounds.
Query measures joins/execution/fetch; Server includes Query plus Bag construction
and session release. Neither includes serialization, transfer or client rendering.


<a id="gp-035-045"></a>
## 045 · Isolated JSON/JSONL comparison — 2026-10-29

> **Historical record.** The following experiment used the former gallery runner.

Block ID: **GP-035-045**.

> Historical record: complete-response comparisons retired on 2026-10-30; JSONL is selected for resident invoice loading.

The owner requested separate comparison pages and query, transfer, Bag and search
timings. The local release runner enables them only with `--selection-trials`;
the ordinary gallery retains its existing application and catalogues. Build the
experimental collection in the core with `cd js && node scripts/build-selection-trial.mjs`
and include core `build/selection-trial` in PYTHONPATH alongside the three source
checkouts. No installation or public protocol replacement is required.

`SelectionTrialApplication` adds the local POST route `/gramlot/selection-trial`,
using ordinary page ownership, endpoint and authorization checks. TYTX encodes
one typed record per line; the Kajenn stream batches writes around 64 KiB. Both
comparison pages fully fetch the same read-only Asqueel query before sending.
This tests serialization/transfer, not cursor streaming or server pagination.
The complete-JSON comparison uses ordinary HTTP RPC; the original invoice lesson
retains ordinary WebSocket RPC. No database is changed by these trials.

Verification: 1,000 and 100,000 rows match in every attribute between both HTTP
paths, including Dates and Decimals; abort and unowned requests are rejected.
The runner tests cover enabled and disabled experiment staging. Browser results
are recorded in core GC-375; they are observations, not a release performance SLA.


<a id="gp-035-050"></a>
## 050 · Complete WebSocket comparison — 2026-10-29

> **Historical record.** The following experiment used the former gallery runner.

Block ID: **GP-035-050**.

> Historical record: complete-response comparisons retired on 2026-10-30; JSONL is selected for resident invoice loading.

Owner discarded the progressive DataBinder variant after per-row collection index
reconciliation dominated the test. Its page, component and protocol tests were
removed; no workaround was adopted. The follow-up optional page 03-websocket-rpc
uses ordinary dataRpc over the existing gallery WebSocket. It calls the same
load_trial_json endpoint as the HTTP comparison, with no adapter protocol change.
The runner only stages the additional page and injects the same read-only service.

scripts/verify_selection_trial_websocket.py checks every row attribute at 1,000
and 100,000 between ordinary HTTP and WebSocket RPC, including Dates and Decimals.
Browser observations include gallery iframe/family routing and codec work; they
are application-path measurements, not isolated wire-protocol benchmarks.

<a id="gp-035-065"></a>
## 065 · Asqueel cached selection — local optional experiment

> **Historical record.** The following experiment used the former gallery runner.

Block ID: **GP-035-065**.

Enable `serve_release_gallery.py --selection-trials --cached-trial
--cached-threshold 1000` with the existing database/modules/port arguments and the
packaged `gramlot.collections.selection_trial` collection. The threshold applies to the
actual base selection count, capped by the requested limit. Values up to 1,000
load completely; larger ones use native cachedFetch. Filtering below the threshold
does not change the already-created cache mode. Maximum requested limit is 500,000.

The ordinary Base service remains read-only. cached_trial.create_database uses
`gramlot_base_asqueel`, SET ROLE `gramlot_cached_trial`, statement_timeout 120s,
and the native db.options().cachedFetch model option. Schema/catalog setup is
explicit, never performed automatically at server startup.

The owner approved this one-time local preparation (already applied on 2026-10-29):

```sql
CREATE ROLE gramlot_cached_trial NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE SCHEMA _asql_ AUTHORIZATION gramlot_cached_trial;
GRANT USAGE ON SCHEMA invc TO gramlot_cached_trial;
GRANT SELECT ON invc.invc_state, invc.invc_customer, invc.invc_invoice,
    invc.invc_product, invc.invc_invoice_row TO gramlot_cached_trial;
```

Run only in the explicitly approved local database; do not repeat CREATE statements
against existing objects or extend grants to source databases. PostgreSQL roles
are cluster-level, though these grants apply only to the local copy. Under this
role, `create_database(catalog_only=True)` exposes only the native cache catalog
model. Inspect `session.migration_plan()` before `session.migrate()`; the applied
plan created only `_asql_._asql_cached_fetch` and its owner index. No invoice
migration ran. Effective invoice SELECT is true and INSERT/UPDATE/DELETE false.

Each PageStore generates an unguessable owner; client parameters cannot select a
cache owner or SQL column outside the fixed whitelist. Request start/count and
limit are bounded. Native materialization/sort/search use their own committed
sessions. Closing a PageStore calls cleanup_cached_tables(owner=that_owner).
There is no automatic TTL after process crashes. Source changes are visible only
after Reload; this is a snapshot experiment, not a live database store.

Run local DB verification explicitly with `GRAMLOT_CACHED_TRIAL_DB=1` and
`pytest tests/test_cached_trial.py tests/test_release_gallery.py`. The database
integration case is skipped without this flag; pure protocol/threshold/staging
tests require no prepared cache. Source DB is never modified. The integration
case verifies the XL fixture's 410,429 rows, bounded windows, server search/mixed
sort, switching to resident mode, cleanup and actual-count threshold selection.

<a id="gp-035-070"></a>
## 070 · JSONL resident invoice loading — 2026-10-30

> **Historical record.** The following experiment used the former gallery runner.

Block ID: **GP-035-070**.

Owner selected JSONL for the timing lesson and floating resident invoice-row Grid.
The local release preview always uses SelectionTrialApplication; --selection-trials
now controls only visibility of the JSONL timing lesson, not route availability.
The Base Asqueel launcher uses the same JSONL-capable application. The core
package includes `gramlot.collections.selection_trial`; no extra PYTHONPATH entry
or standalone collection build is required.
Other Base backends do not mount this invoice lesson and retain their existing host.

The complete JSON HTTP/WebSocket comparison pages and their verification script
are retired. Historical timings remain in GC-375. verify_invoice_grid.py checks
all nine limits against independent SQL; verify_selection_trial_http.mjs decodes
JSONL from both the floating page and timing page at 1000/100000, compares every
attribute and checks cancellation, ownership and old-route 404. Ordinary RPC and
its payload handling are unaffected; no public adapter-wide wire contract changes.


Local chart report qualification (2026-11-04) uses the shared ChartPane and
FrameGrid against ordinary dataRpc results. ChartReportPage in gramlot-examples
owns the page composition; SalesCharts owns the read-only Asqueel invoice query.
The core owns chart rendering, column discovery, filtering and configuration.
No new transport or database API is introduced.

From an environment with the current integration checkouts available, run:

```sh
python -m gramlot_py_server.gallery.base.chart_reports --geojson /path/to/australia-states.geojson --port 8901
```

The GeoJSON must contain territory names in properties.name matching the report's
territory column. Open /index for invoice data, /attributes and /values for the
deterministic store variants. Two charts share the filtered store and keep
independent configuration. Choose 2030 for an empty result, 2022 for an unavailable
annual comparison, then 2025 to recover. Fixture year 2023 also changes columns.
The displayed period describes the last successful result, including after an
error. All database sessions are verified read-only.

Repeat browser qualification with an installed Playwright entry module:

```sh
node scripts/verify_chart_reports.mjs /path/to/playwright/index.mjs http://127.0.0.1:8901 /tmp/chart-report-check
```

Chromium and WebKit cover all three routes: reload, shared filter, retained chart
identity and configuration, schema change, empty recovery and error retention.
Focused provider tests are in tests/test_sales_charts.py. The launcher stages only
host injection; maintained pages remain in gramlot-examples. This is local
integration qualification, not a published release or cross-adapter qualification.


Chart composition update — 2026-11-05: the report examples now use the shared
chartPane JavaScript Source composition through the thin Python ChartPane entry.
Charts no longer calculate aggregations; SalesCharts still supplies prepared
state totals, distinct-customer ratios and annual changes. The configuration
contains no aggregation option. Browser qualification uses the composed child
views and covers all three routes in Chromium and WebKit. The standard drawer,
measure configuration, filtering, schema changes and reload recovery remain.


<a id="gp-035-075"></a>
## 075 · Streaming chart qualification — 2026-11-05

> **Historical record.** The following experiment used the former gallery runner.

Block ID: **GP-035-075**.

The chart_reports launcher also stages the canonical examples page and browser
Logic for /streaming. It simulates two sine curves locally through a 600-row Data
Bag and the standard timed controller. No WebSocket or database streaming endpoint
is added. uPlot uses the shared chartPane configurator; ECharts, Plotly and Vega
can display the same line data. Frequency controls request 2/10/30/60 updates per
second; the observed counter reports timer frequency, not rendering FPS.

```sh
node scripts/verify_chart_streaming.mjs /path/to/playwright/index.mjs http://127.0.0.1:8901 /tmp/chart-stream-check
```

Chromium/WebKit qualification covers bounded data, pause/reset/resume, retained
canvas for data updates, four-engine switching, retained configuration and resize.
Observed timer rates in the local run: 2 Hz in both browsers; at a requested 60 Hz,
62.5 Hz in Chromium and 50 Hz in WebKit. These are environment-specific observations,
not performance guarantees. The existing report qualification remains separate.

<a id="gp-035-080"></a>
## 080 · Chart reports

Block ID: **GP-035-080**.

`InvoiceServices` opens report connections on first use and closes them
on application removal. Supply `chart-data/states.geojson` with the eight
Australian state and territory names and localities in `chart-data/sal`.
The site supplies the shared services to Chart lessons. The lessons retain
their own endpoints and stores.
