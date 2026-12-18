# Tracking statuses and custom lists

Beside what it fetches from Steam, steam-manager keeps your own organization of your apps: a
**tracking status** for an app, and **custom lists** of apps. Only your profile's database holds
them: a sync never changes them, `rebuild` keeps them, and `profile remove` deletes them with
the profile. The web interface gives them to a grid's rows too, ticked or every row a filter keeps
([Organizing apps](web.md#organizing-apps)).

## Tracking statuses

An app has one tracking status or none. A profile starts with five: backlog, playing, played,
dropped and on-hold.

```text
steam-manager tracking set playing 620 https://store.steampowered.com/app/440/Team_Fortress_2/
steam-manager tracking clear 440
steam-manager tracking show            # every tracked app, by status
steam-manager tracking show playing    # the apps with one status
```

Each app keeps the day you last changed its status, on your computer's clock. Setting the status
an app has already keeps its day.

Customize the statuses:

```text
steam-manager tracking statuses                     # in order, with how many apps have each
steam-manager tracking add-status finished          # goes last
steam-manager tracking rename-status on-hold paused
steam-manager tracking remove-status paused --to dropped
```

A status that apps have is removed only with `--to`, which first moves them to another status,
dated today. The web interface's [Statuses and lists](web.md#statuses-and-lists) page does all
this too, and also moves a status up or down.

## Custom lists

A custom list is a named set of apps, and an app can be in many. A list stays, even empty, until
you delete it.

```text
steam-manager lists create Co-op
steam-manager lists add Co-op 620 440
steam-manager lists remove Co-op 440
steam-manager lists show               # every list, with its size
steam-manager lists show Co-op         # its apps
steam-manager lists rename Co-op "Couch co-op"
steam-manager lists delete "Couch co-op"
```

Deleting a list that holds apps asks first; a script confirms with `--yes`.

## Naming apps

Name an app by its appid, or paste its store page's address. The names of statuses and lists
match exactly, capitals included.

An app the database doesn't know yet is fine: the command says so, and the next sync fetches it,
since an app with a tracking status or in a custom list is one of the **account apps**
([Syncing](sync.md)). With Augmented Steam turned on, the sync asks that server about it too
([Profiles](profiles.md#augmented-steam)).

## Editing many apps in a spreadsheet

The *Tracked* preset of `v_games` keeps every app with a status or in a list, with its name and
store data ([Reports](reports.md)). Export it, edit it in a spreadsheet, and import it back:

```text
steam-manager export v_games --preset Tracked --output tracked.csv
steam-manager tracking import tracked.csv
steam-manager lists import tracked.csv
```

- `tracking import` reads the columns `appid` and `tracking_status`; an empty
  `tracking_status` means no status.
- `lists import` reads `appid` and `custom_lists`, a JSON array of list names such as
  `["Co-op","Favorites"]`, or `custom_list`, one list per row, as an export of
  `custom_list_app` has it.
- Other columns are ignored, and `appid` may hold a store page's address too.
- Save the file as *CSV UTF-8*. Commas, semicolons and tabs all work.

In Excel, open the export through *Data*, *From Text/CSV*, with the file origin *65001: Unicode
(UTF-8)* and the comma as delimiter. Opened by a double-click, the file is read in Windows' older
encoding: an accented name such as `Coleção` turns into `ColeÃ§Ã£o`, and importing the file
saved back would create that name and move every app to it. Where Excel separates with
semicolons, a double-click also puts each line in one cell; the import then refuses the file.

A CSV export keeps every name as it is, since an import reads the file back. A spreadsheet that
opens it by a double-click can take a cell starting with `=`, `+`, `-` or `@` for a formula,
and run it: app names come from Steam, and a list's name from whoever made the file. To only read the apps, an
XLSX export (`--output tracked.xlsx`) keeps every such cell as text.

An import replaces everything: an app the file leaves out loses its status, and a list the file
leaves out is emptied, though kept. Before it changes anything, it says what it would add, change
and clear, and which statuses or lists it would create, and asks; a script confirms with
`--yes`. A file with a bad row changes nothing: the error names each bad line. An import dates
what it adds or changes today, whatever dates the file holds.

## Backing up

```text
steam-manager export tracked_app --output tracked_app.csv
steam-manager export custom_list_app --output custom_list_app.csv
```

`tracking import tracked_app.csv` and `lists import custom_list_app.csv` restore them, all but
the days the statuses changed. A list that holds no app, and a status no app has, aren't in
these files: `export custom_list` and `export tracking_status` list them.
