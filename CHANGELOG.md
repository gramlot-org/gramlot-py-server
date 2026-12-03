# Changelog

All notable changes to gramlot-py-server are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/). Releases up to 0.3.32 are described
in `.github/release-notes/`.

## [Unreleased]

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
