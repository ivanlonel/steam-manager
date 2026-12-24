"""A progress that records what it is told, for the tests of a sync or an import."""

from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["Recorder"]


class _RecordedPart:
    """A part whose events go to its recorder."""

    def __init__(self, recorder: Recorder, part: str) -> None:
        """
        Hold the recorder.

        :param recorder: Where the events go.
        :param part: The part's name.
        """
        self._recorder = recorder
        self._part = part

    def resize(self, total: int) -> None:
        """
        Record the part's total, learned late.

        :param total: The total.
        """
        self._recorder.events.append(f"resize {total}")
        self._recorder.totals[self._part] = total

    def advance(self, done: int) -> None:
        """
        Record the part's progress.

        :param done: How much more is done.
        """
        self._recorder.events.append(f"advance {done}")
        self._recorder.done[self._part] += done

    def fail(self) -> None:
        """Record the part failing."""
        self._recorder.events.append("fail")

    def end(self) -> None:
        """Record the part ending."""
        self._recorder.events.append("end")


class Recorder:
    """Keep what a sync or an import tells its progress: its events, and each part's sums."""

    def __init__(self, begun: Callable[[str], object] = lambda _part: None) -> None:
        """
        Start with no event.

        :param begun: Told each part's name as it begins.
        """
        self._begun = begun
        self.events: list[str] = []
        """
        Events: ``begin <part>: <total>``, ``resize <n>``, ``advance <n>``, ``fail``, ``end``.
        """
        self.totals: dict[str, int | None] = {}
        """Each part's last total."""
        self.done: Counter[str] = Counter()
        """Each part's advances, added up."""

    def begin(self, part: str, total: int | None) -> _RecordedPart:
        """
        Record a part beginning.

        :param part: Its name.
        :param total: Its total, or ``None``.
        :return: The part, which records its own events.
        """
        self.events.append(f"begin {part}: {total}")
        self.totals[part] = total
        self._begun(part)
        return _RecordedPart(self, part)
