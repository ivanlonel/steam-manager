# steam-manager

A command-line and local web application that gathers a Steam account's store and account data into a per-account SQLite database, and helps manage that account.

It works from public data: the store's catalog, the wishlist and the followed apps, review totals, app sizes, HowLongToBeat's times and other figures from Augmented Steam's server (opt-in), and exports to CSV, TSV, JSON, JSON Lines, Parquet and Excel. It reads your library collections from the file that the Steam client keeps on the computer. Signed in, it also reads the licenses, the library with its play times, achievement progress, game notes, the ignored apps, the wishlist's categories and the tags you applied to apps, and it can change the wishlist, the followed and the ignored apps, and the tags you apply, on Steam. It keeps tracking statuses and custom lists of your own, and can copy them to a Notion database or a Google sheet, to see and edit anywhere. A local web interface does all of it in the browser, and lists the Steam bundles that cost less than the apps you want from them.

## Install and use

[Install](https://ivanlonel.github.io/steam-manager/usage/install.html) it with [`uv`](https://docs.astral.sh/uv/), then follow [Getting started](https://ivanlonel.github.io/steam-manager/usage/getting-started.html). The whole documentation is at https://ivanlonel.github.io/steam-manager/.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: install [`uv`](https://docs.astral.sh/uv/), then `uv sync --locked` and `uv run pytest`.

## License

[MIT](LICENSE)
