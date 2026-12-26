# Changelog

All notable changes to gramlot-py-server are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/). Releases up to 0.3.32 are described
in `.github/release-notes/`.

## [Unreleased]

## [0.7.1] — 2026-12-26

- Resolve login settings and classic WebSocket identities through Kajenn
  on local and remote hosts. Permission changes, session expiry and logout
  take effect on the next protected call without reopening the socket.
- Share collection inventories and stream assets across Python hosts.
- **Migration required.** Use Gramlot 0.7.1 or later and upgrade Kajenn
  primary and workers together to 0.11.0 or later. Visual editing now
  belongs to Gramlot Studio.

## [0.7.0] — 2026-12-24

### Added

- Resolve field metadata, project related fields and compute selection totals with the Asqueel adapter.
- Load, save and delete XML documents with filesystem-backed Forms.
- Use AsqueelPage.writeRecordCluster for authorized updates across related records.
  Set recordClusterOptions on the page to control conflict handling and validation
  by package and table. The caller owns commit and rollback.

### Changed

- Allow current Asqueel releases in the PostgreSQL extra.

## [0.6.3] — 2026-12-20

### Added

- Pause a Kajenn or Kajenn SPA mount with `await application.soft_pause()`
  and resume it with `application.soft_resume()`. A cooperating browser
  lets the page family finish pending PageStore calls within the preparation
  deadline and restores authorized snapshots on resume.

### Changed

- Kajenn WebSocket pages can reconnect after a transport loss with the
  same owner and page ID while the page is retained in the same process.
  An unexpected loss rejects pending calls. The client does not replay
  edits or requests. Uvicorn keeps its terminal disconnect behavior.
- Align the relation examples and verification with Asqueel's native
  `_at_state_name` projection for `@state.name`.

## [0.6.1] — 2026-12-15

### Changed

- Serve gallery lessons directly from their folders and expose the page
  services required by database lessons.
- Pass compiled query result names to database selectors, including
  related fields and empty results (#267).
- Update gallery socket identity, attachments and JSONL login handling.

## [0.6.0] — 2026-12-13

### Breaking changes

- The package requires Gramlot `>=0.6.0,<0.7.0`. Install the 0.6 core together
  with this release.
- `POST /gramlot/rpc` answers `200 application/jsonl` with
  `X-TYTX-Transport: jsonl`: one envelope line, then the `.tytxl` Bag blocks.
  A client reads the answer with the core `read_answer` / `readAnswer`.
- The command `gramlot <environment> gallery` is removed from the five adapters,
  with `add_gallery`, `run_gallery` and `environment_catalogs`. Start the gallery
  with the command `gramlot-gallery` of gramlot-examples.
- The extras `kajenn` and `kajenn-asqueel` require Kajenn `>=0.10.3`. The Kajenn
  adapter selects a database with `get_db(name)` and `get_async_db(name)`.
- The adapters write and serve the automatic JavaScript file that
  `Page.js_auto_requires` names: `foo.js` beside `foo.py` by default. The
  staging of the IDE writes `index.js`. A staged `foo_aux.js` is not the logic
  of the page.

### Added

- `create_site` and `serve_site` in `uvicorn`, `django`, `flask` and `fastapi`:
  one process serves several applications, each below its mount.
- Each adapter is the application of its pages. A page reads it as
  `self.application` and reads files with `self.storage`. Uvicorn, Django, Flask
  and FastAPI have the class `Storage`. A Kajenn page uses the storage of the
  Kajenn server.
- The adapters serve the optional inspector of the core
  (`gramlot-tools-inspector.js`).
- `/gramlot/kajenn-login.js`: when the Kajenn `_auth` application names a login
  dialog, a `main` call refused with `not_authenticated` opens the dialog and
  builds the page after the login. A `not_authorized` refusal shows
  "Access denied" and a Sign out command.
- The adapters pass the site icon settings to the core file server.

### Changed

- On the page WebSocket channel, `source` calls use HTTP. The other calls use
  the socket. The socket reads the identity of the user at each RPC call.
- The Kajenn and Uvicorn adapters serialize the calls of one PageStore, not of
  all the stores. A closed page waits for its running calls.
- The extra `postgresql` requires asqueel `>=0.10.2,<0.11`.

### Removed

- The uses of `Page.devices`.

## [0.5.2] — 2026-12-03

### Fixed

- The upload endpoint of the Uvicorn and Kajenn adapters follows the block protocol of the
  Gramlot core 0.5 browser client (#44). Each POST carries one block of at
  most 256 KB and its `X-Gramlot-Upload-Offset` header. The endpoint answers
  `{"state": "pending", "offset": n}` until the last block, and then the
  result of the transfer. A file larger than one block now uploads.
- The upload target receives each block in one `write` call, so a call
  can carry up to 256 KB.

## [0.5.1] — 2026-12-02

### Changed

- The package requires the Gramlot core 0.5.2 or later, `gramlot>=0.5.2,<0.6.0`.
  Core 0.5.2 runs the IndexPage logic of the gallery without page delegation.

### Added

- The Uvicorn and Kajenn adapters run `PageStore.on_startup` and
  `PageStore.run_sync` (#38). Uvicorn runs a store operation under the store
  lock. When `on_startup` fails, the adapter closes the page and the client
  channel.
- The Flask and Django adapters refuse a PageStore that defines `on_startup`,
  because each request has its own loop.

### Fixed

- The Kajenn DB gallery opens and closes its asqueel session without `with`.
  It works with asqueel 0.9.5 and 0.10 (#42).

## [0.5.0] — 2026-12-02

This version follows the shared Gramlot 0.5.0 line. All Gramlot packages have
the same MAJOR.MINOR version. A fix to one package changes only its PATCH
version. There is no 0.4 release of this package.

### Changed

- **Breaking:** the package requires the Gramlot core 0.5 line,
  `gramlot>=0.5.0,<0.6.0`. Upgrade `gramlot` together with this package.

### Added

- The Kajenn adapter receives binary uploads at `<mount>/gramlot/upload`, as the
  Uvicorn adapter does. Its `capabilities` are now `["auth", "upload"]`. The
  adapter checks the page, the owner cookie, the Kajenn avatar and the
  single-use token before it reads the body. It writes at most 64 KiB at a time
  to the target. With a `spawner`, Kajenn buffers the body in the parent
  process up to `KAJENN_HTTP_MAX_BODY_BYTES`. See GP-505-020 (#29).

### Fixed

- The Asqueel dbSelect provider closes its database session after each selector
  registration and lookup, also when the operation fails (#36).
