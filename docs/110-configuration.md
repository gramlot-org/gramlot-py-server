# 110 · Uvicorn configuration

Document ID: **GP-110**.

Derived from a guide of the archived gramlot-uvicorn repository.

[Paired view](../docs_llm/110-configuration.md).

<a id="gp-110-005"></a>

## 005 · Options

Block ID: **GP-110-005**.

`create_application(pages, **options)` builds an `Application`. Both take the
same options. The Django, Flask and FastAPI adapters take the same options; the
Kajenn adapter takes all of them except `mount_path`, whose role its Kajenn
`mount` plays.

| Option | Type | Default | Effect |
| --- | --- | --- | --- |
| `pages` | `str` or `Path` | required | the pages folder served by the core `GramlotFileServer` |
| `mount_path` | `str` | `""` | the mount prefix of the browser URLs; see section 010 |
| `page_ttl` | `int` or `float`, seconds | `1800` | a page that is not closed expires after this time; must be finite and positive |
| `max_pages` | `int` | `1000` | the number of open pages the process accepts; the next opening answers 503 |
| `content_security_policy` | `str` or `None` | `None` | the `Content-Security-Policy` header of HTML pages; see section 015 |
| `library_source` | `"cdn"` or `"local"` | `"cdn"` | where the pages take the third-party libraries of the components; see section 015 |
| `assets` | `dict` or `None` | `None` | URLs below the prefix served from files; see section 030 |
| `collections` | sequence | `()` | the component collections of the application; see section 090 |

`pages`, `page_ttl`, `max_pages`, `library_source` and `collections` are passed
to the core server (`GramlotFileServer`); the adapter keeps `mount_path`,
`content_security_policy` and `assets`. A value of `page_ttl` or `max_pages`
outside the rule, or a `library_source` other than `"cdn"` and `"local"`, raises
`ValueError` when the application is created. `page_ttl` counts from the last
call to the page: every call to a page that has not expired starts the period
again.

The base theme of the core server, its option `css_theme` (default
`gramlot-base`), is not an option of the adapters: every page gets
`gramlot-base` before its `Page.css`, unless the page sets `Page.css_theme`.

The environment variable `GRAMLOT_DEV` of the core applies to every adapter.
Unset, the runtime URL serves the minified `gramlot.min.js` and each page file
runs once per process. `YES` runs the page file again at each opening. `DEBUG`
also serves the readable `gramlot.js`. Any other value raises `ValueError`.

<a id="gp-110-010"></a>

## 010 · Mount prefix

Block ID: **GP-110-010**.

`mount_path` is the prefix of the URLs of this application, for example
`/py`. The ASGI `path` carries it: the application answers `/py/…` with the
prefix removed, and 404 to every other path. `/py` without the final slash
answers 301 to `/py/`, with the query string, because pages link each other
with relative URLs. The application passes the prefix to `open_page` as
`prefix`. The core adds it once to the root-relative URLs of the bootstrap
document: runtime, main, source, close, companions and root-relative
`Page.css` URLs. The owner cookie is set with `Path=/py`, or `Path=/` without
a prefix. Leading and trailing slashes are normalized: `"py"`, `"/py"` and
`"/py/"` give `/py`.

The rule is the same in the Django, Flask and FastAPI adapters. The Uvicorn
application expects the request path with the prefix: a proxy that removes it
makes every request answer 404.

<a id="gp-110-015"></a>

## 015 · Content Security Policy

Block ID: **GP-110-015**.

The application chooses the policy. Gramlot defines two profiles and never sets
the header itself. The adapter sends the configured string as the
`Content-Security-Policy` header of every HTML page, composed by the core
`GramlotServer.content_security_policy(policy, nonce)`: `{nonce}` is replaced by
the nonce of the bootstrap script of that opening, and the origins of the
third-party libraries are added. The header is not sent on
the runtime, the companions or the protocol responses. It is not sent at all
when the option is `None`. The rule is the same in all five adapters.

| Profile | Value | Pages that run |
| --- | --- | --- |
| Strict | `script-src 'nonce-{nonce}'; object-src 'none'; base-uri 'none'` | named logic only: methods of the page's `class Logic` |
| Permissive | `script-src 'nonce-{nonce}' 'unsafe-eval'; object-src 'none'; base-uri 'none'` | named logic and inline code (`formula`, `script`, `==`, button `action`, `connect_on<event>`, `_if`/`_else`) |

Under the strict profile an inline declaration fails in the browser with an
`EvalError` that names the node and the attribute, for example:

```text
dataFormula 'dataFormula_0' 'formula': inline code blocked by the Content Security Policy of the page (no 'unsafe-eval'); move the code to named logic (a method of the page's class Logic) or serve the page with the permissive CSP profile, which allows 'unsafe-eval'
```

Nothing is written to the Data and nothing is mounted. The logic module is
imported by the bootstrap script, which carries the nonce, so `script-src`
needs no `'self'`. The import map that resolves `@gramlot/gramlot/page` carries
the same nonce.

`library_source` says where the components take their third-party libraries,
for example ECharts. With `"cdn"` (the default) the libraries that have a CDN
copy load from jsDelivr (`https://cdn.jsdelivr.net`) at the exact version of the
core manifest. The import map carries the integrity of each CDN module, and the
core adds the jsDelivr origin to `script-src` (else `default-src`) and to
`connect-src` (else `default-src`). A policy without such a directive leaves
that kind unrestricted. The strict profile is sent as
`script-src 'nonce-…' https://cdn.jsdelivr.net; object-src 'none'; base-uri 'none'`.
With `"local"` the libraries load from the copies served with the collections
and the policy is sent as configured. The bootstrap `<html>` carries
`data-gramlot-library-source` with the value of the option.

<a id="gp-110-020"></a>

## 020 · Owner and request identity

Block ID: **GP-110-020**.

The first `GET` of a page sets the cookie `gramlot_owner` (`HttpOnly`,
`SameSite=Lax`, `Path` as in section 010) with a random token when the browser
sends none. Every page opened by that browser is registered with this token as
its owner. A call to `/gramlot/rpc` succeeds only when the request carries the
cookie of the owner; otherwise the answer is the outcome `page_expired`.
`close` forgets only a page of the same cookie.
A page ID is not a login: the cookie identifies a browser, not a user. The
application adds its own authentication in front of the adapter.

<a id="gp-110-025"></a>

## 025 · Limits

Block ID: **GP-110-025**.

- Protocol requests (`/gramlot/rpc`, `/gramlot/close`) must be `POST` with
  `Content-Type: application/json`. Another media type answers 415.
- The adapter fixes no request body size. A web server in front may set one
  and answer 413.
- A body that is not UTF-8 answers 400; a leading byte order mark is removed.
  A body of `/gramlot/rpc` that `GramlotServer.call` refuses as an envelope
  answers 400; a body of `/gramlot/close` that is not a JSON object with a
  string `pageId` answers 400.
- Every response of this adapter carries `Cache-Control: no-store`, except the
  runtime, the Markdown runtime and the core themes, which carry
  `Cache-Control: no-cache`, a strong `ETag` and `Last-Modified` and answer 304
  to a matching `If-None-Match` or `If-Modified-Since`.
- The page registry lives in the process: pages opened by one worker are
  unknown to another. On `lifespan.shutdown` the application forgets every
  open page.

<a id="gp-110-030"></a>

## 030 · Assets

Block ID: **GP-110-030**.

`assets` maps URLs below the mount prefix to files. Each value has `file`, a
path, and `type`, the media type of the answer:

```python
from gramlot_examples import build_gallery

application = create_application(
    "pages", mount_path="/py", assets=build_gallery()["assets"],
)
```

`GET` and `HEAD` of a URL of the map answer the file with its media type and
`Cache-Control: no-store`; another method answers 405. The map comes before the
companions and the pages, and after the runtime `/assets/gramlot.js` and the
core themes `/themes/…`, which every adapter serves without configuration. The form
is the `assets` part of `build_gallery` of `gramlot-examples`, which serves the
example gallery. A URL outside the map follows the rules of
[What is served](010-writing-pages.md).


<a id="gp-110-035"></a>

## 035 · An installable application root

Block ID: **GP-110-035**.

Set `installable = True` and `app_icon = "/app-icon.png"` on `pages/index.py`,
with the application's `title`. Serve that square 512×512 PNG through the existing
asset map, for example:

```python
application = create_application("pages", assets={
    "/app-icon.png": {"file": "assets/app-icon.png", "type": "image/png"},
})
```

All five adapters expose GET/HEAD `<mount_path>/app.webmanifest`, with
`application/manifest+json`. The default root Page method builds its JSON; override
`manifest(self, *, base_url="./")` for additional fields. There is no `@endpoint`
decorator or RPC envelope, and reading the manifest opens no page session. A
disabled root answers 404; unsupported methods answer 405. Child pages do not
advertise a manifest. The default icon path and launch/scope URLs include the
mount prefix. Manifest content is public metadata.

Map the gallery icon in the assets of its application. Other applications
can extend core `IndexPage` for the same navigation, iframe tabs and configurable frame regions: [authoring guide](https://github.com/gramlot-org/gramlot/blob/main/docs/public/095-writing-pages.md#gc-095-110).
Use HTTPS or localhost to install; the server must remain running afterward.
Safari on macOS Sonoma or later uses File → Add to Dock. No offline cache is added.

<a id="gp-110-090"></a>
## 090 · Application component collections

Block ID: **GP-110-090**.

All five adapters accept `collections=()` and forward it to the core server. Each entry has `grammar` (generated JSON object) and `module` (root-relative browser module URL); serve that module through `assets`. The core guide [Components](https://github.com/gramlot-org/gramlot/blob/main/docs/public/105-components.md#gc-105-035) describes an entry. A gallery host passes the `collections` of `build_gallery` of `gramlot-examples` to the adapter. Restart the gallery after you rebuild the development assets.


Verify prepared collections when building or updating an installation. The server indexes package paths and command namespaces without hashing or retaining file bodies. Applications share the index for identical collection descriptors while keeping separate registrations and mount paths. GET streams assets in 64 KiB blocks. HEAD uses file metadata only. Keep the installation unchanged until restart. The server serves fingerprinted URLs with `Cache-Control: public, max-age=31536000, immutable`. The fixed registry is discovered from page declarations. Page bootstrap includes only that page's collections. Restart after changing collection definitions. The runtime and the core themes use `no-cache` with a strong `ETag` and `Last-Modified`, so browsers store them and revalidate them with a 304; other assets, HTML and RPC retain `no-store`.

Known upstream limitation: Kajenn 0.5.0 rewrites `Content-Length` to zero on HEAD responses. GET content and caching remain correct. The other adapters preserve representation length. See [Kajenn issue 77](https://github.com/kajenn-org/kajenn/issues/77).


<a id="gp-110-095"></a>
## 095 · Optional Markdown resource

Block ID: **GP-110-095**.

The core's `markdown_url` is the sibling `gramlot-markdown.js` of `runtime_url`.
The shared adapter serves this packaged resource through `send_revalidated`, with
JavaScript media type, `no-cache`, `ETag` and `Last-Modified`. The bootstrap
import map includes the mount prefix. The parser is fetched on first use, not because a collection is
available. Deploy the corresponding wheel resources and collection artifacts
together; no CDN fallback is used.


<a id="gp-110-100"></a>
## 100 · Optional inspector resource

Block ID: **GP-110-100**.

The core's `inspector_url` is the sibling `gramlot-tools-inspector.js` of `runtime_url`.
The shared adapter serves this packaged resource through `send_revalidated`, as the
Markdown resource. The bootstrap import map names it as `@gramlot/gramlot/tools/inspector`,
with the mount prefix. A page fetches it when it calls `gramlot.dev.openInspector()`.
