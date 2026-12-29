# Reports and exports

## Reports

A **report** is a table steam-manager computes from the database. Each one is also in the
database as a view of the same name, so any SQLite tool sees it, and the
[web interface](web.md) shows each one in a grid you can filter and order.

`v_wishlist`
: Every app on the wishlist, in Steam's order, with its store data: reviews, price and discount,
release dates, developers and publishers, platforms and Steam Deck support, age ratings,
[what a game's missing DLC costs](#missing-dlc) and more.
Signed in, `wishlist_categories` lists the wishlist categories each app is in.

`v_wishlist_category_size`
: Each wishlist category's name and how many apps it holds. Signed in.

`v_achievement_status`
: Each owned app's name and achievements: how many are unlocked, the share, and whether all are.
Signed in.

`v_applied_tags`
: Every tag you applied to an app in the store, or reported as wrong there, a row per app and tag.
It knows only the apps a sync has read for them ([Syncing](sync.md#steps)). Signed in.

`v_games`
: Every app the database knows from the store, with reviews or without, and every app on one of the
account's lists or organized by you, even one the store no longer describes: its type, whether the store lists it, its reviews and scores,
its price, its release date, whether it is on the wishlist, owned, ignored or followed, and its
tracking status and custom lists. Then every column the database holds once per app: its store
data, its short texts (not the long descriptions, which its page in the web interface shows), its
three review summaries, its best offer (`offer_*`) and home price, the other sources' figures, its
play times, achievements (`achievements_*`), wishlist entry (`wishlist_*`), why it is ignored
(`ignored_reason`), [when and how you got it](#licenses) (`license_*`), [how large it is](#sizes)
(`install_mb` and `download_mb`) and [what its missing DLC costs](#missing-dlc) (`missing_dlc_*`), each blank where the
database has nothing. Last come its lists: its tags, the heaviest first, the ones you applied, its
genres, store categories and content descriptors, the languages of its
interface, full audio and subtitles, its wishlist categories, its best offer's discounts, its publishers,
developers, franchises and manufacturers, its demos and playtests, what its age rating warns of, its Steam
awards, and more. A game you own and never played shows 0 minutes, and an app you don't own a blank, so
`owned AND playtime_forever = 0` finds the unplayed ones. Four presets of it keep one list each:
*Owned*, the library, which lists a game your family shares only once you have played it; *Ignored*,
the apps the account ignores in the store, and why; *Followed*, the apps it follows; and *Tracked*,
the apps you gave a tracking status or put in a custom list, those no sync has fetched yet included.
Open one from the web interface's **Preset** menu ([Presets](web.md#presets)), or export it with
`export v_games --preset Owned`.

`v_steam_writes`
: Every change to the account's lists sent to Steam through steam-manager, newest first, with its
outcome and what it lost ([Changing your lists on Steam](steam-writes.md#the-write-log)).

### Prices

The reports show the home country's prices only, in its currency. `price` in `v_games` is the
price before any discount. An app the home store doesn't sell shows no price, and in
`v_games` and `v_wishlist` the store that described it, in `store_country`: prices from the fallback stores are in the database
(`offer_price`), never in a report.

### Licenses

Signed in, `v_games` says when and how you got each app, from your account's **licenses**:

| Column            | What it holds                                                          |
| ----------------- | ---------------------------------------------------------------------- |
| `license_date`    | The day you got it, in UTC                                             |
| `license_payment` | How it was paid for, such as `key`, `card`, `wallet`, `gift` or `free` |
| `license_country` | The code of the country it was got from, such as `BR`                  |
| `license_count`   | How many of your licenses hold it                                      |

Only licenses in force count: one that is pending, that expired or was cancelled, or that you only
borrow, doesn't. When several hold an app, the first three columns are the earliest one's. All four
are blank for an app none of them holds, such as one your family shares with you.

A license is for a **package**, a set of apps, and a publisher can add an app to one it has already
sold. So a date can be older than the app itself.

The licenses also cover what the library leaves out, such as DLC. `owned` still says only what the
library lists, so this filter finds the DLC you have (4 is Steam's number for DLC):

```text
type = 4 AND license_date IS NOT NULL
```

Three tables hold the rest, ended licenses included, to export or to open in the web interface:
`license`, `package` and `package_app`, which says what apps each package holds.

### Sizes

`v_games` says how large an app is, from its **app info**, what Steam tells its own client about it.
A sync asks for it without signing in, for the account apps and the apps of your licenses:

| Column        | What it holds                                                                |
| ------------- | ---------------------------------------------------------------------------- |
| `install_mb`  | How much Steam installs, in millions of bytes                                |
| `download_mb` | How much it downloads for that, usually less, as the files travel compressed |

Both are for Windows, in English. An app that isn't for Windows shows its size on Linux, or else on
macOS. The filter `owned` with the order `install_mb DESC` lists your largest games first. The Steam
client knows more about your account, so it can show another figure, or show one where these are
blank:

- Most DLC is blank, as Steam lists its files under the game, whose own size leaves them out.
- Where an app's files depend on the package it came with, such as one for each region, the size is
  that of all of them.
- `download_mb` is blank where Steam's own figure can't be true, as for many older games.
- An app that Steam tells about in part, except to its owners, has no size, and no name or type either
  when only app info gave them.

The `app_info` table holds the sizes in bytes, whether Steam held a part back (`missing_token`), and
in `contents` all it told, as JSON, such as how the app starts and where its saves are.

App info also names the apps that neither the store nor your library names, such as DLC no longer
sold, and says what each one is. So a search by name and a filter by `type` find these too.

### Missing DLC

`v_games` and `v_wishlist` say what a game's **missing DLC** costs: the DLC that the store lists for
it, that you don't have, and that the home store sells by itself.

| Column                       | What it holds                                           |
| ---------------------------- | ------------------------------------------------------- |
| `missing_dlc_count`          | How many DLC the game lacks                             |
| `missing_dlc_price_in_cents` | What they cost together in the home store now, in cents |

The filter `owned AND family_shared IS NOT 1 AND missing_dlc_count > 0` with the order
`missing_dlc_price_in_cents DESC` lists your games by what completing each one would cost.

Both columns are 0 for a game that lacks none, and blank where that isn't known:

- for an app that isn't a game;
- for a game without a full entry from the home store: a sync fetches those of the account apps, and
  [two commands](sync.md#the-whole-catalog) bring the others;
- for a game you have, until a signed-in sync has read what the packages of your [licenses](#licenses)
  hold, as only they say what DLC you have.

In a profile that isn't signed in, no app is known to be yours, so a game that you have shows all of its
DLC as missing.

What your family shares, or a subscription or a trial lends you, isn't yours. Free DLC doesn't
count, nor does DLC whose name says that there is nothing to play in it, such as a soundtrack, an
artbook or a wallpaper. The figure can't tell everything:

- It is mostly a ceiling. The store doesn't tell a costume from an expansion, and a season pass counts
  beside what it delivers.
- Some DLC is left out: Steam lists 200 of a game at most, and sells a few only together with something
  else.
- The words are English, so an extra whose name is in another language counts. DLC to play whose name
  has one of them doesn't, as some called *bonus content*.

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
users' and OpenCritic's scores, and its Widescreen Gaming Forum grades. `v_games` and `v_wishlist`
show the times, peaks and scores:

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
app IGDB knows, the IGDB game its appid names and how long IGDB's users took to beat it. `v_games`
and `v_wishlist` show it right after HowLongToBeat's times:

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
how a sync asks for them). `v_games` and `v_wishlist` show them right after Steam's prices:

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

The `itad_shop_price` table holds what each shop asks for an app now, in the same currency and
units, a row for each price:

| Column               | What it holds                                                                     |
| -------------------- | --------------------------------------------------------------------------------- |
| `appid`              | The app                                                                           |
| `position`           | The price's place in IsThereAnyDeal's list, from 0                                |
| `shop`               | The shop                                                                          |
| `drm`                | The DRMs of the copy it sells, as a JSON array of names; blank when none is given |
| `price_amount_int`   | Its price now                                                                     |
| `regular_amount_int` | Its price without its cut                                                         |
| `cut`                | Its cut, in percent                                                               |
| `low_amount_int`     | The lowest price IsThereAnyDeal recorded there; blank when it recorded none       |
| `url`                | The link to the price, through IsThereAnyDeal                                     |

A shop can ask two prices for one app, as for keys of two platforms. After the home country
changes, this table keeps the former country's prices until a sync asks for the new one's.

No report shows this table, but a [filter](web.md#filtering-and-ordering) can read it, to look
only at the shops you buy from. In `v_wishlist`, this one keeps the apps with a cut at Steam or
Nuuvem whose price at the cheaper of the two is as low as any recorded at either:

```sql
(SELECT max(cut) > 0 AND min(price_amount_int) <= min(low_amount_int)
 FROM itad_shop_price AS sold
 WHERE sold.appid = v_wishlist.appid AND shop IN ('Steam', 'Nuuvem'))
```

Without `max(cut) > 0`, it would also keep every app that never cost less, free ones included. Only
shops that sell the app now have a row: a lower price at a shop that sells it no more isn't
compared, though `itad_low_shop` names that shop when it is the lowest price of all. The shops' names
are IsThereAnyDeal's, capitals included; the grid of `itad_shop_price` shows them.

### Tracking statuses and custom lists

`v_games` and `v_wishlist` show how you organized each app:

| Column                    | What it holds                                                                  |
| ------------------------- | ------------------------------------------------------------------------------ |
| `tracking_status`         | Its tracking status, such as `playing`                                         |
| `tracking_status_changed` | The day you last changed it, as `YYYY-MM-DD`, on your own clock                |
| `custom_lists`            | The custom lists it is in: a JSON array of their names, sorted, capitals first |

An app you didn't organize shows blanks. The columns come last in `v_wishlist`, and follow
`followed` in `v_games`. The tables behind them,
`tracking_status`, `tracked_app`, `custom_list` and `custom_list_app`, hold your own data:
nothing a sync fetches can rebuild them. [Tracking statuses and custom lists](tracking.md) says
how to set them.

### Library collections

In the library of the Steam client, you can group your games into **library collections**. In `v_games`,
`library_collections` holds the ones each app is in: a JSON array of their names, sorted, capitals first.
The preset *Owned* shows the column, and **Columns** shows it elsewhere. Its header filters by a collection as
that of `custom_lists` does by a list ([Header filters](web.md#header-filters)); to find the games in none, write
`library_collections IS NULL` in WHERE.

Every sync reads the collections again from the file that the Steam client keeps on this computer, signed in
or not ([Syncing](sync.md#steps)). So a change you make in Steam shows after the next sync, and one you make
on another computer once Steam has run on this one too. steam-manager never changes them.

- A **dynamic** collection doesn't show, nor does the one that Steam makes for EA Play: Steam fills them by a
  filter, and only the Steam client works out which games those are. A non-Steam game doesn't show either.
- *Favorites* and *Hidden* are collections too, named in the language that the Steam client had when you last
  changed them.
- An app in two collections of the same name shows the name twice.
- Without a sign-in, a profile doesn't know the library, so its *Owned* is empty. Filter `v_games` without a
  preset instead.

The table behind the column, `library_collection_app`, has a row for each app of a collection.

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
