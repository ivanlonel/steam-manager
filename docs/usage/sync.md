# Syncing

A **sync** fetches what is stale, archives each answer as it arrives, and loads it into the
database. It can be left alone, stopped and run again.

## Steps

A sync runs these steps, always in this order, loading what each one fetched before the next:

`lookups`
: The store's tags and store categories.

`wishlist`, `followed`
: The account's wishlist and the apps it follows. Signed in ([Signing in](signin.md)), the
wishlist step reads a private profile's wishlist too, and also the wishlist's categories.

`ignored`
: Signed in only: the apps the account ignores in the store, and why.

`library`
: Signed in only: the library with its play times, the apps marked private and the games with
notes; then each owned app's achievement progress and each game's notes.

`applied-tags`
: Signed in only: the tags you applied to apps in the store, or reported as wrong there. Steam has
no list of them, so this step reads the store page of each app known to have one, about a second and a half
a page. It learns of an app when you [sync that app](web.md#syncing-chosen-apps).

`licenses`
: Signed in only: which apps each package you have a **license** of holds, so that the database says
when and how you got each app. Steam sends the licenses themselves whenever the sign-in is renewed
([below](#signed-in)). This step asks about their packages without signing in, 255 at a time: about 30
requests for an account with 7,000. A package that Steam tells nothing of keeps what it told before, and
the next sync asks about it again.

`collections`
: Your **library collections**, the groups you put games into in the library of the Steam client. The
client keeps them in a file on this computer. Every profile has this step, as it reads that file and asks
Steam nothing. A change you make in Steam shows after the next sync. Where the account never signed in
to Steam, what an earlier sync read stays.

The wishlist's, the followed, the library's and the ignored apps, and those you gave a tracking
status or put in a custom list, are the **account apps**. Being in a library collection doesn't make an
app one of them.

`app-info`
: What Steam tells its own client about each account app, and each app of your licenses: how large it
is, how it starts, where its saves are. Every profile has this step, as it asks without signing in,
255 apps at a time: about a minute and a half for 15,000. An app that Steam tells nothing of keeps what
it told before, and the next sync asks about it again.

`augmented`
: Augmented Steam's figures for the account apps, private ones included, when the profile turned
it on ([Profiles](profiles.md#augmented-steam)). It runs alongside the steps after it.

`catalog`
: The apps each of the profile's stores lists, with a **light entry** for each.

`apps`
: A **full entry** for each account app and for the apps it points at (its DLC, the DLC it
requires, demos, base game, soundtrack and the like), asked from the home store first and then from each fallback store for
the apps the earlier ones don't sell. Then the account apps' current players, and the names of
genres the store hasn't named yet.

`itad`
: IsThereAnyDeal's prices for the account apps, in the home country, when the profile turned it on
and keeps a key ([IsThereAnyDeal's prices](itad.md)).

`igdb`
: IGDB's game and time to beat for every app in the catalog, when the profile keeps a Twitch app
([IGDB's time to beat](igdb.md)).

`reviews`
: Exact positive and negative review totals for the account apps with more than 100 reviews, the
most reviewed first, then the account apps' review history. Up to 100 reviews, the store's own
figures give the totals exactly already.

`steam-manager sync` runs every step, the signed-in ones only when the profile is signed in,
`itad` only when it turned IsThereAnyDeal on, and `igdb` only when it keeps a Twitch app.
Name steps to run only those, still in their order:

```text
steam-manager sync wishlist apps
```

## Signed in

The first signed-in sync takes much longer than the ones before it: the library's and the ignored
apps are account apps too, so it asks their players and full entries, about 6,000 more apps for
a large library.

A sync that runs `wishlist`, `ignored`, `library`, `applied-tags` or `licenses` first renews the
profile's sign-in: it logs on to Steam for a token that reads the account for a day, or takes the one
an earlier sync kept, once Steam says that it still serves. When the sign-in no longer works (it
expired, or was ended at Steam, or a pasted token's day is over, or an earlier version made it),
the steps that need none still run, and the summary ends with why:

```text
Sign-in: Steam no longer accepts this sign-in, which expired or was revoked; run steam-manager signin.
```

and the sync exits 1, so a scheduled sync shows it. The library and the ignored apps stay as the
last sync loaded them. When Steam doesn't answer the renewal at all, the summary names the request
that failed instead, or says why when Steam refuses for now, such as
`Steam refused the logon after too many attempts (EResult 84)`, and the sync also exits 1; the next
sync tries again. A credential store that failed is named the same way, without the advice to sign
in. If it failed to keep a sign-in Steam had just extended, the summary says whether that sign-in
was ended at Steam: sign in again once the store works.

When Steam has locked the account, the steps that need no sign-in still run, the sync exits 1, and
the summary ends:

```text
Sign-in: Steam has locked this account, as the Steam client explains.
```

The sign-in is kept, and the next sync tries again
([When Steam locks the account](signin.md#when-steam-locks-the-account)).

Each logon also brings the account's licenses, which a sync or a [Steam write](steam-writes.md)
archives at once. No request asks for them, not even with `--force`, so they are as recent as the last
renewal, about a day. While the token an earlier version got still serves, there may be none yet: the
`licenses` step then asks nothing, the sync still exits 0, and the summary says

```text
Licenses: Steam sends them when the sign-in is next renewed, within a day.
```

A pasted token logs nobody on, so the line is `Licenses: a pasted token brings none.`

Naming `ignored`, `library`, `applied-tags` or `licenses` for a profile that isn't signed in exits 1
before asking anything. On a system with no credential store, which can't keep a sign-in, the summary
ends `Sign-in: …` with the reason and the sync exits 0.

## What is stale

Each kind of answer has a maximum age ([Profiles](profiles.md#maximum-ages)). A sync asks again
only for answers older than that, so a second sync right after the first asks almost nothing.
`--force` fetches everything the steps need, however fresh. A sync also asks again for a list whose
last [Steam write](steam-writes.md) was cut off before it fetched the result.

`steam-manager status` shows what the archive holds: for each kind of answer and country, how
many, the newest one's time, and how many are stale. It counts every stale answer, including
some a sync won't need again, such as the full entry of an app no longer on your lists. A `-`
in the stale column marks a kind that has no maximum age: light entries, which go stale with their
listing, the licenses, which come when the sign-in is renewed, and the library collections, which
every sync reads again.

## Stopping and resuming

Press Ctrl-C to stop a sync. Every answer that arrived is in the archive; a sync, or any command
that opens the profile, loads what wasn't loaded yet. Running `steam-manager sync` again goes on
from what is still stale.

If you press Ctrl-C while the database is loading, the load finishes first, so the database never
holds half a load. Its bar says so, and a second Ctrl-C waits too.

## What it prints

Progress goes to standard error: on a terminal, a bar for each part with its count, if it counts
anything, and the time left; when the output goes to a file or another program, one plain line per
part as it ends, such as `wishlist: 1 of 1`.

Before the steps, a part named `opening` opens the profile, which loads what the archive holds
that the database doesn't. After an upgrade that changes the Steam tables, that is the whole archive, and
it takes minutes; its bar keeps moving until it ends. A first Ctrl-C waits for it to end, and a
second stops it: what it had loaded is loaded again by the next open.

The summary goes to standard output, here of `steam-manager sync lookups wishlist followed`; a
whole sync lists more kinds:

```text
Fetched 4 answers: followed_apps 1, store_categories 1, tags 1, wishlist 1.
Loaded 638 rows into 3 tables.
Nothing unknown, no mismatches.
```

It can also hold:

- `Failed: GET <endpoint> failed: <reason> after <n> attempts`: a request that still failed
  after its retries. Its part (one app, a batch of 100 apps, a listing) is skipped, and the
  next sync asks for it again.
- `Stopped: stopping requests to <host>: <reason> (<n> failed requests in a row)`: ten requests
  in a row failed on that host, three got no answer at all, or it asked for a longer pause than
  the retries allow, so the sync asked it nothing more. The steps that use other hosts still ran.
- `Failed: Steam refused the anonymous logon…`: Steam wouldn't answer the `licenses` or the
  `app-info` step for now, so that step asked nothing more. The steps after it still ran, and the next
  sync asks again.
- `Failed: cloud-storage-namespace-1.json: <reason>`: the file that holds the library collections
  couldn't be read, as while Steam writes it, or isn't of the shape that steam-manager knows. What an
  earlier sync read stays, and the next sync reads the file again.
- `Stopped: stopping IsThereAnyDeal's batches: 3 failed in a row`, or `IGDB's`, or `Steam's` for the
  `licenses` and `app-info` steps: three batches in a row failed, so the step asked about no more apps, or packages;
  each failed batch has its `Failed:` line. The steps after it still ran, and the next sync asks for
  those left again.
- `Stopped: stopping requests to every host: <reason> (<n> failed requests in a row)`: requests
  in a row to more than one host got no answer at all, so the network looks down, and the sync
  asked nothing more. Sync again once it is back.
- `Augmented Steam: N stale apps wait for the next sync.`: see
  [below](#augmented-steams-hourly-limit).
- `Unknown field <path>: <count>`: Steam sent a field that nothing in the database stores yet,
  and `Mismatch <name>: <count>`: a value that doesn't agree with the others. Neither is lost
  (the answer stays in the archive), but both are worth an
  [issue](https://github.com/ivanlonel/steam-manager/issues).
- `Skipped <kind> <key> <country>: <reason>`: an answer that can't be loaded, which the sync asks
  for again once it is stale.
- `Licenses: …`: none came yet, or none comes, which isn't a failure: see [above](#signed-in).
- `Library collections: found none of this account's in a Steam client on this computer.`: Steam isn't
  here, or this account never signed in to it, or has no library collection yet. This isn't a failure
  either, and what an earlier sync read stays.
- `IGDB: <reason>.`: Twitch refused the profile's Twitch app, so IGDB wasn't asked
  ([IGDB's time to beat](igdb.md#what-a-sync-asks)), or the credential store failed to give it;
  either exits 1. `IGDB: the catalog isn't listed yet; run steam-manager sync catalog.` says
  IGDB waits for a listing, and isn't a failure. It comes before the `Sign-in:` line.
- `IsThereAnyDeal: <reason>.`: IsThereAnyDeal refused the profile's key, or the profile turned
  IsThereAnyDeal on but keeps no key the credential store can give
  ([IsThereAnyDeal's prices](itad.md#what-a-sync-asks)); either exits 1. It comes after the
  `IGDB:` line and before the `Sign-in:` line.
- `Sign-in: <reason>…`: see [above](#signed-in).

A sync exits with code 0 when it ran to the end, even when some requests failed. It exits 1
when a host stopped, when the profile's sign-in no longer works or Steam has locked its account,
when Twitch refused its Twitch app or the credential store failed to give it, when IsThereAnyDeal
refused its key or a profile that turned IsThereAnyDeal on keeps none, and when it couldn't start:
a command line it can't read, no profile it can choose, a `settings.json` with a mistake,
`augmented` or `--augmented-all` asked of a profile that hasn't turned Augmented Steam on,
`ignored`, `library`, `applied-tags` or `licenses` asked of a profile that isn't signed in, `itad`
asked of a profile that hasn't turned IsThereAnyDeal on or keeps no key, or `igdb` asked of a profile
that keeps no Twitch app.

A store that lists no app at all is warned about after the sync: Steam answers a country code it
doesn't know, such as `UK` (the United Kingdom is `GB`), with an empty store rather than an error.

## Augmented Steam's hourly limit

Augmented Steam's server answers 200 requests an hour from one address, and the extension in
your browser spends the same 200. When it refuses twice in a row, the `augmented` step waits for
the hour to end while the other steps run, then asks again; once the rest of the sync has ended,
it stops waiting. While it waits, a line says until when:
`augmented: waiting for the server's hour, until 14:05 UTC`. If the server asks for a pause
much longer than its hour, the step ends at once. The apps it didn't reach are counted in the
summary:

```text
Augmented Steam: 2657 stale apps wait for the next sync.
```

When a pause that long ended the step, the line says so, and each sync until the pause ends asks
one app or two and stops:

```text
Augmented Steam: 2657 stale apps wait for the next sync; its server asked for a pause of 180 min, longer than its hour.
```

This isn't a failure: the sync still exits 0, and the next sync asks those apps, the ones never
asked first.

To ask every stale app in one run, however long it takes, use `--augmented-all`. It asks one app
every 18 seconds, so 200 fit in an hour, and the sync waits for all of them. Like the
`augmented` step, it needs `augmented_steam` on:

```text
steam-manager sync --augmented-all
```

## The whole catalog

By default only the account apps and the apps they point at get a full entry; every other app
in your stores has a light entry: its name, type, review summary and a few more fields. Two
commands give every app a full entry.

`catalog fetch --full` asks Steam for each app the stores list, so a sync must have listed the
catalog first. It takes hours, and stopped halfway, it goes on from what is still stale when
run again:

```text
steam-manager catalog fetch --full
```

`catalog import` takes minutes instead, from the output of the public
[steam-games](https://www.kaggle.com/code/ivanlonel/steam-games) Kaggle notebook. Download its
output files `steam_games_raw.jsonl.gz` (required) and `steam_games.csv` (optional, for exact
review totals) into one folder, then:

```text
steam-manager catalog import path/to/folder
```

Each imported answer is dated by the time the notebook began writing the file, before its
fetches, so it errs old. Where the database has both an imported answer and one your syncs
fetched, it shows the newer one. The summary says how many answers the archive took of those
read: importing the same files again takes none. Review totals for apps that no store item names show
without a name until a sync fetches them, and the summary counts them. A sync never counts
an imported answer as fresh: it fetches the account apps as usual, and `catalog fetch --full`
after an import fetches every app again, which takes hours. Prices are kept under the country
the notebook asked; the reports show only your home country's.

For exact review totals across the whole catalog, not only the account apps:

```text
steam-manager sync reviews --catalog-reviews
```

## Rebuilding and checking

`steam-manager rebuild` empties the database's Steam tables and loads the whole archive into them
again, asking Steam nothing. It prints what the load found, as a sync's summary does. Your
tracking statuses, custom lists and write log aren't Steam's, and a rebuild keeps them.

`steam-manager db check` runs SQLite's integrity and foreign-key checks on the database and exits
1 when either fails.

## What leaves your computer

Only requests: to `store.steampowered.com`, `api.steampowered.com` and `steamcommunity.com`; to the
client servers Steam lists, over an encrypted connection; when the profile turned
it on, to `api.augmentedsteam.com`; when it turned IsThereAnyDeal on and keeps a key, to
`api.isthereanydeal.com`; and when it keeps a Twitch app, to `id.twitch.tv` and `api.igdb.com`.
None carries a password (only `signin --password` sends one, encrypted by Steam's key), and no
cookie a server set is kept. The Twitch app's secret goes to Twitch's token request alone, in its
body; IGDB gets appids, the client ID and the token. IsThereAnyDeal gets the account apps' appids
and the home country, with the key in a header. Signed in, the sign-in's token goes to one client
server alone, with the name the account signs in with, hashes of the profile's machine ID, the cell
ID Steam last gave ([What is kept](signin.md#what-is-kept)), the kind of system, such as Windows 11,
and `steam-manager` as the computer's name. The request to `api.steampowered.com` for the list of
client servers carries the cell ID too. What packages hold, and app info, are asked over connections of
their own, which log on as Steam's anonymous user. They name neither the account nor the profile, but
what they ask about is the account's: its licenses' packages, each with the token its license brought,
their apps, and the account apps. The requests that
read the account carry the access token the client server answers, to Steam alone: the store's
userdata page in its login cookie, the others as a parameter. The profile's files stay in its folder; an export is written only where you ask.

[Commands](../reference/generated/commands.rst) lists every command and its options.
