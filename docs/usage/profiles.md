# Profiles and settings

A **profile** holds what steam-manager gathers about one Steam account: its settings, its
database and its **raw archive**. You can keep several, one per Steam account.

## Where profiles live

Profiles live in a data folder of their own, never beside the program:

| System  | Data folder                                                                   |
| ------- | ----------------------------------------------------------------------------- |
| Windows | `%LOCALAPPDATA%\steam-manager`, or `~\AppData\Local\steam-manager` without it |
| macOS   | `~/Library/Application Support/steam-manager`                                 |
| Linux   | `$XDG_DATA_HOME/steam-manager`, or `~/.local/share/steam-manager` without it  |

Set `STEAM_MANAGER_HOME` to use another folder. Each profile is a folder named by the account's
SteamID64, holding three files:

- `settings.json`: the profile's settings, described below.
- `steam.sqlite`: the database the reports and exports read.
- `archive.sqlite`: the raw archive, the latest answer to each request, from Steam, Augmented
  Steam or an import, as it was sent. The database is built from it, so `steam-manager rebuild` can fill the database again without asking Steam, all but your tracking statuses, custom lists and write log, which only the database holds. It grows
  to gigabytes with a full catalog.

`steam-manager profile show` prints a profile's folder, its settings, whether it asks IGDB and
IsThereAnyDeal, whether it keeps a Notion token and a Google service account's key, and whether it
is signed in. The IGDB line says `IGDB: on` while the profile keeps a Twitch app
([IGDB's time to beat](igdb.md)), `IGDB: off`, or `IGDB: unknown, <reason>` when the credential
store can't be read. The IsThereAnyDeal line says `IsThereAnyDeal: on` when the `itad` setting is
on and the profile keeps a key ([IsThereAnyDeal's prices](itad.md)), `IsThereAnyDeal: off`,
`IsThereAnyDeal: off, a key is kept`,
`IsThereAnyDeal: on, but no key is kept: run steam-manager itad keep`, or
`IsThereAnyDeal: unknown, <reason>`. The Notion line says `Notion: a token is kept`,
`Notion: no token is kept`, or `Notion: unknown, <reason>`. The Google Sheets line says
`Google Sheets: the key of <email> is kept`, naming the service account ([Cloud copies](cloud.md)),
`Google Sheets: no service account's key is kept`, or `Google Sheets: unknown, <reason>`. The last
line says `Signed in: until <date> UTC`, `Signed in: no`,
`Signed in: no, the pasted token expired at <date> UTC`,
`Signed in: no, an earlier version's sign-in is no longer used: sign in again`, or
`Signed in: unknown, <reason>` ([Signing in](signin.md)).

## Choosing a profile

With one profile, every command uses it. With several, name one with `--profile` and its
SteamID64:

```text
steam-manager sync --profile 76561197960287930
```

or set `STEAM_MANAGER_PROFILE` for the commands that follow. In PowerShell:

```text
$env:STEAM_MANAGER_PROFILE = "76561197960287930"
```

In a POSIX shell:

```text
export STEAM_MANAGER_PROFILE=76561197960287930
```

`--profile` wins over the variable. `steam-manager profile list` shows the profiles there are.

`steam-manager profile remove` deletes a profile's folder after asking. Since its archive can take
hours to fetch again, and its database holds your tracking statuses, custom lists
([Tracking statuses and custom lists](tracking.md)) and write log
([Changing your lists on Steam](steam-writes.md#the-write-log)), which nothing can fetch again, a
script must confirm with `--yes`: without a terminal to ask on, the command refuses. When another program holds one
of the profile's files, nothing changes and the command says what to close. Otherwise a
signed-in profile is signed out, its sign-in ended at Steam, and all that the system's credential
store keeps for the profile is forgotten, its keys and tokens included; when either fails, the
profile is kept and the command says why. The web interface adds and removes profiles too
([Profiles](web.md#profiles)).

## The settings file

`profile add` writes `settings.json`. Afterwards only a ranking of the wishlist changes it, by `wishlist rank` or the web interface's Ranking
page, to keep the ranking sent, the presets saved in the web interface, and the cloud copies, which the
`cloud` commands and the web interface's *Cloud copies* page change and each export updates: edit the rest on the profile's page in the web interface ([A profile's page](web.md#a-profiles-page)), or with any text editor,
and the next command reads it. A typical file:

```json
{
  "steamid": 76561197960287930,
  "home_country": "BR",
  "fallback_countries": ["US"],
  "language": "english",
  "max_ages": {"store_item": "P3D"},
  "augmented_steam": false,
  "itad": false
}
```

A mistake in it stops that profile's commands, with a line naming the file and each setting
that is wrong, or saying it isn't UTF-8 text (as Windows PowerShell 5.1's `>` writes UTF-16). The other profiles' commands still run, and `profile list` lists them before that
line.

`steamid`
: The account's SteamID64, which is also the profile folder's name. Leave it as it is: a file
naming another SteamID is refused, as is a profile folder copied or renamed under another name
(rename it back, or remove it). Edit the file as text: a tool that reads its numbers as floating
point, such as JavaScript's `JSON.parse` or jq 1.6, rounds the SteamID (76561197960287930
becomes 76561197960287940).

`home_country`
: The store whose prices the reports show. Two letters, as Steam's store writes them: `GB` for the
United Kingdom, not `UK`. A code Steam doesn't know isn't an error to Steam: its store simply
lists no app, and the sync warns about it.

`fallback_countries`
: The stores asked, in order, for the apps the earlier ones don't sell, so that every app gets
its store page. Their prices are kept in the database but never shown in the reports, which show
the home country's only. An empty list asks the home store alone.

`language`
: The language of the store's texts, as one of Steam's API language codes: `english`, `german`,
`french`, `italian`, `koreana`, `spanish`, `schinese`, `tchinese`, `russian`, `thai`,
`japanese`, `portuguese`, `polish`, `danish`, `dutch`, `finnish`, `norwegian`, `swedish`,
`hungarian`, `czech`, `romanian`, `turkish`, `brazilian`, `bulgarian`, `greek`, `arabic`,
`ukrainian`, `latam`, `vietnamese` or `indonesian`.

`max_ages`
: How old each kind of answer may grow before a sync fetches it again. Name only the kinds you
want to change; the others keep the defaults below, including new defaults a later release
brings.

`augmented_steam`
: Whether a sync asks Augmented Steam's server about the account apps
([below](#augmented-steam)). Off unless you turn it on.

`itad`
: Whether a sync asks IsThereAnyDeal for the account apps' prices, with the key the profile keeps
([IsThereAnyDeal's prices](itad.md)). Off unless you turn it on, as `profile add --itad` does.

`ranking`
: How the wishlist was last ranked, as `{"by": "wilson_score DESC", "keep": "1-20"}`: `wishlist rank`
and the Ranking page start from it ([Ranking the wishlist](steam-writes.md#ranking-the-wishlist)). Absent before the first.

`grid_presets`, `chart_presets` and `ranking_presets`
: The presets saved in the web interface ([Presets](web.md#presets)), by table or report and then by
name: a grid's as `{"where": "owned", "order": "name", "columns": ["appid", "name"]}`, a chart's with
the fields of its address, and a ranking's, under `v_wishlist`, as `ranking` has it. Each is absent
while it holds none, and the presets that come with steam-manager aren't in the file.

`cloud_copies`
: The cloud copies ([Cloud copies](cloud.md)), by name: each one's platform, the page or database it
is in, its preset, and the columns its last export wrote. The `cloud` commands and the web interface's
*Cloud copies* page change it, and each export keeps what it created. Absent while there is none.

## Maximum ages

Each age is an ISO 8601 duration: `PT30M` is 30 minutes, `PT12H` 12 hours, `P3D` 3 days.

| Kind                       | Default | What it is                                                 |
| -------------------------- | ------- | ---------------------------------------------------------- |
| `store_categories`         | `P7D`   | The store categories                                       |
| `tags`                     | `P7D`   | The store's tags                                           |
| `wishlist`                 | `PT1H`  | The wishlist                                               |
| `followed_apps`            | `PT1H`  | The apps the account follows                               |
| `owned_games`              | `PT1H`  | The library, signed in                                     |
| `last_played_times`        | `PT1H`  | When each app was first and last played, signed in         |
| `private_apps`             | `PT1H`  | The apps marked private, signed in                         |
| `store_userdata`           | `PT1H`  | The store's userdata, with the ignored apps, signed in     |
| `wishlist_categories`      | `PT1H`  | The wishlist's categories, signed in                       |
| `wishlist_item_categories` | `PT1H`  | A wishlisted app's categories, signed in                   |
| `games_with_notes`         | `PT1H`  | The games with notes, signed in                            |
| `achievement_progress`     | `P1D`   | An app's achievement progress, signed in                   |
| `game_notes`               | `P1D`   | A game's notes, signed in                                  |
| `applied_tags`             | `P7D`   | The tags you applied to an app, signed in                  |
| `package_info`             | `P7D`   | What a package you have a license of holds, signed in      |
| `app_info`                 | `P7D`   | What Steam tells its own client about an app               |
| `listing`                  | `P7D`   | The apps a country's store lists, with their light entries |
| `store_item`               | `P1D`   | An app's full entry                                        |
| `current_players`          | `P1D`   | An app's current player count                              |
| `app_reviews`              | `P7D`   | An app's exact review totals                               |
| `review_histogram`         | `P7D`   | An app's review history                                    |
| `augmented_app`            | `P14D`  | An app's figures from Augmented Steam                      |
| `igdb_app`                 | `P30D`  | An app's IGDB game and its time to beat                    |
| `itad_app`                 | `P1D`   | An app's prices from IsThereAnyDeal                        |
| `app_genres`               | `P30D`  | An app's genre names, asked only for a genre with none     |

The wishlist, the followed apps and the signed-in lists are one request each, so their hour
mostly means that a sync run again right after an interruption skips them. The licenses have no
maximum age, as they come whenever the sign-in is renewed ([Syncing](sync.md#signed-in)), nor have the
library collections, which every sync reads again.

## Augmented Steam

[Augmented Steam](https://augmentedsteam.com/) is a browser extension whose server, run by
IsThereAnyDeal, answers for any app: HowLongToBeat's times to beat it, the day's and all-time
peaks of players, Metacritic users' and OpenCritic's scores, and the Widescreen Gaming Forum's
grades. With `augmented_steam` on, each sync asks it about each account app whose answer is
stale, and the database keeps them in the `augmented_app` table. Signed in, the account apps
include the library and the ignored apps, private ones too: a profile that turned it on before
signing in asks about them from its first signed-in sync. They also include the apps you gave a
tracking status or put in a custom list.

It is off by default because each request tells that server one of your account apps' ids, from
your address. Turn it on when you add the profile:

```text
steam-manager profile add 76561197960287930 --country BR --augmented-steam
```

or later, by setting `"augmented_steam": true` in `settings.json`. The server allows 200
requests an hour; [Sync](sync.md#augmented-steams-hourly-limit) explains how a sync shares them.

[Commands](../reference/generated/commands.rst) lists every command and its options.
