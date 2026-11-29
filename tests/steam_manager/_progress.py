"""A progress that records what it is told, for the tests of a sync or an import."""

from collections import Counter

__all__ = ["Recorder"]


class Recorder:
    """Keep what a sync or an import tells its progress: its events, and each part's sums."""

    def __init__(self) -> None:
        """Start with no event."""
        self.events: list[str] = []
        """Each event: ``begin <part>: <total>``, ``resize <n>``, ``advance <n>`` or ``end``."""
        self.totals: dict[str, int | None] = {}
        """Each part's last total."""
        self.done: Counter[str] = Counter()
        """Each part's advances, added up."""
        self._part = ""

    def begin(self, part: str, total: int | None) -> None:
        """
        Record a part beginning.

        :param part: Its name.
        :param total: Its total, or ``None``.
        """
        self.events.append(f"begin {part}: {total}")
        self._part = part
        self.totals[part] = total

    def resize(self, total: int) -> None:
        """
        Record the part's total, learned late.

        :param total: The total.
        """
        self.events.append(f"resize {total}")
        self.totals[self._part] = total

    def advance(self, done: int) -> None:
        """
        Record the part's progress.

        :param done: How much more is done.
        """
        self.events.append(f"advance {done}")
        self.done[self._part] += done

    def end(self) -> None:
        """Record the part ending."""
        self.events.append("end")
