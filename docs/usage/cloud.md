# Cloud copies

A **cloud copy** keeps your tracking statuses and custom lists in a Notion database: a backup off
the computer, a way to see and edit them from a phone or another computer, and a way to share them.
A preset of `v_games` drives it ([Presets](web.md)): its filter picks the apps, and its columns the
data shown beside their statuses and lists. A profile can keep several, such as one of the whole
library and one of the wishlist for friends.

Nothing is automatic, and `sync` never touches a copy: it changes only when you export to it, and
your statuses and lists only when you import from it, each after a preview.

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

## Keeping it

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
one is kept ([Profiles](profiles.md)).

## Adding a copy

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
name. A name finds one copy whatever its case, and a database holds one copy.

On another computer, give the link of the database instead. steam-manager takes it only if it is a
copy steam-manager made, with the columns every copy has, and the next export reads it first:

```text
Added the cloud copy Games, whose database in Notion the next export reads first.
```

## What a copy holds

Every copy has the columns `appid`, `name`, `tracking_status`, `tracking_status_changed`,
`custom_lists` and `store_page`, a link to the app's store page; then the preset's columns, by the
names the report gives them, or the grid's default ones when the preset names none. These are the
**managed columns**, which steam-manager writes. A row's cover is the app's header image.

- The status is a select, and `custom_lists` a multi-select, as are the other lists of names, such
  as the tags and the languages. Notion takes 100 values in a row; past that they are cut, and the
  export counts the cut.
- Every status, in order, and every custom list, unused and empty ones included, are the options of
  those two columns, so that the copy holds them all.
- Notion refuses a name holding a comma, and takes two names that differ only in case for one, so
  an export refuses a status or a list named so, and says which.
- A copy holds at most 10,000 apps, as many as a query in Notion reads.

Columns you add in Notion are yours: steam-manager never reads them and never writes them. A
managed column you rename or retype stops the next export or import, which names it, since
steam-manager wouldn't know where to write or what to read. A column added to the preset appears in the copy at the next export,
and one taken out of it is removed there; Notion keeps it under *Deleted properties*.

## Exporting

```text
steam-manager cloud export Games
```

reads the copy first, then shows what the export does there:

```text
It adds 2 rows:
  400 Portal
  620 Portal 2
It changes 1 row:
  220 Half-Life 2: tracking_status
It overwrites 1 edit made in Notion that no import brought in:
  220 Half-Life 2: status playing becomes finished
Each row added is a block, and a Free Notion workspace holds a limited number of them unless the token is a personal access token; deleting a row gives none back.
Go ahead? [y/N]
```

It names the first ten rows of each kind and counts the rest. It also names the rows it would remove
that name no app steam-manager knows, such as a row you added in Notion, and a status or list made
in Notion that it would drop. An answer other than `y` sends nothing, and `--yes` skips the
question, as a script needs. When nothing changes, it says so and asks nothing:

```text
Nothing changes: 60 rows are as they should be.
```

Each export keeps an **export record** of what it sent: the status and lists of each app, and every
status and list.

Don't edit the copy while an export runs. The export sends what the preview showed, without reading
the copy again, and only the cells that change: an edit to another cell is kept, but one to a cell
the export changes is written over. Notion lets a token send 180 requests a minute; 60 rows took
about 30 seconds.

A row Notion refuses doesn't stop the export, and the summary names it; ten refused in a row stop
it. The block limit, a token Notion refuses, or a copy it no longer finds, such as one deleted or no
longer shared, stop it at once, with what to do:

```text
Added 12 rows.
The export stopped: the Notion workspace has reached its Free plan's block limit.
Export again to send the rest.
error: the Notion workspace has reached its Free plan's block limit: a personal access token isn't held to it: run steam-manager notion keep
```

An export that stops, or in which a row failed, ends with code 1. Every row Notion took is in the
export record, and the next export sends the rest. The statuses, lists and columns that go are
dropped only once every row is written, so that no row loses a status meanwhile.

## Importing

```text
steam-manager cloud import Games
```

reads the copy and shows which statuses and lists edited there it brings back:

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

- Only what changed in Notion since the last export or import comes in, as the export record tells. A
  status changed on both sides since then keeps the one steam-manager has, and the preview names
  the app. A status that changes is dated the day of the import.
- A row deleted in Notion clears nothing, and the next export puts it back.
- A row added in Notion brings its app in, named by its appid, in `appid`, or by its store page's
  link, in `store_page`. It only adds: its status, if it has one, and its lists, never clearing
  what the app has. A row with neither has nothing to bring in, and a row naming no app,
  or two, or rows of one app that disagree, are skipped; the preview names them. Apps no sync has
  fetched are counted, and the next sync fetches them, as with `tracking set`.
- A status or a list Notion offers that steam-manager lacks is created, a status going last.
  Nothing is renamed, reordered or deleted: a name renamed in Notion comes in as a new one, which
  its apps move to, and the old one stays, empty. A status or a list deleted here since the export
  isn't brought back, and the preview names each app Notion put in it since.
- A copy nothing was exported to from this profile, such as one added on another computer,
  replaces the statuses and lists of the apps it holds, as the preview's first line says. That
  import starts the export record, so `cloud list` shows it as the copy's last export.

An answer other than `y` changes nothing, and `--yes` skips the question. When nothing comes in, it
says so and asks nothing. The statuses, the lists and the export record change together, so an
import that fails changes nothing; and the profile is read again once you answer, so a status you
set meanwhile counts as a change made here. An export or import run in another terminal while you
answer stops the import, which says to import again: the copy as its preview read it would undo
what that one did. A copy whose first export hasn't run has no database yet, and nothing to
import.

## Listing and removing

```text
steam-manager cloud list
```

```text
Games: the preset My games, in Notion, last exported 2026-12-19 18:30:00 UTC
Wishlist: the preset Friends, in Notion, never exported
```

`steam-manager cloud remove Games` forgets the copy and its export record. Its database stays in
Notion, where you can delete it.
