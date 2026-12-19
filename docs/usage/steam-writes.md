# Changing your lists on Steam

Signed in ([Signing in](signin.md)), steam-manager changes three of the account's lists on Steam: its
wishlist, the apps it follows and the apps it ignores. It also applies tags to apps. Each change is a **Steam write**.

```text
steam-manager wishlist add 620 https://store.steampowered.com/app/440/Team_Fortress_2/
steam-manager wishlist remove 620
steam-manager wishlist rank --by "wilson_score DESC" --keep 1-20
steam-manager wishlist category add Co-op 620 440
steam-manager wishlist category match "Best reviewed" --where "wilson_score >= 95"
steam-manager follow 620
steam-manager unfollow 620
steam-manager ignore 620                    # not interested
steam-manager ignore 620 --owned-elsewhere  # played on another platform
steam-manager unignore 620
steam-manager tag add Puzzle 620 400
steam-manager tag report Puzzle 440         # the tag is wrong there
```

Name an app by its appid, or paste its store page's address. `wishlist rank` takes none: it puts the whole
wishlist in a new order ([Ranking the wishlist](#ranking-the-wishlist)). The `wishlist category` commands sort it into
Steam's wishlist categories ([Wishlist categories](#wishlist-categories)), and the `tag` commands apply tags and
report them ([Tags](#tags)).

## The preview

Nothing reaches Steam until you agree. Each command first shows what it would change:

```text
Remove 2 apps from the wishlist:
  620 Portal 2, rank 12, added 2023-11-14, in Co-op
  400 Portal, unranked, added 2024-03-02
At the last sync, 1 app was already off the wishlist.
Steam forgets each one's rank, date and categories: added back, it comes unranked, dated that day.
Go ahead? [y/N]
```

It names the first ten apps and counts the rest. A script can't answer, so it confirms with `--yes`;
without it, a command whose input isn't a terminal shows the preview, sends nothing and exits 1.

The preview shows your lists as the last sync left them. When you changed one on Steam since, run
`steam-manager sync wishlist`, `followed` or `ignored` first: an app the database has in place already
isn't sent when no other app would change. Before a list's first sync there is nothing to preview,
so the command says which sync to run and exits 1. Tags need `steam-manager sync lookups`, which brings their names.

## What a write does

Once you agree, the command renews the sign-in, fetches the list from Steam again, and sends only
what still changes: an app a second, a ranking whole, in one request, or up to 256 apps of a category at a time. Then it fetches the list once more, so the reports show the
result, and says what became of the apps:

```text
Removed 2 apps from the wishlist.
1 app was already off the wishlist.
```

An app Steam refuses doesn't stop the others. The summary names it, with why:

- `no such app`, or `EResult` and Steam's number for another reason;
- `already on it` or `already off it`, for the wishlist, and `nothing changed`, for the followed apps: the
  app was already so. It can also mean that the change was made but Steam's answer was lost, so the
  second try found it made: the list fetched at the end shows which;
- `off the wishlist, or in too many categories`, for a wishlist category, or `off the wishlist` alone for an app
  to come out of one;
- `no tag in the answer` or `it took another tag`, for a tag: Steam's answer didn't confirm the one sent;
- the HTTP error of a request that failed.

When Steam stops answering, or refuses ten changes in a row, not counting apps it doesn't have or that were
already so, the apps left are counted as not sent: run the command again later. So are they when another program, such as a
sync, holds the database for more than a few seconds. If the list can't be fetched or read at the start,
nothing is sent. Ctrl-C sends nothing more; what was already sent stays changed, and the next sync
brings the lists up to date, however fresh they are.

The command exits 0 when every app that would change did and the database has the list as it is now,
and 1 otherwise.

## Ranking the wishlist

`wishlist rank` sorts the wishlist, shows the new ranks, and sends the order once you agree:

```text
steam-manager wishlist rank --by "wilson_score DESC" --keep 1-20,101-150
```

```text
Rank the wishlist by wilson_score DESC, keeping ranks 1-20,101-150.
As of the last sync, 212 of 340 apps change rank:
  21. 400 Portal, now 88
  22. 620 Portal 2, now 21
  ...and 210 more
5 others keep their rank but are renumbered, as Steam's numbers skip some or are missing.
The write log keeps the old order, which an undo puts back.
Go ahead? [y/N]
```

A **rank** is an app's place on the wishlist, from 1, as the store's page shows it. It is the column
`original_sort_order` of the report `v_wishlist`. Steam keeps a number of its own for each app, which can
skip some and is missing for an app never ranked. A ranking numbers the whole list from 1, as the store's
page does when you drag an app, so some apps are sent though they keep their rank.

`--by`
: The order, as an SQL ORDER BY over any columns of `v_wishlist`, such as `"final_price_in_cents, name"` or
`"hltb_story_minutes NULLS LAST"`. `DESC` puts the largest first. Blanks come first otherwise, and last with
`DESC`, unless `NULLS LAST` or `NULLS FIRST` says so. Apps the order leaves equal stay as they are among
themselves.

`--keep`
: The ranks whose apps stay where they are, as ranges and single ranks separated by commas. The other
apps fill the other ranks.

`--preset`
: A ranking saved under a name in the web interface, whatever the case: its order and its kept ranks, in place
of `--by` and `--keep`, which it refuses beside it, as it does `--undo`.

The profile keeps the last ranking you agreed to, in its [settings file](profiles.md#the-settings-file).
So after a sync brought new apps and scores, `steam-manager wishlist rank` alone ranks again the same way,
and an option given replaces only its own part: `--keep ""` keeps no rank. Windows PowerShell 5.1 drops an
empty argument, so write `--keep=` there.

The order sent is the one you saw. An app that left the wishlist since the last sync is skipped, and one
that joined it goes last. Steam answers for the whole order at once. If the list fetched at the end still
shows another rank for some apps, the summary counts them and the command exits 1.

A run cut off before it fetched the list again leaves the old order here. Until a sync brings the new one,
`wishlist rank` and its `--undo` refuse: they would read the kept ranks, and what to undo, off the old one.

## Wishlist categories

Steam sorts a wishlist into categories, such as *Co-op*, and an app can be in several. Signed in, a sync brings
them, `v_wishlist` lists each app's in `wishlist_categories`, and `v_wishlist_category_size` counts each one's apps.

```text
steam-manager wishlist category add Co-op 620 440
steam-manager wishlist category remove Co-op 440
steam-manager wishlist category match "Best reviewed" --where "wilson_score >= 95"
steam-manager wishlist category rename Co-op "Play together"
steam-manager wishlist category notify "Play together" on
```

Each shows what it would change and asks, as the others do. A category is found by its name, whatever the case
and the spaces.

`add` and `remove`
: Put apps in a category, or take them out of it. An app that isn't on the wishlist can't be in one: the preview
counts it and leaves it out. Taken out, an app stays on the wishlist.

`match`
: Makes the category hold exactly the apps a filter keeps: it puts in those that are missing and takes out
every other one. `--where` is an SQL condition over the columns of `v_wishlist`, as the web interface's WHERE
box takes, or `--preset` names a preset of the `v_wishlist` grid whose filter to take. Give the filter again,
or the preset, after the next sync to bring the category up to date.
One that keeps no app empties the category, and the preview says so.

`rename`
: Gives a category another name, which no other category may have.

`notify`
: Turns Steam's notifications about the category's apps `on` or `off`.

The preview of a match shows both halves:

```text
Put 2 apps in Best reviewed:
  620 Portal 2
  400 Portal
At the last sync, 41 apps were already in Best reviewed.
Take 1 app out of Best reviewed:
  440 Team Fortress 2
Go ahead? [y/N]
```

**Steam can't delete a category.** It can be renamed, and the store's page hides one that holds no app. So `add` and
`match` refuse a name the wishlist doesn't have, unless `--create` says to create it. Steam holds an app to 16
categories; it passes over one that is in as many already, and the summary names it.

When the request that creates a category fails, Steam may have created it all the same, and the summary says so. Send
the same command again: it uses the category if it is there.

If the wishlist fetched at the end doesn't show some apps in the category, or still shows them in one they were taken
out of, the summary counts them and the command exits 1.

The opposite command undoes `add` and `remove`, and the write log says which apps a match moved. It keeps no rename and no
change of notifications, which name no app: their preview shows what they replace.

## Tags

A **tag** is a word the store's users put on an app, such as *Puzzle*. An app's page shows the ones most of them
applied. The `tag` commands add your vote:

```text
steam-manager tag add Puzzle 620 400
steam-manager tag remove Puzzle 400
steam-manager tag report Puzzle 440
steam-manager tag unreport Puzzle 440
```

`add` and `remove`
: Apply a tag to apps, or withdraw one you applied.

`report` and `unreport`
: Tell Steam that a tag is wrong for apps, or take that back. An app known not to show the tag is left out, as the
store offers a report only on the tags it shows. Most apps you don't have, follow or wish for have no tags in the
database: they are sent all the same, and the preview counts them.

**Both are public votes**: Steam counts them in the tags everyone sees on the app, and the preview says so. You can
have applied a tag to an app or reported it there, not both, so one replaces the other: the preview and the summary
count those replaced.

A tag is found by its name, whatever the case and the spaces. A name Steam doesn't list is refused, as it may be
mistyped. `tag add --create` applies it all the same, which may add it for everyone to see. In some languages two of
Steam's tags share a name: the command then gives their numbers, and takes one in place of the name.

Steam has no list of the apps you tagged: each app's store page says it, about a second and a half a page. A sync
reads again only the pages of the apps known to have a tag of yours. So the preview counts the apps never read, and
the run goes a hundred apps at a time: it reads their pages, sends only what changes, then reads the changed ones
again, so that a run Steam refuses ends within minutes:

```text
Apply the tag Puzzle to 2 apps:
  620 Portal 2
  400 Portal, which you reported it on
1 of the apps to change was never read for your tags: the run reads each app's store page first, and sends only what changes. Where it finds your report of it, this replaces it.
On 1 of them this replaces your report of it.
A tag is a public vote: Steam counts it in the tags everyone sees on the app.
Go ahead? [y/N]
```

An app whose page can't be read isn't sent, and the others are. One without a store page of its own, such as one taken
off the store, can't be tagged. If a page read at the end doesn't show the change, the summary counts it and the
command exits 1.

A tag you applied or withdrew on the store's own page shows here only once the app's page is read again. So a command
can say that there is nothing to change when there is: sync the app from its page in the browser first
([An app's page](web.md#an-app-s-page)).

The report `v_applied_tags` lists the tags you applied and reported, for the apps read so far.

## The write log

The profile keeps a **write log**: a row for each app sent, written before it is, so a run cut off
halfway keeps what each removal lost, and each app's old rank. `v_steam_writes` shows it, newest first:

```text
steam-manager export v_steam_writes --output writes.csv
```

| Column       | What it holds                                                                                                                                                                                                                                                                                                                                |
| ------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `writeid`    | The row's number, in the order sent                                                                                                                                                                                                                                                                                                          |
| `written_at` | When it was sent, in UTC                                                                                                                                                                                                                                                                                                                     |
| `action`     | Such as `wishlist remove`                                                                                                                                                                                                                                                                                                                    |
| `appid`      | The app                                                                                                                                                                                                                                                                                                                                      |
| `name`       | Its name, blank until a sync fetches it                                                                                                                                                                                                                                                                                                      |
| `reason`     | Why it was to be ignored: `not interested` or `owned elsewhere`                                                                                                                                                                                                                                                                              |
| `rank`       | The rank a ranking gave it                                                                                                                                                                                                                                                                                                                   |
| `category`   | The wishlist category it was put in or taken out of                                                                                                                                                                                                                                                                                          |
| `tag`        | The tag applied to it, reported on it or withdrawn                                                                                                                                                                                                                                                                                           |
| `outcome`    | `done`, `failed:` and why, or `unanswered`                                                                                                                                                                                                                                                                                                   |
| `before`     | What the change lost, as JSON: a wishlist item's rank (`rank`), Steam's own number for it (`priority`, which can skip some, and is `null` for an unranked app), date and categories, or why the app was ignored; blank when it lost nothing. For a ranking, `priority` alone; for a tag that replaces a report or is replaced by one, `vote` |

An `unanswered` app was sent when the run was cut off, by Ctrl-C say, before its answer was logged:
Steam may have changed it or not, and the next sync shows which.

The log is your own data, as tracking statuses are: a sync or `rebuild` never changes it, and
`profile remove` deletes it with the profile.

## Undoing a write

The opposite command undoes a write: `follow` undoes `unfollow`, `unignore` undoes `ignore`, and `wishlist category remove`
undoes `wishlist category add`. `tag remove` undoes `tag add`, and `tag unreport` undoes `tag report`; when the log's
`before` has a `vote`, apply or report the tag again to bring that back. A
changed reason comes back by ignoring the app again for the one in `before`.

`wishlist rank --undo` puts back the order from before the last ranking, after the same preview, and is
logged as a ranking itself: undone twice, the ranking is back. It is for the order alone: an app that was
unranked stays last but gets a number, and the numbers Steam skipped close up. Apps added since stay by
the number they have, and removed ones stay off. The ranking the profile keeps isn't changed.

A wishlist removal comes back only in part. `wishlist add` puts the app back unranked and dated that
day: Steam keeps neither its rank, its date nor its categories. The log's `before` has them, to rank
and sort the app again on Steam.

[Commands](../reference/generated/commands.rst) lists every command and its options.
