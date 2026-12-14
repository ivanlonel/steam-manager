"""The lines that tell the user what a load, a sync or an import did, and what needs a look."""

from typing import TYPE_CHECKING, Final

from steam_manager.kaggle import GAMES_FILE

if TYPE_CHECKING:
    from steam_manager.kaggle import ImportReport
    from steam_manager.loader import LoadReport
    from steam_manager.sync import SyncReport

__all__ = ["HEALTHY", "SKIPPED_SHOWN", "import_summary", "load_summary", "sync_summary"]

HEALTHY: Final = "Nothing unknown, no mismatches."
"""The last line of a load that found nothing to look at."""
SKIPPED_SHOWN: Final = 10
"""How many of the lines an import skipped its summary names."""


def load_summary(report: LoadReport) -> list[str]:
    """
    Describe a load: the rows it wrote, then each thing in it worth a look.

    :param report: What the load did and found.
    :return: The lines: rows loaded; each unknown field, each mismatch that happened and each
        skipped answer; or, when there is none, :data:`HEALTHY`.
    """
    lines = [f"Unknown field {path}: {count}" for path, count in sorted(report.unknown.items())]
    lines += [
        f"Mismatch {name}: {count}" for name, count in sorted(report.mismatches.items()) if count
    ]
    lines += [
        f"Skipped {skipped.kind} {skipped.key} {skipped.country}: {skipped.reason}"
        for skipped in report.malformed
    ]
    rows = f"Loaded {report.loaded.total()} rows into {len(report.loaded)} tables."
    return [rows, *(lines or [HEALTHY])]


def sync_summary(report: SyncReport) -> list[str]:
    """
    Describe a sync: what it fetched, each failed request, each host that stopped, its loads.

    :param report: What the sync did and found.
    :return: The lines: answers fetched by kind; each failure, named by its endpoint; why each
        host that kept failing stopped; how many apps wait for Augmented Steam, when any does,
        and the pause its server asked for when that ended the step; then
        :func:`load_summary` of its loads.
    """
    kinds = ", ".join(f"{kind} {count}" for kind, count in sorted(report.fetched.items()))
    fetched = f"Fetched {report.fetched.total()} answers" + (f": {kinds}." if kinds else ".")
    failed = (f"Failed: {reason}" for reason in report.failed)
    stopped = (f"Stopped: {reason}" for reason in report.stopped)
    apps = "1 stale app waits" if report.waiting == 1 else f"{report.waiting} stale apps wait"
    paused = (
        f"; its server asked for a pause of {round(report.paused / 60)} min, longer than its hour"
        if report.paused
        else ""
    )
    which = " of these apps" if report.chosen else ""
    line = f"Augmented Steam: {apps} for the next sync{which}{paused}."
    waiting = [line] if report.waiting else []
    return [fetched, *failed, *stopped, *waiting, *load_summary(report.load)]


def import_summary(report: ImportReport) -> list[str]:
    """
    Describe an import: what it archived, the lines it skipped, then its load.

    :param report: What the import did and found.
    :return: The lines: the answers archived of those read, by kind and country; that the
        archive held the rest as new or newer; the review totals for apps the raw file lacks; up
        to :data:`SKIPPED_SHOWN` skipped lines, then how many more; that no exact totals came in
        without the table; then :func:`load_summary` of its load.
    """
    read = report.imported.total()
    kinds = ", ".join(f"{kind} {count}" for kind, count in sorted(report.imported.items()))
    lines = [f"Imported {report.archived} of {read} answers" + (f": {kinds}." if kinds else ".")]
    if report.archived < read:
        lines.append("The archive held answers as new or newer for the rest.")
    if report.nameless:
        totals = (
            "1 review total is" if report.nameless == 1 else f"{report.nameless} review totals are"
        )
        lines.append(
            f"{totals} for apps that no store item names: they show without a name until a "
            "sync fetches them."
        )
    lines += [f"Skipped {line}" for line in report.skipped[:SKIPPED_SHOWN]]
    if len(report.skipped) > SKIPPED_SHOWN:
        lines.append(f"...and {len(report.skipped) - SKIPPED_SHOWN} more skipped")
    if not report.csv:
        lines.append(f"No {GAMES_FILE}: no exact review totals imported.")
    return lines + load_summary(report.load)
