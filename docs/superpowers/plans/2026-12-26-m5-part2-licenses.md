# Licenses and App Info, Part 2: the Licenses, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the database says when and how the account got each app: every license, the package it is for, and the apps that
package holds.

**Architecture:** Steam sends the account's licenses at each logon, unasked. The connection keeps them, and the run archives them
before it opens the profile. A new step, `licenses`, asks what each package holds over a second connection, logged on as Steam's
anonymous user. One load turns both kinds of answers into three tables, and `v_games` works out four columns from them.

**Tech stack:** nothing new.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Licenses and app info (milestone 5)* (normative).
**Decision:** `docs/adr/0008-package-contents-and-app-info-without-the-account.md`.
**Roadmap:** `docs/superpowers/plans/README.md`, *Licenses and app info*.

## Context

What the checks showed on 2026-12-26, with no account signed in:

- **Steam tells an anonymous session what a package holds.** Asked with the access tokens their licenses bring, 255 of 255
  packages came whole, each the same as the Steam client's own copy; without the tokens, 60 of them came incomplete. So the
  choice in ADR 0008 stands, and the owner has nothing to decide again.
- **A package's contents** are a 4-byte number, 1, then binary KeyValues with one root, named by the package's number. The 7,000 or
  so looked at hold only nested objects, text and 32-bit numbers, and no key repeats. `size` is their length, and `sha` the SHA-1 of
  all but the first number.
- **The license columns of `v_games`**, on a database with some 280,000 rows and 7,000 made-up licenses: scalar
  subqueries add 1 ms to the grid's first page and take 0.5 s to sort every row by date. A join on a CTE took 30 ms and 0.45 s,
  and a table filled by the load 0 ms and 0.4 s. The subqueries need no other table, so they win.

Not shown yet: that Steam sends the licenses after this program's own logon. Only part 4's check, with the account, can tell.

### Builder's calls (say so if you disagree with one)

- **The account's connection sends what it sent before.** It listens for up to ten seconds more when Steam sends no licenses.
- **The anonymous session names no area (cell ID 0) at its first logon**, as in the check. The spec has it name the cell ID, but
  that is kept with the account's sign-in; without it, nothing in the session comes from the account but the packages asked about.
- **The licenses are archived before the profile opens**, for a sync and a Steam write alike, so nothing that fails later loses
  them. Opening the profile loads them.
- **Three failed requests in a row end the step**, as with IGDB. A refused anonymous logon ends it at once.
- **A package stays in the database when its license goes**, as its answer does in the archive.
- **Steam's numbers stay numbers** in `license` and `package`, as in `app.type`, but for the payment method, which is in words.
- **Part 1's two deferred minors are settled here.** The lock's text, which reads badly inside `signout`'s longer sentence, becomes
  `Steam has locked this account, as the Steam client explains`. And a state that a wait passes over is remembered.

## Global Constraints

- "The account sends Steam nothing new." Every test of an account's connection compares the numbers of the messages sent.
- Of a package's access token: "the archive keeps it, since a later run may have to ask again, and the database, an export, a
  message or a log never holds it."
- Nothing in the anonymous session names the profile or the account.
- `_client.proto` declares only the messages and fields used, with upstream's names and numbers; `just protos` writes
  `_client_pb2.py` and its `.pyi`, never a hand.
- "**Report, don't drop.**" A field no message declares is archived under its number, and a load counts it.
- Test first, each test seen failing. Mirrored test files; 90% branch coverage. Docstrings, typing, suppressions and `__all__` as
  `CLAUDE.md` says; new submodules go in their package's `__all__`. The spec and the docs change in the commit that changes the
  behaviour.
- Nothing signs in to Steam. Only Task 2's live test contacts it, as the anonymous user. The repository is public: nothing here
  speaks of any real account.
- The work stays in its worktree (`.claude/worktrees/m5-licenses`, `uv run` for everything), on top of part 1's branch.

## Review Focus

1. **Steam refuses the anonymous logon**, as when too many come from one address. The step ends alone, the sync goes on, and the
   line can't be taken for trouble with the account. Task 4: `test_a_refused_anonymous_logon_ends_the_step_alone`.
1. **The connection drops halfway through an answer sent in parts.** Another server is asked for all of it. Task 2:
   `test_a_server_lost_between_two_parts_is_left_for_another`.
1. **Steam leaves a package out of its answer.** A warning names it, and the next sync asks again. Task 2:
   `test_a_package_left_out_is_logged_and_not_archived`.
1. **One package's contents can't be read.** Its earlier rows stay, the others load, and the summary names it. Task 3:
   `test_a_package_that_cant_be_read_keeps_its_rows`.
1. **The run ends after the logon and before any step**, by Ctrl-C or an error. The next open loads the licenses. Task 4:
   `test_the_licenses_outlive_a_run_cut_short`.

### Task 1: The connection keeps the licenses Steam sends

**Files:** modify `src/steam_manager/steam/_client.proto`, `src/steam_manager/steam/client.py`,
`src/steam_manager/steam/signin.py`, the spec, `docs/usage/signin.md`, `docs/usage/sync.md`, `docs/superpowers/plans/README.md`; test
`tests/steam_manager/_cm.py`, `steam/test_client.py`, `steam/test_signin.py` and the tests that quote the lock's text.

**Produces:**

```python
SteamClient.licenses: CMsgClientLicenseList | None  # a property; None when none came, it was refused, or it lists none
Renewal.licenses: CMsgClientLicenseList | None = None  # left out of its repr

# _cm.py
LICENSES: Final[CMsgClientLicenseList]  # result 1; package 17906, twice, each with an access token
def welcomed(…, licenses: CMsgClientLicenseList | bytes | None = LICENSES) -> bytes  # None sends none; welcoming passes it on
```

- [ ] `_client.proto`: `CMsgClientLicenseList` with `eresult = 1 [default = 2]` (int32) and `licenses = 2`, a repeated `License` with
  upstream's 18 fields: `package_id` 1, `time_created` 2 and `time_next_process` 3 (fixed32), `minute_limit` 4 and `minutes_used` 5
  (int32), `payment_method` 6, `flags` 7, `purchase_country_code` 8 (string), `license_type` 9, `territory_code` 10 and
  `change_number` 11 (int32), `owner_id` 12, `initial_period` 13, `initial_time_unit` 14, `renewal_period` 15, `renewal_time_unit` 16,
  `access_token` 17 (uint64), `master_package_id` 18; the others uint32. Run `just protos`.
- [ ] Write the tests:

```python
@pytest.mark.parametrize("together", [True, False])
@pytest.mark.parametrize("first", [780, 5430])
def test_a_logon_brings_the_licenses(first: int, *, together: bool) -> None:
    # the logon's answer, then the two messages in either order, in one frame or three
    # after a call, client.licenses == LICENSES, and servers.numbers == [9805, 5514, 151, 706]

@pytest.mark.parametrize(
    "sent",
    [None, CMsgClientLicenseList(eresult=2), CMsgClientLicenseList(eresult=1), b"\xff"],
    ids=["never", "refused", "empty", "unreadable"],
)
def test_a_renewal_without_licenses_says_so(…) -> None:  # test_signin.py
    # renew_access still gives its token; renewal.licenses is None
    assert messages(caplog) == ["Steam didn't send the account's licenses"]

def test_a_state_passed_over_is_remembered() -> None:
    # a first call, even_locked, whose answer comes behind a locked account's state; the next call raises AccountLockedError
```

- [ ] See them fail, then implement. `_wait` notes the messages 5430 and 780 whenever it reads one, and `_leave` forgets them. A call
  that isn't `even_locked` waits for the two once per session, the state first, within one patience; a lock ends the wait.
  `renew_access` reads `licenses` before it closes the connection, and logs the warning.
- [ ] `AccountLockedError` says `Steam has locked this account, as the Steam client explains`, in the spec, the docs and the tests
  too. Both minors of part 1 leave the roadmap.
- [ ] `uv run pytest tests/steam_manager`, `just lint` and `just type-check` pass. Commit: `feat(steam): keep the licenses a logon brings`.

### Task 2: What a package holds, asked without an account

**Files:** create `src/steam_manager/steam/packages.py`; modify `src/steam_manager/steam/_client.proto`,
`src/steam_manager/steam/client.py`, `src/steam_manager/answers.py`, the spec; test `tests/steam_manager/_packages.py`,
`steam/test_packages.py`, `steam/test_client.py`, `steam/test_live.py`.

**Consumes:** `CMsgClientLicenseList` and `LICENSES`, from Task 1.
**Produces:**

```python
@dataclass(frozen=True, slots=True)
class Anonymous:  # client.py, in __all__
    cell_id: int = 0
    steamid: ClassVar[int] = 0x01A0_0000_0000_0000

SteamClient(transport, logon: Logon | Anonymous | None = None, *, patience=PATIENCE_SECONDS)
async def product_info(  # SteamClient; the answer's parts put together
    self, request: CMsgClientPICSProductInfoRequest, *, interval: float
) -> CMsgClientPICSProductInfoResponse
LogonRefusedError(eresult, *, anonymous: bool = False)  # "Steam refused the anonymous logon (EResult 84)"

Kind.LICENSES = "licenses"  # answers.py
Kind.PACKAGE_INFO = "package_info"

# steam/packages.py
PACKAGES_BATCH: Final = 255
PACKAGES_INTERVAL: Final = 1.0
def licenses_answer(steamid: int, sent: CMsgClientLicenseList) -> Answer
async def package_info(client: SteamClient, tokens: Mapping[int, int], *, reported: MutableSet[str]) -> list[Answer]

# tests/steam_manager/_packages.py: a package's contents as Steam sends them
def contents(packageid: int, *appids: int, **values: int | str) -> bytes
```

- [ ] `_client.proto`: `CMsgClientPICSProductInfoRequest` (8903) with `packages = 1`, each a `PackageInfo` of `packageid` 1 and
  `access_token` 2 (uint64); `CMsgClientPICSProductInfoResponse` (8904) with `packages = 3`, each a `PackageInfo` of `packageid` 1,
  `change_number` 2, `missing_token` 3 (bool), `sha` 4 and `buffer` 5 (bytes) and `size` 6, then `unknown_packageids = 4` and
  `response_pending = 6` (bool). The others are uint32. Run `just protos`.
- [ ] Write the tests:

```python
def test_an_anonymous_logon_names_nobody() -> None:
    assert servers.numbers == [9805, 5514, 8903, 706]
    assert servers.received[1].header.steamid == Anonymous.steamid
    assert CMsgClientLogon.FromString(servers.received[1].body) == CMsgClientLogon(
        protocol_version=PROTOCOL_VERSION, cell_id=0, client_os_type=os_type() % 2**32, client_language="english"
    )
    # and the lock of an account the server speaks of stops nothing

def test_an_anonymous_logon_waits_its_turn() -> None:
    # after an account's, over the same transport: clock.sleeps == [10.0]
def test_an_answer_in_parts_is_put_together() -> None:  # three parts, response_pending on the first two
def test_a_server_lost_between_two_parts_is_left_for_another() -> None:  # the whole answer is the second server's
def test_a_refused_anonymous_logon_says_whose_it_was() -> None:
# and test_nothing_a_call_carries_ever_shows covers a package's token

# test_packages.py
def test_the_licenses_are_archived_by_their_fields_names() -> None:
    assert json.loads(answer.body) == {"eresult": 1, "licenses": [{"package_id": 17906, …, "access_token": "9223372036854775813"}]}
def test_a_field_steam_adds_is_archived_under_its_number() -> None:  # 19, in a license and in a package
def test_each_package_is_an_answer_of_its_own() -> None:
    # {"packageid": 17906, "change_number": 7, "sha": …, "buffer": <base64>, "size": …}; one Steam doesn't know: {"packageid": 1}
    # the request holds each package's token, and no answer does
def test_a_package_left_out_is_logged_and_not_archived(caplog: pytest.LogCaptureFixture) -> None:
```

- [ ] See them fail, then implement. `call`'s loop over servers moves to a method that `product_info` shares; the patience counts for
  each part. A message's JSON is `MessageToDict(…, preserving_proto_field_name=True)`, with its `UnknownFieldSet` at every depth. The
  answer's own fields that nothing reads are logged once a run, by `report_unknown`.
- [ ] A live test, `test_a_package_is_told_without_an_account`, asks about 17906, the package of Steam's dedicated servers, which the
  anonymous user holds: its answer is fully declared. Run it once: `uv run pytest -m live -k without_an_account`.
- [ ] Spec: what the check showed, the anonymous session's cell ID, and that a package Steam doesn't know is archived as its number.
- [ ] The tests, `just lint` and `just type-check` pass. Commit: `feat(steam): ask what a package holds without the account`.

### Task 3: The tables

**Files:** create `src/steam_manager/db/schema/licenses.py`, `src/steam_manager/steam/models/licenses.py`,
`src/steam_manager/loader/keyvalues.py`, `src/steam_manager/loader/licenses.py`; modify `src/steam_manager/loader/__init__.py`,
`src/steam_manager/loader/write.py`, `src/steam_manager/db/schema/__init__.py`, the spec; test each new module's mirror,
`db/schema/test_base.py` and `loader/test___init__.py`.

**Consumes:** the two kinds, `licenses_answer` and `contents`, from Task 2.
**Produces:**

```python
class License(SteamBase):  # license; key: position, its place in Steam's list
    # packageid (a reference to package, indexed), time_created and time_next_process (dates), minute_limit, minutes_used,
    # payment_method (a word), flags, in_force (never blank), purchase_country_code, license_type, territory_code,
    # change_number, owner_id, initial_period, initial_time_unit, renewal_period, renewal_time_unit, master_package_id
class Package(SteamBase):  # package; key: packageid
    # change_number, billing_type, license_type, status, missing_token (Steam held something back), contents (JSON)
class PackageApp(SteamBase):  # package_app; key: packageid, appid; indexed by appid

def read_binary(data: bytes) -> dict[str, object]  # loader/keyvalues.py; raises MalformedAnswerError
def licenses(answer: LicensesAnswer, rows: Rows, findings: Findings) -> None  # loader/licenses.py
def package(info: PackageInfo, rows: Rows, findings: Findings) -> None
Writer.clear(tables, keys, by: str = "appid")
```

- [ ] Write the tests:

```python
# test_keyvalues.py
def test_each_kind_of_value_is_read() -> None:  # nested 0, text 1, int32 2, float32 3, uint64 7, int64 10, end 8
@given(length=st.integers(0, len(DATA) - 1))
def test_cut_short_it_is_malformed(length: int) -> None:
@pytest.mark.parametrize("data", […], ids=["bytes after the end", "an unknown kind", "a key twice"])
def test_what_cant_be_read_is_malformed(data: bytes) -> None:
def test_text_that_isnt_utf_8_shows_its_bytes() -> None:  # b"\xe9t\xe9" gives r"\xe9t\xe9"

# test_licenses.py
@pytest.mark.parametrize(
    ("flags", "in_force"),
    [(0, True), (0x1, True), (0x2000, True), (0x80000, True)]
    + [(ended, False) for ended in (0x4, 0x8, 0x10, 0x20, 0x400, 0x800, 0x4000, 0x40000)],
)
def test_a_license_is_in_force_until_it_ends(flags: int, *, in_force: bool) -> None:
@pytest.mark.parametrize(
    ("method", "word"),
    [(0, None), (1, "key"), (2, "card"), (4, "PayPal"), (8, "gift"), (64, "automatic"), (128, "wallet"), (129, "Valve")]
    + [(131, "promotion"), (134, "subscription"), (138, "PIX"), (160, "CashOptionsThailand"), (1024, "free")]
    + [(1025, "FamilyGroup"), (133, "133"), (9999, "9999")],
)
def test_a_payment_method_is_in_words(method: int, word: str | None) -> None:
def test_a_package_whose_size_or_hash_differs_is_a_mismatch() -> None:  # package_info.size, package_info.sha
def test_a_package_starts_with_a_one() -> None:  # any other number is malformed

# test___init__.py
def test_the_licenses_and_their_packages_load(…) -> None:  # one with no package answer yet has a blank package
def test_an_app_only_a_package_names_has_a_blank_row(…) -> None:
def test_a_package_that_cant_be_read_keeps_its_rows(…) -> None:
def test_a_license_steam_no_longer_lists_goes(…) -> None:  # its package stays
def test_no_table_holds_a_packages_token(…) -> None:  # the token's digits are nowhere in the database's dump
```

- [ ] See them fail, then implement. The licenses load by `_replace_list`; the packages by the pattern of `_applied_tags`, clearing
  `package_app` by package. `package` joins `FILLED_PARENTS` and `_REPLACED`. The payment methods are SteamKit's `EPaymentMethod`
  (at `3fd5b41`): two texts of names, from 1 and from 134, split and numbered, then 256, 512 and 1025, and the spec's words over them.
- [ ] Spec: the three tables' columns, and what stays when a license goes. The docstrings of `flags`, `billing_type`, `license_type` and
  `status` list Steam's numbers, which the reference pages then show.
- [ ] The tests, `just lint`, `just type-check` and a fresh docs build pass. Commit: `feat(db): store licenses and what packages hold`.

### Task 4: The step

**Files:** modify `src/steam_manager/sync.py`, `src/steam_manager/credentials.py`, `src/steam_manager/profiles.py`,
`src/steam_manager/actions/sync.py`, `src/steam_manager/actions/writes.py`, `src/steam_manager/cli/sync.py`, `docs/usage/sync.md`,
`docs/usage/profiles.md`, `docs/usage/signin.md`, `CHANGELOG.md`, the spec; test `_accounts.py`, `test_sync.py`,
`test_credentials.py`, `cli/test_sync.py`, `actions/test_sync.py`, `actions/test_writes.py`.

**Consumes:** `Renewal.licenses`, from Task 1; `Anonymous`, `licenses_answer` and `package_info`, from Task 2; `LicensesAnswer` and the
tables, from Task 3.
**Produces:**

```python
Step.LICENSES = "licenses"  # after APPLIED_TAGS; in _SIGNED_IN and _TOKENED, not in _PER_APP
MAX_AGES[Kind.PACKAGE_INFO] = timedelta(days=7)  # LICENSES has none: they come with a logon
SyncReport.unlicensed: bool = False  # the step ran, and no licenses are archived that can be read
async def access_token(…, renewed: Callable[[Renewal], object] = …) -> str | None  # called once the renewal is kept

@dataclass(frozen=True, slots=True)
class Access:  # actions/sync.py, in __all__
    token: str | None = None  # left out of its repr
    refused: SignInError | CredentialStoreError | FetchError | None = None
    pasted: bool = False
    fetched: Counter[str] = field(default_factory=Counter)  # what was archived; the run adds it to its report
async def access(context: Context, transport: Transport, folder: Path, progress: Progress) -> Access

# _accounts.py: Auth answers the anonymous logon and 8903 too
Auth.licenses: CMsgClientLicenseList | None; Auth.packages: dict[int, bytes]  # contents by package; others are unknown
Auth.packages_asked: list[dict[int, int]]; Auth.anonymous_eresult: int = 1
```

- [ ] Write the tests:

```python
# cli/test_sync.py: a signed-in profile whose one package holds 90 and 205
def test_a_sync_gathers_the_licenses_and_their_packages(run: Run, home: Path) -> None:
    assert run("sync", "licenses", steam=steam) == 0
    # "Fetched 2 answers: licenses 1, package_info 1."; auth.packages_asked == [{17906: <its token>}]
    # a second sync logs nobody on and asks about no package
def test_licenses_that_havent_come_yet_are_no_failure(…) -> None:  # a kept token that serves: code 0, and the line
    # "Licenses: Steam sends them when the sign-in is next renewed, within a day."
def test_a_pasted_token_brings_no_licenses(…) -> None:  # code 0: "Licenses: a pasted token brings none."
def test_the_licenses_need_a_sign_in(…) -> None:  # code 1: "error: licenses needs a sign-in: run steam-manager signin"

# test_sync.py
def test_packages_go_255_at_a_time(profile: OpenProfile) -> None:  # 256 licenses: two requests, one anonymous logon
def test_a_package_is_asked_about_again_after_a_week(profile: OpenProfile) -> None:
def test_a_refused_anonymous_logon_ends_the_step_alone(profile: OpenProfile) -> None:
    assert report.failed == ["Steam refused the anonymous logon after too many attempts (EResult 84)"]
    assert report.stopped == []  # and the steps after it ran
def test_three_failed_requests_in_a_row_end_the_step(profile: OpenProfile) -> None:
    assert report.stopped == ["stopping Steam's batches: 3 failed in a row"]

# actions/
def test_a_write_that_renews_keeps_the_licenses(home: Path, store: MemoryStore) -> None:  # test_writes.py
def test_the_licenses_outlive_a_run_cut_short(home: Path, store: MemoryStore) -> None:  # test_sync.py
    # Ctrl-C at the first request after the logon; opening the profile then fills `license`
```

- [ ] See them fail, then implement. `access` archives the licenses once the token is kept, and before the profile opens. The step reads
  the packages and their tokens from the archived licenses, and asks for the stale ones over one `SteamClient(…, Anonymous())`. Its
  part of the progress is `packages`. The `Licenses:` line comes before `IGDB:`.
- [ ] Docs: `sync.md` (the step, *Signed in*, the two `Licenses:` lines, *What leaves your computer*, and why `status` shows `-` for
  the licenses, which come only with a logon), `profiles.md` (the age),
  `signin.md` (what a logon brings), the `sync` command's docstring, the changelog and the spec.
- [ ] The tests, `just lint`, `just type-check` and a fresh docs build pass. Commit: `feat(sync): gather the account's licenses`.

### Task 5: The report and the pages

**Files:** modify `src/steam_manager/db/reports/games.py`, `src/steam_manager/browse/grid.py`,
`src/steam_manager/browse/app_page.py`, `src/steam_manager/web/templates/app.html`, `docs/usage/reports.md`, `docs/usage/web.md`,
`CHANGELOG.md`, the spec; test `db/reports/test_games.py`, `browse/test_grid.py`, `browse/test_app_page.py`, `web/test_app.py`.

**Consumes:** `License`, `Package` and `PackageApp`, from Task 3.
**Produces:** `license_date`, `license_payment`, `license_country` and `license_count` in `v_games`, after the `ignored_` columns.

- [ ] Write the tests:

```python
def test_v_games_shows_an_apps_earliest_license(…) -> None:
    # 620 in three packages: 2011 (expired), 2014-05-13 23:30 by key from BR, 2016 free, and a fourth license with no date
    assert row == ("2014-05-13", "key", "BR", 3)
def test_v_games_shows_no_license_where_none_is_in_force(…) -> None:  # four blanks; `owned` is as it was
def test_the_package_grid_hides_the_contents_at_first(…) -> None:
def test_an_apps_page_shows_its_licenses_and_packages(…) -> None:  # sections (license, "packageid") and (package, "packageid")
def test_an_apps_page_folds_a_packages_contents(…) -> None:  # "of the packages that hold it", and the JSON in <details>
```

- [ ] See them fail, then implement: four scalar subqueries over `package_app` and `license`, by `time_created` with blanks last, then
  `position`. The count is blank where it is 0. `_naming` gains the tables that name a package.
- [ ] Docs: what each column says, that a date can be older than the app itself (a publisher can add one to a package later), that
  `owned` doesn't change, and how to find DLC the account holds: `type = 4 AND license_date IS NOT NULL`.
- [ ] The tests, `just lint`, `just type-check` and a fresh docs build pass. Commit: `feat(reports): show how the account got each app`.

## After the tasks

- [ ] With no request to Steam, on a copy of a real profile: archive made-up licenses for the packages the Steam client keeps, with
  their real contents. Time the load and the first page, and look at an app's page and the `package` grid in Chrome and in Firefox,
  Back and reload included. Then delete the copy.
- [ ] `just check`, a fresh docs build, and `git diff m5-locked-account...HEAD | wc -c` under 150,000.
- [ ] Once part 1 is on `main`, rebase on it and open the pull request, `feat: gather the account's licenses`; one fresh reviewer; its
  findings; the pull request's number in the roadmap; merge by rebase on green CI.
- [ ] Left for part 4's check, with the account: that Steam sends the licenses after this logon, and that the packages in force are
  those the store's userdata lists as owned (`rgOwnedPackages`).
