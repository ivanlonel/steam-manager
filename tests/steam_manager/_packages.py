"""Packages as Steam tells of them, for the tests that ask about them or load them."""

import hashlib
import json
import struct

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
    Pack a number of 32 bits or a text of Steam's binary KeyValues.

    :param name: Its name.
    :param held: The number or the text.
    :return: The value, packed.
    """
    if isinstance(held, int):
        return b"\x02" + name.encode() + b"\x00" + struct.pack("<i", held)
    return b"\x01" + name.encode() + b"\x00" + held.encode() + b"\x00"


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
