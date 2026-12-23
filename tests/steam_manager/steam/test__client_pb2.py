"""Tests for the client protocol's messages, as the generated module reads them."""

from steam_manager.steam._client_pb2 import (
    CAuthentication_BeginAuthSessionViaCredentials_Response,
    CMsgProtoBufHeader,
)


def test_an_enum_value_steam_adds_is_still_read() -> None:
    """A kind of confirmation nobody here knows keeps its number, for an error to name it."""
    sent = b"\x22\x02\x08\x63"  # allowed_confirmations (4), 2 bytes: confirmation_type (1) is 99
    answer = CAuthentication_BeginAuthSessionViaCredentials_Response.FromString(sent)

    assert [allowed.confirmation_type for allowed in answer.allowed_confirmations] == [99]


def test_a_missing_result_reads_as_a_failure() -> None:
    """An answer whose header holds no result reads as EResult 2, Fail, never as a success."""
    assert CMsgProtoBufHeader.FromString(b"").eresult == 2
