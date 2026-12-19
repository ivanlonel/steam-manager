# Getting started

This walks through a first profile, a first sync and a first export. Install steam-manager first
([Install](install.md)).

## Make your Steam profile public

Without a sign-in ([Signing in](signin.md)), steam-manager reads your wishlist and the apps you
follow as anyone could, so it needs your Steam profile to be public. It asks for the apps you
follow that way even when signed in. In Steam, open your profile, then *Edit Profile*, *Privacy
Settings*, and set *My profile* and *Game details* to *Public*.

A private profile isn't an error: the sync gets an empty wishlist and an empty list of followed
apps, and `v_wishlist` comes out empty. If yours does, make the profile public, then fetch both
lists again:

```text
steam-manager sync wishlist followed --force
```

## Add a profile

A **profile** holds everything steam-manager gathers about one Steam account. Create one from
your SteamID64, your profile's address, or the name your custom profile URL ends in, and name
your **home country**, the store whose prices
the reports show:

```text
steam-manager profile add https://steamcommunity.com/id/your-name --country BR
```

```text
steam-manager profile add 76561197960287930 --country BR
```

The command prints the profile's folder. A country is two letters, as Steam's store writes it:
`GB` for the United Kingdom, not `UK`.

The apps your home store doesn't sell are asked from the **fallback countries**, `US` unless you
name others with `--fallback`, repeated for each one in order; `--empty-fallback` asks the home
store alone. `--language` picks the language of the store's texts, as one of Steam's API
language codes such as `english` (the default), `brazilian` or `german`.

With the `web` extra ([Install](install.md#extras)), `steam-manager web` adds it from the
browser instead: with no profile yet, it opens on the page that adds the first
([Profiles](web.md#profiles)).

## Sync

```text
steam-manager sync
```

A **sync** fetches what is stale: the store's tags and store categories; your wishlist and the
apps you follow; the list of apps each of your countries' stores sells, with a **light entry** for
each; a **full entry**, all the store page holds, for the apps on your lists and the apps they
point at (DLC, demos, the base game); and, for the apps on your lists, their exact review counts,
review history and current players. The first sync fetches the most; later ones fetch only what
has grown older than its maximum age.

Progress goes to the terminal as one bar per part. When the sync ends, it prints a summary: the
answers fetched by kind, any request that failed, and what loading them into the database found.
A healthy run ends with:

```text
Nothing unknown, no mismatches.
```

You can stop a sync with Ctrl-C at any time. What it already fetched is kept, and running
`steam-manager sync` again carries on from there.

To see what the profile holds and what is stale (here after `sync lookups wishlist followed`; a
whole sync lists more kinds):

```text
steam-manager status
```

```text
kind                 country archived  newest                stale
followed_apps        -              1  2026-12-01 03:21 UTC      0
store_categories     -              1  2026-12-01 03:20 UTC      0
tags                 -              1  2026-12-01 03:20 UTC      0
wishlist             -              1  2026-12-01 03:20 UTC      0
```

## Export a report

A **report** is a ready-made table: `v_wishlist` for your wishlist, `v_games` for every app with
review totals or on one of your lists, whose presets keep one list each, and `v_app_scores` for
each app's review scores. Export
one as CSV:

```text
steam-manager export v_wishlist --output wishlist.csv
```

The file's extension picks the format: `.csv`, `.tsv`, `.json`, `.jsonl`, and with the extras
installed `.parquet` and `.xlsx`. Without `--output`, the export goes to the terminal as CSV, ready
to pipe into another program. To save it, use `--output` rather than `>`: Windows PowerShell 5.1
re-encodes what `>` writes, which garbles names outside ASCII.

A **preset** exports only the rows a grid's filter keeps, in its order and its columns. `v_games` brings
*Owned*, *Ignored*, *Followed* and *Tracked*, and the web interface saves your own:

```text
steam-manager export v_games --preset owned --output owned.csv
```

A column the preset names is matched whatever its case, and exported once. One the report no longer has is left out,
and the export says so; a preset none of whose columns remain is refused.

## Open the database

Everything lands in a SQLite database you can open with any SQLite tool, such as
[DB Browser for SQLite](https://sqlitebrowser.org/) or the `sqlite3` shell. To find it:

```text
steam-manager db path
```

The reports are in it as views of the same names.

[Commands](../reference/generated/commands.rst) lists every command and its options.
