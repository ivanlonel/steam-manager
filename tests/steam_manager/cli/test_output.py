"""Tests for how a command shows the parts of its run: bars on a terminal, lines on a pipe."""

import io
import sys
from dataclasses import replace
from typing import TYPE_CHECKING

from rich.console import Console

from steam_manager.cli.output import PlainProgress, RichProgress, progress_for, stderr_progress
from tests._fakes import MemoryStore
from tests.steam_manager._accounts import fake_context
from tests.steam_manager._steam import FakeSteam
from tests.steam_manager.cli.conftest import Terminal

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_the_loading_part_says_ctrl_c_waits() -> None:
    """A load can't stop halfway, so its bar says Ctrl-C waits for it."""
    screen = io.StringIO()
    console = Console(file=screen, force_terminal=True, width=120)
    progress = RichProgress(console)

    progress.begin("loading", None).end()

    assert "Ctrl-C waits" in screen.getvalue()


def test_the_opening_part_says_what_ctrl_c_does() -> None:
    """A sync's open can't stop at the first Ctrl-C, so its bar says a second one stops it."""
    screen = io.StringIO()
    console = Console(file=screen, force_terminal=True, width=120)
    progress = RichProgress(console)

    progress.begin("opening", None).end()

    assert "a second one stops it" in screen.getvalue()


def test_a_bar_shows_its_count() -> None:
    """A part's bar shows how much of its total is done, its total learned late."""
    screen = io.StringIO()
    console = Console(file=screen, force_terminal=True, width=120)
    progress = RichProgress(console)

    part = progress.begin("catalog BR", None)
    part.resize(2)
    part.advance(2)
    part.end()

    assert "2/2" in screen.getvalue()


def test_a_bar_with_nothing_to_count_shows_no_count() -> None:
    """A part that reads a copy counts nothing, and a 0 would pass for what it found there."""
    screen = io.StringIO()
    progress = RichProgress(Console(file=screen, force_terminal=True, width=100))

    progress.begin("reading the copy", None).end()
    uncounted = screen.getvalue()
    progress.begin("wishlist", 0).end()

    assert "reading the copy" in uncounted
    assert "0/" not in uncounted
    assert "0/0" in screen.getvalue()


def test_overlapping_bars_keep_their_own_counts() -> None:
    """Two parts open at once each count on their own bar, and both are left on screen."""
    screen = io.StringIO()
    console = Console(file=screen, force_terminal=True, width=120)
    progress = RichProgress(console)

    first = progress.begin("a", 2)
    second = progress.begin("b", 3)
    first.advance(2)
    first.end()
    second.advance(3)
    second.end()

    assert "2/2" in screen.getvalue()
    assert "3/3" in screen.getvalue()


def test_overlapping_parts_print_their_own_lines() -> None:
    """Two parts open at once each print their own line when they end."""
    stream = io.StringIO()
    progress = PlainProgress(stream)

    first = progress.begin("a", 2)
    second = progress.begin("b", 3)
    first.advance(2)
    first.end()
    second.advance(3)
    second.end()

    assert stream.getvalue().splitlines() == ["a: 2 of 2", "b: 3 of 3"]


def test_a_load_on_a_pipe_says_done() -> None:
    """A part that counts nothing, as a load, says it is done."""
    stream = io.StringIO()

    PlainProgress(stream).begin("loading", None).end()

    assert stream.getvalue().splitlines() == ["loading: done"]


def test_a_part_without_a_total_shows_its_count() -> None:
    """A part that counts without a total, as an import's raw file, shows its count."""
    stream = io.StringIO()
    part = PlainProgress(stream).begin("Kaggle store items", None)

    part.advance(3)
    part.end()

    assert stream.getvalue().splitlines() == ["Kaggle store items: 3"]


def test_a_failed_part_says_how_far_it_got() -> None:
    """A part that failed says so, after its count when it has a total."""
    stream = io.StringIO()
    progress = PlainProgress(stream)
    counted = progress.begin("full entries BR", 5)
    uncounted = progress.begin("catalog BR", None)

    counted.advance(2)
    for part in (counted, uncounted):
        part.fail()
        part.end()

    assert stream.getvalue().splitlines() == [
        "full entries BR: 2 of 5, failed",
        "catalog BR: failed",
    ]


def test_ended_bars_are_finished() -> None:
    """A bar with nothing to do, or without a total, as a load's, ends finished."""
    screen = io.StringIO()
    progress = RichProgress(Console(file=screen, force_terminal=True, width=100))

    progress.begin("wishlist", 0).end()
    progress.begin("catalog BR", None).end()
    loading = progress.begin("loading", None)
    other = progress.begin("players", 1)
    loading.end()
    other.advance(1)
    other.end()

    lines = screen.getvalue().splitlines()
    for name in ("wishlist", "catalog BR", "loading", "players"):
        last = next(line for line in reversed(lines) if name in line)
        assert "0:00:00" in last, name


def test_a_failed_bar_says_so() -> None:
    """A bar whose part failed is left on screen marked failed."""
    screen = io.StringIO()
    part = RichProgress(Console(file=screen, force_terminal=True, width=100)).begin("a", None)

    part.fail()
    part.end()

    assert "a (failed)" in screen.getvalue()


def test_a_terminal_gets_bars_and_a_pipe_lines() -> None:
    """The progress follows where the output goes."""
    assert isinstance(progress_for(Console(file=Terminal())), RichProgress)
    assert isinstance(progress_for(Console(file=io.StringIO())), PlainProgress)


def test_forced_color_on_a_pipe_still_gets_lines() -> None:
    """FORCE_COLOR, as CI sets it, makes rich call a pipe a terminal; a log still gets lines."""
    console = Console(file=io.StringIO(), _environ={"FORCE_COLOR": "1"})

    assert isinstance(progress_for(console), PlainProgress)


def test_stderr_progress_reads_the_contexts_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The context's environment, not the process's, decides whether standard error gets bars."""
    monkeypatch.setattr(sys, "stderr", Terminal())
    context = fake_context(tmp_path, FakeSteam(), MemoryStore())

    assert isinstance(stderr_progress(context), RichProgress)
    assert isinstance(
        stderr_progress(replace(context, environ={"TTY_COMPATIBLE": "0"})), PlainProgress
    )
