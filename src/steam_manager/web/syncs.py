"""What the web server runs, one of each kind at a time, each run in its own thread."""

import asyncio
import contextlib
import logging
import threading
from typing import Final, Literal, TypedDict, override
lazy from collections.abc import Callable, Coroutine  # the docs read the type aliases

from steam_manager.sync import Part, Progress
lazy from steam_manager.actions.sync import SyncOutcome

__all__ = [
    "STOPPED",
    "STOPPED_CHANGE",
    "STOPPED_EXPORT",
    "STOPPED_IMPORT",
    "STOPPED_PREVIEW",
    "STOPPED_WRITE",
    "ChangingError",
    "PartState",
    "RecordedProgress",
    "RunState",
    "Runs",
    "What",
    "Work",
]

STOPPED: Final = (
    "Stopped. What it fetched is archived; the next sync, or the next start of steam-manager web,"
    " loads it."
)
"""What a stopped sync says, as one stopped by Ctrl-C leaves its answers to the next load."""
STOPPED_WRITE: Final = (
    "Stopped. v_steam_writes lists each app sent, and what became of it; the next sync brings the"
    " lists up to date."
)
"""What a stopped Steam write says: what was sent stays changed."""
STOPPED_CHANGE: Final = (
    "Stopped. Steam may have changed the category all the same: the store's page of the wishlist"
    " shows it. A sync of the wishlist that fetches fresh answers too brings it here."
)
"""What a stopped change of a wishlist category says: it names no app, so no log holds it."""
STOPPED_PREVIEW: Final = "Stopped. Nothing was sent or changed."
"""What a stopped preview of an export or an import says."""
STOPPED_EXPORT: Final = "Stopped. What was sent stays in the copy; export again to send the rest."
"""What a stopped export says, as one stopped by Ctrl-C keeps the record of what was sent."""
STOPPED_IMPORT: Final = "Stopped. Nothing was changed."
"""What a stopped import says: it changes everything or nothing."""

_LOGGER: Final = logging.getLogger(__name__)

type What = Literal["sync", "catalog", "apps", "write", "category", "preview", "export", "import"]
"""
What a run does: a sync, the whole catalog's full entries, chosen apps, a Steam write to apps, or
one to a wishlist category itself; or the preview of a cloud copy's export or import, the export,
or the import.
"""
type Work = Callable[[Progress], Coroutine[object, object, SyncOutcome]]
"""A run's work: given the progress to tell, it runs, and says how it ended."""


class ChangingError(Exception):
    """A run can't start: something it needs, or the profile itself, is changing."""


class PartState(TypedDict):
    """One part of a run, as the page shows it."""

    name: str
    """The part's name, such as ``catalog BR``."""
    done: int
    """How much it did."""
    total: int | None
    """How much it has to do, or ``None`` while that is unknown."""
    failed: bool
    """Whether it failed."""
    ended: bool
    """Whether it ended."""


class RunState(TypedDict):
    """A profile's run, as the page polls it."""

    state: Literal["idle", "running", "ended", "stopped", "failed"]
    """Whether a run goes on, or how the last one ended; ``idle`` when none ran."""
    what: What | None
    """What the run does, or ``None`` when none ran."""
    parts: list[PartState]
    """Its parts, in the order they began."""
    code: int | None
    """The exit code the command would give, once it ended by itself."""
    summary: list[str]
    """The lines the command prints, or why the run stopped or failed."""
    notes: list[str]
    """The command's ``error:`` and ``warning:`` lines."""
    running: str | None
    """
    The SteamID64 of the profile whose run goes on, whichever profile this is, or ``None``; as
    text, since a JavaScript number rounds it.
    """


class _RecordedPart(Part):
    """A part whose count a page reads from another thread."""

    def __init__(self, state: PartState, lock: threading.Lock) -> None:
        """
        Hold the part's state.

        :param state: Its state, which the progress lists.
        :param lock: Guards every part's state.
        """
        self._state = state
        self._lock = lock

    @override
    def resize(self, total: int) -> None:
        """
        Set the part's total.

        :param total: The total.
        """
        with self._lock:
            self._state["total"] = total

    @override
    def advance(self, done: int) -> None:
        """
        Count what the part did.

        :param done: How much more is done.
        """
        with self._lock:
            self._state["done"] += done

    @override
    def fail(self) -> None:
        """Mark the part failed."""
        with self._lock:
            self._state["failed"] = True

    @override
    def end(self) -> None:
        """End the part."""
        with self._lock:
            self._state["ended"] = True


class RecordedProgress(Progress):
    """Keep each part's count, for a page to read while the run goes on in another thread."""

    def __init__(self) -> None:
        """Start with no part."""
        self._lock = threading.Lock()
        self._parts: list[PartState] = []

    @override
    def begin(self, part: str, total: int | None) -> Part:
        """
        Begin keeping a part's count.

        :param part: Its name.
        :param total: How much it has to do, or ``None``.
        :return: The part.
        """
        state = PartState(name=part, done=0, total=total, failed=False, ended=False)
        with self._lock:
            self._parts.append(state)
        return _RecordedPart(state, self._lock)

    def parts(self) -> list[PartState]:
        """
        Copy every part's state as it is now.

        :return: The parts, in the order they began.
        """
        with self._lock:
            return [part.copy() for part in self._parts]


class _Run:  # pylint: disable=too-many-instance-attributes  # a thread's run, and how it ended
    """One profile's run: its thread, its loop and task once they are up, and how it ended."""

    def __init__(self, steamid: int, what: What) -> None:
        """
        Prepare the run.

        :param steamid: The profile's SteamID64.
        :param what: What it does.
        """
        self.steamid = steamid
        """The profile's SteamID64."""
        self.what: What = what
        """What it does."""
        self.progress = RecordedProgress()
        """Its parts."""
        self.thread: threading.Thread | None = None
        """The thread it runs in, once started."""
        self.loop: asyncio.AbstractEventLoop | None = None
        """Its event loop, once up."""
        self.task: asyncio.Task[SyncOutcome] | None = None
        """Its task, once up."""
        self.stopping = False
        """Whether a stop was asked, maybe before the task was up."""
        self.state: Literal["running", "ended", "stopped", "failed"] = "running"
        """Whether it runs, or how it ended."""
        self.outcome: SyncOutcome | None = None
        """What its work returned, once it ended by itself."""
        self.reason: str | None = None
        """Why it failed, once it did."""

    @property
    def called(self) -> str:
        """What its messages and its thread call it."""
        match self.what:
            case "write" | "category":
                return "Steam write"
            case "preview" | "export" | "import":
                return self.what
            case _:
                return "sync"


class Runs:
    """
    Run one thing of a kind at a time in the whole server, each in a thread with its own loop.

    Every run has its own transport, so two at once would double the rate of the requests to the
    hosts it asks. The syncs and Steam writes are one kind, the exports and imports of cloud
    copies, which ask other hosts, another. Each profile's last run is kept, to show, until the
    next one or a restart.
    """

    def __init__(self, named: str = "a sync or a Steam write", changes: str = "sign-in") -> None:
        """
        Start with no run.

        :param named: What a refusal calls a run.
        :param changes: What of a profile changes only while it is held, beside the profile.
        """
        self.named = named
        """What a refusal calls a run."""
        self.changes = changes
        """What of a profile changes only while it is held, beside the profile itself."""
        self._lock = threading.Lock()
        self._current: _Run | None = None
        self._last: dict[int, _Run] = {}
        self._held: set[int] = set()

    def start(self, steamid: int, what: What, work: Work) -> int | None:
        """
        Start a run, unless one goes on.

        :param steamid: The profile's SteamID64.
        :param what: What the run does.
        :param work: The run's work.
        :return: ``None`` once started, or the SteamID64 of the profile whose run goes on.
        :raise ChangingError: When the profile is held, as it or what its runs need changes.
        """
        with self._lock:
            current = self._current
            if current is not None and current.state == "running":
                return current.steamid
            if steamid in self._held:
                message = (
                    f"{steamid}'s {self.changes} or profile is changing: try again once that ends"
                )
                raise ChangingError(message)
            run = _Run(steamid, what)
            # Not a daemon: the server's shutdown waits for it, so its answers reach the archive.
            # Said outright: a thread is otherwise a daemon when the one starting it is, as the
            # server's workers are.
            run.thread = threading.Thread(
                target=self._run, args=(run, work), name=f"{run.called} {steamid}", daemon=False
            )
            self._current = run
            self._last[steamid] = run
            run.thread.start()
        return None

    def _run(self, run: _Run, work: Work) -> None:
        """
        Run the work in this thread's own event loop, and keep how it ended.

        :param run: The run.
        :param work: Its work.
        """

        async def main() -> SyncOutcome:
            with self._lock:
                run.loop = asyncio.get_running_loop()
                run.task = asyncio.current_task()
                stopping = run.stopping
            if stopping:
                raise asyncio.CancelledError
            return await work(run.progress)

        # Failed until told otherwise: a handler that raises, wording a broken error, keeps it.
        state: Literal["ended", "stopped", "failed"] = "failed"
        outcome: SyncOutcome | None = None
        reason: str | None = f"The {run.called} failed"
        try:
            outcome = asyncio.run(main())
            state, reason = "ended", None
        except asyncio.CancelledError:
            state, reason = "stopped", None
        except Exception as error:  # a bug: the page says so, the log shows it
            _LOGGER.exception("the %s of %s failed", run.called, run.steamid)
            reason = f"The {run.called} failed: {type(error).__name__}: {error}"
        except BaseException as error:  # SystemExit, say: it ends the thread, as it would
            _LOGGER.exception("the %s of %s failed", run.called, run.steamid)
            reason = f"The {run.called} failed: {type(error).__name__}"
            raise
        finally:  # whatever ended it, the run isn't running, and the next may start
            with self._lock:
                run.state, run.outcome, run.reason = state, outcome, reason

    def hold(self, steamid: int) -> Literal["held", "running", "changing"]:
        """
        Hold a profile for one change at a time, of what its runs need or of the profile itself.

        A sync would read the sign-in as it starts and renew it, and keep the renewed token after
        a sign-out forgot the old one, leaving it working at Steam. So would a poll, whose
        approval another change meanwhile would leave out of reach.

        :param steamid: The profile's SteamID64.
        :return: ``held``, to be released once; or, holding nothing, ``running`` while the
            profile's run goes on, or ``changing`` while another change holds it.
        """
        with self._lock:
            current = self._current
            if current is not None and current.state == "running" and current.steamid == steamid:
                return "running"
            if steamid in self._held:
                return "changing"
            self._held.add(steamid)
            return "held"

    def release(self, steamid: int) -> None:
        """
        Release the hold on a profile.

        :param steamid: The profile's SteamID64.
        """
        with self._lock:
            self._held.discard(steamid)

    def forget(self, steamid: int) -> None:
        """
        Forget a profile's last run, as its removal does, so an account added again starts idle.

        :param steamid: The profile's SteamID64.
        """
        with self._lock:
            self._last.pop(steamid, None)

    def running(self) -> int | None:
        """
        Name the profile whose run goes on.

        :return: Its SteamID64, or ``None`` when no run goes on.
        """
        with self._lock:
            run = self._current
            return run.steamid if run is not None and run.state == "running" else None

    def state(self, steamid: int) -> RunState:
        """
        Tell how a profile's run goes, or how its last one ended.

        :param steamid: The profile's SteamID64.
        :return: Its state.
        """
        with self._lock:
            current = self._current
            running = (
                str(current.steamid)
                if current is not None and current.state == "running"
                else None
            )
            run = self._last.get(steamid)
            if run is None:
                return RunState(
                    state="idle",
                    what=None,
                    parts=[],
                    code=None,
                    summary=[],
                    notes=[],
                    running=running,
                )
            outcome = run.outcome
            if run.state == "stopped":
                said = {
                    "write": STOPPED_WRITE,
                    "category": STOPPED_CHANGE,
                    "preview": STOPPED_PREVIEW,
                    "export": STOPPED_EXPORT,
                    "import": STOPPED_IMPORT,
                }
                summary = [said.get(run.what, STOPPED)]
            elif run.reason is not None:
                summary = [run.reason]
            else:
                summary = list(outcome.summary) if outcome else []
            return RunState(
                state=run.state,
                what=run.what,
                parts=run.progress.parts(),
                code=outcome.code if outcome else None,
                summary=summary,
                notes=list(outcome.notes) if outcome else [],
                running=running,
            )

    def stop(self, steamid: int) -> bool:
        """
        Stop a profile's run as Ctrl-C stops a sync: a load under way ends first.

        :param steamid: The profile's SteamID64.
        :return: Whether a run of that profile was going on.
        """
        with self._lock:
            run = self._current
            if run is None or run.steamid != steamid or run.state != "running":
                return False
            run.stopping = True
            loop, task = run.loop, run.task
        if loop is not None and task is not None:
            # The loop closes once the work ends: a stop that comes just then has nothing to do.
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(task.cancel)
        return True

    def stop_all(self) -> None:
        """Stop the run going on, if any, and wait for its thread to end."""
        with self._lock:
            run = self._current
        if run is None or run.thread is None:
            return
        self.stop(run.steamid)
        run.thread.join()
