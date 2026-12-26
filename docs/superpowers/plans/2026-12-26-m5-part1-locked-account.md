# Licenses and App Info, Part 1: a Locked Account, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** when Steam has locked an account, a run says so, renews nothing and asks nothing that needs its sign-in.

**Architecture:** the client connection learns of a lock in three ways: the flags in a logon's answer, the account state Steam
sends right after it unasked, and a logon refused with 73. A call on a locked account raises `AccountLockedError`, a `FetchError`,
which syncs and Steam writes already report without advising `signin`. Ending a sign-in goes ahead all the same.

**Tech stack:** nothing new: `protobuf` and `websockets`; `grpcio-tools`, run apart, writes the messages' module.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Licenses and app info (milestone 5)* (normative).
**Roadmap:** `docs/superpowers/plans/README.md`, *Licenses and app info*.

## Context

The owner decided on 2026-12-26 that "when Steam has locked the account, a sync says so and asks nothing that needs the sign-in",
and that this comes first, before the parts that need checks on an account. Today a lock shows only as a step that fails, or not
at all.

**What the code showed (2026-12-26):**

- `SteamClient._wait` drops what follows the message it waits for in the same frame, so a state that Steam puts in the frame of
  the logon's answer would be lost.
- Only two calls log the account on: `renew_access` and `revoke`, each over a connection of its own.
- `access` (`actions/sync.py`) hands a `FetchError` to syncs and to Steam writes alike. A sync then ends its summary
  `Sign-in: <error>.` with code 1, after the steps that need no sign-in, and a write sends nothing and says why.

### Builder's calls (say so if you disagree with one)

- **What reaches Steam stays the same**: the same logon, the same calls, as many of them. A session can last longer: about a
  second, until the state arrives, or ten more when it never does.
- **`signout` ends a locked account's sign-in**, without waiting for the state: its user asked for it. `signin` and
  `profile remove`, which end one the same way, do too. Only a logon refused with 73 stops them, and then the sign-in is kept.
- **Debug lines say whether the state came, and what it says**: part 4's check on the owner's account reads them.
- **The client sign-in's five last minors are settled here**, in the code this part touches or two stages old. Three are fixed.
  Two are dropped, both about naming an earlier version's sign-in after something else failed: each profile meets that once, at
  its upgrade to 0.5.0. The sixth goes with the live check's documentation.

## Global Constraints

- "The account sends Steam nothing new." Every test of a connection compares the numbers of the messages sent.
- A renewal logs on three times at most, 10 s apart, as now.
- "**Secrets never leak.**" Messages are never logged or quoted in an error: their text holds the tokens they carry.
- `_client.proto` declares only the messages and fields used, with upstream's names and numbers; `just protos` writes
  `_client_pb2.py` and its `.pyi`, never a hand.
- Test first, each test seen failing. Mirrored test files; 90% branch coverage. Docstrings, typing, suppressions and `__all__` as
  `CLAUDE.md` says. The spec and the docs change in the commit that changes the behaviour.
- No step contacts Steam, and no live test runs. The repository is public: nothing here speaks of any real account.
- The work stays in its worktree (`.claude/worktrees/m5-design`, `uv run` for everything), and the main checkout as it is while a
  sync runs. The pull request merges after the v0.5.0 tag.

## Review Focus

1. **Steam never sends the account's state.** The renewal goes on once the patience runs out, over the same connection. Task 1:
   `test_a_state_that_never_comes_holds_up_no_call`.
1. **The connection drops between the logon's answer and the state.** One other server is asked, ten seconds later. Task 1:
   `test_a_server_lost_before_the_state_is_left_for_another`.
1. **The state comes behind a large account's licenses, megabytes of them.** It is still read. Task 1:
   `test_the_state_is_read_wherever_it_comes`.
1. **The lock ends.** The next run renews with the same sign-in, and nobody signs in again. Task 2:
   `test_a_lock_that_ends_needs_no_new_sign_in`.
1. **The user of a locked account signs out.** The sign-in is ended at Steam. Task 2:
   `test_a_locked_accounts_sign_in_can_be_ended`.

### Task 1: The connection tells a locked account

**Files:** modify `src/steam_manager/steam/_client.proto`, `src/steam_manager/steam/client.py`; test
`tests/steam_manager/_cm.py`, `tests/steam_manager/steam/test_client.py`.

**Produces:**

```python
class AccountLockedError(FetchError):  # client.py, in __all__; takes nothing
    # str: "Steam has locked this account; the Steam client says why"

async def call[M: Message](  # SteamClient; raises AccountLockedError unless even_locked
    self, method: str, request: Message, answer: type[M], *, interval: float, even_locked: bool = False
) -> Reply[M]

# _cm.py: what follows a logon's answer; locked=None sends no state
def welcomed(*, account, eresult=1, heartbeat=0, cell_id=0, flags: int = 0, locked: bool | None = False) -> bytes
def welcoming(reaction, *, …, flags: int = 0, locked: bool | None = False) -> Reaction  # the same two, passed on
```

- [ ] Rename the branch to `m5-locked-account` and commit this plan: `docs(plans): plan the locked account`.
- [ ] `_client.proto`: `optional uint32 account_flags = 6;` in `CMsgClientLogonResponse`, and under a
  `// steammessages_clientserver.proto` line a `CMsgClientIsLimitedAccount` that holds `optional bool bis_locked_account = 3;`
  alone. Run `just protos`.
- [ ] `_cm.py`: `welcomed` puts `flags` in the logon's answer, and after the licenses it already sends a message 5430 with
  `locked`, or none for `None`; `welcoming` passes both on. `uv run pytest tests/steam_manager` passes as before.
- [ ] Write the tests:

```python
LOCKDOWN: Final = 0x0080_0000  # EAccountFlags


@pytest.mark.parametrize(
    "reaction",
    [
        welcoming(answering(OURS), flags=LOCKDOWN, locked=None),
        welcoming(answering(OURS), locked=True),
    ],
    ids=["by its flags", "by its state"],
)
def test_a_locked_account_is_asked_nothing(reaction: Reaction) -> None:
    servers = FakeCM(reaction)
    with pytest.raises(AccountLockedError) as caught:
        polled(servers, logon=LOGON)
    assert str(caught.value) == "Steam has locked this account; the Steam client says why"
    assert isinstance(caught.value, FetchError)
    assert servers.numbers == [9805, 5514, 706]
    assert servers.open == 0


def test_a_logon_refused_to_a_locked_account_says_so() -> None:
    servers = FakeCM(welcoming(answering(OURS), eresult=73))
    with pytest.raises(AccountLockedError):
        polled(servers, logon=LOGON)
    assert servers.numbers == [9805, 5514]


@pytest.mark.parametrize("together", [True, False])
def test_the_state_is_read_wherever_it_comes(*, together: bool) -> None:
    state = CMsgClientIsLimitedAccount(bis_locked_account=True)
    welcome = [
        packed(751, CMsgClientLogonResponse(eresult=1)),
        packed(780, bytes(2**22)),
        packed(5430, state),
    ]
    frames = [bundled(*welcome)] if together else welcome
    with pytest.raises(AccountLockedError):
        polled(FakeCM(lambda received: frames if received.number == 5514 else ()), logon=LOGON)


def test_a_state_that_never_comes_holds_up_no_call() -> None:
    servers = FakeCM(welcoming(answering(OURS), locked=None))
    assert polled(servers, logon=LOGON).body == OURS
    assert servers.numbers == [9805, 5514, 151, 706]


def test_a_server_lost_before_the_state_is_left_for_another() -> None:
    def lost(received: Received) -> list[bytes | None]:
        return [welcomed(account=ACCOUNT, locked=None), None] if received.number == 5514 else []

    clock = FakeClock()
    servers = FakeCM(lost, welcoming(answering(OURS)))
    assert polled(servers, servers.transport(clock), LOGON).body == OURS
    assert servers.numbers.count(5514) == 2
    assert clock.sleeps == [10.0]


def test_a_locked_account_can_be_asked_all_the_same() -> None:
    servers = FakeCM(welcoming(answering(OURS), flags=LOCKDOWN, locked=None))
    # client.call(METHOD, PollRequest(), PollAnswer, interval=0.0, even_locked=True), in asyncio.wait_for(…, 3)
    # with the usual patience of ten seconds: the answer is OURS, so nothing waited for the state
```

- [ ] Run `uv run pytest tests/steam_manager/steam/test_client.py`: the new tests fail, first for want of `AccountLockedError`.
- [ ] Implement in `client.py`. `_Kind` gains `ACCOUNT_STATE = 5430`. `_wait` goes on from where the last one stopped in a
  frame, and leaving a server forgets that rest and what was known of a lock. `_log_on` raises `AccountLockedError` for 73, and
  notes a lock its answer's flags give. `_ask`, unless `even_locked`, waits once per session for the state, a full patience of its
  own, when the flags gave no lock. Silence there loses no server; a dropped connection does.
- [ ] The tests pass, as do `uv run pytest tests/steam_manager` and `just lint` and `just type-check`.
- [ ] Commit: `feat(steam): tell a locked account at its logon`.

### Task 2: A run on a locked account

**Files:** modify `src/steam_manager/steam/signin.py`, `GLOSSARY.md`, `CHANGELOG.md`, `docs/usage/sync.md`,
`docs/usage/signin.md`, the spec; test `tests/steam_manager/_accounts.py`, `tests/steam_manager/steam/test_signin.py`,
`tests/steam_manager/test_credentials.py`, `tests/steam_manager/cli/test_sync.py`, `tests/steam_manager/actions/test_writes.py`.

**Consumes:** `AccountLockedError`, `call(…, even_locked=True)` and `welcoming(…, flags=, locked=)`, from Task 1.
**Produces:** `Auth.locked: bool` (`_accounts.py`), `False` at first: the state Steam sends after each logon. No signature
changes in `src/`.

- [ ] Write the tests:

```python
# steam/test_signin.py
def test_a_locked_accounts_sign_in_isnt_renewed() -> None:
    servers = FakeCM(welcoming(answering(RENEWED), locked=True))
    with pytest.raises(AccountLockedError):
        asyncio.run(renew_access(servers.transport(), LOGON, replace=True))
    assert not servers.calls

def test_a_locked_accounts_sign_in_can_be_ended() -> None:
    servers = FakeCM(welcoming(answering(b""), flags=0x0080_0000, locked=None))
    asyncio.run(asyncio.wait_for(revoke(servers.transport(), LOGON), 3))
    assert [name for name, _ in servers.calls] == ["Authentication.RevokeToken#1"]

# test_credentials.py: a store that keeps KEPT, and auth.locked = True
def test_a_lock_that_ends_needs_no_new_sign_in() -> None:
    # access_token raises AccountLockedError, and the store keeps KEPT and no access token
    # auth.locked = False: access_token then gives ACCESS, and the store still keeps KEPT

# cli/test_sync.py: a signed-in profile, and auth.locked = True
def test_a_locked_account_still_syncs_the_public_steps(…) -> None:
    assert run("sync", "wishlist", "library", steam=steam) == 1
    assert "GetWishlist" in steam.methods()
    assert "GetOwnedGames" not in steam.methods()
    assert not any("access_token" in params for _, params in steam.asked)
    # the summary's last line:
    # "Sign-in: Steam has locked this account; the Steam client says why."

# actions/test_writes.py: the same profile, and wishlist=[]
def test_run_write_on_a_locked_account_sends_nothing(home: Path, store: MemoryStore) -> None:
    assert (outcome.code, outcome.summary) == (1, [])
    assert outcome.notes == [
        "error: wishlist add needs a sign-in: Steam has locked this account; the Steam client says why"
    ]
    assert steam.wishlist == []
```

- [ ] Run them. `test_a_locked_accounts_sign_in_can_be_ended` fails; the others already hold after Task 1, so see each fail
  once with `even_locked=True` in `renew_access`.
- [ ] `revoke` passes `even_locked=True`. `renew_access`, `revoke` and `access_token` say in their docstrings what a lock does.
- [ ] Docs, each with the exact line a user sees:
  - Spec: *The account* gains **A locked account**, in a sentence that links to the milestone's section, and `signout`'s rule;
    *`sync` and the sign-in* names a lock among the reasons that end `Sign-in: <why>.` with code 1.
  - `docs/usage/sync.md`, *Signed in*: the line, that the other steps ran, that the sign-in is kept, and that the next sync tries
    again.
  - `docs/usage/signin.md`: a section *When Steam locks the account*: Steam decides it, and its client says why; steam-manager
    can't lift it. Until a sync next logs on, which can take a day, nothing here shows it. `signout` still ends the sign-in.
  - `GLOSSARY.md`, beside *Sign-in*: **Locked account**, "An account Steam has closed to its owner until the lock is lifted.
    Its sign-in is kept, and serves nothing meanwhile." *Avoid*: banned, limited, suspended (Steam uses each for something else).
  - `CHANGELOG.md`, *Unreleased*, *Added*.
- [ ] The tests pass, and a fresh docs build does: `just clean`, then `just docs`.
- [ ] Commit: `feat(signin): renew nothing for a locked account`.

### Task 3: The client sign-in's last minors

**Files:** modify `src/steam_manager/steam/client.py`, `src/steam_manager/actions/signin.py`, `docs/usage/signin.md`,
`docs/usage/sync.md`, `docs/superpowers/plans/README.md`, the spec; test `tests/steam_manager/steam/test_client.py` and the four
test files that quote `Steam refused the logon (EResult 84)`.

- [ ] Tests, seen failing: `test_a_throttled_logon_says_so`, for 84 (RateLimitExceeded) and 87 (AccountLoginDeniedThrottle), wants
  `Steam refused the logon after too many attempts (EResult <n>)`, while 5 still says `Steam refused the logon (EResult 5)`.
  `test_os_type_of_each_system` gains `("linux", "5.4.0-216-generic", -185)` and `("linux", "5.10.0-36-amd64", -182)`, SteamKit's
  numbers; 5.15 stays -186.
- [ ] Implement both in `client.py`, and make `LEFT_BEHIND` say `which Steam may still accept`. Update the spec, the docs and the
  tests that quote either text.
- [ ] Roadmap, *Steam client sign-in, part B*: take out the three fixed and the two dropped; the one on `access_token`'s docstring
  stays for the live check's pull request.
- [ ] Commit: `fix(signin): settle the client sign-in's last minors`.

## After the tasks

- [ ] `just check`, a fresh docs build, and `git diff main...HEAD | wc -c` under 150,000. If the live check's documentation is
  merged by then, rebase on it first: both change the roadmap's introduction and the spec's *The account*. Then move
  this part's two changelog entries under the new *Unreleased*: a clean rebase leaves them under 0.5.0.
- [ ] Open the pull request, `feat(signin): say when Steam has locked the account`; one fresh reviewer; its findings; the pull
  request's number in the roadmap; merge by rebase on green CI, after the v0.5.0 tag.
- [ ] Left for part 4's check, with the account: that Steam sends the state after this logon, which the debug lines show.
