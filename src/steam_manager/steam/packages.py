"""Archive an account's licenses, and ask Steam what their packages hold and of its apps."""

from base64 import b64encode
from collections import defaultdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from google.protobuf.json_format import MessageToDict
from google.protobuf.unknown_fields import UnknownFieldSet

from steam_manager.answers import Kind
from steam_manager.steam._client_pb2 import CMsgClientPICSProductInfoRequest
from steam_manager.steam.client import PRODUCT_INFO
from steam_manager.steam.webapi import item_answer, report_left_out, report_unknown

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, MutableSet

    from google.protobuf.message import Message

    from steam_manager.answers import Answer
    from steam_manager.steam._client_pb2 import (
        CMsgClientLicenseList,
        CMsgClientPICSProductInfoResponse,
    )
    from steam_manager.steam.client import SteamClient

__all__ = ["PRODUCTS_BATCH", "PRODUCTS_INTERVAL", "app_info", "licenses_answer", "package_info"]

PRODUCTS_BATCH: Final = 255
"""The most packages or apps one request asks about, as ArchiSteamFarm does."""
PRODUCTS_INTERVAL: Final = 1.0
"""The seconds to leave between two such requests."""


def _undeclared(message: Message) -> dict[str, object]:
    """
    Read the fields of a message that ``_client.proto`` doesn't declare.

    :param message: The message; those inside it are read on their own.
    :return: Each field's values by its number, bytes in base64.
    """
    found: defaultdict[str, list[int | str]] = defaultdict(list)
    for field in UnknownFieldSet(message):  # type: ignore[attr-defined]  # its stub can't iterate
        value = field.data
        found[str(field.field_number)].append(
            value if isinstance(value, int) else b64encode(value).decode()
        )
    return dict(found)


def _named(message: Message) -> dict[str, object]:
    """
    Turn a message into protobuf's own JSON form, whole.

    :param message: The message.
    :return: Each field it holds by its name, or by its number when none is declared.
    """
    return MessageToDict(message, preserving_proto_field_name=True) | _undeclared(message)


def licenses_answer(steamid: int, sent: CMsgClientLicenseList) -> Answer:
    """
    Make an answer of the licenses a logon brought.

    :param steamid: The account's SteamID64, which keys the answer.
    :param sent: The licenses.
    :return: The answer. It holds their packages' access tokens, to ask what those hold with.
    """
    item = _named(sent) | {"licenses": [_named(license_) for license_ in sent.licenses]}
    return item_answer(
        Kind.LICENSES, item, key=str(steamid), country="", fetched_at=datetime.now(UTC)
    )


async def _told(
    client: SteamClient, request: CMsgClientPICSProductInfoRequest, reported: MutableSet[str]
) -> CMsgClientPICSProductInfoResponse:
    """
    Ask about packages or apps, and log once a run what Steam adds around them.

    :param client: A connection that logs on.
    :param request: What is asked about.
    :param reported: The fields nothing stores that this run logged so far; new ones are added.
    :return: What Steam told.
    """
    told = await client.product_info(request, interval=PRODUCTS_INTERVAL)
    report_unknown(PRODUCT_INFO, _undeclared(told), (), reported)
    return told


def _answers(
    kind: Kind, asked: Collection[int], found: Mapping[int, Mapping[str, object]], *, what: str
) -> list[Answer]:
    """
    Make an answer of each package or app whose contents came, and log the others.

    Be the others left out, unknown to Steam or held back, an answer without contents would
    replace one that has them.

    :param kind: What the answers are about.
    :param asked: The numbers of those asked about.
    :param found: What Steam told of each whose contents came, by its number.
    :param what: What they are.
    :return: The answers, each keyed by its number.
    """
    now = datetime.now(UTC)
    report_left_out(PRODUCT_INFO, asked, found, what=what)
    return [
        item_answer(kind, item, key=str(number), country="", fetched_at=now)
        for number, item in found.items()
    ]


async def package_info(
    client: SteamClient, tokens: Mapping[int, int], *, reported: MutableSet[str]
) -> list[Answer]:
    """
    Ask what packages hold.

    :param client: A connection that logs on, as the anonymous user or as an account.
    :param tokens: Each package's access token, or 0 for none, by packageid; at most
        :data:`PRODUCTS_BATCH`.
    :param reported: The fields nothing stores that this run logged so far; new ones are added.
    :return: One answer per package whose contents came, keyed by packageid; the others are only
        logged.
    """
    request = CMsgClientPICSProductInfoRequest(
        packages=[
            CMsgClientPICSProductInfoRequest.PackageInfo(packageid=packageid, access_token=token)
            for packageid, token in tokens.items()
        ]
    )
    told = await _told(client, request, reported)
    found = {package.packageid: _named(package) for package in told.packages if package.buffer}
    return _answers(Kind.PACKAGE_INFO, tokens, found, what="packages")


async def app_info(
    client: SteamClient, appids: Collection[int], *, reported: MutableSet[str]
) -> list[Answer]:
    r"""
    Ask what Steam tells its own client of apps.

    No access token is asked for: Steam gives next to none for the apps it tells little of.

    :param client: A connection that logs on, as the anonymous user or as an account.
    :param appids: The apps; at most :data:`PRODUCTS_BATCH`.
    :param reported: The fields nothing stores that this run logged so far; new ones are added.
    :return: One answer per app whose text came, keyed by appid; the others are only logged. The
        text goes in as it is, without the zero byte that ends it; a byte that isn't UTF-8 shows
        as its number, such as ``\xe9``.
    """
    request = CMsgClientPICSProductInfoRequest(
        apps=[CMsgClientPICSProductInfoRequest.AppInfo(appid=appid) for appid in appids]
    )
    told = await _told(client, request, reported)
    found = {
        app.appid: _named(app)
        | {"buffer": app.buffer.removesuffix(b"\x00").decode(errors="backslashreplace")}
        for app in told.apps
        if app.buffer
    }
    return _answers(Kind.APP_INFO, appids, found, what="apps")
