"""Tests for what the cloud copies share."""

import pytest
from pydantic import ValidationError

from steam_manager.cloud.model import CloudCopy, Platform


def test_a_copy_keeps_only_what_it_declares() -> None:
    """A copy names its platform, its place and its preset; anything else in it is refused."""
    copy = CloudCopy(platform=Platform.NOTION, target="0f" * 16, preset="Tracked")

    assert (copy.table, copy.columns) == ("", ())
    with pytest.raises(ValidationError, match="extra_forbidden"):
        CloudCopy.model_validate({**copy.model_dump(), "token": "secret-notion"})
