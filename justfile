# Tasks for steam-manager: run `just` to list them. The application itself never needs just.
# Recipes run in sh, or in PowerShell on Windows, so they stick to plain commands.

# -CommandWithArgs (PowerShell 7.4 or later) passes a recipe's arguments as $args; -Command
# would paste them into the command text.
set windows-shell := ["pwsh.exe", "-NoLogo", "-NoProfile", "-CommandWithArgs"]

export PYTHONUTF8 := "1"

[private]
default:
    @just --justfile "{{ justfile() }}" --list --unsorted

# Install the dependencies and the git hooks: everything a fresh clone needs
[group("setup")]
bootstrap: sync hooks

# Install the locked dependencies
[group("setup")]
sync:
    uv sync --locked

# Update uv.lock to the newest versions pyproject.toml allows
[group("setup")]
lock:
    uv lock --upgrade

# Run the git hooks on every commit
[group("setup")]
hooks:
    uv run prek install --overwrite

# Write the client protocol's Python module from _client.proto. Its protoc, 35.1, must be no newer
# than the protobuf in pyproject.toml, or the module refuses to load.
[group("setup")]
protos:
    uv run --isolated --no-project --with grpcio-tools==1.86.1 python -m grpc_tools.protoc --proto_path=src --python_out=src --pyi_out=src src/steam_manager/steam/_client.proto

# Remove build, test and cache artifacts (keeps the virtual environment)
[group("setup")]
clean:
    uv run python -c "import pathlib, shutil; [shutil.rmtree(name, ignore_errors=True) for name in ('build', 'dist', 'htmlcov', 'junit', 'docs/_build', '.hypothesis', '.pytest_cache', '.mypy_cache', '.ruff_cache', 'docs/api/generated', 'docs/reference/generated')]; [path.unlink() for path in pathlib.Path().glob('.coverage*')]"

# Fix what can be fixed automatically, then format
[group("qa")]
format:
    uv run ruff check --fix
    uv run ruff format

# Run the linters installed with the project: ruff, pylint (flake8 has its own environment: `just prek flake8`)
[group("qa")]
lint:
    uv run ruff check
    uv run pylint src tests

# Run the type checkers: ty, mypy
[group("qa")]
type-check:
    uv run ty check
    uv run mypy .

# Run every git hook on every file, or only the named ones: `just prek mypy` (prek only sees tracked files: `git add` new ones first)
[group("qa")]
prek *hooks:
    uv run prek run --all-files {{ hooks }}

# Everything CI checks: every hook, then the tests
[group("qa")]
check: prek test

# Run the tests; arguments go to pytest, quoted ones whole: `just test -k "a and b"`
[group("test")]
[positional-arguments]
[unix]
test *args:
    uv run pytest "$@"

# Run the tests; arguments go to pytest, quoted ones whole: `just test -k "a and b"`
[group("test")]
[positional-arguments]
[windows]
test *args:
    uv run pytest @($args | Select-Object -Skip 1)

# Serve the HTML coverage report at http://localhost:PORT, to this machine only
[group("test")]
cov-serve port="8080":
    uv run python -m http.server --bind 127.0.0.1 --directory htmlcov {{ port }}

# Build the documentation site into docs/_build/html; any warning fails the build
[group("docs")]
docs:
    uv run sphinx-build -M html docs docs/_build -j auto -W --keep-going

# Serve the documentation at http://localhost:PORT, to this machine only, rebuilding on every change
[group("docs")]
docs-live port="8000":
    uv run sphinx-autobuild docs docs/_build/html --host 127.0.0.1 --port {{ port }} --ignore "*/api/generated/*" --ignore "*/reference/generated/*"
