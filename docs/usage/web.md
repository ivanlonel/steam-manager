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

and opens that address in your browser. `--port` chooses another port, from 0 to 65535 (0
lets the system choose), and `--no-browser` leaves the browser closed. While it runs, it changes
your tracking statuses and custom lists ([Organizing apps](#organizing-apps)), keeps each profile's
settings and keys ([A profile's page](#a-profiles-page)), runs the syncs you start from its
Sync page ([Syncing](#syncing)), exports to your cloud copies and imports from them
([Cloud copies](#cloud-copies)), and changes your lists on Steam once you agree
([Changing your lists on Steam](#changing-your-lists-on-steam)). A sync from the command line can run beside it
too, and what a sync loads shows when you reload the page. It also adds and removes profiles
([Profiles](#profiles)): with no profile yet, it starts on the page that adds the first. A
profile `steam-manager profile add` creates while it runs shows after a restart.

When the port is taken, as by another `steam-manager web`, it says so before opening anything:

```text
error: port 8765 is taken: choose another with --port
```

and when the system keeps the port from this program, as some do with the ports below 1024:

```text
error: port 80 is refused to this program: choose another with --port
```

## The grid

Each report and table opens in a grid: the reports across the top, and every table of the
database under **Tables**. A profile opens on `v_games`; with several profiles, the first page
lists them.

The grid shows each value as the report or table holds it: `price` in whole units, the
`*_in_cents` columns in cents, IsThereAnyDeal's amounts in its own units
([Reports](reports.md#isthereanydeals-prices)), dates as text. What you see is what
your SQL compares. The pager at the bottom turns the pages and chooses 25, 50, 100 (the first),
250, 500, 1000, 2500, 5000 or 10000 rows a page, or **All**: every row the filter keeps, on one
page, under the same 10-second limit. All is refused past 5 million values, its rows times its
shown columns: filter the rows or hide columns first. It counts the rows the filter keeps.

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

A column whose name holds a dot or a space goes in double quotes, as `v_wishlist`'s VR columns do:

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
- **Lists**: `genres`, `store_categories`, `custom_lists`, `wishlist_categories`, `library_collections`,
  `tags`, `applied_tags` and the three language lists of `v_games` offer the names the column holds.
  Choosing `Co-op` in `custom_lists` writes
  `EXISTS (SELECT 1 FROM json_each("custom_lists") WHERE value = 'Co-op')`. Each list is a JSON
  array, so `Action` in `genres` leaves out `Action RPG`.

Typed filters apply on Enter, or on leaving the box, never halfway through typing.

A comparison leaves out the rows without a value, as SQL does: a blank is neither equal nor
unequal to anything. `<> played` on `tracking_status` keeps the apps with another status, not
those with none. To keep those too, write `"tracking_status" IS NOT 'played'` in WHERE.

## Columns

**Columns**, above the grid, lists every column. A tick shows a column and no tick hides it, and
**Up** and **Down** move it; dragging a header moves it too. Each change is kept in the profile's
`settings.json`, under `columns`, and the grid opens with it next time; with a preset open, the
change stays in the page's address instead, until **Save** ([Presets](#presets)). Hiding every column
returns the grid to its default columns. The `package` and `app_info` tables hide `contents`, a long
text, until you show it. A page holds only the shown columns, so showing one reads the page again, which clears the
ticks and says so.

## Charts

**Chart**, beside the grid's menus, opens the grid's Chart page with its WHERE and ORDER BY boxes,
and draws the rows they keep. Choose a **Kind** and a column, **X**, then **Apply**:

- A **bar chart** groups the rows by X's value, one bar each. A list column, such as `genres` or
  `custom_lists`, counts each of its names, so a row counts once under each; a blank value or an
  empty list counts under `(blank)`. A flag shows `yes` and `no`. **Measure** counts the rows, or
  sums or averages a number column, **Y**, which is off for a count, leaving out the rows whose Y
  holds no number. The 50 largest bars show, largest first; a number X shows its first 50 values in
  order.
- A **histogram** counts a number column's values in about **Bins** bins (10, 20 or 50) of a round
  width, such as 5 or 0.2.
- A **line** measures a date column by year or month (**By**): every period from the first date to
  the last, an empty one as 0, or as a gap for an average. A date column holds text that begins
  as a date, such as `2011-04-19`, or a Unix time. A line spans at most 1,200 periods: a stray date, such as one in the
  year 1000, is refused with the first and last period and what to do, which is to chart by year
  or filter it out.
- A **scatter chart** places each row by two number columns, X across and Y up. It shows the first
  5,000 rows in the ORDER BY box's order, so the order chooses which show. Hovering a point names
  its row, and clicking it opens its app's page.

The caption under the chart says how many rows the filter keeps, how many it left out for having
no number or no date to place, and how many bars or points it didn't show. **Data**, under the
caption, holds the same figures as a table.

The page's address holds the whole chart: bookmark it, or send it to yourself, and it draws the
chart again from the database as it is then. **Grid** goes back to the grid with the same boxes.
A chart runs under the same guard and 10-second limit as a page, and its refusals show under the
form, such as `name isn't a number column: a histogram needs one`.

## Presets

A preset keeps what a page shows under a name, to open it again: a grid's WHERE, ORDER BY and
columns, a whole chart, or a ranking of the wishlist. Grids, charts and rankings keep theirs apart,
so a grid's preset and a chart's of the same name are two. The profile keeps them in
`settings.json` ([The settings file](profiles.md#the-settings-file)).

**Preset**, beside **Chart** above a grid, lists them: **No preset**, the presets that come with
steam-manager, then yours. A link opens one; its address ends in `?preset=` and the name, and a
bookmark of it opens the preset as it is then. `v_games` brings four:

| Preset   | The apps it keeps                                                         |
| -------- | ------------------------------------------------------------------------- |
| Owned    | The games the account owns, with their play times and library collections |
| Ignored  | The apps the account ignores, and why                                     |
| Followed | The apps the account follows                                              |
| Tracked  | The apps with a tracking status or on a custom list                       |

A preset opened fills the boxes and the columns. **Apply**, a header filter, a header click, and
showing, hiding or moving a column keep it open and mark it `(changed)`; nothing is saved until
**Save**, which puts what the page shows in the open preset. Type a name and **Save as** to save
the page under it, which asks before it replaces a preset of that name, whatever its case and
spaces. **Rename** gives the open preset the name typed, keeping what the page shows, changes
and all, and **Delete** deletes it, which leaves the page without a preset. It asks first, and names
the [cloud copies](#cloud-copies) that export the preset, since each needs another before its next
export. The presets that come with steam-manager can't be changed, renamed or deleted, only saved
under another name. **Save** says `apply the filter first` while a box holds something not applied yet.

A preset renamed or deleted meanwhile, such as in another tab, is said to be gone, with the names
of those there are. **Save**, **Rename** and **Delete** then change nothing, and a page whose
address names it opens from the rest of the address with no preset open, as **Apply** does. A column the preset
shows that the grid no longer has is left out, and the page says which; so is a column that its
WHERE or ORDER BY names in double quotes, which SQLite would otherwise read as text. Back to a page,
whether the browser kept it in memory or in its cache, asks the server for it again, so that its menu isn't older than
the presets.

The Chart page and the Ranking page have the same menu, and **Save as** there once a chart is
drawn or a ranking previewed. A field the address gives wins over the preset's. Without a preset,
the Ranking page opens with the last ranking you sent, as before, and **Send to Steam** makes the
one sent the last, whichever preset it came from.

`export`, `cloud add` ([Cloud copies](cloud.md)), `wishlist rank` and `wishlist category match`
([Steam writes](steam-writes.md)) take a preset by its name with `--preset`; saving, renaming and
deleting one happen here.

## Organizing apps

A grid whose rows name apps, by an `appid` column, has a column of boxes to tick and an
**Organize** menu. It sets or clears an app's tracking status, and adds apps to a custom list or
removes them ([Tracking statuses and custom lists](tracking.md)), for either:

- **Ticked rows**: tick a row's box, or press Space on it. Each tick adds its row to the others,
  and Shift+click on a box ticks or unticks every row from the last box clicked. Turning the page
  clears the ticks. The change is made at once.
- **Every row the filter keeps**: the rows WHERE keeps once applied, on every page. While the box
  holds a filter not applied yet, the menu says `apply the filter first` and does nothing. The server
  counts their apps and asks first, such as
  `Give the status playing to 12 apps, every one the filter keeps?`, and nothing changes until you
  agree.

**Name** offers the statuses, or the lists, there are. One nobody has yet is created on the way,
and the answer says so: `Gave wishlisted to 3 apps. Created the status wishlisted.` The
`tracking set` and `lists add` commands refuse such a name instead. A name loses the spaces around
it, and one holding a control character is refused. An app no sync has fetched yet is counted,
and the next sync fetches it. After a change, the grid shows its page again, with the new values.

While a sync loads what it fetched, it holds the profile's database. A change waits up to five
seconds for it, then changes nothing and says

```text
another program is writing this profile's files: try again once it ends
```

## Changing your lists on Steam

Signed in, the browser adds apps to the wishlist or removes them, sorts them into its categories,
follows or unfollows them, ignores them or stops, and applies tags to them or reports them, as the commands do
([Changing your lists on Steam](steam-writes.md)):

- **Steam**, beside **Sync** on a grid whose rows name apps, changes the **Ticked rows**, or **Every
  row the filter keeps**. To prune the wishlist, filter `v_wishlist` down to what should go, then
  remove every row the filter keeps.
- The same menu sorts wishlisted apps into Steam's
  [wishlist categories](steam-writes.md#wishlist-categories). **Put in a wishlist category** and
  **Take out of a wishlist category** take its **Name**. **Match a wishlist category to the filter**
  makes it hold exactly the rows the filter keeps, so it never takes ticked rows: the filter's other
  pages, and the rest of the category, would go unseen. A name the wishlist doesn't have creates the
  category, and the preview says so first, as Steam can't delete one.
- It changes [tags](steam-writes.md#tags) too: **Apply a tag**, **Withdraw a tag**, **Report a tag as wrong** and **Take back the
  report of a tag**. **Name** then offers the tags Steam lists and yours. One that neither has is applied only once you
  agree to the preview, which says that everyone may see it. For one of two tags that share a name, type the number the
  message gives. To clean up a tag you applied, filter `v_applied_tags` down to
  it and withdraw it from every row the filter keeps.
- The **Steam** section of an app's page says whether the app is on the wishlist, followed or ignored,
  and why, as the last sync left them, with a button for each change that would do something. For an
  app on the wishlist it also shows its categories, each with **Take out**, and a box to put it in
  another. Then come the tags you applied to it, each with **Withdraw**, and those you reported, each with **Take back**,
  with a box to apply a tag and one to report a tag the app shows. Both lists say `not read yet` until **Sync this
  app**, or a change of the app's tags, reads its store page.
- [Statuses and lists](#statuses-and-lists) renames the wishlist's categories and turns Steam's
  notifications about their apps on or off.

Each first shows the command's preview and asks; nothing reaches Steam until you agree. A run then
sends exactly the apps previewed, on the Sync page, which shows its parts and ends with the command's
summary. **Stop** there sends nothing more, but what was already sent stays changed:

```text
Stopped. v_steam_writes lists each app sent, and what became of it; the next sync brings the lists up to date.
```

A rename or a change of notifications names no app, so the write log doesn't have it. Stopped, it says to look at
the store's page instead:

```text
Stopped. Steam may have changed the category all the same: the store's page of the wishlist shows it. A sync of the wishlist that fetches fresh answers too brings it here.
```

The `v_steam_writes` grid shows the write log. To put back what a removal took off, tick its rows there
and add them to the wishlist: they come back unranked, dated that day.

### Ranking the wishlist

**Rank**, beside **Chart** on the `v_wishlist` grid, opens the Ranking page with the grid's order, to put
the wishlist in that order on Steam, as `wishlist rank` does
([Ranking the wishlist](steam-writes.md#ranking-the-wishlist)). It ranks every app, whatever the filter
keeps:

1. Write the **ORDER BY** and the ranks to keep, such as `1-20, 101-150`, then **Preview**. The boxes start
   with the last ranking you sent.
1. Read the table: every app with its new rank and its rank now.
1. **Send to Steam** sends that order, with no other question, and opens the Sync page, where the run ends
   with the command's summary. After a change in the boxes, it says `preview the order first` and sends nothing.

Once you have ranked, the page links to the order from before the last ranking. That shows the same table,
and **Send to Steam** puts the order back.

## An app's page

An appid in a grid, in `appid` or any column whose name ends in it, opens that app's page. It
shows the app's name, its header image and screenshots, which your browser loads from Steam's
image server, and links to its store page and to IsThereAnyDeal's best price when the database has
one. Below them comes everything the database holds about the app, a section for each table that
names it: one row as names and values, several as a table. A table naming apps in two columns,
such as `app_dlc`, gives a section for each, so a DLC's page shows the game that lists it. In
`app`, another app's row, such as a DLC naming this game as its parent, shows only its appid, name
and type: its own page has the rest. The
prices and discounts of the offers its store page sells, such as the game alone or a bundle,
follow too, and so do your licenses that hold the app and their packages
([Licenses](reports.md#licenses)): **JSON** unfolds all that Steam says of a package, and in
`app_info` all that it tells its own client about the app ([Sizes](reports.md#sizes)). Every appid on
the page links to that app's page too.

Under the links, **Organize** shows the app's tracking status and custom lists. It sets the status
or clears it, takes the app out of a list or adds it to one, at once. Its boxes offer the
statuses and the lists there are, and one nobody has yet is created on the way, as in a grid. The
page shows the change once it reloads.

## Bundles

In a sale the same apps are in many Steam bundles, and what a bundle costs you depends on what you
already have. **Bundles**, linked from every page, lists the ones that cost less than the apps you
care about in them would cost separately. It works from what the last sync brought, and asks no
source for anything.

Choose, then press **Show**. The address keeps your choices, so a bookmark brings them back:

- **Apps you care about**: the wishlist, one of its categories or a custom list. The number is how
  many of its apps you don't have.
- **Separately at**: where you would buy them otherwise. Steam always counts; tick other shops too,
  or **any shop**. They are the shops where [IsThereAnyDeal](itad.md) finds copies that activate on
  Steam, so there are none before a sync has fetched its prices.
- **You pay up to** and **Missing DLC up to**, in your currency, and **Name**, a part of the
  bundle's name or of one of those apps', show fewer bundles.

| Column              | What it holds                                                                          |
| ------------------- | -------------------------------------------------------------------------------------- |
| Bundle              | Its name, which opens its store page                                                   |
| You pay             | What it costs you, without what you already have                                       |
| Separately          | What the apps you care about in it cost without it, each where it is cheapest          |
| Saved               | The difference, and its share of what they cost separately                             |
| Apps you care about | Each one's price in the bundle, its price separately, and what it cost before          |
| Missing DLC         | What the [DLC you would still lack](reports.md#missing-dlc) costs, with the list of it |
| Other new apps      | How many apps it brings that you neither have nor asked for, with the list of them     |
| You have            | How many of its apps you have                                                          |
| Sale ends           | The day, in UTC, when a discount on what you would pay for ends                        |

The bundles that save you the most come first. Click a heading to sort by its column, and again to
turn the order round. Missing DLC reads `at least` when the database has no full entry of one of the
games, as that is what lists its DLC.

**Separately** counts a Steam package once, whatever it brings: an app that you would get with another
one's package adds nothing. The page gives the days of its prices, but not those of the missing DLC's:
a sync of [chosen apps](#syncing-chosen-apps) leaves their DLC's as they were.

What an app cost before reads `below its historical low, 26.00`, `24.98 in the last year` or
`historical low 3.69, in 2019-06`. These are IsThereAnyDeal's prices of a single copy at any shop,
whichever you tick. An app that the bundle's packages sell only together with others has none. When
IsThereAnyDeal's prices don't match Steam's, as in another currency, the page says so and does
without them.

Whether a bundle is worth its price is yours to judge: the page gives no score. What else it brings
costs you money, and never counts in its favour.

Some bundles don't show:

- Those that another one beats: it brings the same apps you care about for less, or more of them
  for no more, and leaves no dearer missing DLC. Of two alike, only one shows. Tick **Also those
  another beats** to see them all.
- Those the page can't judge. **Left out** counts them for each reason:
  - A new app in it has no price in your home store.
  - Steam sells it, or a package in it, only whole, and you have a part of that.
  - Its packages don't add up to Steam's price. Steam doesn't say which packages a bundle is made
    of, so the page works them out, and Steam's own price is the check.
  - One of its discounts has ended since its price was fetched. To read the prices again, tick
    `catalog`, `apps` and **Fetch fresh answers too** on the [Sync page](#syncing): a sync alone asks
    only for what is [stale](sync.md#what-is-stale), which takes a day for the account apps' prices
    and a week for the others'.
- Those after the first 500, in the order you chose.

What you have is what your library lists, and what the packages of your
[licenses](reports.md#licenses) hold, but for what your family shares, or a subscription or a trial
lends you. Until a signed-in sync has read both, the page says which one it lacks, and counts as
new what only that would tell. It also says how many of the apps you care about no sync has asked your
home store about, as in a new profile or after you change the home country: their bundles may be
missing until you sync.

## Statuses and lists

**Statuses and lists**, linked from every grid and app page, does what the `tracking` and `lists`
commands do to the sets themselves ([Tracking statuses and custom lists](tracking.md)):

- Each tracking status, in order, with how many apps have it. **Up** and **Down** move it one place,
  which only this page does. **Rename** renames it on its apps too. **Remove** removes it: when apps
  have it, first choose the status they move to, dated today.
- **Add a status** adds one after the others.
- Each custom list, with how many apps it holds. **Rename** keeps its apps. **Delete** asks first
  when it holds apps, such as `Delete the list Co-op and its 12 apps?`.
- **Create a list** creates an empty one.
- Each [wishlist category](steam-writes.md#wishlist-categories), with how many apps it holds. **Rename**
  renames it on Steam, and **Turn notifications on** or **off** switches Steam's notifications about
  its apps. Each asks first, then runs on the Sync page. Putting an app in a category is what creates
  one, from a grid or an app's page.

A name taken, or one holding a control character, is refused with the reason, and a busy database
gets the same answer as organizing apps.

## Cloud copies

**Cloud copies**, linked from every page, keeps copies of your tracking statuses and custom lists in
Notion or Google Sheets, as the `cloud` commands do ([Cloud copies](cloud.md)). First keep what
reaches them, a Notion token or a service account's key, on the [profile's page](#a-profiles-page).

**Add a cloud copy** takes a name, the platform, a link and a preset of `v_games`. The link is that of
the Notion page the copy goes under, or of the spreadsheet it goes in; for a copy made on another
computer, it is that of its database or its sheet ([Adding a copy](cloud.md#adding-a-copy)). Each copy
then shows where it is and when it was last exported, with what can be done with it:

- **Export** reads the copy, then shows what the export adds, changes, removes and overwrites there,
  as `cloud export` does ([Exporting](cloud.md#exporting)).
- **Import** shows which statuses and lists edited in the copy it brings back
  ([Importing](cloud.md#importing)).
- **Rename** gives the copy another name in steam-manager. Its database or its sheet keeps its title.
- **Change preset** gives it the preset chosen in the menu beside it, which counts from the next
  export. One deleted since reads `(gone)` there: choose another.
- **Remove** forgets the copy, after asking. Its database or its sheet stays where it is.

An export or an import changes nothing until you agree. Its preview shows under **The last run**,
above the copies, and says

```text
The preview is ready: nothing is sent or changed until you go ahead.
```

**Go ahead** then sends or brings in exactly what it shows, and **Cancel** drops it. The preview waits
in the server, so closing or reloading the page keeps it. It goes when another preview starts, when
the page changes a copy and when the server stops: in a tab that still shows it, **Go ahead** then
changes nothing and says `that preview is gone: export or import again`. An export's preview serves
for 15 minutes, as the command's does.

A preview, an export and an import run in the server, as a sync does, with the same **Stop**. An
export has a bar, which counts its requests. A preview shows `reading the copy`, which can take a
while when it holds thousands of apps. One of them runs at a time, whatever the profile, and a sync or
a Steam write can run beside it. A preview or an import that was stopped changed nothing. An export
that was stopped says

```text
Stopped. What was sent stays in the copy; export again to send the rest.
```

While one runs, the profile's copies stay as they are: adding or removing one, renaming it or giving it
another preset says

```text
an export or an import is running for 76561197960287930: wait for it to end, or stop it
```

One that ends with an error, such as a token Notion refuses, shows what the command says, with a link
to the profile's page. Ctrl-C on the server stops it and waits for it, as it does for a sync.

## A profile's page

**Profile**, linked from every page, shows the profile's folder and the lines
`steam-manager profile show` prints about its sign-in, IGDB, IsThereAnyDeal, Notion and Google Sheets
([Profiles](profiles.md)). It signs the profile in and out ([Signing in](#signing-in)). Below,
it changes what `profile add` set and keeps the keys:

- **Settings** holds the home country, the fallback countries, separated by commas or spaces, the
  language, and whether each sync asks Augmented Steam and IsThereAnyDeal. Under **Maximum ages**,
  each kind of answer takes how long it stays fresh as an ISO 8601 duration, such as `PT12H` for
  12 hours; an empty box takes the default, which it shows. **Save** checks every box as
  `profile add` checks its options, and when one is wrong saves nothing and names it:

  ```text
  home_country: Value error, a country is two letters, such as BR, not 'B'
  ```

  A new home country turns the reports to its prices and currency at once, empty until a sync
  has fetched them. While a sync loads, it gets the same answer as organizing apps and is not
  saved.

- **IGDB** keeps the profile's Twitch app ([IGDB's time to beat](igdb.md)): **Keep** asks Twitch to
  check the client ID and secret, as `igdb keep` does, then keeps them in the system's credential
  store. **Forget** forgets them, after asking.

- **IsThereAnyDeal** keeps the profile's key the same way ([IsThereAnyDeal's prices](itad.md)).
  While IsThereAnyDeal is off in the settings, keeping a key says

  ```text
  Kept the IsThereAnyDeal key. Turn IsThereAnyDeal on in the settings to have each sync ask for prices.
  ```

  and forgetting it while IsThereAnyDeal is on says to turn it off too, or each sync ends with an
  error asking for one.

- **Notion** keeps the token with which the profile's cloud copies reach Notion
  ([A token for Notion](cloud.md#a-token-for-notion)): **Keep** asks Notion to check it, keeps it in
  the same store and names the workspace it reaches. **Forget** forgets it, after asking; Notion goes
  on accepting it until you revoke it there.

- **Google Sheets** keeps a service account's key
  ([A service account for Google Sheets](cloud.md#a-service-account-for-google-sheets)). Choose the
  JSON file the Google Cloud console downloads. **Keep** has Google check the key, keeps it in the same
  store and nowhere else, and says which address to share each spreadsheet with: the file can be
  deleted then. Any other file is refused, saying which one to download. **Forget** forgets the key,
  after asking; Google goes on accepting it until you delete it in the console.

- **Remove** removes the profile as `steam-manager profile remove` does, after asking: it signs
  the profile out, forgets all that the system's credential store keeps for it, its keys and tokens
  included, and deletes its folder, archive, database, tracking statuses, custom lists and write log
  included. When another program holds one of its files, the profile is kept, served as before, still
  signed in and with its keys, and the page says what to close. Once removed, **Profiles** opens and
  says which folder went. Its cloud copies stay in Notion and Google Sheets. While the profile's sync,
  Steam write, export or import runs, it is refused: wait for the run to end, or stop it.

A key or secret goes to the credential store alone: no answer or page shows it once sent. A sync that runs meanwhile goes on with the keys and settings it
read when it started.

## Signing in

The **Sign-in** section of a profile's page signs it in as `steam-manager signin` does
([Signing in](signin.md)), and keeps the sign-in in the system's credential store:

- **Sign in with a QR code** ends the sign-in the profile has, then shows a code to scan with
  the Steam Mobile App (Steam Guard, then the QR icon) and approve. Steam renews the code every 20
  seconds or so, and the page shows each new one. Once approved, the page says
  `Signed in; the sign-in is kept in the system's credential store.`
- **Sign in with the password** takes the account name and password, then the Steam Guard code
  Steam asks for, from the email or the mobile app. When Steam also takes an approval in the app
  or by the email's link, **Approved instead** waits for it; when it takes only an approval, the
  page says where and waits, as it does once a code is sent: `Waiting for Steam to confirm the sign-in…`.
  The password box is emptied once sent, and a mistyped password keeps the sign-in the profile
  had.
- **Paste a token** takes the value of the `steamLoginSecure` cookie, as `signin --token` does
  ([By pasting a token](signin.md#by-pasting-a-token)). It lasts at most a day and isn't renewed.
- **Sign out** ends the sign-in at Steam and forgets it, after asking.
- **Cancel**, while a sign-in waits, stops it: the page stops asking Steam, and a sign-in can begin
  again once any request already on its way to Steam ends. That takes a moment, or up to a few
  minutes while Steam can't be reached. The sign-in the profile had stays, unless a QR code replaced it.
  An approval that comes as you click is ended at Steam; if that fails, the page says to remove
  steam-manager from the account's authorized devices. One that was being kept already stays, and the
  page then shows the profile signed in.

A new sign-in ends the one before, at the moment the command ends it. One that steam-manager 0.4.0
or earlier made is only forgotten: the page then says to remove it from the account's authorized
devices ([After an upgrade](signin.md#after-an-upgrade)). While the profile's sync runs, signing in
or out is refused: wait for the run to end, or stop it. While a sign-in, a sign-out or a removal is
on its way, a sync's start is refused the same way, and so is another of them, from a second tab
say: `the sign-in of 76561197960287930 is changing: try again in a moment`. A sync can still start
while the page waits for your approval: the wait then ends with
`a sync or a Steam write is running for 76561197960287930: wait for it to end, or stop it`, and you
sign in again once it ends.
While Steam can't be reached, the page goes on waiting for your approval, and a code that didn't
reach Steam can be sent again.
A refused key or token is emptied from its box.

## Profiles

**Profiles**, which each page's SteamID links, lists the profiles, each with its grid, home
country and Profile page, and adds one. With several profiles, or none, the server opens on it.
**Add a profile** takes the account as `profile add` does (its SteamID64, its profile URL, or
the name its custom URL ends in), the home country, the fallback countries, the language, and
whether each sync asks Augmented Steam and IsThereAnyDeal. **Add** checks the settings first,
then asks Steam who the account is, creates the profile and opens its page, served at once.
An account that has a profile already is refused, saying where it is.

## Syncing

**Sync**, linked from every page, runs what `steam-manager sync` and
`steam-manager catalog fetch --full` run ([Syncing](sync.md)):

- Tick the steps to run, or none for every one, and the options: **Fetch fresh answers too** is
  `--force`, **Exact review totals for every app with enough reviews** is `--catalog-reviews`, and
  **Ask Augmented Steam about every stale account app** is `--augmented-all`. **Start** starts it.
- **Fetch the whole catalog** fetches a full entry for every app the catalog lists, after asking,
  since it takes hours ([The whole catalog](sync.md#the-whole-catalog)). **Fetch fresh full entries
  too** is its `--force`.

While it runs, each part shows a bar and its count, as the command's do; a bar whose total isn't
known yet moves without filling, and shows no count before it has one. Once it ends, the page shows
what the command prints: the summary, then its errors and warnings, and, when one of them made it end
with code 1, a link to the profile's page, where the sign-in, keys and settings are ([A profile's page](#a-profiles-page)).
The sync renews the profile's sign-in and reads its keys as the command does; signing in is on the
profile's page ([Signing in](#signing-in)).

The sync runs in the server: closing or reloading the page leaves it running, and the Sync page
shows it again. One sync or Steam write runs at a time, whatever the profile: another profile's Sync page says
`A sync or a Steam write is running for 76561197960287930.` until it ends, and a second start says

```text
a sync or a Steam write is already running for 76561197960287930: wait for it to end, or stop it
```

**Stop** stops it as Ctrl-C stops the command: a load under way ends first, the button reads
**Stopping…** meanwhile, and the page says

```text
Stopped. What it fetched is archived; the next sync, or the next start of steam-manager web, loads it.
```

Ctrl-C on the server stops a running sync the same way, and waits for it, saying

```text
Stopping what runs for 76561197960287930: a load under way ends first
```

A second Ctrl-C ends the server at once, but the command still stops the sync and waits for it.

### Syncing chosen apps

A sync can ask about chosen apps alone, instead of the account's: Steam's full entry, app info, current
players, review totals and histogram for each, the tags you applied to it when signed in, and Augmented Steam, IsThereAnyDeal and IGDB when the
profile asks them. Each is asked again whatever its answer's age, and the apps a chosen one points
at, such as its DLC, aren't asked. IGDB then learns which apps you chose, even before the catalog is
listed ([IGDB](igdb.md)).

- **Sync this app**, on an app's page, syncs that app.

- **Sync**, beside **Organize** on a grid whose rows name apps, syncs the **Ticked rows**, or
  **Every row the filter keeps**. Before syncing a search, it counts the apps and asks, since each
  is asked about again:

  ```text
  Sync 2 apps, every one the filter keeps? It asks every source the profile uses about each again.
  ```

  A custom list's apps are such a search: filter `v_games` by the list under its `custom_lists`
  header, then sync every row the filter keeps.

Either opens the Sync page, which shows the run as it shows a sync.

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
- A value over 16 MiB is refused: `string or blob too big`. No column Steam fills comes near it.
- Anything else SQLite refuses shows its own message, such as `no such column: nope`.

The server answers only this computer. Another site's page can link to it, but can't have your
browser fetch from it, frame it, run its queries or organize your apps: the server refuses such a
request. Pages run no
script but the server's own, so text a store sent, such as a game's name, shows as text.
