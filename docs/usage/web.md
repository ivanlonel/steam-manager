# The web interface

`steam-manager web` shows your profiles' reports and tables in the browser, a page of rows at a
time, filtered and ordered by SQL you type. It answers this computer alone: no other computer
can reach it, and it asks no password.

## Starting it

The web interface needs the `web` extra ([Install](install.md#extras)). Then:

```text
steam-manager web
```

opens every profile first, as other commands do, which loads what each archive holds that's new
and can take a while after an upgrade. Then it prints

```text
Serving on http://127.0.0.1:8765/ (Ctrl-C stops it)
```

and opens that address in your browser. `--port` chooses another port, and `--no-browser` leaves
the browser closed. While it runs, it only reads the profiles: a sync can run beside it, and what
the sync loads shows when you reload the page. A profile added while it runs shows after a
restart.

When the port is taken, as by another `steam-manager web`, it says so before opening anything:

```text
error: port 8765 is taken: choose another with --port
```

## The grid

Each report and table opens in a grid: the reports across the top, and every table of the
database under **Tables**. A profile opens on `v_games`; with several profiles, the first page
lists them.

The grid shows each value as the report or table holds it: `price` in whole units, the
`*_in_cents` columns in cents, IsThereAnyDeal's amounts in its own units
([Reports](reports.md#isthereanydeals-prices)), dates as text. What you see is what
your SQL compares. The pager at the bottom turns the pages and chooses 25, 50, 100 or 250 rows a
page, and counts the rows the filter keeps.

## Filtering and ordering

Above the grid, **WHERE** takes a SQL condition and **ORDER BY** a list of sort keys, as they
would follow those words in SQLite. Enter, or **Apply**, shows the first page of what they keep
(Shift+Enter starts a new line in WHERE). The address keeps both, so a bookmark or a reload
shows the same rows.

Some filters on `v_games`:

```sql
percent_positive >= 90 AND review_count >= 1000
```

```sql
name LIKE '%portal%'
```

A condition can read any table of the database, such as `app_dlc` for apps with DLC, which the
report doesn't show:

```sql
appid IN (SELECT appid FROM app_dlc)
```

A column whose name holds a dot or a space goes in double quotes, as `v_wishlist`'s and
`v_owned`'s VR columns do:

```sql
"vr_support.vrhmd" = 1
```

and the same in ORDER BY:

```sql
"vr_support.vrhmd" DESC, name
```

Clicking a column's header moves it to the front of ORDER BY, ascending; a second click makes it
descending, and a third takes it out. The other keys keep their order.

## Header filters

Under each header, a filter writes its SQL into WHERE, joined by `AND`, and applies it. WHERE
stays the grid's one filter: what a header filter wrote can be changed or deleted there like any
other SQL. When WHERE holds an `OR` outside parentheses, it goes in parentheses first, so the new
condition applies to all of it.

What a filter takes depends on what its column holds:

- **Text**, such as `name`: what you type is looked for anywhere in it. `portal` writes
  `"name" LIKE '%portal%' ESCAPE '\'`, with any `%` or `_` you typed escaped. A value that
  starts with `=`, `<>`, `!=`, `<`, `<=`, `>` or `>=` compares instead, which gives dates a
  range: `>= 2020-01-01` on `steam_release_date` writes `"steam_release_date" >= '2020-01-01'`.
- **Numbers**, such as `price`: a number, after one of those operators if you like. `>= 10`
  writes `"price" >= 10`, and `5` writes `"price" = 5`. Anything else is refused with the reason.
- **Flags**, such as `owned`: `yes` writes `"owned" = 1`, and `no` writes
  `coalesce("owned", 0) = 0`, which keeps the rows without a value too.
- **Lists**: `genres`, `store_categories`, `custom_lists` and `wishlist_categories` offer the names
  the column holds. Choosing `Co-op` in `custom_lists` writes
  `EXISTS (SELECT 1 FROM json_each("custom_lists") WHERE value = 'Co-op')`, and `Action` in
  `genres` writes `', ' || "genres" || ', ' LIKE '%, Action, %' ESCAPE '\'`, which leaves out
  `Action RPG`.

Typed filters apply on Enter, or on leaving the box, never halfway through typing.

## Columns

**Columns**, above the grid, lists every column. A tick shows a column and no tick hides it, and
**Up** and **Down** move it; dragging a header moves it too. Each change is kept in the profile's
`settings.json`, under `columns`, and the grid opens with it next time. Hiding every column
returns the grid to its default columns.

## An app's page

An appid in a grid, in `appid` or any column whose name ends in it, opens that app's page. It
shows the app's name, its header image and screenshots, which your browser loads from Steam's
image server, and links to its store page and to IsThereAnyDeal's best price when the database has
one. Below them comes everything the database holds about the app, a section for each table that
names it: one row as names and values, several as a table. A table naming apps in two columns,
such as `app_dlc`, gives a section for each, so a DLC's page shows the game that lists it. The
prices and discounts of the offers its store page sells, such as the game alone or a bundle,
follow too. Every appid on the page links to that app's page too.

## Download

**Download** writes what the grid shows: the rows the WHERE box keeps, in the ORDER BY box's
order, with the columns shown, in their order. It takes any of the formats of
`steam-manager export` (CSV, TSV, JSON, JSON Lines, Parquet and Excel), and the file is named
after the grid, such as `v_games.csv`. Parquet and Excel need their extras, as `export` does,
and an Excel sheet holds at most 1,048,575 rows; either refusal shows under the boxes. The filter
runs under the same guard as a page, but stops after 5 minutes instead of 10 seconds, since
writing every row takes longer. Only the grid's own page can start a download.

## What it refuses

A filter or an order runs only as a read of your own database:

- A `;` outside a string or a comment, unbalanced parentheses, and a string, quoted name or
  comment left open are refused, with the reason under the boxes, such as
  `the filter holds a ';': it takes one condition, not a second statement`.
- The database is opened read-only, and while your SQL runs SQLite refuses anything but reading,
  such as a write hidden in a subquery.
- A query still running after 10 seconds is stopped: `the query took longer than 10 s`.
- Anything else SQLite refuses shows its own message, such as `no such column: nope`.

The server answers only this computer. Another site's page can link to it, but can't have your
browser fetch from it, frame it or run its queries: the server refuses such a request. Pages run no
script but the server's own, so text a store sent, such as a game's name, shows as text.
