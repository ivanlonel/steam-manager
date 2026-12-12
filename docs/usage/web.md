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
