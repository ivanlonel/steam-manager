"""Archive an account's licenses, and ask Steam what the packages they are for hold."""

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
    from collections.abc import Mapping, MutableSet

    from google.protobuf.message import Message

    from steam_manager.answers import Answer
    from steam_manager.steam._client_pb2 import CMsgClientLicenseList
    from steam_manager.steam.client import SteamClient

__all__ = ["PACKAGES_BATCH", "PACKAGES_INTERVAL", "licenses_answer", "package_info"]

PACKAGES_BATCH: Final = 255
"""The most packages one request asks about, as ArchiSteamFarm does."""
PACKAGES_INTERVAL: Final = 1.0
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


async def package_info(
    client: SteamClient, tokens: Mapping[int, int], *, reported: MutableSet[str]
) -> list[Answer]:
    """
    Ask what packages hold.

    :param client: A connection that logs on, as the anonymous user or as an account.
    :param tokens: Each package's access token, or 0 for none, by packageid; at most
        :data:`PACKAGES_BATCH`.
    :param reported: The fields nothing stores that this run logged so far; new ones are added.
    :return: One answer per package whose contents came, keyed by packageid. The others are only
        logged, be they left out, unknown to Steam or held back: an answer without contents would
        replace one that has them.
    """
    request = CMsgClientPICSProductInfoRequest(
        packages=[
            CMsgClientPICSProductInfoRequest.PackageInfo(packageid=packageid, access_token=token)
            for packageid, token in tokens.items()
        ]
    )
    told = await client.product_info(request, interval=PACKAGES_INTERVAL)
    now = datetime.now(UTC)
    report_unknown(PRODUCT_INFO, _undeclared(told), (), reported)
    found = {package.packageid: _named(package) for package in told.packages if package.buffer}
    report_left_out(PRODUCT_INFO, tokens, found, what="packages")
    return [
        item_answer(Kind.PACKAGE_INFO, item, key=str(packageid), country="", fetched_at=now)
        for packageid, item in found.items()
    ]
