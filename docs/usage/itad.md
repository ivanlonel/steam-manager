# IsThereAnyDeal's prices

[IsThereAnyDeal](https://isthereanydeal.com/) follows game prices at many shops, Steam among
them, and records each game's lowest. steam-manager can ask it, for each account app, the best
price now at any shop, the historical low with its shop and date, and the lowest prices of the
last year and three months, in the home country's currency, and show them beside Steam's own
price in the reports ([Reports](reports.md#isthereanydeals-prices)).

It is asked with your own **IsThereAnyDeal key**: the API key of an app you register with
IsThereAnyDeal, free, which steam-manager keeps for the profile.

## Registering an app

Sign in to IsThereAnyDeal, open <https://isthereanydeal.com/apps/my/>, register an app, and copy
its API key. steam-manager uses the key alone, not the OAuth credentials the page also gives. An
account whose email is verified may send 1,000 requests in five minutes, far more than a sync
sends.

## Keeping it

```text
steam-manager itad keep
```

asks for the key, which isn't shown as you type. It asks IsThereAnyDeal to check it, with one
request about Portal 2 and one for its prices, then keeps it in the system's credential store,
beside the profile's sign-in and never in the profile's folder:

```text
Kept the IsThereAnyDeal key for 76561197960287930. Set "itad": true in the profile's settings.json to have each sync ask for prices.
```

The second sentence shows only while the profile doesn't ask IsThereAnyDeal yet
([below](#turning-it-on)). Without a terminal, the key is the first line of standard input, so a
script can read it from a file only you can read:

```text
steam-manager itad keep < itad-key.txt
```

A key holding a character that isn't printable ASCII is refused before anything is asked, as one
read from a file saved as UTF-16 (as Windows PowerShell 5.1's `>` writes) or with a byte order
mark would be.

When IsThereAnyDeal refuses it, after a typo or because the key was made again since, nothing is
kept and the command exits 1:

```text
error: IsThereAnyDeal refused the API key (HTTP 403): nothing was kept
```

Keeping a key again replaces the one the profile had. Neither command prints the key.

The web interface's Profile page keeps and forgets the key too, and turns IsThereAnyDeal on and
off ([A profile's page](web.md#a-profiles-page)).

## Turning it on

Each request tells IsThereAnyDeal, under your key, which apps your account cares about, so a
profile asks only once you turn its `itad` setting on too. Turn it on when you add the profile:

```text
steam-manager profile add 76561197960287930 --country BR --itad
```

or later, by setting `"itad": true` in `settings.json` ([Profiles](profiles.md#the-settings-file)).
`steam-manager profile show` says `IsThereAnyDeal: on` once both are there, and otherwise which
one is missing. Turning the setting off again stops the step: the prices last loaded stay in the
reports and no longer change.

## What a sync asks

Each sync's `itad` step runs after `apps` and before `igdb` ([Syncing](sync.md#steps)), and asks
about every account app whose answer is older than a day
([Maximum ages](profiles.md#maximum-ages)), since prices change with each sale. It asks in the
home country, 200 apps at a time, at most two requests a second, three requests for each 200:

1. which IsThereAnyDeal game each appid is;
1. what each shop asks for the games now, and their lows of the last year and three months;
1. their historical lows, with the shop and the date.

IsThereAnyDeal gets the account apps' appids, the home country and the key, which travels in a
request header, never in an address. After a change of home country, every app's prices are
stale: the reports leave out those of the former country, and the next sync asks again.

When IsThereAnyDeal refuses the key, the step ends, the other steps run, and the summary ends
with:

```text
IsThereAnyDeal: the key was refused (HTTP 403); run steam-manager itad keep.
```

and the sync exits 1. With the setting on and no key the credential store can give, the step is
skipped, and the summary says why, also with code 1:

```text
IsThereAnyDeal: the profile has no IsThereAnyDeal key: run steam-manager itad keep.
```

The `IsThereAnyDeal:` line comes after the `IGDB:` line and before the `Sign-in:` line. Naming
the step, as in `steam-manager sync itad`, exits 1 before asking anything when the setting is off
or no key can be read. With the setting off, a plain `steam-manager sync` skips the step without
reading the credential store.

## The figures

The `itad_app` table holds one row for each account app IsThereAnyDeal knows, in the home
country's currency: the best deal now (its shop, price, regular price, cut and link), the
historical low (its price, regular price, cut, shop and date), and the lowest prices of the last
year and three months. The reports show them right after Steam's price, and
[Reports](reports.md#isthereanydeals-prices) explains their units. They are what IsThereAnyDeal
said when a sync last asked: a sale that began since shows after the next sync.

The `itad_shop_price` table holds what every shop asks for those apps: its price, regular price,
cut and link, and the lowest price recorded there. A filter can so look only at the shops you buy
from, as [the example in Reports](reports.md#isthereanydeals-prices) does. The web interface's
[Bundles page](web.md#bundles) compares Steam's bundles with buying the apps in them at the shops
you tick, and says what each app cost before.

Each link is IsThereAnyDeal's, kept as it sent it: it goes through IsThereAnyDeal's redirect and
carries a tag naming your IsThereAnyDeal app (`?app=…`). An export that holds links, of a report
or of a table, carries that tag too.

## Forgetting it

```text
steam-manager itad forget
```

forgets the key, and says whether one was kept. While the setting is on, it adds that each sync
exits 1 asking for a key until you set `"itad": false` too. The prices already loaded stay.
`steam-manager profile remove` forgets the key too.

## Terms

IsThereAnyDeal's API is free for personal use under the terms in its
[documentation](https://docs.isthereanydeal.com/), which ask an app to name IsThereAnyDeal as its
source and to change none of its data. The prices are IsThereAnyDeal's: steam-manager stores
them as sent, links included, and they stay on your computer. steam-manager isn't affiliated
with IsThereAnyDeal.
