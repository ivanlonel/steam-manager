"""Turn what Steam tells its own client of an app into its row, with the app's two sizes."""

import json
from typing import TYPE_CHECKING, Final

from steam_manager.db.schema.app_info import AppInfo
from steam_manager.loader.keyvalues import read_text
from steam_manager.loader.rows import MalformedAnswerError
from steam_manager.steam.models.app_info import AppContents

if TYPE_CHECKING:
    from collections.abc import Mapping

    from steam_manager.loader.rows import Findings, Rows
    from steam_manager.steam.models.app_info import AppInfoAnswer, Depot

__all__ = ["app_info"]

_TYPES: Final[Mapping[str, int]] = {
    "game": 0,
    "demo": 1,
    "mod": 2,
    "movie": 3,
    "dlc": 4,
    "guide": 5,
    "application": 6,
    "video": 7,
    "series": 8,
    "episode": 9,
    "hardware": 10,
    "music": 11,
    "beta": 12,
    "tool": 13,
    "advertising": 14,
}
_SYSTEMS: Final = ("windows", "linux", "macos")
_UNSET: Final = frozenset({"", "0"})
# What doesn't compress takes up to 5% more to download, and small files take their headers more.
# Steam's figure for older files is often 0 or far above that (checked 2026-12-26).
_MOST: Final = 1.1
_HEADERS: Final = 1_000_000


def app_info(info: AppInfoAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn what Steam tells of an app into its row.

    :param info: What Steam tells.
    :param rows: Where the row goes.
    :param findings: Where fields nothing stores are counted, and so is an app that Steam says it
        held a part of back in only one of its two ways to say it.
    :raise MalformedAnswerError: When the contents aren't the app's, or can't be read.
    :raise pydantic_core.ValidationError: When a value of theirs isn't of its kind, such as a text
        for a number.
    """
    stored = {"appid", "change_number", "missing_token", "buffer"}
    findings.rest(info, "app_info", {*stored, "only_public", "size", "sha"})
    findings.same("app_info.only_public", info.only_public, info.missing_token)
    contents = read_text(info.buffer).get("appinfo", {})
    held = AppContents.model_validate(contents)
    if held.appid != info.appid:
        message = "its contents aren't the app's"
        raise MalformedAnswerError(message)
    install, download = _sizes(held)
    rows.add(
        AppInfo,
        appid=info.appid,
        change_number=info.change_number,
        name=held.common.name,
        type=_TYPES.get((held.common.type or "").lower()),
        install_bytes=install,
        download_bytes=download,
        missing_token=info.missing_token,
        contents=json.dumps(contents, ensure_ascii=False),
    )


def _sizes(app: AppContents) -> tuple[int | None, int | None]:
    """
    Add up what Steam would install for an app, and download for it.

    :param app: What Steam tells of the app.
    :return: Both, in bytes, for the first system with files, the ones the app is for coming
        first; neither, when it has no files; and no download when one of its files' can't be true.
    """
    for system in sorted(_SYSTEMS, key=lambda name: name not in app.common.oslist):
        counted = [
            depot.manifests.public
            for depot in app.depots.values()
            if depot.manifests.public is not None and _installs(depot, app.appid, system)
        ]
        if counted:
            install = sum(one.size for one in counted)
            known = all(
                one.download <= one.size * _MOST + _HEADERS and (one.download or not one.size)
                for one in counted
            )
            return install, sum(one.download for one in counted) if known else None
    return None, None


def _installs(depot: Depot, appid: int, system: str) -> bool:
    """
    Tell whether Steam would install a depot with its app, on a computer of 64 bits in English.

    :param depot: The depot.
    :param appid: The app: a DLC lists files of its own as its game does, under the DLC's number.
    :param system: The computer's system.
    :return: Whether it would. A redistributable, which all apps share, doesn't count.
    """
    config = depot.config
    flags = {config.lowviolence, config.steamdeck, config.highqualityaudio, depot.sharedinstall}
    return (
        system in (config.oslist or system)
        and config.osarch in {"", "64"}
        and config.language in {"", "english"}
        and config.realm in {"", "steamglobal"}
        and depot.dlcappid in {"", str(appid)}
        and flags <= _UNSET
    )
