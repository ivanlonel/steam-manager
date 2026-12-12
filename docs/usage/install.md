# Install

steam-manager runs on Windows, macOS and Linux. It is released on
[GitHub](https://github.com/ivanlonel/steam-manager/releases), not on PyPI.

## With uv

[uv](https://docs.astral.sh/uv/getting-started/installation/) is all you need: it fetches
Python 3.15 for steam-manager when your computer doesn't have it. Install release {{ release }}
as a command of its own (another release has its own address on the
[releases page](https://github.com/ivanlonel/steam-manager/releases)):

{{ install_block }}

Then check that it runs:

```text
steam-manager --version
```

If your shell can't find `steam-manager`, run `uv tool update-shell` and open a new terminal.

## Extras

The [web interface](web.md) and two export formats each need an extra: `web`, `parquet` and
`excel`. CSV, TSV, JSON and JSON Lines exports need nothing more. Name the extras you want in
brackets before the release's address:

{{ install_extras_block }}

Keep the double quotes: without them, PowerShell and some POSIX shells read the brackets
themselves.

## Upgrade

Install the newer release's wheel the same way, adding `--force`, and naming again the extras
you installed. Your profiles are kept: they live in a data folder of their own, not beside the
program.

## Uninstall

```text
uv tool uninstall steam-manager
```

This leaves your profiles in place. Delete them first with `steam-manager profile remove` if you
want them gone.

## Without installing

`uvx` runs a release once without installing it:

{{ uvx_block }}

In a Python environment you manage yourself, install the wheel with any installer; then
`python -m steam_manager` is the same program as `steam-manager`.

[Commands](../reference/generated/commands.rst) lists every command and its options.
