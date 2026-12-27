"""Tests for the models of what Steam tells its own client of an app."""

from hashlib import sha1

import pytest
from pydantic import ValidationError

from steam_manager.steam._client_pb2 import CMsgClientPICSProductInfoResponse
from steam_manager.steam.models.app_info import AppContents, AppInfoAnswer
from steam_manager.steam.models.base import unknown_fields
from tests.steam_manager._packages import app_text, archived_app


def test_every_field_of_the_message_is_declared() -> None:
    """A load reports the fields no model declares, so the model has all of the message's."""
    fields = CMsgClientPICSProductInfoResponse.AppInfo.DESCRIPTOR.fields

    assert list(AppInfoAnswer.model_fields) == [field.name for field in fields]


def test_an_app_is_read() -> None:
    """Its contents are the text the archive holds, and their hash is bytes again."""
    held = app_text(620, common={"name": "Portal 2"})

    info = AppInfoAnswer.model_validate_json(archived_app(620, held))

    assert unknown_fields(info) == []
    assert (info.appid, info.change_number, info.size) == (620, 7, len(held))
    assert info.buffer == held.decode().removesuffix("\0")
    assert info.sha == sha1(held[:-1], usedforsecurity=False).digest()


def test_what_isnt_a_depot_is_left_out_of_an_apps_depots() -> None:
    """Steam lists an app's branches and settings among its depots, which have numbers."""
    depots = {
        "621": {"manifests": {"public": {"size": "12", "download": "7"}}},
        "branches": {"public": {"buildid": "1"}},
        "baselanguages": "english",
    }

    held = AppContents.model_validate({"appid": "620", "depots": depots})

    assert list(held.depots) == ["621"]
    public = held.depots["621"].manifests.public
    assert public is not None
    assert (public.size, public.download) == (12, 7)


def test_depots_that_are_no_block_are_refused() -> None:
    """A text where Steam lists an app's depots isn't taken for an app without any."""
    with pytest.raises(ValidationError, match="depots"):
        AppContents.model_validate({"appid": "620", "depots": "621"})
