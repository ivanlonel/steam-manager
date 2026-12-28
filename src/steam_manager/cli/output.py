"""How a command shows the parts of its run on standard error: bars, or plain lines on a pipe."""

from typing import IO, TYPE_CHECKING, Final, override

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeRemainingColumn,
)
from rich.progress import Progress as Bars
from rich.text import Text

from steam_manager.sync import Part, Progress

if TYPE_CHECKING:
    from rich.progress import Task

    from steam_manager.actions.context import Context

__all__ = ["PlainProgress", "RichProgress", "progress_for", "stderr_progress"]

_LOADING: Final = "loading (Ctrl-C waits for the load to finish)"
_OPENING: Final = "opening (Ctrl-C may wait for it to end; a second one stops it)"
"""
A sync's open runs on its event loop's thread, so a first Ctrl-C waits for it; a second stops
it, and the next open loads again what it had loaded.
"""


def _described(part: str) -> str:
    """
    Describe a part: what Ctrl-C does to a load or an open, which can't stop at once, is said.

    :param part: The part's name.
    :return: Its description.
    """
    return {"loading": _LOADING, "opening": _OPENING}.get(part, part)


class _Count(MofNCompleteColumn):
    """A bar's count, left out while a part without a total has counted nothing."""

    @override
    def render(self, task: Task) -> Text:
        """
        Draw the count.

        :param task: The bar's task.
        :return: The count, or nothing: a 0 would pass for what the part found.
        """
        return super().render(task) if task.fields["sized"] or task.completed else Text()


class _Bar(Part):
    """A part drawn as a bar of its progress's."""

    def __init__(self, bars: Bars, task: TaskID) -> None:
        """
        Hold the bar.

        :param bars: The bars it is drawn among.
        :param task: Its task among them.
        """
        self._bars = bars
        self._task = task
        self._failed = False

    @override
    def resize(self, total: int) -> None:
        """
        Set the bar's total.

        :param total: The total.
        """
        self._bars.update(self._task, total=total, sized=True)

    @override
    def advance(self, done: int) -> None:
        """
        Advance the bar.

        :param done: How much more is done.
        """
        self._bars.advance(self._task, done)

    @override
    def fail(self) -> None:
        """Mark the bar failed, which its description says when it ends."""
        self._failed = True

    @override
    def end(self) -> None:
        """Leave the bar as it ended, above the bars still open: finished, unless it failed."""
        bars = self._bars
        task = next(task for task in bars.tasks if task.id == self._task)
        # A part without a total, as a load, is whole once it ends: its count becomes its total.
        bars.update(
            self._task,
            total=task.completed if task.total is None else task.total,
            description=f"{task.description} (failed)" if self._failed else task.description,
            refresh=True,
        )
        if len(bars.task_ids) > 1:
            # Printed above the live display, which keeps only the open bars: a full sync's
            # twenty-odd bars would overflow the terminal.
            bars.console.print(bars.make_tasks_table([task]))
        else:
            bars.stop()
        bars.remove_task(self._task)


class RichProgress(Progress):
    """Draw each part as a bar with its count and time left, left on screen when it ends."""

    def __init__(self, console: Console) -> None:
        """
        Prepare the bars.

        :param console: The terminal to draw on.
        """
        remaining = TimeRemainingColumn()
        # Its half-second cache keeps a bar with nothing done at -:--:-- once it has ended.
        remaining.max_refresh = 0
        self._bars = Bars(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(),
            _Count(),
            remaining,
            console=console,
        )

    @override
    def begin(self, part: str, total: int | None) -> Part:
        """
        Draw the part's bar.

        :param part: Its name.
        :param total: How much it has to do, or ``None``.
        :return: The bar.
        """
        task = self._bars.add_task(_described(part), total=total, sized=total is not None)
        self._bars.start()
        return _Bar(self._bars, task)


class _Line(Part):
    """A part counted until it ends, then printed as one line."""

    def __init__(self, stream: IO[str], part: str, total: int | None) -> None:
        """
        Start counting.

        :param stream: Where the line goes.
        :param part: The part's name.
        :param total: How much it has to do, or ``None``.
        """
        self._stream = stream
        self._part = part
        self._total = total
        self._done = 0
        self._failed = False

    @override
    def resize(self, total: int) -> None:
        """
        Set the part's total.

        :param total: The total.
        """
        self._total = total

    @override
    def advance(self, done: int) -> None:
        """
        Count what the part did.

        :param done: How much more is done.
        """
        self._done += done

    @override
    def fail(self) -> None:
        """Mark the part failed, which its line says."""
        self._failed = True

    @override
    def end(self) -> None:
        """Print the part's line: its count, and whether it failed."""
        if self._total is not None:
            counted = f"{self._done} of {self._total}" + (", failed" if self._failed else "")
        elif self._failed:
            counted = "failed"
        else:
            counted = str(self._done) if self._done else "done"
        print(f"{self._part}: {counted}", file=self._stream)


class PlainProgress(Progress):
    """Print a line per part when it ends, for a pipe or a log: no bar and no escape code."""

    def __init__(self, stream: IO[str]) -> None:
        """
        Prepare the lines.

        :param stream: Where they go.
        """
        self._stream = stream

    @override
    def begin(self, part: str, total: int | None) -> Part:
        """
        Start counting a part.

        :param part: Its name.
        :param total: How much it has to do, or ``None``.
        :return: The part, printed when it ends.
        """
        return _Line(self._stream, part, total)


def progress_for(console: Console) -> RichProgress | PlainProgress:
    """
    Pick how to show a sync's progress, by where the output goes.

    :param console: The console the output goes to.
    :return: Bars on a terminal, plain lines otherwise.
    """
    # rich calls a pipe a terminal when FORCE_COLOR is set, as CI often sets it: a log would
    # fill with the bars' redraws.
    if console.is_terminal and console.file.isatty():
        return RichProgress(console)
    return PlainProgress(console.file)


def stderr_progress(context: Context) -> RichProgress | PlainProgress:
    """
    Show a command's parts on standard error, as bars when it is a terminal.

    :param context: What the command runs with; its environment can force colors.
    :return: Bars on a terminal, plain lines otherwise.
    """
    return progress_for(Console(stderr=True, _environ=context.environ))
