# Keep a QR Sign-in Alive (milestone 2, part 1c) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a QR sign-in stops dying after about 210 days: a sync takes the new refresh token Steam
gives, and keeps it in the credential store.

**Architecture:** `renew_access` can also ask Steam to replace the refresh token (`renewal_type` 1)
and returns both tokens. Only a sync asks; `revoke` never does. The sync keeps a new token before it
goes on, and one the store can't keep is ended at Steam, as `signin` already does. A live spike comes
first and decides when to ask.

**Tech stack:** nothing new (httpx through `Transport`, keyring).

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *The account* (lines 225–256),
*Commands* (354–377, 419–427), *Transport* (576–578). Roadmap: `docs/superpowers/plans/README.md`.

## Context

Part 1b is merged; part 1c is the next stage, by the owner's decision of 2026-12-02: spike first, then
keep the token Steam renews, and `signout` ends whichever is current. Today every renewal sends
`renewal_type` 0, so the sign-in ends about seven months after the QR code, however often it syncs.

Known from other clients (read 2026-12-04, none of it checked here):

- `GenerateAccessTokenForApp` answers `access_token` and, optionally, `refresh_token` (SteamTracking's
  protobufs). Whether a new one comes "is at the discretion of the Steam backend", and once it does,
  **the old one stops working** (node-steam-session). node-steam-user says it comes when the token is
  "nearly expired". No source gives the number of days.
- ArchiSteamFarm always sends Allow. steam-idler-python asks only in the last 30 days.

So the danger is a replacement that gets lost: an answer that never arrives, or a store that fails
to write, leaves the profile with a dead token.

## Global Constraints

**The owner's sync is running** (`sync --augmented-all --catalog-reviews`, from this checkout and its
`.venv`, started 2026-12-04 13:31, over 36 hours left). Until the owner says it ended:

- All work happens in a worktree with its own `.venv`. In `D:\ivanl\git\steam-manager` itself: no
  `uv`, `just` or `prek`, no edit, and no checkout, pull, merge or rebase. The `uv-sync` hook runs after
  those and would change the environment the sync runs in, and `src/` has lazy imports.
- Never `just bootstrap` or `prek install` in the worktree: the git hooks are shared.
- No steam-manager command on the real profile: opening it loads, and would compete with the sync for
  the files' write lock. No `-m live` tests: they share the sync's address and its hosts' limits.
- The kept sign-in isn't read, renewed, replaced or revoked. The credential entry goes by SteamID, so
  another `STEAM_MANAGER_HOME` would **not** protect it: never run `signin` or `signout` for that account.
- No Python process is killed by name.

The rest is CLAUDE.md's: each test seen failing first; full typing; Sphinx docstrings; no token in a
message, log, `repr`, fixture or the repository; Conventional Commits with a body; lines up to 99.

## Review Focus

1. **A store that reads but can't write when Steam replaces the token:** the new token is ended at
   Steam, the summary says so, exit 1, and the public steps still run (Task 3).
1. **`signout` after a replacement** revokes the new token, not the old one, and never asks for another
   replacement on the way (Tasks 2 and 3).
1. **No replacement in the answer**, the usual case, or an empty one: the entry isn't written (Task 3).
1. **The new token in any output or `repr`** (Tasks 2 and 3).
1. **An answer lost after Steam replaced the token:** the retry sends the old one, may be refused, and
   the summary says to run `signin`. Accepted, since not retrying would lose the sign-in too; the spec
   says so (Task 4).

______________________________________________________________________

### Task 0: The worktree, and this plan in the repository

**Files:** Create `docs/superpowers/plans/2026-12-04-m2-part1c-signin-renewal.md` (this plan). Modify
`docs/superpowers/plans/README.md` (name the plan in the decision's paragraph; Task 4 fills the row).

- [ ] From the main checkout:
  `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/signin-renewal -b feat/signin-renewal main`
  (`.claude/worktrees/` is git-ignored; without hooks, nothing syncs an environment). Then, in the
  worktree only, `uv sync --locked`.
- [ ] Check the isolation: `uv run python -c "import steam_manager; print(steam_manager.__file__)"` in the
  worktree names the worktree, and the main checkout's `git status` is clean on `1baa811`.
- [ ] Baseline: `just test` in the worktree passes. Commit `docs(plans): plan part 1c, keeping a QR sign-in alive`.

### Task 1: Live spike with the owner (gate)

A throwaway script in the session's scratchpad, never committed, run by the owner in a second terminal
from the worktree, so the QR code shows live. It signs in **on its own**, as `steam-manager spike`, and
holds its tokens in memory only: no profile, no credential store. It prints and records statuses,
`x-eresult`, field names, claim names and lifetimes in days; never a token, `jti`, `sub` or IP claim.
About 20 requests, 1 s apart, so the running sync doesn't notice. It stops on a 429.

- [ ] Ask the owner before starting. They scan the code and approve.
- [ ] **R1** the fresh refresh token's claim names, and `exp` less `iat` and `nbf`, in days.
- [ ] **R2** `renewal_type` 0: the answer's fields. **R3** `renewal_type` 1: is there a `refresh_token`? If
  so, its lifetime against the old one's; if not, once more after 60 s.
- [ ] Only if R3 gave one: **R4** does the old token still renew, at once and after 60 s? **R5** does the
  access token from R2 still answer `EnumerateTokens`? **R6** does asking again replace it again? If the
  old one goes on, does revoking it leave the new one renewing?
- [ ] **R7** `EnumerateTokens`: how many entries are named `steam-manager spike`.
- [ ] **R8** always, also after an error: revoke every token the script got, then check each gets
  `x-eresult` 15. If one can't be revoked, tell the owner to remove `steam-manager spike` from the
  account's authorized devices.
- [ ] Record the findings in this plan and pick the branch. **Found on 2026-12-04, and the first row
  below is the branch:** a brand-new refresh token lasts 211.8 days (claims `aud`, `exp`, `iat`,
  `ip_confirmer`, `ip_subject`, `iss`, `jti`, `nbf`, `oat`, `per`, `sub`). `renewal_type` 1 is accepted
  (`x-eresult` 1) and answers only `access_token`, at once and a minute later, as type 0 does. The access
  token also says when the refresh token ends (`rt_exp`). `RevokeToken` ended the sign-in, and renewing
  then got 15. R4 to R6 had nothing to check.

| A brand-new sign-in asking for a replacement | What the sync does                                                                                    |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| gets none                                    | **Always asks**, as ArchiSteamFarm does: Steam limits itself. When it gives one stays owed (Task 4).  |
| gets one, and the old one stops              | Asks only with **under 105 days left** (half its life), so a lost answer can rarely cost the sign-in. |
| gets one, and the old one goes on            | The same 105 days, and the old one is revoked once the new one is kept, so none works out of reach.   |
| is refused, or anything else                 | Stop, and go back to the owner with what Steam answered.                                              |

### Task 2: Ask Steam to replace the refresh token

**Files:** Modify `src/steam_manager/steam/signin.py`, `src/steam_manager/credentials.py` (its one caller, to
read `.access_token`). Create `tests/fixtures/steam/signin/renewal_replaced.json`. Test:
`tests/steam_manager/steam/test_signin.py`.

**Interfaces, produces:**

```text
@dataclass(frozen=True, slots=True)
class Renewal:  # in __all__
    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)  # the one that replaces the one sent

async def renew_access(
    transport: Transport, *, refresh_token: str, steamid: int, replace: bool = False
) -> Renewal  # replace sends renewal_type 1, else 0
```

The fixture is `{"response": {"access_token": "ACCESS_TOKEN", "refresh_token": "NEW_REFRESH_TOKEN"}}`,
from the spike when it saw one, else from the protobuf, as the test's docstring says. The helpers that
fill the placeholders replace `NEW_REFRESH_TOKEN` **before** `REFRESH_TOKEN`, which it contains.

- [ ] Tests, each seen failing:
  - `test_renew_access_returns_a_new_access_token`: now `== Renewal(ACCESS)`, still `renewal_type` 0.
  - `test_renew_access_returns_the_refresh_token_that_replaces_it`: `replace=True` posts
    `"renewal_type": 1` and returns `Renewal(ACCESS, NEW_REFRESH)`.
  - `test_asking_for_a_replacement_steam_doesnt_give`: `replace=True` on `renewal.json` gives
    `refresh_token is None`.
  - `test_revoke_ends_the_sign_in`: also `posted(requests[0])["renewal_type"] == 0`.
  - `test_repr_never_shows_a_token`: also `repr(Renewal(ACCESS, REFRESH))`.
- [ ] Implement; `uv run pytest tests/steam_manager/steam/test_signin.py tests/steam_manager/test_credentials.py`
  passes. Commit `feat(signin): ask Steam for a refresh token that replaces the old`.

### Task 3: The sync keeps it

**Files:** Modify `src/steam_manager/credentials.py`, `src/steam_manager/cli/signin.py` (`_end` goes; `signin`
calls `keep`). Tests: `tests/steam_manager/test_credentials.py`, `tests/steam_manager/cli/conftest.py`,
`tests/steam_manager/cli/test_signin.py`, `tests/steam_manager/cli/test_sync.py`.

**Interfaces, consumes** Task 2's `Renewal` and `replace`. **Produces:**

```text
# credentials.py, in __all__
async def keep(transport: Transport, store: Credentials, steamid: int, refresh_token: str) -> None
```

`keep` remembers a refresh token Steam just gave. When the store fails, it revokes that token as best it
can and raises a **plain** `CredentialStoreError`, never `NoCredentialStoreError`, which `sync` reads as a
profile that can't have signed in and ends with code 0. Its messages are `_end`'s, reworded to fit a sync,
where the user made no new sign-in: `<the store's error>; the sign-in was ended at Steam`, or
`<the store's error>; ending the sign-in at Steam failed: remove steam-manager from the account's authorized devices`.
`keep` replaces `_end` and `signin`'s inner `try`; the outer one already prints the error.

`access_token` asks with `replace=True` (or by the spike's branch), and calls `keep` before it returns,
only for a non-empty token, inside the `renewing()` block, so a failure marks the `sign-in` part failed.
`cli/sync.py` needs no change: `_access` catches `CredentialStoreError` already. `credentials.py` gains
`revoke` and `FetchError`; no import cycle comes of it.

`Auth` in `conftest.py` gains `replacement: str | None = None`, the refresh token a renewal of type 1 gets.
`FailingWrites` moves from `cli/test_signin.py` to `tests/_fakes.py`, since three files now use it; seed it
through `.entries`, because its writes raise.

- [ ] Tests in `test_credentials.py`, each seen failing:
  - `test_a_refresh_token_steam_replaces_is_kept`: the store then holds `SignIn(new, renewable=True)`, and
    the access token is returned.
  - `test_a_renewal_without_a_replacement_writes_nothing`: a store whose `set_password` raises still
    gives the access token.
  - `test_an_empty_replacement_keeps_the_sign_in`: `"refresh_token": ""` overwrites nothing.
  - `test_a_replacement_the_store_cant_keep_is_ended`, parametrized on whether the revocation works:
    both messages above, the new token is the one revoked, and no token is in the message. A write
    that raises `NoKeyringError` gives `type(error) is CredentialStoreError` too.
  - Only on a 105-day branch: `test_a_replacement_is_asked_for_in_the_last_half_of_its_life`,
    parametrized at 106 days (type 0) and 104 (type 1), against
    `REPLACE_WITHIN: Final = timedelta(days=105)` and `token_claims(…).expires - now`.
  - Only if the old token goes on working: `test_the_replaced_refresh_token_is_ended`, the old one revoked
    after the new one is in the store; a revocation that fails doesn't fail the sync.
- [ ] Tests on the command line:
  - `test_signout_after_a_sync_ends_the_replacement` (`cli/test_signin.py`): sync with
    `auth.replacement` set, then `signout`; `auth.revoked == [auth.replacement]`.
  - `test_a_replacement_the_store_cant_keep_still_syncs_the_public_steps` (`cli/test_sync.py`): exit 1,
    `GetWishlist` asked, `sign-in: failed` on standard error, and the last line
    `Sign-in: the system's credential store failed (RuntimeError); the sign-in was ended at Steam.`
  - `test_no_output_ever_holds_a_token`: also a sync that gets a replacement.
  - `test_a_store_that_fails_after_approval_ends_the_sign_in`: only its two messages change. It pins the
    move of `_end`.
- [ ] Implement; `just test` passes. Commit `feat(credentials): keep the refresh token Steam replaces`.
- [ ] Only if the spike saw a replacement: one more scan by the owner, and a scratchpad script that calls
  the real `access_token` with a dictionary as its store and `now` near the expiry, checks the kept token
  renews, and revokes it. Otherwise Steam gives nothing to check yet.

### Task 4: Docs, then the pull request

**Files:** Modify the spec, `src/steam_manager/transport.py` (`post`'s docstring),
`tests/steam_manager/test_transport.py` (the docstring of `test_a_post_is_retried_like_a_get`),
`docs/usage/signin.md`, `docs/usage/sync.md`, `CHANGELOG.md`, `docs/superpowers/plans/README.md`.

- [ ] Spec: *Tokens* (what the spike saw, dated; what only other clients say, named as theirs); *Keeping
  it* (a sync keeps a replacement, `signout` ends the current one, a store that can't keep it);
  *`sync` and the sign-in* (that summary line); *Transport* (a renewal that may replace the token is
  the one POST a retry may not repeat: after a lost answer Steam can refuse the old token, and the
  summary says to sign in again). Two syncs of one profile renewing at once, and a `signout` during a
  sync's renewal, can do the same or leave the new token in the authorized devices: one sentence, no
  lock.
- [ ] `docs/usage/signin.md:23` "renews itself for about seven months" becomes what is true on the spike's
  branch, promising no renewal nobody saw: about seven months, longer when Steam replaces it during a
  sync, and `profile show` says until when. `docs/usage/sync.md:67-68` gains the same fact.
- [ ] CHANGELOG: amend the `sync` line in *Unreleased*, since sign-in isn't released yet.
- [ ] Roadmap: part 1c's row gets its pull request, and the decision's paragraph says what was found. If
  the spike saw no replacement, *Owed* gains a check: in the last two months of the owner's sign-in (if it
  dates from part 1, it ends about 2027-07-01), see whether a sync moved `profile show`'s date, and correct
  the docs either way.
- [ ] Deferred minors: none of the listed ones is in code this stage touches. They stay, and **part 2's plan
  must fix or delete each** (two stages after part 1b), with the owner's two calls
  (`app.dlc_packageid`, `app_dlc_dependency` in `_REFERENCES`) asked then.
- [ ] In the worktree: `just check` and `just docs` pass; `git diff main...HEAD | wc -c` is under 150,000.
- [ ] Push and open one pull request, not a draft. Dispatch one fresh reviewer on Opus, told the Global
  Constraints above. Fix Critical and Important findings, each seen failing first; ledger the Minor
  ones. Sourcery's budget is spent until about 2026-12-07: don't wait for it.
- [ ] On green CI: `gh pr merge --rebase`, **without** `--delete-branch`, which would move the main checkout.
- [ ] Report every ruling with its cost if wrong, and the deferred minors. Delete the ledger.
- [ ] **Once the owner says the sync ended:** `git pull --ff-only` in the main checkout and
  `git worktree remove .claude/worktrees/signin-renewal`. Until then both wait, and the report says so.
  Offer to add the running-sync rule (work in a worktree; the `uv-sync` hook) to CLAUDE.md.

## Verification

- `just check` and `just docs` in the worktree, then CI on the pull request.
- Live: the spike (Task 1), and Task 3's second scan when Steam does replace a fresh token.
- The running sync: the main checkout is still clean on `1baa811`, and the owner's process is still
  there, checked after Task 0 and before the report.
