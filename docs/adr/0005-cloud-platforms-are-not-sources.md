# Cloud platforms are not sources

A cloud copy holds two kinds of data: what the sources gave (Steam, Augmented Steam, IGDB,
IsThereAnyDeal), which only goes out, and the user's tracking statuses and custom lists, which an
import brings back. So Notion and Google Sheets are not sources: what they answer is never stored in
the raw archive (ADR 0002), and no loader turns it into rows. An export or import reads the copy,
compares it with the profile and with the export record, and keeps nothing of the answer itself.

## Considered options

- Treat each platform as one more source: its answers archived, a loader for them, and every field no
  model declares counted and reported. A rebuild would then replay statuses and lists edited in the
  cloud as if they were facts a source gave, undoing what the user changed since in steam-manager,
  and the data columns, which came from the sources in the first place, would come back as a second
  version of themselves. The user's own columns, which steam-manager never reads, would be archived
  and reported as unknown fields.
- Read only what an import applies, and forget the rest: chosen.

## Consequences

- Rule 4 of `CLAUDE.md` (report, don't drop) doesn't cover a cloud copy: its columns of the user's
  own are ignored, deliberately, and its managed columns are read for what an export or import needs.
- What steam-manager keeps of a cloud copy is the export record, in user tables: what the user
  sent, as the write log keeps what the user did on Steam (ADR 0004).
- A rebuild leaves the tracking statuses and custom lists as they are: they come back from the cloud
  only through an import the user previews and agrees to.
