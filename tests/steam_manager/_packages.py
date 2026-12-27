"""Packages and apps as Steam tells its client of them, for the tests that ask or load them."""

import hashlib
import json
import struct
from collections.abc import Mapping

from google.protobuf.json_format import MessageToDict

from steam_manager.steam._client_pb2 import CMsgClientPICSProductInfoResponse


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
