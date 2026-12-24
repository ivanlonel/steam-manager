"""Tests for the syncs the web server runs, one at a time, each in a thread of its own."""

import asyncio
import logging
import threading
import time
from importlib.resources import files
from typing import TYPE_CHECKING, Final, NoReturn, get_args, override

import pytest

from steam_manager.actions.sync import SyncOutcome
from steam_manager.web.syncs import (
    STOPPED,
    STOPPED_CHANGE,
    STOPPED_WRITE,
    ChangingError,
    RecordedProgress,
    Runs,
    What,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from steam_manager.sync import Progress
    from steam_manager.web.syncs import RunState

STEAMID: Final = 76561197960287930
"""A SteamID64, past what a JavaScript number holds exactly."""
DONE: Final = SyncOutcome(0, ["Fetched: 2 answers."], ["warning: a note"])
"""What a gated run ends with."""


def gated(gate: threading.Event) -> Callable[[Progress], Coroutine[object, object, SyncOutcome]]:
    """
    Make a run's work that begins a part, then waits for the gate before it ends it.

    :param gate: Opened when the work may end.
    :return: The work.
    """

    async def work(progress: Progress) -> SyncOutcome:
        part = progress.begin("lookups", 2)
        while not gate.is_set():  # noqa: ASYNC110  # the gate is set from the test's thread
            await asyncio.sleep(0.01)
        part.advance(2)
        part.end()
        return DONE

    return work


def settled(runs: Runs, steamid: int) -> RunState:
    """
    Wait for a profile's run to end, as the page's polling does.

    :param runs: The runs.
    :param steamid: The profile.
    :return: Its state once it isn't running.
    """
    deadline = time.monotonic() + 10
    while (state := runs.state(steamid))["state"] == "running":
        assert time.monotonic() < deadline, "the run never ended"
        time.sleep(0.01)
    return state


def begun(runs: Runs, steamid: int) -> None:
    """
    Wait until a profile's run has begun its first part.

    :param runs: The runs.
    :param steamid: The profile.
    """
    deadline = time.monotonic() + 10
    while not runs.state(steamid)["parts"]:
        assert time.monotonic() < deadline, "the run never began"
        time.sleep(0.01)


def test_recorded_parts_keep_their_counts() -> None:
    """Each part keeps its name, count, total, and whether it failed and ended."""
    progress = RecordedProgress()

    first = progress.begin("catalog BR", None)
    first.resize(3)
    first.advance(2)
    first.fail()
    first.end()
    progress.begin("loading", 5).advance(1)

    assert progress.parts() == [
        {"name": "catalog BR", "done": 2, "total": 3, "failed": True, "ended": True},
        {"name": "loading", "done": 1, "total": 5, "failed": False, "ended": False},
    ]


def test_a_profile_without_a_run_is_idle() -> None:
    """A profile no run has started on is idle, with nothing to show."""
    assert Runs().state(1) == {
        "state": "idle",
        "what": None,
        "parts": [],
        "code": None,
        "summary": [],
        "notes": [],
        "running": None,
    }


def test_a_run_ends_with_its_outcome() -> None:
    """A run that ends shows its parts, its code, its summary and its notes."""
    runs, gate = Runs(), threading.Event()

    assert runs.start(1, "sync", gated(gate)) is None
    begun(runs, 1)
    assert runs.state(1)["state"] == "running"
    gate.set()

    assert settled(runs, 1) == {
        "state": "ended",
        "what": "sync",
        "parts": [{"name": "lookups", "done": 2, "total": 2, "failed": False, "ended": True}],
        "code": 0,
        "summary": ["Fetched: 2 answers."],
        "notes": ["warning: a note"],
        "running": None,
    }


def test_one_run_at_a_time_whatever_the_profile() -> None:
    """A start while a run goes on is refused, naming the profile it runs on."""
    runs, gate = Runs(), threading.Event()
    runs.start(1, "sync", gated(gate))

    assert runs.start(2, "catalog", gated(gate)) == 1
    assert runs.start(1, "apps", gated(gate)) == 1
    assert runs.state(2)["state"] == "idle"
    gate.set()
    assert settled(runs, 1)["state"] == "ended"
    assert runs.start(2, "catalog", gated(gate)) is None
    assert settled(runs, 2)["what"] == "catalog"


def test_two_kinds_of_runs_go_on_together() -> None:
    """A profile's sync and its export run at once, each in a thread named by what it does."""
    syncs, clouds = Runs(), Runs("an export or an import", "list of cloud copies")
    gate = threading.Event()

    assert syncs.start(1, "sync", gated(gate)) is None
    assert clouds.start(1, "export", gated(gate)) is None

    assert [runs.state(1)["state"] for runs in (syncs, clouds)] == ["running", "running"]
    assert {each.name for each in threading.enumerate()} >= {"sync 1", "export 1"}
    gate.set()
    assert [settled(runs, 1)["what"] for runs in (syncs, clouds)] == ["sync", "export"]


def test_stop_cancels_the_run() -> None:
    """A stopped run ends stopped, saying its answers are kept; nothing is left to stop."""
    runs, gate = Runs(), threading.Event()
    runs.start(1, "sync", gated(gate))
    begun(runs, 1)

    assert runs.stop(1) is True

    state = settled(runs, 1)
    assert (state["state"], state["code"], state["summary"]) == ("stopped", None, [STOPPED])
    assert state["parts"] == [
        {"name": "lookups", "done": 0, "total": 2, "failed": False, "ended": False}
    ]
    assert runs.stop(1) is False


def test_a_stopped_write_names_the_write_log() -> None:
    """A stopped Steam write says where its changes are told: no load brings back what it did."""
    runs, gate = Runs(), threading.Event()
    runs.start(1, "write", gated(gate))
    begun(runs, 1)

    runs.stop(1)

    assert settled(runs, 1)["summary"] == [STOPPED_WRITE]
    assert "v_steam_writes" in STOPPED_WRITE


@pytest.mark.parametrize(
    ("what", "said"),
    [
        ("preview", "Stopped. Nothing was sent or changed."),
        ("export", "Stopped. What was sent stays in the copy; export again to send the rest."),
        ("import", "Stopped. Nothing was changed."),
    ],
)
def test_a_stopped_cloud_run_says_what_it_left(what: What, said: str) -> None:
    """A stopped preview, export or import says what it left behind, not what a sync would."""
    runs, gate = Runs(), threading.Event()
    runs.start(1, what, gated(gate))
    begun(runs, 1)

    runs.stop(1)

    assert settled(runs, 1)["summary"] == [said]


def test_a_stopped_category_change_names_the_stores_page() -> None:
    """A rename or a change of notifications isn't in the write log, which names apps."""
    runs, gate = Runs(), threading.Event()
    runs.start(1, "category", gated(gate))
    begun(runs, 1)

    runs.stop(1)

    assert settled(runs, 1)["summary"] == [STOPPED_CHANGE]
    assert "v_steam_writes" not in STOPPED_CHANGE
    assert "the store's page" in STOPPED_CHANGE


def test_the_sync_page_names_every_run() -> None:
    """The page's script says what runs from a list of its own, which nothing else checks."""
    script = (files("steam_manager.web") / "static" / "sync.js").read_text(encoding="utf-8")

    for what in get_args(What.__value__):
        assert f"\n  {what}: " in script


def test_a_stop_right_after_the_start_stops_the_run() -> None:
    """A stop asked before the run's loop is up still stops it, before its work begins."""
    runs, gate = Runs(), threading.Event()
    runs.start(1, "sync", gated(gate))

    assert runs.stop(1) is True

    assert settled(runs, 1)["state"] == "stopped"


def test_stop_names_only_the_running_profile() -> None:
    """Stopping a profile that isn't the one running stops nothing."""
    runs, gate = Runs(), threading.Event()
    runs.start(1, "sync", gated(gate))

    assert runs.stop(2) is False
    gate.set()
    assert settled(runs, 1)["state"] == "ended"


@pytest.mark.parametrize(
    ("what", "called"),
    [
        ("sync", "sync"),
        ("write", "Steam write"),
        ("preview", "preview"),
        ("export", "export"),
        ("import", "import"),
    ],
)
def test_a_run_that_raises_ends_failed(
    caplog: pytest.LogCaptureFixture, what: What, called: str
) -> None:
    """A bug ends the run failed with its reason, logs its traceback, and frees the next start."""

    async def broken(_progress: Progress) -> SyncOutcome:
        raise ValueError("boom")  # noqa: EM101  # the test's own failure

    runs, gate = Runs(), threading.Event()
    gate.set()

    with caplog.at_level(logging.ERROR, logger="steam_manager.web.syncs"):
        assert runs.start(1, what, broken) is None
        state = settled(runs, 1)

    assert (state["state"], state["code"]) == ("failed", None)
    assert state["summary"] == [f"The {called} failed: ValueError: boom"]
    assert f"the {called} of 1 failed" in caplog.text
    assert "ValueError: boom" in caplog.text
    assert runs.start(1, "sync", gated(gate)) is None
    assert settled(runs, 1)["state"] == "ended"


@pytest.mark.filterwarnings(
    "ignore::pytest.PytestUnhandledThreadExceptionWarning"  # the SystemExit ends its thread
)
def test_a_run_that_exits_ends_failed_and_frees_the_next_start() -> None:
    """A SystemExit in the work, which no ``except Exception`` sees, still ends the run failed."""

    async def exiting(_progress: Progress) -> SyncOutcome:
        raise SystemExit(3)

    runs, gate = Runs(), threading.Event()
    gate.set()
    assert runs.start(1, "sync", exiting) is None
    state = settled(runs, 1)
    runs.stop_all()  # its thread's error is told here, where the warning is ignored

    assert (state["state"], state["summary"]) == ("failed", ["The sync failed: SystemExit"])
    assert runs.start(1, "sync", gated(gate)) is None
    assert settled(runs, 1)["state"] == "ended"


class _Untellable(Exception):  # noqa: N818  # an error, named for what it can't do
    """An error whose message can't be told: its ``__str__`` raises."""

    @override
    def __str__(self) -> NoReturn:
        """
        Fail to say what went wrong.

        :raise RuntimeError: Always.
        """
        raise RuntimeError


@pytest.mark.filterwarnings(
    "ignore::pytest.PytestUnhandledThreadExceptionWarning"  # the handler's error ends its thread
)
def test_a_run_whose_error_cant_be_told_ends_failed() -> None:
    """A run whose error breaks the handler that words it still ends failed, saying so."""

    async def untellable(_progress: Progress) -> SyncOutcome:
        raise _Untellable

    runs = Runs()
    assert runs.start(1, "sync", untellable) is None
    state = settled(runs, 1)
    runs.stop_all()  # its thread's error is told here, where the warning is ignored

    assert (state["state"], state["summary"]) == ("failed", ["The sync failed"])


@pytest.mark.filterwarnings(
    "ignore::pytest.PytestUnhandledThreadExceptionWarning"  # the SystemExit ends its thread
)
def test_a_run_that_exits_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """A SystemExit in the work is logged with its traceback, as any other failure is."""

    async def exiting(_progress: Progress) -> SyncOutcome:
        raise SystemExit(3)

    runs = Runs()
    with caplog.at_level(logging.ERROR, logger="steam_manager.web.syncs"):
        assert runs.start(1, "sync", exiting) is None
        settled(runs, 1)
        runs.stop_all()  # its thread's error is told here, where the warning is ignored

    assert "the sync of 1 failed" in caplog.text
    assert "SystemExit: 3" in caplog.text


def test_every_profiles_state_names_the_run_going_on() -> None:
    """Each profile's state names the profile whose run goes on, as text; none once it ends."""
    runs, gate = Runs(), threading.Event()
    assert runs.state(STEAMID)["running"] is None
    runs.start(STEAMID, "sync", gated(gate))

    assert runs.state(STEAMID)["running"] == runs.state(2)["running"] == str(STEAMID)
    gate.set()
    settled(runs, STEAMID)
    assert runs.state(2)["running"] is None


def test_stop_all_waits_for_the_run_to_end() -> None:
    """Stopping every run returns once the run's thread is gone."""
    runs, gate = Runs(), threading.Event()
    runs.start(1, "sync", gated(gate))
    begun(runs, 1)

    runs.stop_all()

    assert runs.state(1)["state"] == "stopped"
    assert not [thread for thread in threading.enumerate() if thread.name.startswith("sync ")]


def test_stop_all_without_a_run_does_nothing() -> None:
    """Stopping every run when none runs returns at once."""
    Runs().stop_all()


def test_a_run_started_from_a_daemon_thread_isnt_one() -> None:
    """A run started from a server's worker thread, a daemon, still holds the process open."""
    runs, gate = Runs(), threading.Event()
    starter = threading.Thread(target=runs.start, args=(1, "sync", gated(gate)), daemon=True)
    starter.start()
    starter.join()

    [thread] = [each for each in threading.enumerate() if each.name == "sync 1"]
    gate.set()
    assert not thread.daemon
    assert settled(runs, 1)["state"] == "ended"


def test_running_names_the_profile_whose_run_goes_on() -> None:
    """The run going on is named by its profile, and none once it ended."""
    runs, gate = Runs(), threading.Event()
    assert runs.running() is None
    runs.start(1, "sync", gated(gate))

    assert runs.running() == 1
    gate.set()
    settled(runs, 1)
    assert runs.running() is None


def test_a_second_hold_is_refused() -> None:
    """One change holds a profile at a time, and its sync starts only once that one released it."""
    runs, gate = Runs(), threading.Event()
    gate.set()

    held = [runs.hold(STEAMID), runs.hold(STEAMID)]
    with pytest.raises(ChangingError, match="sign-in or profile is changing"):
        runs.start(STEAMID, "sync", gated(gate))
    runs.release(STEAMID)
    held.append(runs.hold(STEAMID))
    runs.release(STEAMID)
    started = runs.start(STEAMID, "sync", gated(gate))

    assert held == ["held", "changing", "held"]
    assert started is None
    assert settled(runs, STEAMID)["state"] == "ended"


def test_a_running_profile_cant_be_held() -> None:
    """While a profile's sync runs, it isn't held; another profile is."""
    runs, gate = Runs(), threading.Event()
    runs.start(STEAMID, "sync", gated(gate))

    held = [runs.hold(STEAMID), runs.hold(STEAMID + 1)]
    gate.set()

    assert held == ["running", "held"]
    settled(runs, STEAMID)
