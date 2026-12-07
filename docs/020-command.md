# 020 · The gramlot command

Document ID: **GP-020**.

[Paired view](../docs_llm/020-command.md).

The package installs the command `gramlot`. Its form is environment first, then
verb: `gramlot <environment> <verb>`. The environments are the five adapters:
`uvicorn`, `django`, `flask`, `fastapi` and `kajenn`. There is no default
environment.

```sh
gramlot --help
gramlot django --help
gramlot django new --help
```

The npm package `@gramlot/gramlot-js-server` installs a command with the same
name, `gramlot`, for JavaScript pages
([gramlot-js-server](https://github.com/gramlot-org/gramlot-js-server)). The
two do not clash: this `gramlot` runs from the Python virtual environment where
the package is installed, and the npm `gramlot` runs through `npx` or
`node_modules/.bin`.

<a id="gp-020-005"></a>

## 005 · new: a project from the quick start

Block ID: **GP-020-005**.

`gramlot <environment> new <folder>` writes the quick start project of the
README into `folder`. The folder must not exist or must be empty; otherwise the
command stops with `<folder> exists and is not an empty folder` and writes
nothing.

| Environment | Files of the framework | Start command | Page |
| --- | --- | --- | --- |
| `uvicorn` | `app.py` | `uvicorn app:application` | <http://127.0.0.1:8000/> |
| `django` | `settings.py`, `urls.py` | `django-admin runserver --settings=settings --pythonpath=.` | <http://127.0.0.1:8000/> |
| `flask` | `app.py` | `flask --app app run --port 8000` | <http://127.0.0.1:8000/> |
| `fastapi` | `app.py` | `uvicorn app:app` | <http://127.0.0.1:8000/> |
| `kajenn` | `config.py` | `kajenn serve config.py --port 8000` | <http://127.0.0.1:8000/pages/> |

Every project also has:

- `requirements.txt`: `gramlot-py-server[<environment>]>=0.2.11`, and
  `gramlot-py-server[fastapi,uvicorn]>=0.2.11` for FastAPI, which needs a server;
- `pages/index.py`: the page, whose formula names the method `greeting`;
- `pages/index.js`: the page module, which exports `class Logic` with
  `greeting`. It runs in the browser.

The page has no inline code, so every project sends the strict Content
Security Policy profile. The command prints the files, the commands to install
and start the project, and the URL of the page:

```text
$ gramlot uvicorn new hello
Created hello for uvicorn:
  app.py
  requirements.txt
  pages/index.js
  pages/index.py
Start it:
  cd hello
  python -m pip install -r requirements.txt
  uvicorn app:application
Then open http://127.0.0.1:8000/
```

Flask starts on port 8000 like the other environments: on macOS the default
port of `flask run`, 5000, is taken by AirPlay Receiver. An existing project,
such as a Django site, needs no `new`: the guide of its framework shows how to
add the pages to it.

<a id="gp-020-015"></a>

## 015 · Errors

Block ID: **GP-020-015**.

| Message | Cause |
| --- | --- |
| `gramlot django: asgiref is not installed. Install the extra: python -m pip install "gramlot-py-server[django]"` | the framework of the environment is missing; the module named is the first import that fails |
| `gramlot uvicorn new: hello exists and is not an empty folder` | `new` on a folder in use, or on a file |
| `argument environment: invalid choice` | an environment that is not registered |

<a id="gp-020-020"></a>

## 020 · Environments are entry points

Block ID: **GP-020-020**.

`gramlot` reads the entry points of the group `gramlot_py_server.commands`. The
name of an entry point is an environment; its value is a function
`commands(verbs)` that adds the verbs of that environment to an
`argparse` subparsers object. Only the chosen environment is imported, so
`gramlot --help` needs no framework. This package declares:

```toml
[project.entry-points."gramlot_py_server.commands"]
uvicorn = "gramlot_py_server.uvicorn:commands"
django = "gramlot_py_server.django:commands"
flask = "gramlot_py_server.flask:commands"
fastapi = "gramlot_py_server.fastapi:commands"
kajenn = "gramlot_py_server.kajenn:commands"
```

Each verb sets `run` on its parser; `run(options)` returns the exit status. A
package that adds an adapter registers its environment the same way, and an
adapter adds a verb of its own in its `commands` without changing the others.
`gramlot_py_server.scaffold.add_new` adds the verb `new` of this package.

<a id="gp-020-025"></a>

## 025 · Update a packaged Python gallery

Block ID: **GP-020-025**.

Stop the running gallery. Activate the **same virtual environment** that runs it.
For Uvicorn and the common gallery:

```sh
python -m pip install --upgrade "gramlot-py-server[uvicorn,gallery]" gramlot gramlot-examples
python -m pip check
python -m pip show gramlot gramlot-examples gramlot-py-server
python -c "import sys, gramlot, gramlot_examples, gramlot_py_server; print(sys.executable); print(gramlot.__file__); print(gramlot_examples.__file__); print(gramlot_py_server.__file__)"
```

For another adapter, replace `uvicorn` and its extra with that adapter. FastAPI
also needs the `uvicorn` extra. Start the gallery again from the gramlot-examples
repository, with the interpreter that you updated. Compare versions with the
READMEs of the repositories. Do not expect equal version numbers.

Name all three packages in the upgrade command: pip's default dependency strategy
is `only-if-needed`, so upgrading just the adapter may keep an older core or
examples package that still satisfies its minimum requirement. See
[pip's upgrade options](https://pip.pypa.io/en/stable/cli/pip_install/#cmdoption-U).

**Published wheels contain the JavaScript bundles. No npm command is needed for
this route.** If the printed module paths point into repository checkouts, or you
use `PYTHONPATH`/editable installs, follow the
[source-checkout procedure](https://github.com/gramlot-org/gramlot-examples/blob/main/docs/010-gallery.md#ge-010-050)
instead; upgrading a wheel does not rebuild those source directories.

Reload the browser after restarting. Verify Publish/Subscribe and the inspector's
Styles tab using the [update checklist](https://github.com/gramlot-org/gramlot/blob/main/docs/public/018-quickstart.md#gc-018-025).
If a newer menu opens a 404 page, check that the old process really stopped and
that the browser uses the new process's port and mount path.


<a id="gp-020-030"></a>
## 030 · Hosted gallery download

Block ID: **GP-020-030**.

Hosted Python and Node galleries can display a footer link to a serverless ZIP.
For a Python gallery, give the URL of the ZIP to `stage` as
`serverless_download_url`, for example `/downloads/gramlot-gallery-serverless.zip`.
The deployment serves that static file. The gallery does not make an archive for
each request. Omit the argument when no archive is available. Custom gallery
subclasses use `serverless_download_url` (Python) or `serverlessDownloadUrl` (JavaScript).

Build the archive with `gramlot-serverless gallery OUTPUT`, include the complete
output directory, and tell users to unzip it and open `index.html`. Both hosted
galleries may serve the same artifact: Python server execution is not embedded in
the download; the serverless gallery uses the JavaScript equivalents and browser
Workers. Its named endpoints execute locally, without a Python or Node server.

<a id="gp-020-035"></a>
## 035 · IDE sample workspace and Remote Edit

Block ID: **GP-020-035**.

`gramlot_py_server.gallery.stage` adds **Tools and IDE** to every Python gallery. This category combines
**Live Source playground**, **Browse a directory on disk** and the IDE.
The directory tree uses `file_system_tree` and `FileSystemLogic` with the host
filesystem endpoints, loads subfolders on expansion, and exposes only the
disposable sample documents. It is read-only, including when IDE saves are enabled.

Open its IDE page to edit
Python, JSON, HTML, Markdown or Typst sample documents. The host automatically opens
a temporary copy of the package's sample directory; other server directories are
not accessible. The copy excludes `__pycache__`, dot-prefixed entries and compiled
Python files (`.pyc` and `.pyo`), including inside subdirectories. Ordinary
document folders are preserved. Opening a Python document never executes it.

By default, changes stay in the browser draft. Undo, Redo and Revert remain
available, but Save is disabled and the host rejects document writes. To allow
explicit saving of gallery lesson sources and files in the temporary sample workspace,
pass `remote_edit=True` to `stage` in the script of a local host:

```python
assets = stage(folder, catalogs, prefix, remote_edit=True)
```

The argument has the same effect with all five adapters. It is a host setting,
not a client preference or an authentication mechanism. Keep it false on the
public demo. Save writes lesson sources to the installed examples location. Use
an editable source checkout to keep your own copy. To reload and execute the
updated Python page, also pass `reload=True` to the `serve` of the adapter.
Each call of `stage` writes a new copy of the IDE sample workspace.

The reusable `gramlot_py_server.ide.stage_ide(pages, roots=[...], remote_edit=False)`
stages the IDE using Page.gramlots and the standard bootstrap. `FileSystemPageMixin`
owns directory/read/save/create RPCs, with explicit roots, symlink/traversal rejection,
UTF-8 text limits, revision checks and Python syntax validation on save. These
endpoints do not provide Python execution or native compiler requests.
