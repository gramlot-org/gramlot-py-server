"""Install the public core, examples and Bag sources at the refs that a CI run names.

Each ref comes from an environment variable. The workflow sets it from the
workflow_dispatch input of the same name:

- GRAMLOT_REF: gramlot-org/gramlot
- GRAMLOT_EXAMPLES_REF: gramlot-org/gramlot-examples
- GENRO_BAG_REF: genro-org/genro-bag
- GENRO_BAG_JS_REF: genro-org/genro-bag-js

A package without a ref keeps the release that pip installed from PyPI.
With no ref, the script does nothing.
"""
from pathlib import Path
import os
import subprocess
import sys
ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = ROOT / "build/source-dependencies"
REPOSITORIES = {
    "gramlot": ("gramlot-org", "GRAMLOT_REF"),
    "gramlot-examples": ("gramlot-org", "GRAMLOT_EXAMPLES_REF"),
    "genro-bag": ("genro-org", "GENRO_BAG_REF"),
    "genro-bag-js": ("genro-org", "GENRO_BAG_JS_REF"),
}
def run(*args, cwd):
    subprocess.run(args, cwd=cwd, check=True)
def source_ref(name):
    return os.environ.get(REPOSITORIES[name][1], "")
def checkout(name):
    owner = REPOSITORIES[name][0]
    ref = source_ref(name)
    path = DEPENDENCIES / name
    if path.exists():
        run("git", "fetch", "--depth=1", "origin", ref, cwd=path)
        run("git", "switch", "--detach", "FETCH_HEAD", cwd=path)
    else:
        run("git", "clone", "--depth=1", f"--branch={ref}",
            f"https://github.com/{owner}/{name}.git", str(path), cwd=ROOT)
    run("git", "log", "-1", "--format=%H %s", cwd=path)
    return path
def main():
    names = [name for name in REPOSITORIES if source_ref(name)]
    if not names:
        print("No source ref: the PyPI releases stay installed.")
        return
    if source_ref("genro-bag-js") and not source_ref("gramlot"):
        sys.exit("GENRO_BAG_JS_REF needs GRAMLOT_REF: only the core runtime build uses genro-bag-js.")
    DEPENDENCIES.mkdir(parents=True, exist_ok=True)
    paths = {name: checkout(name) for name in names}
    install = ("npm", "install", "--install-links", "--ignore-scripts", "--package-lock=false", "--no-audit", "--no-fund")
    editable = []
    if "genro-bag" in paths:
        editable += ["-e", str(paths["genro-bag"])]
    core_packages = ()
    if "gramlot" in paths:
        core = paths["gramlot"]
        run(*install, cwd=core / "js")
        run(*install, cwd=core / "tools/gramlot-builder")
        if "genro-bag-js" in paths:
            run(*install, "--no-save", f"@genrojs/bag@file:{paths['genro-bag-js']}", cwd=core / "js")
        run("npm", "run", "build", cwd=core / "js")
        core_packages = (f"@gramlot/gramlot@file:{core / 'js'}",
                         f"@gramlot/builder@file:{core / 'tools/gramlot-builder'}")
        editable += ["-e", str(core)]
    if "gramlot-examples" in paths:
        examples = paths["gramlot-examples"]
        run(*install, cwd=examples)
        if core_packages:
            run(*install, "--no-save", *core_packages, cwd=examples)
        run("npm", "run", "build", cwd=examples)
        editable += ["-e", str(examples)]
    run(sys.executable, "-m", "pip", "install", *editable, cwd=ROOT)
if __name__ == "__main__":
    main()
