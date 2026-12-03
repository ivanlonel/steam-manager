"""Tests for the models of an app's images and videos."""

import json
from pathlib import Path
from typing import Final

import pytest

from steam_manager.steam.models.base import unknown_fields
from steam_manager.steam.models.media import Assets, Screenshots, Trailers

FIXTURES: Final = Path(__file__).parents[3] / "fixtures" / "steam" / "store_item"
"""The recorded full entries."""
SHOWING: Final = [
    path
    for path in sorted(FIXTURES.glob("*.json"))
    if "assets" in json.loads(path.read_text(encoding="utf-8"))
]
"""The recorded full entries that show images."""


@pytest.mark.parametrize("path", SHOWING, ids=[path.stem for path in SHOWING])
def test_every_recorded_image_and_video_is_declared(path: Path) -> None:
    """A recorded full entry's images, screenshots and trailers are read with nothing left over."""
    item = json.loads(path.read_text(encoding="utf-8"))

    parts = [
        Assets.model_validate(item["assets"]),
        Assets.model_validate(item.get("assets_without_overrides", {})),
        Screenshots.model_validate(item.get("screenshots", {})),
        Trailers.model_validate(item.get("trailers", {})),
    ]

    assert [unknown_fields(part) for part in parts] == [[], [], [], []]


def test_a_recorded_trailer_reads_its_files() -> None:
    """A trailer's short versions and adaptive streams are read, each a file of its own."""
    item = json.loads((FIXTURES / "620-BR.json").read_text(encoding="utf-8"))

    trailers = Trailers.model_validate(item["trailers"])

    highlight = trailers.highlights[0]
    assert highlight.trailer_name == "Portal 2 E3 Demo (Excursion Funnels)"
    assert [file.type for file in highlight.microtrailer] == ["video/webm", "video/mp4"]
    assert highlight.adaptive_trailers
    assert len(trailers.other_trailers) == 16


def test_a_recorded_screenshot_reads_its_place() -> None:
    """Each screenshot keeps its file and its place in the page's order."""
    item = json.loads((FIXTURES / "620-BR.json").read_text(encoding="utf-8"))

    screenshots = Screenshots.model_validate(item["screenshots"])

    assert len(screenshots.all_ages_screenshots) == 12
    assert screenshots.all_ages_screenshots[0].ordinal == 1
