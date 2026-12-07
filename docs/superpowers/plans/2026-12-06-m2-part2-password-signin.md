# Sign-in by Account Name, Password and Steam Guard (milestone 2, part 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `signin --password` signs a profile in with the account name, the password and a Steam Guard
code, and keeps a refresh token that renews like a QR sign-in's. Part 1b's deferred minors are paid down,
as the two-stage rule requires.

**Architecture:** the password sign-in is another way to get the same mobile-app refresh token. It fetches
Steam's RSA key, encrypts the password with it, begins a credentials session, sends a code when Steam asks
for one, then polls as the QR sign-in does. After that it reuses `keep`, `sign_out` and the owner check, so
`sync`, `signout` and `profile show` don't change. A live spike with the owner comes first. The minors go in
a second pull request.

**Tech stack:** nothing new. The RSA encryption is the standard library's `pow` with PKCS#1 v1.5 padding
from `secrets`, so no dependency is added (CLAUDE.md: the standard library before a dependency).

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`: *The account* (lines 214–275),
*Commands* (330–334), the `signin` builder's calls (368–392), the loader (805–843) and the sync's references
(~930). Roadmap: `docs/superpowers/plans/README.md`.

## Context

Part 1c is merged (#42), and #43–#45 followed it. Part 2 is next in the owner's order of 2026-12-01.

**The owner's decisions (2026-12-06):** spike first, run by the owner. The option is `--password`. On the
minors: `app.dlc_packageid` stays (item deleted), and `app_dlc_dependency` joins the sync's references.

**What other sources say (read 2026-12-06; none of it checked here yet):**

- SteamTracking's `steammessages_auth.steamclient.proto`:
  - `GetPasswordRSAPublicKey` takes `account_name` and answers `publickey_mod`, `publickey_exp` (hex strings)
    and `timestamp` (uint64).
  - `BeginAuthSessionViaCredentials` takes `device_friendly_name`, `account_name`, `encrypted_password`,
    `encryption_timestamp`, `remember_login`, `platform_type`, `persistence`, `website_id`, `device_details`
    {`device_friendly_name`, `platform_type`, `os_type`, `gaming_device_type`}, `guard_data`, `language` and
    `qos_level`. It answers `client_id`, `request_id`, `interval`,
    `allowed_confirmations[]` {`confirmation_type`, `associated_message`}, `steamid`, `weak_token`,
    `agreement_session_url` and `extended_error_message`.
  - `UpdateAuthSessionWithSteamGuardCode` takes `client_id`, `steamid` (fixed64), `code` and `code_type`.
  - `EAuthSessionGuardType`: Unknown 0, None 1, EmailCode 2, DeviceCode 3, DeviceConfirmation 4,
    EmailConfirmation 5, MachineToken 6, LegacyMachineAuth 7.
- node-steam-session (MobileApp over the Web API):
  - Requests: the RSA key by GET, everything else by POST. `website_id` is `"Mobile"`. `device_details` has
    `os_type` `EOSType.AndroidUnknown` (-500) and `gaming_device_type` 528.
  - Headers: `user-agent: okhttp/4.9.2`, `cookie: mobileClient=android; mobileClientVersion=777777 3.10.3`,
    and `origin=SteamMobile` on the GET.
  - Password: encrypted with jsbn's RSA, which pads by PKCS#1 v1.5 and encodes the text as UTF-8, then
    base64.
  - Codes: an email code is offered before a device code. A wrong code is EResult 65 (email) or 88
    (device), and the caller may try again. A wrong password is EResult 5.
  - "MobileApp platform doesn't support machine tokens at all."

**What part 2 reuses as it is:** `keep`, `sign_out`, `token_claims`, `revoke`, the credential entry and its
`renewable: true`, and `PollAuthSessionStatus`. A password sign-in's refresh token is a mobile app's, as a
QR sign-in's is, so the sync, `signout` and `profile show` need no change (the spike checks this, S6).

**Builder's calls** (the spec records each one, marked so):

- **Prompts:**
  - The account name and the code are read with `input()` and are shown as typed, as `profile remove`'s
    question is. The password goes through `Context.read_secret`, so it is hidden.
  - None of them is ever an argument.
  - An empty answer or end of input raises an error. A prompt is never asked again in a loop.
  - The code is `strip().upper()`ed: Steam Guard codes use upper-case letters and digits only.
- **The account is checked before any code.** The `steamid` Steam answers must be the profile's; otherwise
  the error names both and nothing exists to revoke. After approval the token's `sub` is checked too, by the
  helper the QR sign-in uses.
- **The earlier sign-in ends once Steam accepts the password and the account matches**, before the code
  is asked. A mistyped password leaves it kept (as a mistyped token does today).
- **Steam Guard:**
  - A code when Steam offers one: the email code first, then the mobile app's, as node-steam-session
    chooses. A wrong code (65 or 88) is asked for again.
  - When only a confirmation is offered: a line saying where to approve, then poll.
  - `None`: poll at once.
  - Anything else alone (a machine token, an unknown number): an error naming the numbers.
- **No machine token is kept.** A mobile sign-in has none, and `new_guard_data`, if Steam sends it, is
  dropped.
- **Two pull requests:** A, the sign-in (Tasks 0–4); B, the minors (Tasks 5–8). Each is under 150,000 diff
  characters.

## Global Constraints

- **A running sync** (CLAUDE.md, *Known constraints*): Task 0 asks the owner. While one runs, work in a
  worktree with its own `.venv`, and run nothing on the real profile or its credential entry. The spike asks
  Steam for a sign-in of its own and never touches the store, so it may run beside a sync.
- **Secrets never leak:**
  - No password, account name, token, `weak_token`, `request_id` or `new_guard_data` in a message, a log, a
    `repr`, a fixture or the repository.
  - Objects that hold one hide it with `field(repr=False)`.
  - Errors name the EResult and never quote what was typed.
  - Test secrets carry a `secret-` prefix (CLAUDE.md's Hypothesis note).
- **Fixtures** come from the spike and are sanitized before they are committed: every token, id, name and
  key value becomes a placeholder. The raw recordings stay in the scratchpad and are deleted.
- **CLAUDE.md's rules:**
  - Each test is seen failing first.
  - Full typing, and Sphinx docstrings with an attribute docstring for each field.
  - `__all__` lists every new public name.
  - Lines up to 99 characters.
  - Glossary terms: *sign-in*, never "login" or "session" for the sign-in itself.
  - Conventional Commits, each with a body.
- **Each pull request:**
  - Never a draft. `just check` and `just docs` pass first.
  - One fresh reviewer on Opus (memory: no Fable).
  - Regrade the findings. Fix Critical and Important, each seen failing first; ledger the Minor ones.
  - Merge by rebase on green CI. Sourcery gets one round.

## Review Focus

1. **A mistyped password, or Steam's rate limit after several:** one line naming the cause (EResult 5, or
   84), exit 1, the earlier sign-in still kept, nothing revoked. Task 2
   `test_a_refused_password_names_the_eresult`; Task 3 `test_a_refused_password_keeps_the_earlier_sign_in`.
1. **A wrong or stale Steam Guard code:** asked for again. An empty answer or end of input ends the
   command, never a loop. Task 3 `test_a_wrong_code_is_asked_for_again` and `test_no_code_ends_the_sign_in`.
1. **The name of another of the user's accounts:** refused before any code is asked, with nothing kept or
   revoked and the earlier sign-in intact. Task 3 `test_another_accounts_name_is_refused_before_any_code`.
1. **The password, the account name or a token in any output, message or `repr`:** Task 2
   `test_repr_never_shows_a_token`; Task 3 `test_no_output_ever_holds_a_token`, extended.
1. **A guard steam-manager can't satisfy** (a machine token alone, or an unknown number): one line naming
   it, nothing kept. Task 3 `test_a_guard_it_cant_satisfy_is_named`.

______________________________________________________________________

## Pull request A: the sign-in

### Task 0: Where to work, and this plan in the repository

**Files:** Create `docs/superpowers/plans/2026-12-06-m2-part2-password-signin.md` (this plan). Modify the
README (the decision's paragraph; Task 4 fills in the row).

- [ ] Ask the owner whether a sync is running.
  - If one is: `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/password-signin -b feat/password-signin main`,
    then `uv sync --locked` in the worktree only. Use `uv run` for everything there.
  - Otherwise: `git switch -c feat/password-signin` in the main checkout.
- [ ] Baseline: `just test` passes.
- [ ] Commit `docs(plans): plan part 2, sign-in by password and Steam Guard`.

### Task 1: Live spike with the owner (gate)

The script is throwaway. It lives in the session's scratchpad and is never committed. The owner runs it
with `uv run python <script>` in their own terminal, from the checkout of Task 0.

- **Where it signs in:** on its own, as `steam-manager spike`, through `Transport` and `webapi.call`. That is
  the path the product will use (form-encoded `input_json`). Tokens are held in memory only.

- **What it asks:** the account name (`input`), the password (`getpass`) and the code (`input`).

- **What it writes:** `findings.json` and sanitized fixtures, both in the scratchpad.

  - Findings: statuses, `x-eresult`s, field names, guard numbers, claim names, `aud` and lifetimes in days.
  - It never writes a value of a token, an id, the name, the key or any IP claim.
  - It compares Steam's `steamid` with the profile folders under `default_home` and records only "matches".

- **Pacing:** requests 1 s apart, and it stops on a 429.

- [ ] **S1** `GetPasswordRSAPublicKey` by GET (`input_json`: `account_name`). Record the fields, the modulus' bits and the
  timestamp's JSON type.

- [ ] **S2**, form A: `BeginAuthSessionViaCredentials` by POST. It sends the QR sign-in's fields
  (`device_friendly_name`, `platform_type` 3) plus `account_name`, `encrypted_password` (PKCS#1 v1.5, base64),
  `encryption_timestamp`, `remember_login` true, `persistence` 1 and `website_id` `"Mobile"`. No extra headers.

  - Record `x-eresult`, the fields, `allowed_confirmations`' types, `interval` and whether `steamid` matches.
  - If it isn't 1, ask the owner whether the password was right. Then, only once, try form B:
    node-steam-session's `device_details`, its two headers, and `origin=SteamMobile` on the GET.

- [ ] **S3**, if a code is offered:

  - Send `BBBBB` (a wrong code) and record `x-eresult`.
  - Ask the owner for the real code, send it and record `x-eresult`.
  - Send the same code again and record `x-eresult`: does a repeat after a lost answer pass?
  - If only a confirmation is offered: print where to approve, then poll.

- [ ] **S4** `PollAuthSessionStatus` until a refresh token arrives, at most 2 minutes. Record the fields (is there a
  `new_guard_data`?).

- [ ] **S5** The refresh token's claim names, its `aud` (the QR one's is web, renew, derive, mobile) and its
  lifetime in days.

- [ ] **S6** `GenerateAccessTokenForApp` with `renewal_type` 0 answers 1 and an `access_token`: the sync can renew it.
  `EnumerateTokens` lists one `steam-manager spike`.

- [ ] **S7**, always, also after an error: `RevokeToken`, then a renewal that should get 15. If the revocation
  fails, tell the owner to remove `steam-manager spike` from the account's authorized devices.

- [ ] Sanitized fixtures under `tests/fixtures/steam/signin/`:

  - `rsa_key.json`: `publickey_mod` becomes `"MODULUS"`, and the timestamp keeps its JSON type.
  - `begin_password.json`: `client_id` `"1000000000000000003"`, `request_id` `"cGFzc3dvcmQtcmVxdWVzdA=="`, `steamid`
    `"76561197960287930"`, `weak_token` `"WEAK_TOKEN"`.
  - `code_accepted.json` and `code_refused.json`.
  - `poll_password_approved.json`, only if it differs from `poll_approved.json`: `REFRESH_TOKEN`, `ACCESS_TOKEN`,
    `"example_account"`, `"GUARD_DATA"`.
  - Any other string value is replaced by `"REDACTED"`.
  - Read every file before `git add`.

- [x] Record the findings here, and choose the branch. **Found on 2026-12-06** (three runs; the first two
  sent a mistyped password, which forms A and B both got EResult 5 for, with an empty
  `extended_error_message`):

  - S1: the key answers 1, a 2048-bit modulus and a timestamp that is a JSON string.
  - S2: form C, plain form fields as steampy sends them, began (1) with the right password; form A
    wasn't tried with it. The answer holds `allowed_confirmations` 3 and 4 (no
    `associated_message`), `client_id`, `interval` 5, `request_id`, `steamid` (the profile's) and
    `weak_token`.
  - S3: the wrong code got 88. The right code got 29, twice, and so did its repeat, with the poll
    then approved at once and `had_remote_interaction` true.
  - S4: the first poll held `access_token`, `account_name`, `had_remote_interaction` and
    `refresh_token`; no `new_guard_data`.
  - S5: the refresh token has the QR one's claims and `aud` (web, renew, derive, mobile) and lasts
    211.9 days.
  - S6: renewing answers 1; `EnumerateTokens` lists one `steam-manager spike`, platform type 3.
  - S7: revoked (1), and renewing then got 15.
  - **The branch:** form C for `BeginAuthSessionViaCredentials`, and `submit_code` counts 29 as accepted.

| What the spike finds                                         | What the code sends                                     |
| ------------------------------------------------------------ | ------------------------------------------------------- |
| Form A begins, and its token renews (S6)                     | Form A, with `call` as it is                            |
| Only form B begins                                           | Form B: `call` gains \`headers: Mapping[str, str]       |
| A repeated right code answers 29 (or anything but 1, 65, 88) | `submit_code` counts that EResult as accepted           |
| Refused in both forms, or a token whose `aud` lacks renew    | Stop, and go back to the owner with what Steam answered |

### Task 2: Steam's side of the password sign-in

**Files:** Modify `src/steam_manager/steam/signin.py`. Test `tests/steam_manager/steam/test_signin.py`. Fixtures from
Task 1.

**Interfaces, produces** (each name is in `__all__`):

```text
class Guard(IntEnum):  # EAuthSessionGuardType
    NONE = 1; EMAIL_CODE = 2; DEVICE_CODE = 3; DEVICE_CONFIRMATION = 4; EMAIL_CONFIRMATION = 5

@dataclass(frozen=True, slots=True)
class PasswordChallenge:
    client_id: str
    request_id: str = field(repr=False)
    interval: float
    steamid: int                # the account the name is, as Steam says
    guards: frozenset[int]      # every confirmation_type allowed; any one completes the sign-in

async def begin_password(transport: Transport, *, account_name: str, password: str) -> PasswordChallenge
async def submit_code(transport: Transport, challenge: PasswordChallenge, code: str, guard: Guard) -> bool
async def poll_password(transport: Transport, challenge: PasswordChallenge) -> str | None
```

- `guards` is a set of ints because Steam may send a number `Guard` doesn't name.
- `begin_password` asks for the key, encrypts and begins. It raises `SignInError` on any `x-eresult` other than 1,
  at either step:
  - 5: `Steam refused the account name or password (EResult 5)`
  - 84: `Steam refused: too many sign-in attempts from this address; try again later (EResult 84)`
  - any other: `Steam refused the sign-in (EResult <n>)`
- `submit_code` posts `client_id`, `steamid` (as a string), `code` and `code_type`. It returns `False` on 65 or 88, and
  `True` on 1 (and on the spike's repeat EResult). Any other EResult raises
  `Steam refused the code (EResult <n>)`.
- `poll_password` returns the refresh token, or `None` while waiting.
  - It shares a private `_poll(transport, client_id, request_id, interval)` with `poll_qr`. That helper posts,
    raises the existing "wasn't approved in time" on a refusal, and returns the `response` object.
- `_encrypted(password: str, modulus: str, exponent: str) -> str` is private. It builds
  `00 02 <nonzero random bytes from secrets> 00 <UTF-8 password>`, sized to the modulus, then
  `pow(block, e, n)`, then base64. Add a `ponytail:` comment: textbook PKCS#1 v1.5, as Steam asks, and only the
  client's own password goes through it, so the timing of `pow` reveals nothing to anyone else.

The test key is two Mersenne primes, with no dependency:
`P, Q = 2**521 - 1, 2**607 - 1; MODULUS = P * Q; PRIVATE = pow(65537, -1, (P - 1) * (Q - 1))`.
`signin_answer` also replaces `"MODULUS"` with `f"{MODULUS:x}"`. A `get_input(request)` helper reads a GET's
`input_json` from `request.url.params`.

- [ ] Tests, each seen failing:
  - `test_begin_password_encrypts_the_password_with_steams_key`:
    - The first request is a GET of `GetPasswordRSAPublicKey` with `{"account_name": "secret-name"}`.
    - The POST sends the branch's fields with `encryption_timestamp` as recorded.
    - `pow(int.from_bytes(b64decode(sent)), PRIVATE, MODULUS)` gives a block that starts `b"\x00\x02"`, has at
      least 8 nonzero padding bytes and then a zero, and ends with `"secret-pässwörd".encode()`.
  - `test_each_encryption_is_padded_anew`: two begins send different `encrypted_password`s.
  - `test_begin_password_returns_the_challenge`: it equals
    `PasswordChallenge("1000000000000000003", "cGFzc3dvcmQtcmVxdWVzdA==", <interval>, 76561197960287930, frozenset(<recorded>))`.
  - `test_a_refused_password_names_the_eresult`: parametrized over (5, the step that refuses), (84, …) and
    (2, …). Check the message, and that neither `secret-name` nor the password is in it.
  - `test_submit_code_sends_the_code_and_its_kind`: the posted dictionary, and `True`.
  - `test_a_wrong_code_is_not_accepted`: 65 and 88 give `False`.
  - `test_another_refusal_of_a_code_raises`: 9 raises `SignInError`.
  - `test_a_repeated_code_counts_as_accepted`: only on that branch.
  - `test_poll_password_returns_the_refresh_token`: approved gives `REFRESH`, pending gives `None`, and 9 raises.
  - `test_repr_never_shows_a_token`: also `repr(PasswordChallenge(...))` without its `request_id`.
- [ ] Implement. `uv run pytest tests/steam_manager/steam/test_signin.py` passes, the existing QR tests included.
- [ ] Commit `feat(signin): speak Steam's password sign-in and its Steam Guard codes`.

### Task 3: `signin --password`

**Files:** Modify `src/steam_manager/cli/signin.py` and `tests/steam_manager/cli/conftest.py` (`Auth`). Test
`tests/steam_manager/cli/test_signin.py`.

**Interfaces, consumes** Task 2. **Produces:**

- In `_Account.signin`: `password: bool = False`. Its `:param password:` says it asks for the account name, then the
  password, unseen, then a Steam Guard code if Steam wants one.
- With `--token` too: `fail("--token and --password can't be used together")` before anything is read.
- `async def _typed(context: Context, transport: Transport, steamid: int) -> str` returns the refresh token.
  - Read the name and the password. Both are read before the first request, and an empty one fails then.
  - `begin_password`; then check the account; then `await sign_out(context, steamid)`.
  - Then the code loop, or the confirmation line.
  - Then `poll_password` until a token arrives, then `_owned`.
  - `signin` then calls `keep`, as the QR branch does.
- `async def _owned(transport: Transport, refresh: str, steamid: int) -> str`: the owner check moved out of
  `_scanned` as it is (it revokes another account's token, and its messages don't change). `_scanned` calls it.
- `_asked(prompt: str, what: str) -> str`: `input(prompt).strip()`. An `EOFError` or an empty answer raises
  `SignInError(f"no {what} was given")`.
- Copy:
  - `ACCOUNT = "Steam account name: "`, `PASSWORD = "Password: "`.
  - `CODE = {Guard.EMAIL_CODE: "Steam Guard code from the email Steam sent: ", Guard.DEVICE_CODE: "Steam Guard code from the Steam Mobile App: "}`.
  - `APPROVE = {Guard.DEVICE_CONFIRMATION: "Approve the sign-in in the Steam Mobile App.", Guard.EMAIL_CONFIRMATION: "Approve the sign-in by the link in the email Steam sent."}`.
  - A wrong code prints `Steam refused that code; try again.`
  - Another account's name raises
    `the account name is account <steamid>'s, not this profile's <profile>: nothing was kept`.
  - A guard it can't satisfy raises
    `Steam asks for a confirmation steam-manager can't give (EAuthSessionGuardType <n>, …)`.
- `sign_out` opens its own transport inside `_typed`'s. Accepted: the two run one after the other.
  `# ponytail: a second client for the sign-out; pass the transport in if pacing ever matters.`

`Auth` (conftest) gains:

- A GET's `input_json` read from the query.
- Answers to `GetPasswordRSAPublicKey` (the test modulus), `BeginAuthSessionViaCredentials` (whose `steamid` is
  `account`) and `UpdateAuthSessionWithSteamGuardCode`.
- `confirmations: Sequence[int] | None`, which overrides the recorded `allowed_confirmations`.
- `code: str = "BCDFG"`, the right code; any other gets 88.
- `codes: list[str]`, the codes sent.
- `password_eresult: str = "1"`.

Tests type the name and the code by setting `sys.stdin` to `Terminal("secret-name\nBCDFG\n")`, as
`test_profile_remove_asks_first` does, and the password through `typed="secret-password"`.

- [ ] Tests, each seen failing:
  - `test_signin_password_keeps_the_refresh_token`: exit 0, `auth.codes == ["BCDFG"]`, the store holds
    `SignIn(auth.refresh, renewable=True)`, and the output ends with `SIGNED_IN`.
  - `test_signin_password_ends_the_earlier_sign_in_once_the_password_is_accepted`: `auth.revoked == [old]`,
    and the revocation comes after `BeginAuthSessionViaCredentials`.
  - `test_a_refused_password_keeps_the_earlier_sign_in`: `password_eresult="5"`. Exit 1, the error line from
    Task 2, the store unchanged, `revoked == []`.
  - `test_another_accounts_name_is_refused_before_any_code`: `Auth(account=OTHER)`. Exit 1, the line above,
    `codes == []`, `revoked == []`, the earlier sign-in kept.
  - `test_a_wrong_code_is_asked_for_again`: typed `WRONG` then `BCDFG`. Exit 0, `codes == ["WRONG", "BCDFG"]`, and the
    line is printed.
  - `test_no_code_ends_the_sign_in`: `Terminal("secret-name\n")`. Exit 1, `no code was given`, nothing kept.
  - `test_an_email_code_is_asked_for_as_such`: `confirmations=(2,)`. The email prompt is printed, and
    `code_type` 2 is posted.
  - `test_a_lower_case_code_is_sent_in_capitals`: typed `bcdfg`, and `codes == ["BCDFG"]`.
  - `test_an_approval_in_the_app_is_waited_for`: `confirmations=(4,)` and polls pending then approved. The
    approve line is printed, and the token is kept.
  - `test_an_account_without_steam_guard_signs_in_at_once`: `confirmations=(1,)`. No prompt for a code.
  - `test_a_guard_it_cant_satisfy_is_named`: `confirmations=(6,)`. Exit 1, and the line names 6.
  - `test_password_and_token_together_ask_nothing`: exit 1, and no request.
  - `test_no_account_name_asks_steam_nothing`: `Terminal("")`. Exit 1, `no account name was given`, no request.
  - `test_no_output_ever_holds_a_token`: add a password sign-in. Neither `secret-name`, `secret-password` nor
    a token appears in the output or the error stream.
- [ ] Implement. `just test` passes.
- [ ] Commit `feat(signin): sign in by account name, password and Steam Guard`.

### Task 4: Docs, then pull request A

**Files:** the spec, `docs/usage/signin.md`, `CHANGELOG.md` and `docs/superpowers/plans/README.md`.

- [ ] Spec:
  - *The account*: a "Verified live on <date> (part 2's spike)" bullet with what S1–S6 found and the form
    that is sent.
  - *Keeping it*: "the refresh token of a QR or password sign-in".
  - *Commands*: `signin [--token | --password]`.
  - `signin`'s builder's calls: every call above, dated 2026-12-06.
- [ ] `docs/usage/signin.md`: a section *By account name and password* between the QR code and the pasted token.
  It gives the prompts, which code Steam asks for (the mobile app's, or an email's), that a wrong code is
  asked for again, and that the account name is the sign-in name, not the profile name.
- [ ] CHANGELOG, *Unreleased*: amend the `signin` line ("…by a QR code…, by the account name, password and
  Steam Guard code, or by a token…").
- [ ] Roadmap:
  - Part 2's row gets pull request A, with "(two pull requests: the sign-in, then the minors)".
  - The decision's paragraph gets the owner's calls of 2026-12-06.
- [ ] `just check` and `just docs` pass. `git diff main...HEAD | wc -c` is under 150,000.
- [ ] Push and open the pull request (not a draft), then dispatch the reviewer, and regrade and fix as the
  constraints say.
- [ ] Merge by rebase on green CI.
- [ ] Ask the owner to run `steam-manager signin --password` once on the real profile, then `profile show`, when no
  sync is running.

## Pull request B: part 1b's deferred minors

Branch `fix/part1b-minors` from the new `main`. All eleven are settled:

- Deleted:
  - **A1**, an app only short records describe keeping its first filler. It is a documented ceiling
    (spec 805–808) that a rebuild clears, and a fix needs every app's own stamps.
  - **B1**, `dlc_packageid` stays, by the owner.
- Fixed: the other nine, below.

### Task 5: The loader (A2, B3, B4)

**Files:** `src/steam_manager/loader/__init__.py`, `src/steam_manager/loader/details.py` and
`src/steam_manager/loader/offers.py`. Tests in `tests/steam_manager/loader/test___init__.py`, `test_details.py` and
`test_store_item.py`.

- [ ] **A2.** Read a failed app's holders before `read` writes anything. Split the `AppRelated` query out of
  `_held` (`__init__.py:827-833`) into `_holders(appids: Collection[int]) -> dict[str, set[int]]`. `_gaps` calls it
  before it builds `read`, and passes the result to `_held(holders, appids)`. Commit `a343d25` read it first.
  - Test `test_a_failed_apps_holder_rewritten_by_a_short_record_still_fills_it`, beside
    `test_a_nameless_full_entry_leaves_its_app_to_a_better_holder`:
    - A nameless holder P, loaded earlier with its `included_app` row for X, is nested in another holder's
      answer of this load, so `read` rewrites P.
    - X's own answer fails in this load.
    - X gets P's short record, and `rebuild` agrees.
  - Commit `fix(loader): find a failed app's holders before any short record is written`.
- [ ] **B3.** In `_dlc` (`details.py:316-344`), a `dlc[]` or `dependencies[]` appid already seen in the answer is
  reported through `findings` and not added again.
  - Test `test_a_dlc_or_dependency_repeated_in_an_answer_is_reported`.
  - Commit `fix(loader): report a DLC or dependency an answer repeats`.
- [ ] **B4.** `offers.py:296`: `derived="subscriptions" if option.recurrence_info not in (None, RecurrenceInfo()) else "default"`.
  - Test: `grouped()` in `test_store_item.py` learns to send `recurrence_info: {}`, and `"default"` gives no
    mismatch.
  - Commit `fix(loader): read an empty recurrence_info as no renewal`.

### Task 6: The sync (B2)

- [ ] `src/steam_manager/sync.py:113-122`: `_REFERENCES` gains
  `select(AppDlcDependency.dependency_appid).where(AppDlcDependency.appid.in_(_ACCOUNT))`.
  - The spec's references decision (~930) names it, dated 2026-12-06, the owner's call.
  - Test `test_a_dlc_an_account_dlc_requires_gets_a_full_entry` in `tests/steam_manager/test_sync.py`, with a hand-made
    item whose `extra_details.dlc_for_purchase.dependencies` names an app.
  - Commit `feat(sync): fetch the DLC an account DLC requires`.

### Task 7: Export and the command line (A5, A6, A4)

- [ ] **A5.** In `_parquet`, a column whose inferred type is `null` is cast to its declared type: INT to `int64`; REAL,
  FLOAT or DOUBLE to `float64`; anything else to `string`.
  - `export()` reads the declared types with `pragma_table_info(name)` (the name is checked already) and passes
    them in. Every view column declares one since #44.
  - Test `test_parquet_types_a_column_no_row_fills` in `tests/steam_manager/test_export.py`: `v_games` with no
    Augmented Steam rows gives `hltb_story_minutes` an integer type.
  - Commit `fix(export): type a Parquet column no row fills by its declaration`.
- [ ] **A6.** In `main` (`cli/__init__.py`), after the `OperationalError` clause, add `except DatabaseError` for exactly
  `type(error.orig) is sqlite3.DatabaseError` ("file is not a database", "malformed").
  - It ends with `fail(f"this profile's archive or database can't be read as SQLite ({error.orig})")`.
  - Any other `DatabaseError` (an `IntegrityError` is a bug) is re-raised.
  - Test `test_main_reports_a_file_that_isnt_sqlite`, parametrized over the archive with `status`, and the database
    with `export app` and `rebuild`, each overwritten with garbage bytes.
    `test_main_lets_any_other_database_error_through` still passes.
  - Commit `fix(cli): report a profile file that isn't SQLite in one line`.
- [ ] **A4.** The `_clear_parts` docstring says a text export's writes renew its time, and that Parquet and Excel
  write theirs at the end, well within the day. Commit with A3.

### Task 8: Docs and the test fix (A3, B5), then pull request B

- [ ] **A3.** Spec line 842: the load takes the write lock (`BEGIN IMMEDIATE`) before its first write, waiting up to
  5 s. It does so after it reads `loaded_country` and `loaded_archive` and turns foreign keys off, which
  must come first.
  - Commit `docs: say when a load takes the write lock, and when an export renews its part` (with A4).
- [ ] **B5.** `tests/steam_manager/steam/models/test_store_item.py:53`:
  `and (br := items.get(stem.replace("-US", "-BR"))) is not None and br.success == 15`.
  - Commit `test(steam): skip a US recording without a Brazilian one`.
- [ ] CHANGELOG, *Fixed*: A2, A5, A6 and B4 as a user sees them. *Added*: B2.
- [ ] Roadmap:
  - Empty both minors lists of part 1b.
  - Part 2's row gets pull request B.
  - Carry this stage's new deferred minors and owed items.
- [ ] `just check` and `just docs` pass, and the diff is under 150,000.
- [ ] Pull request (not a draft), the reviewer, regrade and fix, then merge on green CI.
- [ ] Report every ruling and every deferred minor to the owner.

## Verification

- Pull request A:
  - `just check` and `just docs` pass.
  - The spike's S6 shows that a password sign-in renews.
  - The owner's own `signin --password` on the real profile ends with `Signed in`, and `profile show` gives
    `Signed in: until …` about 210 days out.
  - A `sync library` afterwards runs the signed-in steps.
- Pull request B:
  - `just check` and `just docs` pass.
  - A Parquet export of `v_games` read back with pyarrow shows no `null`-typed column.
  - `steam-manager export app` on a profile whose database file is replaced with text prints one `error:` line and
    exits 1. Use a scratch `STEAM_MANAGER_HOME`.
