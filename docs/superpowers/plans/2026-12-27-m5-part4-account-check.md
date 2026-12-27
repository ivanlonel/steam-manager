# Licenses and App Info, Part 4: The Check on the Owner's Account, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** what only a real account can show of the licenses is seen on the owner's, and v0.6.0 is out.

**Architecture:** One of the owner's own daily syncs, run with parts 1 to 3, archives the licenses that Steam sends at its logon and
asks the rest without the account. Everything after it reads the profile's files and asks Steam nothing. What the check contradicts
is fixed test first, against made-up answers of the same shape.

**Tech stack:** nothing new.
**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *Licenses and app info (milestone 5)* (normative).
**Decision:** `docs/adr/0008-package-contents-and-app-info-without-the-account.md`.
**Roadmap:** `docs/superpowers/plans/README.md`, *Licenses and app info*.

## Context

The spec marks two things *To check*, both of the account:

1. Steam sends `ClientIsLimitedAccount` and `ClientLicenseList` after this program's logon, as it does after ArchiSteamFarm's.
1. The packages of the licenses in force are the ones the store's userdata lists as owned (`rgOwnedPackages`).

Three more show best there: that real licenses load with nothing unknown, how long the first sync with the two new steps takes, and
how long an existing database takes to be rebuilt, once, at its first opening (6 to 19 minutes on a copy, by how busy the computer was).

### Builder's calls (say so if you disagree with one)

- **The check is the day's own sync, whole, and nothing else is signed in that day.** The account sends what it sends today: the
  licenses come unasked, and the packages and app info are asked without it.
- **It runs when the kept access token is due,** the day after the last logon: a sync that needs no logon brings no licenses. When
  the summary says `Licenses: Steam sends them when the sign-in is next renewed, within a day.`, the check waits for the next day's.
- **A copy of the profile's folder comes first.** The new version rebuilds the Steam tables from the raw archive at its first
  opening. The copy goes once the check is done.
- **When the licenses don't come, nothing is tried again that day.** The rest of the sync is as good as any day's. The cause is
  looked for in SteamKit's and ArchiSteamFarm's code, fixed, and seen on another day.

## Global Constraints

- Nothing signed in goes to Steam but the owner's daily sync, on their word, after they looked at the account.
- The repository is public: the spec records what holds, never a count, a name or a number of the account's.
- No token in a message, a log, an export or the database.

## Review Focus

1. **A license list that a real account has and no test does:** a flag, a payment method or a field this release doesn't know. It
   loads, and the summary names what is unknown. Task 2.
1. **A package the store lists as owned while its license shows as ended,** or the reverse: a wrong bit in `_ENDED` hides an app's
   date. Task 2.
1. **An app in the library without a license in force,** other than one shared by the family. Task 2.

### Task 1: The sync

**Before:** v0.5.0 is out; #133 and the pull requests of parts 2 and 3 are on `main`; no steam-manager runs.

- [ ] In the main checkout: `git pull --ff-only`, then `uv sync --locked`. Copy the profile's folder.
- [ ] The owner looks at the account, and says go.
- [ ] `uv run steam-manager sync`. Expected: exit 0; one `sign-in` part; the summary counts `licenses` 1, `package_info` and
  `app_info`; no `Failed:`, `Stopped:`, `Sign-in:` or `Licenses:` line; no unknown field.
- [ ] The owner looks at the account again.

### Task 2: What it brought, with no request

- [ ] Compare the licenses with the archived userdata and the library, with a script outside the repository. Expected: every package
  in `rgOwnedPackages` has a license in force, and the reverse but for those the flags or the package's status explain; every app
  the library lists has a license date, but for those shared by the family.
- [ ] Read `contents` of a package whose license looks odd before calling it a mistake.
- [ ] Each difference that is a mistake of this program: a test that fails for it, with a made-up answer, then the fix. Commit:
  `fix(loader): …`.
- [ ] The spec: both *To check* become *checked on* with the date and what was seen; the times. Commit:
  `docs(spec): record what the account's licenses showed`.
- [ ] `just check` and a fresh docs build pass. One pull request, one fresh reviewer, merge by rebase on green CI.

### Task 3: The release

- [ ] As CONTRIBUTING's *Releasing* says: a branch that moves *Unreleased* to `0.6.0` and sets the version, merged by rebase on
  green CI.
- [ ] The tag, only on the owner's word: it publishes.
- [ ] The roadmap: part 4 done, milestone 5 done, and milestone 6 next, which begins with its own interview.
