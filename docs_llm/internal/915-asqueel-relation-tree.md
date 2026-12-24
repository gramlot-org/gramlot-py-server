# 915 · Asqueel relation tree

Document ID: **GP-915**. Status: implemented in isolated development clone; owner acceptance pending.
[Full counterpart](../../docs/internal/915-asqueel-relation-tree.md).

<a id="gp-915-005"></a>
## 005 · Kajenn integration

Block ID: **GP-915-005**.

`AsqueelRelations` opt-in page mixin exposes `relation_tree` only for the
`relation_roots` tuple (empty by default); `relation_database` selects the Kajenn
DB. A request-scoped `async_db` model supplies one relation level per call; paths
follow actual resolver edges with no fixed depth limit. The response replaces Asqueel's server
resolvers with inert Gramlot TreeStoreResolver wire descriptions. Incoming label
and attributes do not authorize anything. The Python `relation_tree` composition
uses TreeStoreLogic and the tree collection; optional `kajenn-asqueel` installs
integration requirements. Applications must authorize access to roots and
reachable metadata; endpoint has no authentication rule of its own.
Re-export `TreeStoreLogic` as `Logic` or delegate `treeStoreMount`, `treeInspect`
and `treeInspectClose`; do not extend it.
Asqueel marks a relation node `loop=true` when its destination table is already
on the same path, including the root. Opening it does not prompt; automatic
search stops at loops.
Under GC-000 amendment 11.105 the adapter adds virtual/composite columns,
captions, type/direction, logical field paths and defined groups. Grouped
relations stay lazy; request group paths are validated against model metadata,
and group/field name collisions fail. Model metadata exposure requires application
authorization. Field/relation type codes use generic `badge` metadata; RO/RM
directions supply `badge_color`. A Source row action opens an attribute-inspection
dialog. Favorites persist per table in browser localStorage and appear inside the
same tree using a Source/Data Bag; selection loads the original path's ancestors.
The favorite action appears only on leaves, with a filled heart and accessible
removal label for saved fields.

The `Internal names` checkbox switches between descriptive captions and technical
node labels; favorites switch to their original field paths. Restored favorite
captions receive the same temporary display filter.

<a id="gp-915-010"></a>
## 010 · Verification and limits

Block ID: **GP-915-010**.

The adapter is integrated into the local common base with the corresponding core;
original working copies remain intact. The complete Python adapter suite passes
337 tests (one skipped), including real SQLite relation metadata and RPC checks.
Core Tree and dbSelect qualification passes Chromium and WebKit; Tree also runs
from file without network requests. Earlier isolated browser checks used the
read-only test_invoice_pg metadata model; this is not integration of the Invoice
application. Public deployment and owner visual acceptance are separate.
Search stops at marked loops. Checkbox state propagates when descendants load;
`checkedPaths` holds the unresolved branch until descendants are available.
The adapter temporarily removes a leading `!!` and optional `[language]` tag
from display captions; original metadata remains until localization is designed.
Full PoC parity and owner acceptance remain pending; no release or deployment.

<a id="gp-915-015"></a>
## 015 · Table-backed Grid

Block ID: **GP-915-015**.

On a page with `AsqueelRelations`, `frameGrid(table=..., configurable=True)`
calls `fieldsTree` to compose the existing `relation_tree` helper. Declare the
table in `relation_roots` and supply `TreeStoreLogic`. The tree owns its
resolver and favorites. A drop carries `fieldpath` to the selection store.
The store checks the model path, resolves a to-one relation to its key
and caption, and requests the related value on the cached selection.
A display alias is not a trusted model path. The adapter compares full model paths
with the compiled projection. An uncached field extends the original
projection and triggers one replacement fetch under the page-owned key.
Keep previous columns in that projection, including hidden ones. Aliases
of projected paths, reordering and restoration use the cache. Include a
single primary key for stable row labels. Sorting uses cached values,
including materialized formulas. The invoice pilot refreshes grouped data
and open branches when the projection changes. No secondary model read
runs while scrolling. Rejections are reported to the requesting page.

With the Python Asqueel adapter, expand a to-many relation and drop a
field from it on the primary Grid. Pick one operation per to-many edge,
starting with the innermost. The header shows the operation and path,
for example `sum(rows.vat)`. Count counts non-null values. Count distinct
counts different non-null values. Text also supports Join with an editable
separator on the outermost edge. Cancel any step to keep the current view.

The store validates every relation and operation against the model.
The separator is bound as a SQL parameter. Each combination of field,
operations and applicable separator gets a stable projection alias.
Asqueel 0.12.0 requires Join in a standalone projection, so only scalar
operations may appear inside another aggregate.

Do not copy tree metadata into a saved Grid structure.
