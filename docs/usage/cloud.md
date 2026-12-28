# Cloud copies

A **cloud copy** keeps your tracking statuses and custom lists in a Notion database or in a sheet
of a Google spreadsheet: a backup off the computer, a way to see and edit them from a phone or
another computer, and a way to share them. A preset of `v_games` drives it ([Presets](web.md)): its
filter picks the apps, and its columns the data shown beside their statuses and lists. A profile
can keep several, such as one of the whole library in Notion and one of the wishlist in a
spreadsheet for friends.

Nothing is automatic, and `sync` never touches a copy: it changes only when you export to it, and
your statuses and lists only when you import from it, each after a preview.

This page gives the commands. The web interface does all of it too: its *Cloud copies* page adds,
exports, imports, renames and removes copies ([Cloud copies](web.md#cloud-copies)), and its Profile
page keeps the token and the key that reach them ([A profile's page](web.md#a-profiles-page)).

## A token for Notion

steam-manager reaches Notion with a **Notion token** of yours, of either kind:

- A **personal access token** acts as you, and reaches every page you can reach, with nothing to
  share. Create one on Notion's [tokens page](https://www.notion.so/developers/tokens) with
  **New token**; it expires after a year unless you choose otherwise. On the Free plan, only the
  workspace's owners may create one, unless they let other members.
- An **internal connection's token**, which Notion used to call an integration's, reaches only the
  pages you share with it. A workspace owner creates the connection on Notion's
  [Developer portal](https://app.notion.com/developers/connections), with **New connection** and
  the authentication method **API token**, and copies the token from its **Configuration** tab.

Choose the personal access token on the Free plan. Notion holds a Free workspace to a lifetime
limit of blocks: 1,000 with two or more members, 5,000 for a one-person workspace created since
2026-11-23. Each row of a cloud copy is a block, and deleting one gives none back. A connection's
writes count against that limit; a personal access token's don't. Choose a connection to keep
steam-manager away from the rest of the workspace, on a paid plan or for a small copy. (Notion's
documentation, read 2026-12-19.)

## Keeping the token

```text
steam-manager notion keep
```

asks for the token, which isn't shown as you type. Notion checks it, and it is kept in the system's
credential store, beside the profile's sign-in and never in the profile's folder:

```text
Kept the Notion token for 76561197960287930, which reaches the workspace Games.
```

Without a terminal, the token is the first line of standard input. `steam-manager notion forget`
forgets it; Notion goes on accepting it until you revoke it there. `profile show` says whether
one is kept ([Profiles](profiles.md)). In the browser, both are under **Notion** on the Profile page.

## A service account for Google Sheets

steam-manager reaches Google Sheets with a **service account**: an account of a Google Cloud
project of yours, which reaches only the spreadsheets shared with it. In the
[Google Cloud console](https://console.cloud.google.com/):

1. Create a project, or choose one of yours.
1. Enable the **Google Sheets API** in it: **APIs & Services**, then **Library**.
1. Create a service account: **IAM & Admin**, then **Service accounts**, then **Create service
   account**. It needs no role.
1. Open it, then **Keys**, **Add key**, **Create new key** and **JSON**: the browser downloads its
   key file.

## Keeping its key

```text
steam-manager google keep "C:\Users\me\Downloads\games-1a2b3c4d5e6f.json"
```

reads the key file, has Google check the key, and keeps it in the system's credential store, as
the Notion token is kept. It says whom to share the spreadsheets with:

```text
Kept the service account's key for 76561197960287930. Share each spreadsheet with steam-manager@games-482913.iam.gserviceaccount.com, as an editor.
```

Delete the downloaded file then: it opens every spreadsheet shared with the account. A file that
isn't a service account's JSON key, such as an OAuth client's or a P12 key, is refused, and nothing
is kept. `steam-manager google forget` forgets the key; Google goes on accepting it until you delete
it in the console, under the service account's **Keys**. `profile show` says whether one is kept,
and whose ([Profiles](profiles.md)). In the browser, both are under **Google Sheets** on the Profile
page, where you choose the key file.

## Adding a copy

### In Notion

Make a page in Notion for the copies to go under. With a connection's token, share it: open the
page's **•••** menu, then **Connections**, and add the connection. Then add the copy, with the
page's link as Notion copies it and the preset that picks its apps:

```text
steam-manager cloud add Games --notion "https://www.notion.so/Cloud-copies-1f2e…" --preset "My games"
```

```text
Added the cloud copy Games: its first export creates its database under the page.
```

Nothing is written to Notion yet. The database the first export creates is titled with the copy's
name.

On another computer, give the link of the database instead. steam-manager takes it only if it is a
copy steam-manager made, with the columns every copy has, and the next export reads it first:

```text
Added the cloud copy Games, whose database in Notion the next export reads first.
```

### In Google Sheets

Share the spreadsheet with the service account's email address, as an editor: **Share**, then the
address. Then add the copy, with the spreadsheet's link as the address bar shows it:

```text
steam-manager cloud add Games --sheets "https://docs.google.com/spreadsheets/d/1Abc…/edit#gid=0" --preset "My games"
```

```text
Added the cloud copy Games: its first export adds its sheet to the spreadsheet.
```

Nothing is written yet. The first export adds two sheets named after the copy: `Games`, the copy's,
and `Games lists`, which holds its statuses and lists. A spreadsheet that already has a sheet of
either name stops that export, which names it.

On another computer, open the copy's sheet and give its link, which names that sheet (`gid=` and a
number). steam-manager takes it only if it is a copy steam-manager made, with its sheet of names
beside it and the columns every copy has, and the next export reads it first:

```text
Added the cloud copy Games, whose sheet in Google Sheets the next export reads first.
```

A name finds one copy whatever its case, and a database or a sheet holds one copy.

In the browser, **Add a cloud copy**, at the end of the *Cloud copies* page, takes the same name, link
and preset.

## What a copy holds

Every copy has the columns `appid`, `name`, `tracking_status`, `tracking_status_changed`,
`custom_lists` and `store_page`, a link to the app's store page; then the preset's columns, by the
names the report gives them, or the grid's default ones when the preset names none. These are the
**managed columns**, which steam-manager writes. Every status, in order, and every custom list,
unused and empty ones included, go with them, so that the copy holds them all. A copy holds at most
10,000 apps.

In Notion:

- A row's cover is the app's header image.
- The status is a select, and `custom_lists` a multi-select, as are the other lists of names, such
  as the tags and the languages. Notion takes 100 values in a row; past that they are cut, and the
  export counts the cut.
- The statuses and lists are the options of those two columns.

In Google Sheets:

- The managed columns' names are in row 1, which is frozen. A row shows no image.
- The sheet of names holds the statuses in column A and the lists in column B. The status column
  offers the statuses in a dropdown, and `custom_lists` the lists, as chips, several to a cell.
  Both only warn of a name they don't offer, which an import brings in.
- The other lists of names, such as the tags, are text, the names joined by a comma and a space.
- Numbers go as numbers and flags as `TRUE` or `FALSE`; the rest as text, which is never read as a
  formula: a list named `=1+1` stays that name. A cell holds 50,000 characters; longer text is cut.
- A row whose managed cells are all empty isn't one of the copy's: a note or a total you type under
  the data, in your own columns, is never read, removed or imported.
- The rows are in your order, so sort them as you like. Rows an export adds go at the bottom, under
  the last row that holds anything.

A comma would split a name in a list, and Notion refuses an option holding one, so an export
refuses a status or a list named so, and says which; it refuses two names that differ only in case
too, which an import couldn't tell apart. In any other list, such as the library collections, a
comma in a name goes as a semicolon.

Columns you add are yours: steam-manager never reads them and never writes them. A managed column
you rename, or retype in Notion, stops the next export or import, which names it, since
steam-manager wouldn't know where to write or what to read. A column added to the preset appears in
the copy at the next export, at the right end of a sheet, and one taken out of it is removed there:
Notion keeps it under *Deleted properties*, and a sheet loses it with its cells.

The preset *Owned* shows the [library collections](reports.md#library-collections) of each game, *Hidden* among
them, so whoever you share a copy of it with sees which games you hid in Steam. To keep that to yourself, hide
the column in the grid, **Save as** a preset of your own, and give the copy that one
([Presets](web.md#presets)).

## Exporting

```text
steam-manager cloud export Games
```

reads the copy first, showing on standard error that it does, then shows what the export does there:

```text
It adds 2 rows:
  400 Portal
  620 Portal 2
It changes 1 row:
  220 Half-Life 2: tracking_status
It overwrites 1 edit made in the cloud copy that no import brought in:
  220 Half-Life 2: status playing becomes finished
Each row added is a block, and a Free Notion workspace holds a limited number of them unless the token is a personal access token; deleting a row gives none back.
Go ahead? [y/N]
```

It names the first ten rows of each kind and counts the rest. It also names the rows it would remove
that name no app steam-manager knows, such as a row you added in the copy, and a status or list
made in the copy that it would drop. The line about blocks is Notion's alone. An answer other than
`y` sends nothing, and `--yes` skips the question, as a script needs. When nothing changes, it says
so and asks nothing:

```text
Nothing changes: 60 rows are as they should be.
```

In the browser, **Export** shows the same preview, and **Go ahead** and **Cancel** answer it.

Answer within 15 minutes: after that the export sends nothing and says to export again, since it
would write over what you edited in the copy after the preview read it. It says so too when the copy
was changed, exported or imported elsewhere meanwhile, as in another terminal.

Each export keeps an **export record** of what it sent: the status and lists of each app, and every
status and list.

An export can run beside a sync. While the sync loads what it fetched, the export waits to record what
it sent, up to 10 minutes each time, shows `waiting for the database` meanwhile, and then goes on.

Don't edit the copy while an export runs. The export sends what the preview showed, without reading
the copy again, and only the cells that change: an edit to another cell is kept, but one to a cell
the export changes is written over. Notion lets a token send 180 requests a minute, a row each; 60
rows took about 30 seconds. Google Sheets takes 60 writes a minute, of up to 1,000 rows each.

In Google Sheets, don't sort, insert or delete rows while an export runs either: a row is known
there by its place. The export reads the sheet again before it writes, and stops, writing nothing
more, when a row is no longer where the preview found it:

```text
The export stopped: rows were added, deleted, moved or sorted in the sheet since the preview.
Export again to send the rest.
error: rows were added, deleted, moved or sorted in the sheet since the preview: export again
```

A request the platform refuses doesn't stop the export, and the summary names its rows, the first
ten of them; ten refused in a row stop it. What no request can get past stops it at once, with what
to do: in Notion the block limit, a token Notion refuses, or a copy it no longer finds, such as one
deleted or no longer shared; in Google Sheets a key Google refuses, a spreadsheet no longer shared
with the service account, the Google Sheets API turned off in its project, or a sheet of the copy
deleted:

```text
Added 12 rows.
The export stopped: the Notion workspace has reached its Free plan's block limit.
Export again to send the rest.
error: the Notion workspace has reached its Free plan's block limit: a personal access token isn't held to it: run steam-manager notion keep
```

An export that stops, or in which a row failed, ends with code 1, and the next export sends the rest.
Every row the platform took is in the export record, except perhaps those of the last request when you
stop the export, or when it gives up waiting for the database. Export again before you import then:
the import would take what those rows hold for edits made in the copy. The statuses, lists and columns
that go are dropped only once every row is written, so that no row loses a status meanwhile.

## Importing

```text
steam-manager cloud import Games
```

reads the copy, as an export does, and shows which statuses and lists edited there it brings back:

```text
It creates the status replaying.
It changes the status of 2 apps:
  400 Portal: none becomes backlog
  620 Portal 2: playing becomes replaying
It puts 1 app in lists:
  620 Portal 2: Co-op
It keeps the status of 1 app changed here too:
  220 Half-Life 2: played here, dropped in the cloud
It skips 1 row:
  Mystery: names no app
Go ahead? [y/N]
```

- Only what changed in the copy since the last export or import comes in, as the export record
  tells. A status changed on both sides since then keeps the one steam-manager has, and the preview
  names the app. A status that changes is dated the day of the import.
- A row deleted in the copy clears nothing, and the next export puts it back.
- A row added in the copy brings its app in, named by its appid, in `appid`, or by its store page's
  link, in `store_page`. It only adds: its status, if it has one, and its lists, never clearing
  what the app has. A row with neither has nothing to bring in, and a row naming no app,
  or two, or rows of one app that disagree, are skipped; the preview names them. Apps no sync has
  fetched are counted, and the next sync fetches them, as with `tracking set`.
- A status or a list the copy holds that steam-manager lacks is created, a status going last.
  Nothing is renamed, reordered or deleted: a name renamed in the copy comes in as a new one, which
  its apps move to, and the old one stays, empty. A status or a list deleted here since the export
  isn't brought back, and the preview names each app the copy put in it since.
- A copy nothing was exported to from this profile, such as one added on another computer,
  replaces the statuses and lists of the apps it holds, as the preview's first line says. That
  import starts the export record, so `cloud list` shows it as the copy's last export.

In the browser, **Import** shows the same preview, and **Go ahead** and **Cancel** answer it.

An answer other than `y` changes nothing, and `--yes` skips the question. When nothing comes in, it
says so and asks nothing. The statuses, the lists and the export record change together, so an
import that fails changes nothing; and the profile is read again once you answer, so a status you
set meanwhile counts as a change made here. An export or import run elsewhere while you answer, as in
another terminal, or a change of the copy, stops the import, which says to import again: the copy as
its preview read it would undo what that one did. A copy whose first export hasn't run has no
database or sheet yet, and nothing to import.

## Listing, changing and removing

```text
steam-manager cloud list
```

```text
Games: the preset My games, in Notion, last exported 2026-12-19 18:30:00 UTC
Wishlist: the preset Friends, in Google Sheets, never exported
```

```text
steam-manager cloud rename Games Library
```

```text
Renamed the cloud copy Games to Library. Its database in Notion keeps its title.
```

gives a copy another name in steam-manager, and keeps its export record. Nothing is sent, so the
database or the sheet keeps its title. Rename it there too if you like: in a spreadsheet, name both
sheets, `Library` and `Library lists`, or `cloud add` on another computer won't take the copy.

```text
steam-manager cloud preset Library Wishlist
```

```text
The cloud copy Library takes its apps and columns from the preset Wishlist now: the next export changes it.
```

gives it another preset. Nothing is sent then either: the next export's preview shows the apps and the
columns that come and go.

`steam-manager cloud remove Games` forgets the copy and its export record. Its database or sheet
stays where it is, for you to delete.

In the browser, the *Cloud copies* page lists the copies, each with **Rename**, **Change preset** and
**Remove**.
