"""Tests for turning Augmented Steam's answers into rows."""

import json
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Final

from steam_manager.augmented_steam import AugmentedAppAnswer
from steam_manager.loader.augmented import augmented
from steam_manager.loader.rows import Findings, Rows

if TYPE_CHECKING:
    from collections.abc import Callable

FIXTURES: Final = Path(__file__).parents[2] / "fixtures" / "augmented_steam"
"""The answers recorded from Augmented Steam's server."""
UNKNOWN: Final = 999999999
"""The appid the recorded answer for an app the server doesn't know was asked for."""


def turned(
    appid: int, name: str, change: Callable[[dict[str, object]], None] | None = None
) -> tuple[list[dict[str, object]], Findings]:
    """
    Turn a recorded answer, changed if need be, into rows.

    :param appid: The app the answer is about.
    :param name: The recorded answer's name, such as ``620``.
    :param change: What to change in it first, in place.
    :return: The ``augmented_app`` rows, and what the turn found.
    """
    data = json.loads((FIXTURES / f"augmented_app-{name}.json").read_bytes())
    if change is not None:
        change(data)
    rows, findings = Rows(), Findings()
    augmented(appid, AugmentedAppAnswer.model_validate(data), rows, findings)
    return rows.tables["augmented_app"], findings


def test_an_answer_becomes_one_row() -> None:
    """Every figure goes to the app's row; the family-sharing flag and recent players don't."""
    rows, findings = turned(620, "620")

    assert rows == [
        {
            "appid": 620,
            "hltb_story_minutes": 514,
            "hltb_extras_minutes": 825,
            "hltb_complete_minutes": 1379,
            "hltb_url": "https://howlongtobeat.com/game/7231",
            "peak_players_today": 1878,
            "peak_players_all_time": 14357,
            "wsgf_url": "https://www.wsgf.org/node/757",
            "wsgf_widescreen": "A",
            "wsgf_ultrawide": "A",
            "wsgf_multi_monitor": "A",
            "wsgf_4k": "Incomplete",
            "metacritic_user_score": 89,
            "metacritic_user_verdict": "Generally favorable",
            "metacritic_user_url": "https://metacritic.com/game/portal-2/user-reviews/?platform=pc",
            "opencritic_score": None,
            "opencritic_verdict": None,
            "opencritic_url": None,
        }
    ]
    assert findings.unknown == Counter()


def test_an_unknown_app_keeps_only_its_zero_peaks() -> None:
    """Sections the server sends as null leave their columns blank, and nothing is reported."""
    rows, findings = turned(UNKNOWN, "unknown")

    [row] = rows
    assert {column: value for column, value in row.items() if value is not None} == {
        "appid": UNKNOWN,
        "peak_players_today": 0,
        "peak_players_all_time": 0,
    }
    assert len(row) == 18
    assert findings.unknown == Counter()


def test_opencritic_fills_its_columns() -> None:
    """OpenCritic's score comes with its verdict and its page."""
    [row], _findings = turned(1091500, "1091500")

    assert (row["opencritic_score"], row["opencritic_verdict"], row["opencritic_url"]) == (
        76,
        "Strong",
        "https://opencritic.com/game/8525/cyberpunk-2077",
    )


def test_a_field_nothing_declares_is_reported() -> None:
    """A field the server adds later is counted by its path, never dropped silently."""

    def grown(data: dict[str, object]) -> None:
        hltb = data["hltb"]
        assert isinstance(hltb, dict)
        hltb["x"] = 1

    _rows, findings = turned(620, "620", grown)

    assert findings.unknown == Counter({"augmented_app.hltb.x": 1})
