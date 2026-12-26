# IGDB's time to beat

IGDB, the Internet Game Database, collects how long its users took to beat each game: to its
credits in a hurry, with some extras, and to 100%. steam-manager can ask IGDB which game each
app of your catalog is, and how long it takes, and show IGDB's figures beside HowLongToBeat's in
the reports ([Reports](reports.md#igdbs-time-to-beat)).

IGDB belongs to Twitch, and it is asked with your own **Twitch app**: one you register with
Twitch, free, whose client ID and secret steam-manager keeps for the profile.

## Registering a Twitch app

IGDB's own steps are at <https://api-docs.igdb.com/#account-creation>. In short:

1. Sign in to Twitch with an account that has two-factor authentication on: Twitch asks for it
   before you can register an app.
1. Open <https://dev.twitch.tv/console/apps/create>.
1. Name the app, set **OAuth Redirect URLs** to `http://localhost` (IGDB doesn't use it), pick a
   category, and set **Client Type** to **Confidential**. Create it.
1. Open the app with **Manage**, copy its **Client ID**, then click **New Secret** and copy the
   secret: Twitch shows it only once.

## Keeping it

```text
steam-manager igdb keep
```

asks for the client ID, shown as you type, then for the secret, which isn't. It asks Twitch to
check them, then keeps them in the system's credential store, beside the profile's sign-in and
never in the profile's folder:

```text
Kept the Twitch app for 76561197960287930: each sync asks IGDB about every app in the catalog.
```

Without a terminal, the client ID is the first line of standard input and the secret the second,
so a script can read them from a file only you can read:

```text
steam-manager igdb keep < twitch-app.txt
```

When Twitch refuses them, after a typo or because the secret was made again since, nothing is
kept and the command exits 1:

```text
error: Twitch refused the client ID and secret (HTTP 403): nothing was kept
```

Keeping a Twitch app again replaces the one the profile had. `steam-manager profile show` says
`IGDB: on` while the profile keeps one. Neither command prints the client ID or the secret.

The web interface's Profile page keeps and forgets the Twitch app too
([A profile's page](web.md#a-profiles-page)).

## What a sync asks

Each sync's `igdb` step runs after `apps` ([Syncing](sync.md#steps)) and asks IGDB about every
app in the catalog whose answer is older than 30 days ([Maximum ages](profiles.md#maximum-ages)):
the account apps, every app a listing named, the apps they point at, and those the packages of your
licenses hold. IGDB gets only appids, 250 to a request, at most four requests a second. The first sync
of a large catalog sends a few thousand requests; after that, the whole catalog goes stale together
once a month.

Until a sync has listed a store's catalog (the `catalog` step, which a plain
`steam-manager sync` runs before `igdb`), the step asks nothing: IGDB would get the account's
apps alone, and with them, through the client ID, which apps are yours. The summary then ends
`IGDB: the catalog isn't listed yet; run steam-manager sync catalog.`

A sync of chosen apps, which the browser starts, is the exception: it asks IGDB about the chosen
apps even before a catalog is listed, so IGDB, and Twitch, learn which apps you chose
([Syncing chosen apps](web.md#syncing-chosen-apps)).

First the step asks Twitch for a token, which the sync holds in memory alone and never keeps,
and ends once the step is done with it; a step with nothing stale asks for none. `igdb keep`
ends the token it checked the Twitch app with too. When Twitch refuses the Twitch app, the step ends, the
other steps run, and the summary ends with:

```text
IGDB: Twitch refused the client ID and secret (HTTP 403); run steam-manager igdb keep.
```

and the sync exits 1. Naming the step, as in `steam-manager sync igdb`, for a profile that keeps
no Twitch app exits 1 before asking anything. A plain `steam-manager sync` skips it.

## The figures

The `igdb_app` table holds one row for each app IGDB knows: the IGDB game the app is, its three
times in minutes, and how many submissions they average. When an appid names several games,
the one with the most submissions counts. The reports show them right after HowLongToBeat's
times ([Reports](reports.md#igdbs-time-to-beat)). IGDB knows many more games than it has times
for: of 252 apps sampled on 2026-12-09, 145 named a game and 8 had a time.

## Forgetting it

```text
steam-manager igdb forget
```

turns IGDB off for the profile: later syncs ask it nothing, and the figures already loaded stay.
`steam-manager profile remove` forgets the Twitch app too.

## Terms

IGDB's API is free under the Twitch Developer Services Agreement, which you accept when you
register the Twitch app. The figures are IGDB.com's, and stay on your computer.
