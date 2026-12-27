"""Packages and apps as Steam tells its client of them, for the tests that ask or load them."""

import hashlib
import json
import struct
from collections.abc import Mapping
from typing import TYPE_CHECKING

from google.protobuf.json_format import MessageToDict

from steam_manager.steam._client_pb2 import (
    CMsgClientPICSProductInfoRequest,
    CMsgClientPICSProductInfoResponse,
    CMsgProtoBufHeader,
)
from steam_manager.steam.client import Anonymous
from tests.steam_manager._cm import CALLS, LOGON, PRODUCT_INFO, packed, welcomed

if TYPE_CHECKING:
    from tests.steam_manager._cm import Received


def nested(name: str, *values: bytes) -> bytes:
    r"""
    Pack an object of Steam's binary KeyValues.

    :param name: Its name.
    :param \*values: What it holds, each packed.
    :return: The object, packed.
    """
    return b"\x00" + name.encode() + b"\x00" + b"".join(values) + b"\x08"


def value(name: str, held: int | str) -> bytes:
    """
    Pack a number or a text of Steam's binary KeyValues.

    :param name: Its name.
    :param held: The number, of 32 bits or, when it needs them, 64; or the text.
    :return: The value, packed.
    """
    named = name.encode() + b"\x00"
    if isinstance(held, str):
        return b"\x01" + named + held.encode() + b"\x00"
    if held < 2**31:
        return b"\x02" + named + struct.pack("<i", held)
    return b"\x07" + named + struct.pack("<Q", held)


def contents(packageid: int, *appids: int, **values: int | str) -> bytes:
    r"""
    Pack what a package holds.

    :param packageid: The package.
    :param \*appids: Its apps.
    :param \**values: Its own values, those a sold package has unless named here.
    :return: The number 1, then the package in binary KeyValues, as Steam sends it.
    """
    own = {"packageid": packageid, "billingtype": 1, "licensetype": 1, "status": 0, **values}
    apps = (value(str(place), appid) for place, appid in enumerate(appids))
    package = nested(
        str(packageid),
        *(value(name, held) for name, held in own.items()),
        nested("extended"),
        nested("appids", *apps),
        nested("depotids"),
        nested("appitems"),
    )
    return struct.pack("<I", 1) + package + b"\x08"


def told(packageid: int, held: bytes) -> CMsgClientPICSProductInfoResponse.PackageInfo:
    """
    Tell of a package, with the size and the hash Steam gives.

    :param packageid: The package.
    :param held: What it holds, as :func:`contents` packs it.
    :return: Its part of an answer.
    """
    return CMsgClientPICSProductInfoResponse.PackageInfo(
        packageid=packageid,
        change_number=7,
        sha=hashlib.sha1(held[4:], usedforsecurity=False).digest(),
        buffer=held,
        size=len(held),
    )


def archived(packageid: int, held: bytes) -> str:
    """
    Write what the raw archive keeps of a package.

    :param packageid: The package.
    :param held: What it holds, as :func:`contents` packs it.
    :return: The answer's text.
    """
    return json.dumps(MessageToDict(told(packageid, held), preserving_proto_field_name=True))


def written(name: str, held: object, depth: int = 0) -> str:
    """
    Write a value or a block of Steam's KeyValues text.

    :param name: Its name.
    :param held: The value, or what the block holds, by name.
    :param depth: How many blocks it is in.
    :return: The text.
    """
    tabs = "\t" * depth
    if isinstance(held, Mapping):
        inside = "".join(written(key, within, depth + 1) for key, within in held.items())
        return f'{tabs}"{name}"\n{tabs}{{\n{inside}{tabs}}}\n'
    escaped = str(held).replace("\\", "\\\\").replace('"', '\\"')
    return f'{tabs}"{name}"\t\t"{escaped}"\n'


def app_text(appid: int, **blocks: object) -> bytes:
    r"""
    Write what Steam tells of an app.

    :param appid: The app.
    :param \**blocks: What the text holds beside the app's number, such as ``common``.
    :return: The app in KeyValues text, then a zero byte, as Steam sends it.
    """
    return written("appinfo", {"appid": appid, **blocks}).encode() + b"\x00"


def told_app(appid: int, held: bytes) -> CMsgClientPICSProductInfoResponse.AppInfo:
    """
    Tell of an app, with the size and the hash Steam gives.

    :param appid: The app.
    :param held: Its text, as :func:`app_text` writes it.
    :return: Its part of an answer.
    """
    return CMsgClientPICSProductInfoResponse.AppInfo(
        appid=appid,
        change_number=7,
        sha=hashlib.sha1(held[:-1], usedforsecurity=False).digest(),
        buffer=held,
        size=len(held),
    )


def archived_app(appid: int, held: bytes) -> str:
    """
    Write what the raw archive keeps of an app.

    :param appid: The app.
    :param held: Its text, as :func:`app_text` writes it.
    :return: The answer's text.
    """
    sent = MessageToDict(told_app(appid, held), preserving_proto_field_name=True)
    return json.dumps(sent | {"buffer": held.decode().removesuffix("\0")})


class Products:
    """Answers Steam's anonymous user as its client servers do; anyone else fails the test."""

    def __init__(self) -> None:
        """Know the one package of the licenses each logon brings, and no app."""
        self.packages = {17906: contents(17906, 90, 205)}
        """What each package Steam knows holds, by its number."""
        self.packages_asked: list[dict[int, int]] = []
        """The packages each request asks about, with their access tokens, in order."""
        self.apps: dict[int, bytes] = {}
        """What Steam tells of each app, by its number, but for those :attr:`unknown`."""
        self.unknown: set[int] = set()
        """The apps Steam tells nothing of; of any other it tells at least the number."""
        self.apps_asked: list[list[int]] = []
        """The apps each request asks about, in order."""
        self.anonymous_eresult = 1
        """The result the anonymous user's logon gets."""

    def __call__(self, received: Received) -> list[bytes]:
        """
        Answer the anonymous user's logon, or its question about packages or apps.

        :param received: What a client sent.
        :return: The answer; nothing for a message that has none, such as a log-off.
        """
        if received.number not in {LOGON, PRODUCT_INFO, *CALLS}:
            return []
        assert received.header.steamid == Anonymous.steamid, (
            f"no message {received.number} to Steam's client servers was expected"
        )
        if received.number == LOGON:
            answer = welcomed(
                account=Anonymous.steamid,
                eresult=self.anonymous_eresult,
                locked=None,
                licenses=None,
            )
            return [answer]
        return [self._tell(received)]

    def _tell(self, received: Received) -> bytes:
        """
        Tell what packages hold, or what Steam tells its client of apps.

        :param received: The request, for one of the two.
        :return: The answer.
        """
        request = CMsgClientPICSProductInfoRequest.FromString(received.body)
        packages = {package.packageid: package.access_token for package in request.packages}
        apps = [app.appid for app in request.apps]
        if packages:
            self.packages_asked.append(packages)
        if apps:
            self.apps_asked.append(apps)
        answer = CMsgClientPICSProductInfoResponse(
            packages=[
                told(package, self.packages[package])
                for package in packages
                if package in self.packages
            ],
            unknown_packageids=[package for package in packages if package not in self.packages],
            apps=[
                told_app(app, self.apps.get(app, app_text(app)))
                for app in apps
                if app not in self.unknown
            ],
            unknown_appids=[app for app in apps if app in self.unknown],
        )
        header = CMsgProtoBufHeader(jobid_target=received.header.jobid_source)
        return packed(8904, answer, header)
