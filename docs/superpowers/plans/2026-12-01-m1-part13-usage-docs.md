# Milestone 1, part 13: usage docs, then v0.1.0

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (inline, as the roadmap's
> "How a stage runs" says). Steps use checkbox (`- [ ]`) syntax. On approval, copy this plan to
> `docs/superpowers/plans/2026-12-01-m1-part13-usage-docs.md` and commit it with Task 1.

**Goal:** A user who has never seen the repository can install steam-manager, create a profile,
sync, and export a report from the documentation site alone. Milestone 1 then ships as v0.1.0.

**Architecture:** Four hand-written MyST pages under `docs/usage/`, plus a command reference that
`docs/conf.py` generates at build time from the CLI's own docstrings with
`cyclopts.docs.rst.generate_rst_docs`, so `--help` and the site can't drift apart. Checked
2026-12-01: cyclopts 5.5.3 renders every command from `make_app(...)` into 327 lines of valid RST.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`. Every claim a page makes is
taken from it (Profiles and settings, Sources, Exports, Commands, Reports, Sync) or from the code,
never from memory.

**Owner's decision (2026-12-01):** docs first, then tag v0.1.0. The install page documents the
release wheel. Pushing the tag is outward-facing, so ask the owner again before pushing it.

## Global constraints

- GLOSSARY.md terms only (profile, raw archive, answer, sync, rebuild, report, light entry, full
  entry, home country, fallback country, account apps), never its *Avoid* list.
- Nothing about the owner: example SteamID `76561197960287930` (Steam's documented example),
  example country `BR`/`US`. No real sync output that holds account data.
- `just docs` (nitpicky, warnings are errors) is the test for every task: see it fail, then pass.
- Lines ≤ 99 characters; mdformat runs on the Markdown.

## Review focus

1. A Windows user in PowerShell: every command block works there too (quoting, `$env:` vs `export`).
1. Someone whose Steam profile or game details are private: the page says what must be public and
   what the error looks like.
1. A user who enables Augmented Steam later: no command changes settings, so the page shows the
   `settings.json` edit.
1. A user who types `UK`: the `GB` hint is on the sync page.
1. A user stuck on the 200-an-hour limit: the page explains the "N stale apps wait" line and
   `--augmented-all`'s 18 s pace.

______________________________________________________________________

### Task 0: Save the CRLF lesson (the owner asked, 2026-12-01)

- [ ] Write `~/.claude/projects/D--ivanl-git-steam-manager/memory/windows-write-text-crlf.md`
  (type `feedback`): on Windows, `Path.write_text` writes CRLF, which the mixed-line-ending hook
  fails; a Python helper writes with `write_bytes` (or `newline="\n"`). **Why:** a helper's output
  failed the hook in part 12b. **How to apply:** any script that writes a tracked file. Link
  \[[bash-escapes-decoded]\].
- [ ] Add its line to `MEMORY.md`.

### Task 1: Generated command reference

**Files:** Modify `docs/conf.py`, `docs/index.md`, `.gitignore`. Create (generated, ignored)
`docs/reference/generated/commands.rst`.

- [ ] Branch `docs/usage-docs` from `main`. Commit this plan.
- [ ] Add `reference/generated/commands` to the Reference toctree in `docs/index.md`; run
  `just docs`; expected FAIL (toctree names a missing document).
- [ ] In `docs/conf.py`, add `write_command_reference(target: Path) -> None` (Sphinx docstring,
  `:param:`), called at module level with `Path(__file__).parent / "reference" / "generated" / "commands.rst"`. It builds the app with `make_app(environ={"STEAM_MANAGER_HOME": "unused"}, connect=connect_to_steam, now=partial(datetime.now, UTC))` (nothing runs; `default_home` needs
  the variable on Windows), writes a `Commands` title, then
  `generate_rst_docs(app, recursive=True, no_root_title=True)`, with `write_bytes` (LF). Imports at
  the top, typed for mypy/ty.
- [ ] `docs/reference/generated/` into `.gitignore` beside `docs/api/generated/`.
- [ ] `just docs` passes; open `_build/html/reference/generated/commands.html` and check `sync`
  and `export` render. `just check`. Commit `docs: generate the command reference from the CLI`.

### Task 2: Install and getting started

**Files:** Create `docs/usage/install.md`, `docs/usage/getting-started.md`. Modify
`docs/index.md` (a "Usage" toctree before Reference), `README.md`, `docs/index.md`'s intro.

- [ ] Toctree entries first; `just docs` FAILS; then write the pages.
- [ ] `install.md`: needs only uv (it fetches Python 3.15); `uv tool install` from the v0.1.0
  release wheel URL; extras `[parquet]`, `[excel]` with the `name[extra] @ URL` form;
  `python -m steam_manager`; upgrade and uninstall (`uv tool uninstall` keeps profiles: say where
  they are). No PyPI (spec Non-goals).
- [ ] `getting-started.md`: `profile add <id or URL> --country BR` (what must be public: read
  `profile add`'s docstring and the wishlist/followed endpoints in `src/steam_manager/steam/`),
  first `sync` and what it fetches by default (light catalog, full entries for account apps),
  `status`, `export v_wishlist --output wishlist.xlsx`, `db path` for a SQL tool.
- [ ] README: drop "nothing is usable yet"; milestone 1 description says Augmented Steam, not
  HowLongToBeat; one install line linking the site. `docs/index.md`'s "Work in progress" line too.
- [ ] Verify the shapes the pages show: `STEAM_MANAGER_HOME=<scratchpad>` with a scratch profile,
  `profile add`, `sync lookups`, `status`, `export`, then `profile remove --yes`. Copy no account
  data into the docs.
- [ ] `just docs`, `just check`. Commit `docs: add install and getting-started pages`.

### Task 3: Profiles, sync, reports

**Files:** Create `docs/usage/profiles.md`, `docs/usage/sync.md`, `docs/usage/reports.md`.

- [ ] Toctree entries first; `just docs` FAILS; then write the pages.
- [ ] `profiles.md`: data folder per OS and `STEAM_MANAGER_HOME`; choosing a profile
  (`--profile`, `STEAM_MANAGER_PROFILE`, the only one implied) with PowerShell and POSIX forms;
  `settings.json` keys with an example; countries (two letters, `GB` not `UK`), fallbacks,
  language codes; maximum ages as ISO 8601 durations, a table of the defaults from `MAX_AGES` in
  `src/steam_manager/profiles.py`; turning `augmented_steam` on by editing the file, and what it
  sends to whom.
- [ ] `sync.md`: steps and their order; staleness and `--force`; interrupting and resuming;
  progress and the summary; exit codes; failures and stopped hosts; Augmented Steam's hourly
  limit, the "N stale apps wait" line, `--augmented-all`; `--catalog-reviews`; the full catalog
  (`catalog fetch --full`, hours) versus `catalog import <folder>` (find the public notebook
  output's URL; ask the owner if it isn't certain); `rebuild`; `db check`; what goes to Steam and
  what never leaves the profile folder.
- [ ] `reports.md`: `v_games`, `v_wishlist`, `v_followed`, `v_app_scores` (read each module in
  `src/steam_manager/db/reports/` for what it holds); home-country prices only; Bayes average and
  Wilson bound; `augmented_app` as a table; export formats, stdout CSV, Excel's limits; reading
  the database from another SQLite tool while a sync writes (WAL, SQLite ≥ 3.44).
- [ ] `just docs`, `just check`. Commit `docs: add the profile, sync and report guides`.

### Task 4: Release notes, roadmap, spec

**Files:** Modify `CHANGELOG.md`, `docs/superpowers/plans/README.md`, the spec's Tooling.

- [ ] CHANGELOG: `[Unreleased]` becomes `## [0.1.0] - <merge date>` (Keep a Changelog), adding a
  "Usage documentation" line; keep an empty `[Unreleased]`; link refs if the file has them.
- [ ] Spec, Tooling: "the command reference is generated from the CLI by cyclopts".
- [ ] Roadmap README: part 13's row with its PR; note milestone 1 shipped as v0.1.0.
- [ ] `just docs`, `just check`. Commit `docs: release milestone 1 as 0.1.0`.

### Task 5: Pull request, review, release

- [ ] `git diff main...HEAD | wc -c` (Git Bash) under 150,000. Open the PR (never a draft).
- [ ] One fresh reviewer on the most capable model, asked to check every page's claim against
  the spec and the code and to run the Review Focus cases. Fix Critical/Important, ledger Minor.
- [ ] Merge by rebase on green CI.
- [ ] **Ask the owner**, then `git tag v0.1.0` on main's merge commit and push the tag. Watch the
  Release workflow; check the release holds the wheel and sdist.
- [ ] Check the documented install against the real release:
  `uvx --from <wheel URL> steam-manager --version` prints `0.1.0`.
- [ ] Report rulings and deferred minors to the owner; carry them into the roadmap.

## Verification

- `just docs` with zero warnings; the four usage pages and the command reference in the built
  site; `just check` green; CI green on three OSes.
- The scratch-profile run in Task 2 matches what the pages show.
- After the tag: the release exists with its wheel, and the install command from `install.md`
  runs.

Skipped: column-by-column report tables (`export` prints the header; add when a user asks), and
the part 1 deferred minors about CONTRIBUTING (contributor docs, not usage).
