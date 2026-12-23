# Steam Client Sign-in, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a profile signs in as a Steam client, over Steam's own client protocol, instead of as the mobile app over HTTPS.

**Architecture:** two pull requests. **A** adds the connection: `Transport` opens WebSockets, and `steam/client.py` speaks to
Steam's client servers (connect, log on, call a method, log off). Nothing uses it yet. **B** moves the sign-in onto it, keeps a
machine ID and the day's access token beside the refresh token, and retires the mobile app's sign-in. A live check follows, only
when the owner says so, and the release waits for it.

**Tech stack:** `websockets~=17.4` and `protobuf~=7.37.1` (both new to the application), `types-protobuf` for the type checkers,
`grpcio-tools` run apart to generate one module, httpx2 through `Transport`, keyring, cyclopts, FastAPI.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *The account* and *Transport* (normative; Task 1 amends it).
**Roadmap:** `docs/superpowers/plans/README.md`, *Steam client sign-in*.
**This file** is committed as `docs/superpowers/plans/2026-12-23-steam-client-signin.md` with Task 1.

## Context

ADR 0001 decided that steam-manager speaks the client protocol itself, over WebSocket, with `protobuf` modules generated from
SteamDatabase/Protobufs, once a stage needs it. On 2026-12-23 the owner moved that need forward: the sign-in part of milestone 5
comes before part 4 of the cloud copies. Licenses, PICS and library collections stay in milestone 5.

**The owner's answers (2026-12-23):**

1. **The sign-in is a Steam client's, as ArchiSteamFarm's is**, and an old mobile sign-in is never used again: commands say to
   run `signin`, and nothing is sent with it.
1. **The live check is slow on purpose**: one sign-in on one machine, reads first, then at most one signed-in sync a day for a
   week, then one wishlist change and its undo. No other tool signs the account in meanwhile. The release waits for all of it.
1. **Part 4 of the cloud copies can go ahead during that week**, as it needs nothing from Steam.

**What was read on 2026-12-23** (SteamKit, ArchiSteamFarm, node-steam-session, node-steam-user, SteamDatabase/Protobufs):

- **Servers:** `GET ISteamDirectory/GetCMListForConnect/v1?cellid=0&cmtype=websockets&realm=steamglobal&maxcount=N` needs no key
  and answers `response.serverlist[]`, each with `endpoint` and `wtd_load`. Connect to `wss://<endpoint>/cmsocket/`.
- **Frames:** a little-endian uint32 of the message's number with bit 31 set, a uint32 of the header's length, a
  `CMsgProtoBufHeader`, the body. `CMsgMulti` holds several, each after its uint32 length, gzipped when `size_unzipped` is set.
- **Numbers** (`enums_clientserver.proto`): Multi 1, ServiceMethodResponse 147, ServiceMethodCallFromClient 151,
  ClientHeartBeat 703, ClientLogOff 706, ClientLogOnResponse 751, ClientLoggedOff 757, ClientLogon 5514,
  ServiceMethodCallFromClientNonAuthed 9804, ClientHello 9805.
- **First message:** `ClientHello` with `protocol_version` 65581. A method is called by `target_job_name`, such as
  `Authentication.BeginAuthSessionViaQR#1`, with a `jobid_source` that its answer gives back as `jobid_target`.
- **Logon:** `CMsgClientLogon.access_token` takes the refresh token, and the header the account's SteamID. SteamKit also sends
  the logon ID (twice, once in a deprecated field), `client_package_version` 1771, `should_remember_password`,
  `supports_rate_limit_response`, `chat_mode` 2, `client_language`, `client_os_type`, `machine_name` and `machine_id`.
- **Results:** 48 (TryAnotherCM) and 20 (ServiceUnavailable) mean another server. ArchiSteamFarm drops its refresh token on 5, 15
  and 27; 26 (Revoked) and 121 (InvalidSignature) mean the same.
- **Since 2025-04-30** Steam renews a client's sign-in only over a logged-on connection (node-steam-session's documentation).
- **The machine ID** is a binary KeyValues object, `MessageObject`, of three SHA-1 hashes named `BB3`, `FF2` and `3B3`;
  node-steam-user has a documented mode that keeps a random one.

### Builder's calls (say so if you disagree with one)

- **`Transport` opens the WebSockets too**, through an injected `dial`, so that a command still gets one object that reaches the
  network and a test still replaces one object.
- **A `SteamClient` connects when first asked, and again after a lost connection**, on another server, at most three servers a
  call (two in the browser, whose requests are retried once). A lost answer is asked again, as over HTTPS today.
- **One call at a time, read in place**: no background reader. A heartbeat task keeps a logged-on connection alive.
- **Enum fields are declared `int32`**: the bytes are the same, and proto2 hides an enum value it doesn't know, which an error is
  to name.
- **The generated module is private** (`steam/_client_pb2.py`), so the docs and the package lists leave it out, and no hook
  touches it. `just protos` writes it again.
- **The handshake names nothing**: no `User-Agent` and no compression, as SteamKit's. The logon's `machine_name` is
  `steam-manager`.
- **The logon ID is worked out from the machine ID**, so it stays the same and never meets ArchiSteamFarm's 1242 or the Steam
  client's own.
- **A kept access token serves while it lasts six more hours**, longer than any signed-in part of a sync, and once Steam still
  takes it: one small request asks, so a sign-in ended at Steam is noticed at once.
- **The machine ID outlives a sign-out**, as a computer's would, and goes with `profile remove`.
- **An old sign-in is told by its token's audience**: a client's holds `client`. `signout` and `signin` forget an old one, send
  nothing, and say to remove it from the account's authorized devices.
- **The browser holds one connection per sign-in** between the page's polls, closed after a minute without one: a connection per
  poll would be twelve a minute, and ArchiSteamFarm leaves ten seconds between two.

## Global Constraints

- "**Secrets never leak.** No token, key or cookie, and no query string of a URL this application requests, in a log line, an
  exception message, an export or the repository." Messages of the protocol are never logged: their text holds tokens.
- "**Private data stays private.** … Test fixtures recorded from Steam are sanitized of account data before they are committed."
- **Until the owner says go, nothing is sent to Steam from an account.** The one live test this stage adds is anonymous.
- Never set a persona state, report a game, or read or send anything else a logged-on client could.
- Test first: every production change has a test seen failing. Mirrored test files; 90% branch coverage.
- Dependencies are declared by the change that first imports them. Docstrings, typing, suppressions and `__all__` as `CLAUDE.md`
  says. English only. Conventional Commits with a body that says why.
- A sync may run from the main checkout: work in a worktree with its own environment, as `CLAUDE.md` says.

## Review Focus

1. **A server that accepts the connection and never answers, or closes it mid-call.** The call goes to another server and ends
   with one error that names no address and no token. Task 4: `test_a_silent_server_is_left_for_another`,
   `test_a_dropped_connection_is_left_for_another`.
1. **Steam refuses the logon for a reason that isn't the sign-in's end** (a rate limit, maintenance, a locked account). The
   sign-in is kept, and no message says to sign in again. Task 8: `test_a_logon_refused_for_now_keeps_the_sign_in`.
1. **A big account's logon is followed by messages larger than a megabyte.** The connection stays up. Task 3:
   `test_a_large_message_arrives`.
1. **The sign-in was ended at Steam while its access token is kept here.** The same command finds out and says to sign in again.
   Task 8: `test_a_kept_token_steam_refuses_is_renewed`.
1. **A profile signed in by an earlier version upgrades.** Every command says what to run, and nothing reaches Steam with the old
   token. Task 8: `test_an_old_sign_in_sends_nothing`; Task 9: `test_signout_of_an_old_sign_in_says_what_is_left`.

## Pull request A: the connection

### Task 1: The order of the stages, and the design

**Files:** `docs/superpowers/plans/README.md`, `docs/superpowers/specs/2026-11-14-steam-manager-design.md` (*Sources*,
*Transport*, *Later milestones*), this file.

- [ ] Roadmap: a section *Steam client sign-in* after *Cloud copies*' table, with parts A, B and the live check; the opening
  paragraph and *Cloud copies* say that it comes before part 4.
- [ ] Spec, *Sources*: "**Steam client protocol**, implemented in-house: the sign-in first, licenses, PICS and library collections
  in milestone 5". *Later milestones*: the sign-in's part named before milestone 5. *Transport*: WebSockets, the client servers,
  their retries and what is never logged.
- [ ] Commit: `docs: plan the Steam client sign-in`.

### Task 2: The messages

**Files:** create `src/steam_manager/steam/_client.proto`, generated `_client_pb2.py` and `_client_pb2.pyi`; modify
`pyproject.toml`, `uv.lock`, `.pre-commit-config.yaml`, `justfile`; test `tests/steam_manager/steam/test__client_pb2.py`.

**Produces:** the module `steam_manager.steam._client_pb2`: `CMsgProtoBufHeader`, `CMsgMulti`, `CMsgIPAddress`,
`CMsgClientHello`, `CMsgClientHeartBeat`, `CMsgClientLogon`, `CMsgClientLogonResponse`, `CMsgClientLogOff`,
`CMsgClientLoggedOff`, and the requests and answers of the seven `Authentication` methods the sign-in uses, with upstream's names
and field numbers.

- [ ] Test: `test_an_enum_value_steam_adds_is_still_read` (an `AllowedConfirmation` of type 99 reads as 99) and
  `test_a_missing_result_reads_as_a_failure` (a header without `eresult` reads as 2). See both fail: no module.
- [ ] Write the `.proto` from upstream at a named commit, and the recipe `just protos`:
  `uv run --isolated --no-project --with grpcio-tools==1.86.1 python -m grpc_tools.protoc --proto_path=src --python_out=src --pyi_out=src src/steam_manager/steam/_client.proto`.
- [ ] Declare `protobuf~=7.37.1` and, in the `type` group, `types-protobuf`; leave the generated files out of the hooks, ruff and pylint.
- [ ] Tests pass, `just check`'s linters pass. Commit: `feat(steam): add the client protocol's messages`.

### Task 3: A WebSocket from the transport

**Files:** modify `src/steam_manager/transport.py`, `pyproject.toml`, `uv.lock`; test `tests/steam_manager/test_transport.py`.

**Produces:**

```python
class Socket(Protocol):  # send(bytes), recv() -> str | bytes, close(), as websockets' connections have
type Dial = Callable[[str], Awaitable[Socket]]
async def open_socket(url: str) -> Socket
class Transport:
    def __init__(self, client, *, clock=…, sleep=…, dial: Dial = open_socket) -> None
    async def dial(self, url: str) -> Socket                      # RequestFailedError, status None
    def paced(self, name: str, interval: float) -> AbstractAsyncContextManager[None]
```

- [ ] Tests, against a `websockets` server on 127.0.0.1: `test_a_socket_carries_bytes_both_ways`,
  `test_a_large_message_arrives` (2 MiB), `test_a_refused_socket_names_the_endpoint_only` (a URL with a query string; the message
  holds neither the query nor the error's own text), `test_a_handshake_refused_fails` (HTTP 503),
  `test_the_handshake_names_no_client`, `test_frames_are_never_logged` (root logger at `DEBUG`). With the fake clock:
  `test_paced_blocks_leave_the_interval_between_them`.
- [ ] `open_socket`: `websockets.asyncio.client.connect` with `user_agent_header=None`, `compression=None`, `max_size` 64 MiB,
  `close_timeout` 2 s. The `websockets` logger joins those kept at `WARNING`.
- [ ] Commit: `feat(transport): open WebSockets`.

### Task 4: Calling a method, signed out

**Files:** create `src/steam_manager/steam/client.py`, `tests/steam_manager/_cm.py` (a fake client server, in memory or served on
127.0.0.1), `tests/steam_manager/steam/test_client.py`.

**Produces:**

```python
@dataclass(frozen=True, slots=True)
class Reply[M: Message]:
    eresult: int
    body: M
class SteamClient:  # an async context manager; connects when first asked
    def __init__(self, transport: Transport, logon: Logon | None = None, *, patience: float = 10.0) -> None
    async def call[M: Message](self, method: str, request: Message, answer: type[M], *, interval: float) -> Reply[M]
    async def close(self) -> None
```

- [ ] Tests: `test_a_call_says_hello_then_asks` (the exact messages sent, in order), `test_answers_to_other_jobs_are_passed_over`,
  `test_an_answer_inside_a_gzipped_multi_is_found`, `test_a_refusal_comes_back_with_its_result`,
  `test_calls_share_one_connection_and_leave_the_interval`, `test_a_busy_server_is_left_for_another` (48, then 20),
  `test_an_old_style_logon_answer_means_another_server`, `test_a_silent_server_is_left_for_another`,
  `test_a_dropped_connection_is_left_for_another`, `test_an_unreadable_message_is_left_for_another`,
  `test_the_third_server_is_the_last`, `test_a_hurried_transport_tries_two`, `test_no_server_listed_is_an_error`,
  `test_a_closed_client_makes_no_more_calls`, and a property: no error and no log line holds a secret of a request.
- [ ] Commit: `feat(steam): call methods on Steam's client servers`.

### Task 5: Logging on

**Files:** modify `steam/client.py` and its tests.

**Produces:**

```python
@dataclass(frozen=True, slots=True)
class Logon:
    steamid: int
    refresh_token: str  # not in its repr
    machine_id: str
class LogonRefusedError(FetchError):  # .eresult
def os_type() -> int  # EOSType of this computer
```

- [ ] Tests: `test_a_logon_sends_what_steamkit_sends` (each field), `test_the_machine_id_is_three_hashes` (155 bytes, the names in
  order, stable), `test_the_logon_id_is_stable_and_our_own`, `test_calls_after_a_logon_are_the_accounts` (number 151, the
  session's id, the SteamID), `test_a_refused_logon_says_its_result`, `test_a_logon_told_to_go_elsewhere_does`,
  `test_a_logged_on_client_beats`, `test_leaving_logs_off_then_closes`, `test_a_session_steam_ends_is_begun_again`,
  `test_nothing_else_is_ever_sent` (no status, no game), `test_os_type_of_each_system` (parametrized).
- [ ] Commit: `feat(steam): log an account on to a client server`.

### Task 6: The pull request

- [ ] A live test, anonymous: a QR sign-in begun over the connection answers a challenge URL (`-m live`; run once no sync runs).
- [ ] `CLAUDE.md`: what the next agent needs to know of the protocol. `docs/conf.py`: protobuf's types aren't linked.
- [ ] `just check`, a fresh docs build, the pull request, one reviewer, one fix pass, merge by rebase.

## Pull request B: the sign-in

### Task 7: Signing in over the connection

**Files:** `steam/signin.py`, its tests, `tests/steam_manager/_accounts.py` (its `Auth` answers as a client server).

**Produces:** `begin_qr`, `poll_qr`, `begin_password`, `submit_code` and `poll_password` take a `SteamClient` in place of the
transport; `renew_access(transport, logon, *, replace=False)` and `revoke(transport, logon)` log on for themselves;
`Claims.audience: frozenset[str]`; `MOBILE_APP` goes.

- [ ] Tests: the device's details (`platform_type` 1, `website_id` `Client`, this computer's `os_type`, the name `steam-manager`,
  no machine ID), each present behaviour of the codes and polls, a renewal's messages in order, a dead sign-in's results
  (5, 15, 26, 27, 121) as `SignInError`, any other as `LogonRefusedError`, and a revocation whose session ends first.
- [ ] Commit: `feat(signin)!: sign in as a Steam client`.

### Task 8: What a profile keeps

**Files:** `credentials.py`, `actions/profiles.py`, their tests.

**Produces:** `machine_id(store, steamid) -> str` (made once), `access_token` as today, reusing the kept one;
`remember` and `forget` drop the kept access token; `forget_machine_id`.

- [ ] Tests: `test_a_kept_token_serves_without_a_logon`, `test_a_token_near_its_end_is_renewed`,
  `test_a_kept_token_steam_refuses_is_renewed`, `test_a_logon_refused_for_now_keeps_the_sign_in`,
  `test_an_old_sign_in_sends_nothing`, `test_the_machine_id_outlives_a_sign_out`, `test_removing_a_profile_forgets_everything`,
  `test_a_store_that_cannot_keep_the_token_still_serves`, each entry under 1,280 characters.
- [ ] Commit: `feat(signin): reuse a day's access token`.

### Task 9: The commands

**Files:** `actions/signin.py`, `cli/signin.py`, their tests.

- [ ] One connection for a whole sign-in; `sign_out` returns what to say; an old sign-in is forgotten, and the line says what is
  left at Steam. Test: `test_signout_of_an_old_sign_in_says_what_is_left`.
- [ ] Commit with Task 7 if the build needs it whole.

### Task 10: The browser

**Files:** `web/signin.py`, its tests.

- [ ] The sign-ins' own event loop, in one thread, holds each waiting sign-in's connection between polls and closes it after a
  minute without one. Tests: `test_polls_share_one_connection`, `test_a_sign_in_nobody_polls_closes_its_connection`,
  `test_a_poll_after_that_connects_again`.
- [ ] Commit: `feat(web): hold a sign-in's connection between polls`.

### Task 11: The words

- [ ] `docs/usage/signin.md`, the spec's *The account* and *Commands*, ADR 0007, `GLOSSARY.md` (*Machine ID*), `CHANGELOG.md`
  (what an upgrade asks of the user), the roadmap's owed item on replaced refresh tokens.
- [ ] `just check`, a fresh docs build, the pull request, one reviewer, one fix pass, merge by rebase.

## Live check: only when the owner says go

- [ ] The old `steam-manager` entries are removed from the account's authorized devices; one QR sign-in, on one machine.
- [ ] Reads, once: library, achievements, notes, ignored apps, wishlist and categories, and one app's tags. A client's token that
  can't read one of them stops the stage for a decision.
- [ ] For a week, at most one signed-in sync a day, with no new sign-in, sign-out or Steam write.
- [ ] One wishlist change and its undo; a tag, on another day, if the owner agrees; one sign-out, seen gone from the authorized
  devices.
- [ ] The spec and `docs/usage/signin.md` say what was seen; then the release.
