# Changelog

All notable changes to gramlot-py-server are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/). Releases up to 0.3.32 are described
in `.github/release-notes/`.

## [Unreleased]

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
