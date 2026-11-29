"""The lines that tell the user what a load or a sync did, and whether anything needs a look."""

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from steam_manager.loader import LoadReport
    from steam_manager.sync import SyncReport

__all__ = ["HEALTHY", "load_summary", "sync_summary"]

HEALTHY: Final = "Nothing unknown, no mismatches."
"""The last line of a load that found nothing to look at."""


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
    Describe a sync: what it fetched, each request that failed, why it stopped, then its loads.

    :param report: What the sync did and found.
    :return: The lines: answers fetched by kind; each failure, named by its endpoint; the reason
        it stopped, when it did; then :func:`load_summary` of its loads.
    """
    kinds = ", ".join(f"{kind} {count}" for kind, count in sorted(report.fetched.items()))
    fetched = f"Fetched {report.fetched.total()} answers" + (f": {kinds}." if kinds else ".")
    lines = [fetched, *(f"Failed: {reason}" for reason in report.failed)]
    if report.stopped:
        lines.append(f"Stopped: {report.stopped}")
    return lines + load_summary(report.load)
