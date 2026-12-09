# impact

**Runs only the tests your diff actually touches.** One `git diff` plus an import graph: no dependencies, no plugins, no changes to your tests.

```console
$ python -m testimpact select --base origin/main
impact · base: origin/main · tests: 2 of 120 (98.3% skipped)
  tests/test_mod0.py
  tests/test_mod60.py
```

A 20–40 minute full run is a feedback loop people give up on — they push and wait for CI instead. A typical PR touches one to three modules. `impact` answers "which of my tests could possibly break from this change" and runs only those files.

---

## Contents

- [How it works](#how-it-works)
- [Install](#install)
- [Quick start](#quick-start)
- [Commands and flags](#commands-and-flags)
- [Configuration in pyproject.toml](#configuration-in-pyprojecttoml)
- [Handled on purpose](#handled-on-purpose)
- [CI: run only impacted tests in a PR](#ci-run-only-impacted-tests-in-a-pr)
- [Using it as a library](#using-it-as-a-library)
- [Benchmarks](#benchmarks)
- [Comparison with alternatives](#comparison-with-alternatives)
- [Limitations](#limitations)
- [FAQ](#faq)
- [Development](#development)
- [Roadmap](#roadmap)

---

## How it works

```
   git diff --base           module index              selection
┌──────────────────┐    ┌──────────────────────┐    ┌─────────────────┐
│ pkg/core.py      │    │ tests/test_core.py   │    │ tests/test_cli  │
│ tests/test_new.py│──▶ │   └─imports→ pkg.core│──▶ │ tests/test_core │
│ README.md        │    │ tests/test_cli.py    │    │                 │
└──────────────────┘    │   └─imports→ pkg.cli │    └─────────────────┘
                        │       └─imports→ ... │            │
                        └──────────────────────┘            ▼
                                                     pytest <2 files>
```

1. **Diff.** `git diff <base>` → changed files (including uncommitted ones and new files).
2. **Index.** Every file is parsed with `ast` and an import graph is built for **your own** modules. Third-party packages (`pytest`, `requests`) never enter the graph — their changes are not yours.
3. **Selection.** A test is impacted if a changed module is reachable from it along the import graph. Traversal is breadth-first, so `--explain` shows the shortest chain.
4. **Run.** The selected files are handed to `pytest` (or any command you like), one path per file.

A module's name comes from its **package chain**, not from its path relative to the repository root: `src/pkg/core.py` is `pkg.core`. That is why src-layouts and namespace packages work.

## Install

```console
pip install -e .            # from source
python -m testimpact ...    # or without installing at all
```

Requires Python 3.9+ and `git`. No dependencies — standard library only.

## Quick start

```console
# 1. what is impacted relative to a branch
impact select --base origin/main

# 2. the same, but explaining why each test made the cut
impact select --base origin/main --explain

# 3. run them right away
impact run --base origin/main -- python -m pytest -q

# 4. safety net: if nothing is impacted, run everything
impact run --fallback-all
```

With explanations:

```console
$ impact select --explain
impact · base: HEAD · tests: 2 of 3 (33.3% skipped)
  tests/test_cli.py
    tests/test_cli.py → testimpact/cli.py → testimpact/index.py
  tests/test_select.py
    tests/test_select.py → testimpact/index.py
```

## Commands and flags

```
impact select [flags]        # print the impacted test files
impact run    [flags] -- <command>
impact who-imports <module>  # which modules import this one (graph debugging)
```

| Flag | What it does |
|---|---|
| `--base <ref>` | what to compare against. Defaults to `[tool.impact].base`, then `origin/main`, `main`, `HEAD` |
| `--root <dir>` | project root (defaults to the git root) |
| `--explain` | show the import chain for every selected test |
| `--quiet` | paths only, one per line (`xargs`-friendly) |
| `--json` | machine-readable output with statistics and cache counters |
| `--all` | every test, no analysis |
| `--fallback-all` | if nothing is impacted, run everything |
| `--mode any\|all` | `any` — one changed module is enough; `all` — a test must cover **every** changed module |
| `--strict` | follow re-exports through `__init__.py` (more tests, fewer misses) |
| `--path <glob>` | restrict the diff to a path (repeatable) |
| `--ignore <glob>` | pattern for files that cannot affect tests |
| `--no-untracked` | ignore new untracked files |
| `--no-cache` | neither read nor write the parse cache |
| `--lang en\|ru` | CLI language. Also `IMPACT_LANG` or `[tool.impact].lang`; English is the default |

`impact run` without a command runs `python -m pytest`.

## Configuration in pyproject.toml

```toml
[tool.impact]
base = "origin/main"        # default comparison base
mode = "all"                # any (default) or all
strict = false              # walk through __init__.py re-exports
fallback_all = false        # run everything when nothing is impacted
no_cache = false
ignore = ["gen/*", "*.pb.py"]   # globs meaning "cannot affect tests"
lang = "en"                 # CLI language: en (default) or ru
```

Command-line flags override the config. On Python 3.11+ the section is read with the standard `tomllib`; on 3.9–3.10 a small built-in parser handles it, so no dependency is pulled in — it understands strings, `true`/`false` and single-line arrays of strings, i.e. exactly what is listed above.

## Handled on purpose

These are the places where a naive "grep the imports" implementation breaks, and where the tool must not skip tests:

- **src-layout**: `src/pkg/core.py` is the module `pkg.core`, not `src.pkg.core`.
- **re-exports**: if `pkg/__init__.py` has `from pkg.a import fa`, then `from pkg import fa` in a test depends on `pkg/a.py`.
- **`__init__.py` does not infect the package**: by default the walk does not go through package re-exports, otherwise every module would impact every test. `--strict` turns those edges on.
- **`conftest.py`**: changing it runs the tests of its directory and everything below; a root `conftest.py` runs every test.
- **config files** (`pyproject.toml`, `setup.cfg`, `tox.ini`, `pytest.ini`, `requirements*.txt`, `.github/workflows/*`) run everything.
- **deleted modules**: the file is gone from the index, but its name is still present in imports — everyone who referenced it, transitively included, lands in the selection.
- **new test files** are selected automatically.
- **docs, images, LICENSE** run nothing.
- **namespace packages without `__init__.py`** — the conventional root (`src`, `lib`) is stripped.
- **service paths** (`.venv`, `__pycache__`, `build`, `node_modules`) never even show up in the report.

## CI: run only impacted tests in a PR

```yaml
name: impacted tests
on: pull_request

jobs:
  tests:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0          # without history there is nothing to diff against
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install testimpact pytest
      - name: Impacted tests only
        run: python -m testimpact run --base "origin/${{ github.base_ref }}" --fallback-all -- python -m pytest -q
```

Why `--fallback-all`: when a PR only touches docs, the step should not silently pass on an empty selection — let it run everything once.

Recommended split: **impacted tests in PRs, a full run on `main`** (and on a schedule). That is the mode this kind of tool exists for.

## Using it as a library

```python
from testimpact import select_from_diff

selection = select_from_diff("origin/main", mode="any", strict=False)
print(selection.tests)          # ['tests/test_cli.py']
print(selection.reduction_pct)  # 66.7
print(selection.reasons)        # {'tests/test_cli.py': ['tests/test_cli.py', 'pkg/cli.py', 'pkg/core.py']}
```

Useful `Selection` fields: `selected`, `total`, `skipped`, `reduction_pct`, `changed_modules`, `vanished`, `ignored`, `config_trigger`, `parse_errors`.

## Benchmarks

Synthetic project: 60 modules, 120 test files.

| | tests run | time |
|---|---|---|
| full run | 120 | 0.14 s |
| `impact` after editing one module | 2 (98.3% skipped) | 0.05 s |
| index (181 files), cold | — | 39 ms |
| index (181 files), from cache | — | 8 ms |

A larger one: 800 modules chained by imports plus 400 tests (1201 files).

| | time |
|---|---|
| index, cold | 199 ms |
| index, from cache | 48 ms |
| full `select` (index from cache) | 67 ms |
| selected after editing one module | 1 of 400 |

The tests in these benchmarks are empty, so the wall-clock win looks modest. Real savings are:

```
time saved ≈ (time of one test) × (number of skipped tests)
```

With database, HTTP and fixture-heavy tests that is minutes instead of tens of minutes. `impact` itself spends tens of milliseconds — orders of magnitude less than a single pytest run.

The cache lives in `.git/impact-cache.json` (never committed, safe to delete) and is invalidated by each file's `mtime` + `size`.

## Comparison with alternatives

| | how it works | pros | cons |
|---|---|---|---|
| **impact** | import graph from `ast` | zero dependencies, works before any test has ever run, explains every choice | Python only, blind to dynamic imports |
| `pytest-testmon` | coverage from previous runs | more accurate on dynamic code (`importlib`, plugins) | needs one full run first, keeps a coverage database, pytest-only plugin |
| `pytest-picked` | changed files from git | very simple | no graph: misses transitive dependencies, config files, `conftest.py` |
| `pytest --lf` | only last-failed tests | instant | about past failures, not about code changes |
| Bazel / Pants | a real dependency graph | maximum accuracy | you have to rewrite the build and the tests |

Combining is reasonable: `impact` for PRs, `pytest-testmon` as a second layer, a full run on `main`.

## Limitations

Stated plainly, so nobody is surprised:

- **Python only.** Parsing is `ast`-based; other languages need a different index.
- **Dynamic imports are invisible**: `importlib.import_module(name)`, module names from config, `__getattr__` magic. If your project does that, use `--strict` and `--fallback-all` in CI.
- **Side effects outside imports** are not modelled: reading data files, environment variables, fixtures from plugins.
- **Granularity is a test file**, not a single test: every test inside a selected file runs.
- **Monorepos** are scanned as a whole (`--root`), without workspace-package separation.
- **Config detection is a known-name list.** An unfamiliar file (`data.yaml`) counts as insignificant unless you add `ignore`/`--path`.
- **Not fully trustworthy:** the tool saves time locally and in PRs, but keep a full run on `main`.

## FAQ

**It selected zero tests — is that fine?**
Run it with `--explain`: if no changed module appears in any import chain, the selection is empty and there is nothing to run. If that is not what you expect, check that the project is committed and that imports are absolute (`import pkg.mod`, not just `from . import mod` inside an executable script).

**A test that clearly should have failed was not selected. Why?**
The dependency is not expressed as an import: dynamic loading, a plugin, a shared data file. Options: `--strict`, or keep a full run on `main` plus `--fallback-all` in PRs.

**Can I redefine what counts as a test?**
For now it is path and file name based: `test_*.py`, `*_test.py`, directories `tests`/`test`. If your layout differs, open an issue.

**Could the cache go stale?**
The key is each file's `mtime_ns` + `size`, plus a format version. When in doubt: `--no-cache` or delete `.git/impact-cache.json`.

**Does it work with Django/Flask/FastAPI?**
Yes — it is about imports, not about a framework. Only settings that come from the environment are not modelled.

## Development

```console
python -m pytest      # 63 tests
```

```
testimpact/gitdiff.py   `git diff` parsing: octal escapes, binary files, deletions
testimpact/index.py     scanning, module names, import graph, re-exports
testimpact/select.py    selection rules: configs, conftest, deleted modules, modes
testimpact/cache.py     AST parse cache in .git/impact-cache.json
testimpact/config.py    [tool.impact] from pyproject.toml
testimpact/cli.py       CLI: select / run / who-imports
```

Adding a selection rule means adding a branch in `select.py:classify` and a test in `tests/test_select.py`.

## Roadmap

- per-test granularity (`pytest --collect-only` plus matching against a module);
- a pytest plugin so no external command is needed;
- incremental graph for monorepos;
- the same rules for TypeScript.

MIT.
