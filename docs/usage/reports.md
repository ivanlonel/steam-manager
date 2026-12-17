# Reports and exports

## Reports

A **report** is a table steam-manager computes from the database. Each one is also in the
database as a view of the same name, so any SQLite tool sees it, and the
[web interface](web.md) shows each one in a grid you can filter and order.

`v_wishlist`
: Every app on the wishlist, in Steam's order, with its store data: reviews, price and discount,
release dates, developers and publishers, platforms and Steam Deck support, age ratings and more.
Signed in, `wishlist_categories` lists the wishlist categories each app is in.

`v_wishlist_category_size`
: Each wishlist category's name and how many apps it holds. Signed in.

`v_owned`
: Every app in the library, family-shared ones included, with the same store data, its play times
in minutes, when it was last played, and whether it is private. Signed in.

`v_achievement_status`
: Each owned app's name and achievements: how many are unlocked, the share, and whether all are.
Signed in.

`v_ignored`
: Every app the account ignores in the store, why (`not interested` or `owned elsewhere`), and the
same store data. Signed in.

`v_followed`
: Every app the account follows, with the same store data.

`v_tracked`
: Every app you gave a tracking status or put in a custom list, with the same store data. An app
no sync has fetched yet is there too, its store data blank until one does.

`v_applied_tags`
: Every tag you applied to an app in the store, or reported as wrong there, a row per app and tag.
It knows only the apps a sync has read for them ([Syncing](sync.md#steps)). Signed in.

`v_games`
: Every app with review totals, and every app on one of the account's lists or organized by you, even
one the store no longer describes: its type, whether the store lists it, its reviews and scores,
its price, its release date, whether it is on the wishlist, owned, ignored or followed, and its
tracking status and custom lists. Then every column the database holds once per app: its store
data, its short texts (not the long descriptions, which its page in the web interface shows), its
three review summaries, its best offer (`offer_*`) and home price, the other sources' figures, its
play times, achievements (`achievements_*`), wishlist entry (`wishlist_*`) and why it is ignored
(`ignored_reason`), each blank where the database has nothing. Last come its lists: its tags, the
heaviest first, the ones you applied, its genres, store categories and content descriptors, the languages of its
interface, full audio and subtitles, its wishlist categories, its best offer's discounts, its publishers,
developers, franchises and manufacturers, its demos and playtests, what its age rating warns of, its Steam
awards, and more. A game you own and never played shows 0 minutes, and an app you don't own a blank, so
`owned AND playtime_forever = 0` finds the unplayed ones.

`v_app_scores`
: Every app's review summary, totals and scores.

`v_steam_writes`
: Every change to the account's lists sent to Steam through steam-manager, newest first, with its
outcome and what it lost ([Changing your lists on Steam](steam-writes.md#the-write-log)).

### Prices

The reports show the home country's prices only, in its currency. `price` in `v_games` is the
price before any discount. An app the home store doesn't sell shows no price, and in
the lists' reports the store that described it, in `store_country`: prices from the fallback stores are in the database
(`offer_price`), never in a report.

### Scores

Steam shows a percentage of positive reviews, which says little for an app with few reviews. The
reports add two scores, from 0 to 100 as the percentage is, that take the count into account:

- `bayes_avg`: the positive share pulled towards the average of every rated app in the database,
  less the more reviews the app has.
- `wilson_score`: the lower bound of the positive share at 99% confidence. An app ranks high only
  with many reviews, mostly positive.

`counts_exact` says whether `positive` and `negative` are Steam's exact totals or an estimate
from its percentage. Up to 100 reviews they are always exact; above that, a sync fetches
the exact totals for the account apps, and `sync reviews --catalog-reviews` for every app.

### Augmented Steam's figures

With Augmented Steam turned on ([Profiles](profiles.md#augmented-steam)), the `augmented_app`
table holds each account app's HowLongToBeat times in minutes, its player peaks, its Metacritic
users' and OpenCritic's scores, and its Widescreen Gaming Forum grades. `v_games`, `v_wishlist`,
`v_owned`, `v_followed`, `v_ignored` and `v_tracked` show the times, peaks and scores:

| Column                  | What it holds                                          |
| ----------------------- | ------------------------------------------------------ |
| `hltb_story_minutes`    | HowLongToBeat's time for the main story                |
| `hltb_extras_minutes`   | HowLongToBeat's time for the main story and its extras |
| `hltb_complete_minutes` | HowLongToBeat's time to complete everything            |
| `peak_players_today`    | The most who played it at once on the day it was asked |
| `peak_players_all_time` | The most who ever played it at once                    |
| `metacritic_user_score` | Metacritic's users' score, out of 100                  |
| `opencritic_score`      | OpenCritic's score, out of 100                         |

An app that was never asked about shows blanks. One Augmented Steam doesn't know shows 0 for both
peaks, as its server sends them, and blanks for the rest. The grades and each site's page are in
`augmented_app` alone: export the table itself.

### IGDB's time to beat

With a Twitch app kept ([IGDB's time to beat](igdb.md)), the `igdb_app` table holds, for each
app IGDB knows, the IGDB game its appid names and how long IGDB's users took to beat it. `v_games`, `v_wishlist`, `v_owned`, `v_followed`, `v_ignored`
and `v_tracked` show it right after HowLongToBeat's times:

| Column                    | What it holds                                                    |
| ------------------------- | ---------------------------------------------------------------- |
| `igdb_hastily_minutes`    | The time to its credits, without spending notable time on extras |
| `igdb_normally_minutes`   | The time to its credits, mixing in some extras                   |
| `igdb_completely_minutes` | The time to 100% completion                                      |
| `igdb_time_to_beat_count` | How many submissions the times average                           |
| `igdb_game_id`            | The IGDB game the app was matched with                           |
| `igdb_game_name`          | That game's name, so a wrong match shows                         |

The times are in whole minutes, rounded down, as HowLongToBeat's are. An app IGDB doesn't know
shows blanks in all six columns. A game IGDB has no time for shows its id and name, with blank
times, and a time nobody submitted is blank: many games IGDB knows have no times yet.

### IsThereAnyDeal's prices

The `itad_app` table holds, for each account app IsThereAnyDeal knows, its prices at the shops
IsThereAnyDeal follows, in the home country's currency ([IsThereAnyDeal's prices](itad.md) says
how a sync asks for them). `v_games`, `v_wishlist`, `v_owned`,
`v_followed`, `v_ignored` and `v_tracked` show them right after Steam's prices:

| Column                         | What it holds                                                         |
| ------------------------------ | --------------------------------------------------------------------- |
| `itad_currency`                | The currency of every amount below                                    |
| `itad_best_price_amount_int`   | The lowest price now, at any shop                                     |
| `itad_best_regular_amount_int` | That shop's price without its cut                                     |
| `itad_best_cut`                | That shop's cut, in percent                                           |
| `itad_best_shop`               | The shop; when several tie, the one with the lowest IsThereAnyDeal id |
| `itad_best_url`                | The link to the deal, through IsThereAnyDeal                          |
| `itad_low_price_amount_int`    | The lowest price ever, at any shop                                    |
| `itad_low_regular_amount_int`  | That shop's price without its cut, then                               |
| `itad_low_cut`                 | That shop's cut then, in percent                                      |
| `itad_low_shop`                | The shop that sold it so                                              |
| `itad_low_at`                  | When, as IsThereAnyDeal gives it                                      |
| `itad_low_1y_amount_int`       | The lowest price in the last year                                     |
| `itad_low_3m_amount_int`       | The lowest price in the last three months                             |

Amounts are whole numbers in the currency's smallest unit as IsThereAnyDeal counts it: cents
for most currencies, so 1999 is 19.99, but whole yen, won and rupiah. Steam's `*_in_cents`
columns count hundredths in every currency, so in yen, won and rupiah the two differ by a
factor of 100. `price` in `v_games` is in whole units: IsThereAnyDeal's amounts are 100 times
it, except in yen, won and rupiah, where the two match.

An app IsThereAnyDeal doesn't know shows blanks in every column. One no shop sells now shows
blank best and period columns, and one without a historical low, blank low columns. After the
home country changes, the prices show blank until a sync asks them for the new country.

### Tracking statuses and custom lists

`v_games`, `v_wishlist`, `v_owned`, `v_followed`, `v_ignored` and `v_tracked` show how you
organized each app:

| Column                    | What it holds                                                                  |
| ------------------------- | ------------------------------------------------------------------------------ |
| `tracking_status`         | Its tracking status, such as `playing`                                         |
| `tracking_status_changed` | The day you last changed it, as `YYYY-MM-DD`, on your own clock                |
| `custom_lists`            | The custom lists it is in: a JSON array of their names, sorted, capitals first |

An app you didn't organize shows blanks. The columns come last, except in `v_games`, where they
follow `followed`, and in `v_tracked`, where they follow `name`. The tables behind them,
`tracking_status`, `tracked_app`, `custom_list` and `custom_list_app`, hold your own data:
nothing a sync fetches can rebuild them. [Tracking statuses and custom lists](tracking.md) says
how to set them.

## Exports

`steam-manager export` writes any report or table:

```text
steam-manager export v_games --output games.xlsx
```

A name that is neither lists the ones there are. `--format` picks the format; without it, the
output's extension does, and an extension that names none, such as `.xls`, needs `--format`:

| Format     | Extension  | Needs                       |
| ---------- | ---------- | --------------------------- |
| CSV        | `.csv`     |                             |
| TSV        | `.tsv`     |                             |
| JSON       | `.json`    |                             |
| JSON Lines | `.jsonl`   |                             |
| Parquet    | `.parquet` | the `parquet` extra, a file |
| Excel      | `.xlsx`    | the `excel` extra, a file   |

Without `--output`, the export goes to standard output as CSV, or in the format `--format`
names, and every other message goes to standard error, so a pipe gets the rows alone.

The file is replaced only once the export is whole: an export that fails, or an Excel file open
in Excel, leaves the earlier file as it was.

Excel holds at most 1,048,575 rows below the header, and an export with more is refused before
anything is written. A cell holds at most 32,767 characters: longer text is cut, and a warning
says how many cells were.

## Reading the database yourself

`steam-manager db path` prints where the database is. It can be read while a sync writes. The
reports' views need SQLite 3.44 or newer: an older SQLite tool opens the tables, but fails on the
views.

[Commands](../reference/generated/commands.rst) lists every command and its options.
