# Contributing Guidelines

Thanks for considering contributing to this project!

These are mostly guidelines, not rules. Use your best judgment, and feel free to propose changes to this document in a pull request.

## Getting set up

You need [`uv`](https://docs.astral.sh/uv/), which installs Python 3.15 and every dependency for you. [`just`](https://just.systems) is optional: each recipe in the `justfile` is a plain command you can run yourself. On Windows, the recipes run in PowerShell 7.4 or later (`pwsh.exe`), not in Windows PowerShell.

```text
git clone https://github.com/ivanlonel/steam-manager
cd steam-manager
just bootstrap        # or: uv sync --locked && uv run prek install --overwrite
```

On two platforms, some development dependencies have no wheel, so uv builds them from source, which takes a Rust toolchain, and for `pyarrow` Arrow's C++ libraries (checked 2026-12-03):

- **Windows arm64**: `pyarrow`, `rust-just`, `taplo` and `typos`.
- **Linux aarch64**: `taplo`.

## Git hooks

Quality checks run as git hooks managed by [prek](https://github.com/j178/prek), a drop-in replacement for pre-commit. `just bootstrap` installs them. To run every hook against the whole tree:

```text
just prek             # or: uv run prek run --all-files
```

prek only checks tracked files, so `git add` new files first. The hook configuration lives in `.pre-commit-config.yaml`.

## Code style and checks

- **Formatting and linting**: [`ruff`](https://docs.astral.sh/ruff/) with every rule selected, plus [`flake8`](https://flake8.pycqa.org/) and [`pylint`](https://www.pylint.org/).
- **Type checking**: [`mypy`](https://mypy-lang.org/) in strict mode and [`ty`](https://docs.astral.sh/ty/). Everything is annotated, tests included.
- **Docstrings**: Sphinx style, without `:type:` or `:rtype:` fields.
- **Dependencies**: [`deptry`](https://deptry.com/) fails on an unused or undeclared one.
- **Generated code**: `just protos` writes `src/steam_manager/steam/_client_pb2.py` and its `.pyi` from `_client.proto`. Commit all three together, and never edit the written ones.

The detailed rules are in [`CLAUDE.md`](https://github.com/ivanlonel/steam-manager/blob/main/CLAUDE.md), and the project's vocabulary is in [`GLOSSARY.md`](https://github.com/ivanlonel/steam-manager/blob/main/GLOSSARY.md).

## Tests

Code is written test-first: a change comes with a test that failed before it.

```text
just test             # or: uv run pytest
just test -k version  # arguments go to pytest
```

Branch coverage must stay at or above 90%. Tests that talk to Steam or Augmented Steam carry the `live` marker and never run unless asked for with `-m live`.

## The user's own tables

The tables holding the user's own data, such as the tracking statuses, are never rebuilt: Alembic migrates them. A change to one in `src/steam_manager/db/user_tables.py` needs a new revision, written by hand, in `src/steam_manager/db/migrations/versions/`, whose `down_revision` is the latest one. `test_the_migrations_build_the_declared_tables` fails until the migrations build exactly the declared tables. SQLite refuses to rename a table while any view names a missing one, the user's own views included, so a revision that alters a table runs its batch operations with `PRAGMA legacy_alter_table = ON`, which lets the rename through; opening the profile writes the reports' views again.

## Documentation

The site is built with [Sphinx](https://www.sphinx-doc.org/) from `docs/`, and any warning fails the build.

```text
just docs             # build into docs/_build/html
just docs-live        # serve at http://localhost:8000, rebuilding on every change
```

## Pull requests

- Run `just check` before opening one; it is what CI runs.
- Keep each pull request self-contained and, where possible, under 150,000 diff characters.
- Don't open drafts: the automated reviewer skips them.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/). Pull requests are merged by rebase.

## Releasing

1. On a branch, move the entries under `## [Unreleased]` in `CHANGELOG.md` to a new `## [X.Y.Z] - YYYY-MM-DD` section, set the version with `uv version X.Y.Z`, and merge the pull request.

1. Tag the merged commit on `main` and push the tag:

   ```text
   git switch main && git pull
   git tag -a vX.Y.Z -m "steam-manager X.Y.Z"
   git push origin vX.Y.Z
   ```

1. The Release workflow checks that the tag names the version in `pyproject.toml`, that `main` holds the tagged commit and that `CHANGELOG.md` has the version's section. It then attaches the wheel and the source distribution to a GitHub Release, with notes generated from the merged pull requests.

## Maintainer setup

What a fork, or the repository itself, needs once, outside the files:

- **Renovate**: give the [Renovate app](https://github.com/apps/renovate) access to the repository. Its configuration is `.github/renovate.json`.
- **`RENOVATE_TOKEN`** secret: a fine-grained personal access token for this repository only, with *Contents: read and write*. The Post-Renovate Hooks workflow pushes with it, because a push with the workflow's own token would not start CI.
- **Pages**: *Settings → Pages → Source: GitHub Actions*.
