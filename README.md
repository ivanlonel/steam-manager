# steam-manager

A command-line and local web application that gathers a Steam account's store and account data into a per-account SQLite database, and helps manage that account.

The first milestone works from public data, with no sign-in: the store's catalog, the wishlist and the followed apps, review totals, HowLongToBeat's times and other figures from Augmented Steam's server (opt-in), and exports to CSV, TSV, JSON, JSON Lines, Parquet and Excel. The web interface and signing in come in later milestones.

## Install and use

[Install](https://ivanlonel.github.io/steam-manager/usage/install.html) it with [`uv`](https://docs.astral.sh/uv/), then follow [Getting started](https://ivanlonel.github.io/steam-manager/usage/getting-started.html). The whole documentation is at https://ivanlonel.github.io/steam-manager/.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: install [`uv`](https://docs.astral.sh/uv/), then `uv sync --locked` and `uv run pytest`.

## License

[MIT](LICENSE)
