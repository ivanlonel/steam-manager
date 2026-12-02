"""Call Steam's Web API, and turn what Steam returns into answers for the raw archive."""

import json
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from steam_manager.answers import Answer, Kind

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    import httpx

    from steam_manager.transport import Transport

WEB_API: Final = "https://api.steampowered.com"
"""The host of Steam's Web API."""
STORE: Final = "https://store.steampowered.com"
"""The host of the store's own pages and their JSON endpoints."""
STEAM: Final = "steam"
"""The source name of every answer Steam gives."""

_LOGGER: Final = logging.getLogger(__name__)


def item_answer(kind: Kind, item: Mapping[str, object], *, key: str, country: str) -> Answer:
    """
    Make an answer from one item of a batched answer, such as one app of a ``GetItems`` batch.

    :param kind: What the item is.
    :param item: The item, as Steam sent it.
    :param key: What the item is about, such as its appid.
    :param country: The store country it was asked in, or ``""``.
    :return: The answer, with the item as compact JSON.
    """
    body = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
    return Answer(STEAM, kind, key, country, body, datetime.now(UTC))


def response_answer(
    kind: Kind, response: httpx.Response, *, key: str, country: str = ""
) -> Answer:
    """
    Make an answer from a whole response, keeping its text as it came.

    :param kind: What the response is about.
    :param response: The response.
    :param key: What it is about within its kind.
    :param country: The store country it was asked in, or ``""``.
    :return: The answer.
    """
    return Answer(STEAM, kind, key, country, response.text, datetime.now(UTC))


def is_json(response: httpx.Response) -> str | None:
    """
    Tell whether an answer is JSON, as the store's own endpoints send unless they fail.

    :param response: The answer.
    :return: ``None`` when it is, else ``"not JSON"``.
    """
    try:
        response.json()
    except ValueError:
        return "not JSON"
    return None


def has_response(response: httpx.Response) -> str | None:
    """
    Tell whether a Web API answer is JSON holding a ``response`` object.

    :param response: The answer.
    :return: ``None`` when it does, else what is wrong with it.
    """
    try:
        body = response.json()
    except ValueError:
        return "not JSON"
    if isinstance(body, dict) and isinstance(body.get("response"), dict):
        return None
    return "no response object"


async def call(
    transport: Transport,
    interface: str,
    method: str,
    *,
    interval: float,
    input_json: Mapping[str, object] | None = None,
    params: Mapping[str, str] | None = None,
    post: bool = False,
    allow: Collection[int] = (),
    check: Callable[[httpx.Response], str | None] | None = None,
) -> httpx.Response:
    """
    Ask a Web API method, retrying any answer that isn't a JSON ``response`` object.

    :param transport: Sends the request.
    :param interface: The interface, such as ``IStoreBrowseService``.
    :param method: The method, such as ``GetItems``.
    :param interval: The seconds to leave after the previous request to the host ended.
    :param input_json: The method's input, sent as the ``input_json`` parameter: in the form
        body of a POST, else in the query string.
    :param params: Plain parameters, such as an ``access_token``, always in the query string.
    :param post: Whether the method is asked by POST, as some answer nothing else.
    :param allow: Statuses besides 2xx that are answers rather than failures.
    :param check: Rejects an answer that has a response object but not what was asked for.
    :return: The answer.
    """
    query = dict(params or {})
    form = (
        {} if input_json is None else {"input_json": json.dumps(input_json, separators=(",", ":"))}
    )

    def checked(response: httpx.Response) -> str | None:
        return has_response(response) or (None if check is None else check(response))

    url = f"{WEB_API}/{interface}/{method}/v1/"
    if post:
        return await transport.post(
            url, interval=interval, params=query, data=form, allow=allow, check=checked
        )
    return await transport.get(
        url, interval=interval, params=query | form, allow=allow, check=checked
    )


def report_unknown(
    method: str, found: Mapping[str, object], known: Collection[str], reported: set[str]
) -> None:
    """
    Log the fields of a batched answer's envelope that nothing stores, once per run.

    Only a batched answer's items reach the raw archive, so a field Steam adds around them could
    be reported nowhere else.

    :param method: The method that answered, such as ``Query``.
    :param found: The envelope, as ``{"metadata": {...}, "ids": [...], "store_items": [...]}``.
    :param known: The dotted paths of the envelope that the endpoint reads or knows it ignores.
    :param reported: The paths logged so far in this run; new ones are added.
    """
    paths: set[str] = set()
    for key, value in found.items():
        if value in (None, [], {}):
            continue
        if isinstance(value, dict) and any(path.startswith(f"{key}.") for path in known):
            paths.update(
                f"{key}.{inner}"
                for inner, inner_value in value.items()
                if f"{key}.{inner}" not in known and inner_value not in (None, [], {})
            )
        elif key not in known:
            paths.add(key)
    if new := sorted(paths - reported):
        reported.update(new)
        _LOGGER.warning("%s sent fields nothing stores: %s", method, ", ".join(new))
