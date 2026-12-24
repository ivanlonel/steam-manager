# Sheets knows a row by its place, checked against its app

A Notion row is a page with an id that stays its own whatever the user does to the database: an
export changes or archives a row by that id. A row of a Google spreadsheet has no such id. Its
only address is its place, row 7 of a sheet, and the user changes places at will: sorting the
sheet, inserting a row, deleting one. An export previews, waits for the user's answer, then writes
(the preview's plan is what runs, as part 2 ruled), and a friend sharing the spreadsheet can sort
it in between. A write to row 7 then lands on another app's row: its status would go to the wrong
app, and a removal would delete a row the user wanted.

steam-manager gives each row of a sheet a key made of its row number and a CRC32 of its `appid` and
`store_page` cells, the two that name its app: `7:1a2b3c4d`. A row that names no app, such as
one a friend added by typing a game's name, gets a CRC32 of all its cells instead, so that it is
never taken for a note under the data that moved up to its place. The preview's plan holds the
keys it read. Before each request that changes or removes rows, the run reads the sheet, works out
every row's key, and stops, writing nothing more, when a key of the request isn't there: the row
moved, or another row took its place. The user exports again, and the new preview reads the sheet
as it now is.

## Considered options

- **The row number alone.** Cheap, and it writes over the wrong app's row whenever the sheet moved.
- **The appid alone, looked up at write time.** It follows a row the user moved, but a sheet may
  hold one app twice, or a row naming its app only by its store page, and a row added in the sheet
  since the preview could be written over or removed by an export that never showed it.
- **A hidden column, or developer metadata, holding an id of steam-manager's.** It could follow a
  sorted row, but it is state the user can't see in a sheet the user owns: a row copied by hand
  would copy its id, and a column deleted by hand would lose every one.
- **Locking the sheet while the export runs** (a protected range). The friends it is shared with
  couldn't edit it meanwhile, and a run cut off would leave it locked.

The checksum costs a read of the sheet before each of those requests, which hold up to 1,000 rows
each, and never writes where the preview didn't look. Rows are changed first, then removed from the
bottom up, then added at the end, so that the run's own writes move no row it has still to write.

## Consequences

- Sorting, inserting or deleting rows while an export runs stops it, and the guide says not to.
  Editing a cell doesn't: only `appid` and `store_page` make the key, and the export sends only the
  cells that change.
- A sort that falls between that read and its write isn't seen: a window of about a second, or as
  long as the retries when the answer to a change is lost and the change is sent again.
- A row naming no app whose cells change while the export runs stops it too, even in the user's
  own columns, which is safer than deleting it with the cells it now holds.
- Two rows of the same app, at the same places, keep the same keys whatever their other cells hold,
  so a run can't tell a swap of two rows of one app; both name that app, and either one is right.
- A CRC32 is no defence against a user forging a collision, and needn't be: the user owns the sheet.
