# Presets and Fewer Views Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven development (the
> roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** save a grid, a chart or a ranking under a name and open it again, in the browser and in the commands; and have `v_games`
with built-in presets replace `v_owned`, `v_ignored`, `v_followed` and `v_tracked`. Then release v0.4.0.

**Architecture:** a preset is what a page's address holds, kept by name in the profile's `settings.json`, beside the column choices and
the last ranking. Opening one is a plain link, `?preset=<name>`. `v_games` first gains the account's missing apps and the columns only the
four views had. Four pull requests: **A** the wider `v_games`, **B** presets in the commands, **C** presets in the browser, **D** the four views go.

**Tech stack:** nothing new. **Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, *The web interface* and *Exports*;
amended in Task 1. Roadmap: `docs/superpowers/plans/README.md`.

## Context

"Continue" resumes after milestone 4 (#101 to #104), all merged. `main` is clean at bc4cefe, its CI is green, no pull request is open and no
sync runs. The owner asked for named presets, and whether the four list reports are needed beside `v_games`.

**The owner's answers (2026-12-17):**

| Question                        | Answer                                                                                        |
| ------------------------------- | --------------------------------------------------------------------------------------------- |
| What a grid's preset holds      | The filter, the sort and the columns                                                          |
| Grids, charts and rankings      | Saved separately, each whole                                                                  |
| Changing an opened preset       | Nothing is saved until *Save*, or *Save as* for a new name                                    |
| Outside the browser             | `export`, `wishlist rank` and `wishlist category match` take one; saving stays in the browser |
| Where one opens                 | A menu on the grid                                                                            |
| The ranking kept today          | Stays what the Ranking page opens with; named ones are added                                  |
| Built-in presets                | Can't be changed, only copied under another name                                              |
| The four views outside the app  | Not used, so they can go                                                                      |
| Apps the store doesn't describe | `v_games` lists them too                                                                      |
| v0.4.0                          | Waits for presets and for the fewer views                                                     |

**What I measured (2026-12-17, on a scratch copy of the profile):**

- Reading `v_games` from a `UNION` of the app ids returns every account app, even one no sync knows. The first page stays at 0 ms, and the
  slowest of nine grid queries went from 353 to 427 ms. `UNION ALL` made the first page take 278 ms; reading from `app` missed the app no sync knows.
- The library names 208 of the 210 owned apps that `v_games` lacks, where `v_owned` shows a blank name.

**Builder's calls** (written into the spec as they land; say so if you disagree with one):

- **Presets live in `settings.json`**, not in a table: columns and the ranking are there already, and it needs no migration. Like those two,
  once used, an older steam-manager refuses the file.
- **One preset per name on each grid, whatever the case.** A built-in preset's name can't be taken.
- **`v_wishlist` stays.** Ranking and category match read its columns. It has presets of its own.
- **`v_games` keeps its own way of showing a value** where the views differed, with one change: an owned game never played shows 0 minutes
  instead of a blank, so `playtime_forever = 0` finds it. An app you don't own stays blank.
- **`--preset` stands alone:** it is refused beside `--by`, `--keep`, `--undo` or `--where`.
- **An address or a bookmark of a removed view answers 404.** The CHANGELOG names the preset that replaces each.
- **Four minors of milestone 4 are fixed here**, as v0.4.0 is the first release to carry them. The other five stay deferred.
- Syncing tracking and custom lists with IGDB lists or Notion databases goes in the roadmap. Nothing is built for it now.

The grid's menu, with a changed preset open:

```text
Chart   ▾ Preset: Short games (changed)   ▸ Columns   ▸ Download   ▸ Organize …
          No preset
          Built in:  Followed   Ignored   Owned   Tracked
          Yours:     Short games   Wish for a sale
          [Save]  [Delete]
          Name [____________]  [Save as]  [Rename]
```

## Global Constraints

- Every rule in `CLAUDE.md`. Tests first, each seen failing.
- Nothing of the owner's profile in the repository: no wishlist category name, no personal filter, no built-in made from one.
- The user's SQL runs under `guarded`, and a name reaches SQL only once it is checked against the database.
- A preset's name travels percent-encoded in an address and escaped in a page.
- The main checkout and its `.venv` stay as they are while a sync runs.

## Review Focus

1. A preset names a column the grid no longer has. The page shows the others and says which is missing; `export` warns. SQLite would otherwise
   write the column's name in every row. (Tasks 6 and 7)
1. A filter of several lines. A text box sends `\r\n`, so a preset just saved or edited by hand must not show as changed. (Task 7)
1. A name holding `&`, `+`, `#`, `%`, a quote or `<`, saved, opened, renamed and deleted. (Task 7)
1. A preset deleted or renamed in another tab: its link, *Save*, *Rename* and *Delete* say so, and no other choice is lost. (Task 7)
1. An app in a custom list that no sync has fetched: in `v_games`, in *Tracked*, and in an export that `lists import` reads back. (Tasks 3 and 10)

## Pull request A: a `v_games` that can stand alone (`presets-games`)

### Task 1: Start the stage

- [ ] **Step 1:** `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/presets -b presets-games main`, then `uv sync --locked` there.
- [ ] **Step 2:** Copy this plan to `docs/superpowers/plans/2026-12-17-presets-and-fewer-views.md`. In the roadmap: milestone 4 done, this stage before
  milestone 5, v0.4.0 after it, the answers above, and the IGDB lists and Notion note under milestone 6. In the spec: the same in *Later milestones*
  (saved filters and more than one ranking leave milestone 6), and a *Presets* section with the answers and the builder's calls.
- [ ] **Step 3:** `GLOSSARY.md`: add **Preset**, "A named filter, sort and columns of a grid, a named chart, or a named ranking, which a profile keeps or
  steam-manager brings. _Avoid_: Saved filter, saved view, template". **Ranking** says that a profile keeps the last one sent, and others as presets.
- [ ] **Step 4:** Commit `docs: plan presets and fewer views`.

### Task 2: Four minors

**Files:** `steam/writes.py`, `writes.py`, `applied_tags.py`, and their tests.

- [ ] `"appids_failed": null` in a category answer reads as no failed app, instead of ending the run with a `TypeError`.
- [ ] After Steam refuses outright (an `EResult`) to create a category, the summary doesn't say that it may have created it. After no answer, it still does.
- [ ] `known_tags` leaves out a tag whose name is blank or that `name_problem` refuses, so no page offers it.
- [ ] A tag preview's line on unread apps names them: `1 of the apps to change was never read`, never "of them".
- [ ] Commit `fix: settle four minors of the Steam writes`, and delete the four from the roadmap.

### Task 3: The account's missing apps

**Files:** create `db/account_apps.py`; modify `sync.py` (`_ACCOUNT`), `db/reports/games.py`; tests beside each.

**Produces:** `ACCOUNT_SELECTS: Final[tuple[Select[int], ...]]`, the six selects of `sync.py`'s `_ACCOUNT`, and `ACCOUNT_APPS: Final = union(*ACCOUNT_SELECTS)`,
which `sync.py` uses instead of its own.

- [ ] **Step 1:** Failing tests in `test_games.py`, with an owned app that has no totals, and one in a custom list that no table knows:

```python
assert [row["appid"] for row in rows] == [70, 620, 999_999_001]
assert rows[0]["name"] == "Half-Life"  # owned_game.library_name, as app.name is blank
assert rows[0]["review_count"] is None  # an app with totals and no summary still shows 0
assert (rows[2]["name"], rows[2]["custom_lists"]) == (None, '["Later"]')
```

- [ ] **Step 2:** Drive the report from `union(select(AppReviewTotal.appid), *ACCOUNT_SELECTS).subquery("d")`, every other table an outer join on
  `d.appid`. One flat `UNION`: SQLite takes no nested compound, and the comment gives the timings above. `name` is `coalesce(app.name, library.library_name)`.
- [ ] **Step 3:** Run `uv run pytest tests/steam_manager/db tests/steam_manager/test_sync.py`, expect a pass. Commit `feat: list every account app in v_games`.

### Task 4: The columns only the views had

**Files:** `db/reports/games.py`, `db/reports/store_columns.py` (drop the underscore of the helpers it lends), `db/reports/followed.py`, and their tests.

**Produces** these columns of `v_games`, after `subtitle_languages`, each with the value the views give:
`wishlist_categories`, `hist_positive`, `hist_negative`, `active_discounts`, `publishers`, `developers`, `franchises`, `manufacturers`, `demos`,
`standalone_demos`, `playtests`, `dlc_parent_appids`, `related_f2p_appid`, `related_f2p_header_text`, `related_f2p_description_text`, `season_pass_appid`,
`interactive_elements`, `rating_descriptors`, `rating_type`, `steam_awards`, `available_documents`, `genreids`, `anticheat_name_loc`.

- [ ] **Step 1:** Failing test `test_v_games_holds_every_fact_of_the_notebooks_lists`, over `v_owned`, `v_ignored` and `v_followed` of `notebook_view`. A table in the
  test maps each notebook column to how `v_games` has it (`"is_followed": "followed"`, `"recurrence_info.packageid": "offer_renewal_id"`), or to a function
  where the value differs (`"packageid": lambda row: row["offer_id"] if row["offer_kind"] == "package" else None`). A notebook column in neither fails the test.
  This test outlives the views.
- [ ] **Step 2:** Failing test for play times: an owned game never played shows 0 in the six counters, `playtime_2weeks` included, and a blank
  `last_playtime`; an app not owned shows blanks.
- [ ] **Step 3:** Implement, reusing `related_ids`, `json_rows`, `history_total` and the credit, demo and playtest helpers. `merged` refuses a name used twice.
- [ ] **Step 4:** Time the nine queries of the context, and an export of every column, on the scratch copy. **Stop and ask** if a query of the default columns
  takes over 100 ms more than on `main`.
- [ ] **Step 5:** Update `docs/usage/reports.md` and the CHANGELOG. Commit `feat: show every fact of the account's lists in v_games`. `just check`, `just docs`, pull
  request, one Opus reviewer, merge.

## Pull request B: presets and the commands (`presets-commands`, from the merged `main`)

### Task 5: What a preset is

**Files:** create `presets.py` and its test; modify `profiles.py` (`Ranking` moves to `presets.py`), `browse/grid.py` (`BUILT_IN`), and their tests.

**Produces:**

```python
# presets.py: models frozen, extra="forbid"
class PresetKind(StrEnum): ...  # GRID = "grid", CHART = "chart", RANKING = "ranking"


class GridPreset(BaseModel): ...  # where: str = "", order: str = "", columns: tuple[str, ...] = ()


class ChartPreset(
    BaseModel
): ...  # where, order, kind, x, y, measure, bins, by: str = "", as the address has them


class Ranking(BaseModel): ...  # by: str, keep: str = "", as today


def find_preset[P](presets: Mapping[str, P], name: str, *, report: str) -> tuple[str, P]: ...


# by seen_name; UserDataError: v_games has no preset 'x'; it has: Followed, Ignored, Owned, Tracked

# profiles.py, Settings: by report, then by name; each left out of the file while empty
grid_presets: frozendict[str, frozendict[str, GridPreset]]
chart_presets: frozendict[str, frozendict[str, ChartPreset]]
ranking_presets: frozendict[str, frozendict[str, Ranking]]  # under "v_wishlist"

# browse/grid.py
BUILT_IN: Final[Mapping[str, Mapping[str, GridPreset]]]


def grid_presets(
    settings: Settings, name: str
) -> dict[str, GridPreset]: ...  # built in, then the user's, each by name
```

| Built in (`v_games`) | Filter                                                    | Columns, before the ones the views share (`_TAIL`)                            |
| -------------------- | --------------------------------------------------------- | ----------------------------------------------------------------------------- |
| Owned                | `owned`                                                   | `appid`, `name`, `playtime_forever`, `last_playtime`                          |
| Ignored              | `ignored`                                                 | `appid`, `name`, `ignored_reason`                                             |
| Followed             | `followed`                                                | `appid`, `name`                                                               |
| Tracked              | `tracking_status IS NOT NULL OR custom_lists IS NOT NULL` | `appid`, `name`, `tracking_status`, `tracking_status_changed`, `custom_lists` |

- [ ] **Step 1:** Failing tests: a settings file without presets is written as before, byte for byte; one with each kind reads back equal; `find_preset` finds
  `owned` for `Owned`, and its error lists what there is.
- [ ] **Step 2:** Failing test: each built-in preset keeps exactly the apps its view lists, over one sample, and names only columns `v_games` has.
- [ ] **Step 3:** Implement. Commit `feat: keep named presets in a profile's settings`.

### Task 6: `--preset`

**Files:** `export.py`, `cli/export.py`, `cli/writes.py`, and their tests.

**Produces:** `export(engine, name, fmt, output, *, preset: GridPreset | None = None, excel_rows=...)`. With a preset it runs `select_text` under
`guarded(connection, seconds=None)`, in the preset's columns, or in every column when it names none.

- [ ] **Step 1:** Failing tests for `export v_games --preset owned`: its rows, order and columns; no such preset, code 1; a filter SQLite refuses, code 1 with
  SQLite's reason and the old output file kept; a column the report lacks left out, with `warning: v_games has no column 'x', which the preset names` on
  standard error; a filter that tries to write refused.
- [ ] **Step 2:** Failing tests for `wishlist rank --preset NAME`: the preview is that of its `by` and `keep`, and once sent it is the last ranking; beside `--by`,
  `--keep` or `--undo` it is refused with `--preset names a whole ranking, so it takes no --by, --keep or --undo`.
- [ ] **Step 3:** Failing tests for `wishlist category match NAME --preset NAME`: it takes the filter of a `v_wishlist` grid's preset; with both or neither of
  `--where` and `--preset`, `give the filter with either --where or --preset`.
- [ ] **Step 4:** Implement. Docs: `steam-writes.md`, `getting-started.md`, the spec's command list, the CHANGELOG. Commit `feat(cli): export, rank and match by a preset`.
  `just check`, `just docs`, pull request, review, merge.

## Pull request C: presets in the browser (`presets-web`, from the merged `main`)

### Task 7: The grid's menu

**Files:** create `web/presets.py`, `web/templates/presets.html`, `web/static/presets.js`; modify `web/app.py`, `web/templates/grid.html`, `web/static/app.js`,
`web/static/request.js`; tests in `tests/steam_manager/web/test_presets.py`.

**Produces:** `preset_routes(app, *, served, saving)`, which shares the settings' lock, and the template and script that Task 8 reuses.

| Request                                        | Body                                        | Answer                                                                                           |
| ---------------------------------------------- | ------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| `GET /p/<steamid>/grid/<name>?preset=<preset>` |                                             | The preset's filter, order and columns; `where`, `order` or `columns` in the address win over it |
| `POST /p/<steamid>/presets/save`               | `kind`, `report`, `name`, `preset`, `apply` | `{"go": address}`, or `{"question": "Replace the preset <name>?"}`                               |
| `POST /p/<steamid>/presets/rename`             | `kind`, `report`, `name`, `new`             | `{"go": address}`                                                                                |
| `POST /p/<steamid>/presets/delete`             | `kind`, `report`, `name`                    | `{"go": address}`, without a preset                                                              |

- [ ] **Step 1:** Failing route tests: save, open, change, *Save*, *Save as*, rename, delete, for a report and for a table the user made. Opened with other
  `where`, `order` or `columns`, the page says `(changed)`, and `settings.json` is untouched.
- [ ] **Step 2:** Failing tests for refusals, each a 400 that keeps the file as it was: an empty name or one with a control character (`clean_name`), a
  built-in name in any case (`Owned comes with steam-manager: save it under another name`), a rename onto another preset, a fragment `check_fragment` refuses. A
  preset that is gone answers 404 with `find_preset`'s message.
- [ ] **Step 3:** Failing tests for the Review Focus: `a\nb` and `a\r\nb` are the same filter; a name such as `A&B + 100% <"#"> 'x'` goes through every
  route; a column that is gone is named in the page's message; two saves at once keep both.
- [ ] **Step 4:** Implement the server and the template. The form carries the open preset's name, so Apply, a header filter and a header click stay in it.
- [ ] **Step 5:** Scripts. With a preset open, a column change isn't saved: `keepColumns` puts the columns in the form and the address
  (`history.replaceState`), and the menu says `(changed)`. *Save* refuses while a box holds something not applied: `apply the filter first`. After a
  change, `location.replace(go)`, so that Back never shows the menu from before it.
- [ ] **Step 6:** Commit `feat(web): open and save a grid's presets`.

### Task 8: Charts and rankings

**Files:** `web/charts.py`, `web/app.py` (`_ranking`), `chart.html`, `ranking.html`, and their tests.

- [ ] Failing tests: `chart/<name>?preset=<preset>` draws what was saved, and any field of the form wins over it; *Save as* shows only once a chart is drawn.
- [ ] Failing tests: `ranking?preset=<preset>` previews it; without one the page opens with the last ranking sent, as today; *Send to Steam* makes the one
  sent the last; changing a grid's preset changes no chart's and no ranking's.
- [ ] Commit `feat(web): save charts and rankings as presets`.

### Task 9: Check it in the browsers

- [ ] With Playwright, in Chrome with its page memory on and in Firefox, on a scratch profile: save, change a column, Apply, *Save*, *Save as*, rename, delete,
  then Back and reload after each; the menu by keyboard alone; a name with markup.
- [ ] `web.md`, the spec and the CHANGELOG. In `CLAUDE.md`, under the Back and reload notes: Firefox doesn't restore a box with `autocomplete="off"` on Back, so an
  empty one there isn't a bug.
- [ ] Commit `docs: explain presets`. `just check`, `just docs`, pull request, review, merge.

## Pull request D: the four views go (`presets-retire-views`, from the merged `main`)

### Task 10: Retire them

**Files:** `db/reports/__init__.py`, `library.py` (`owned` goes, `achievement_status` stays), delete `followed.py`, `ignored.py` and `tracked.py` with their tests, `browse/grid.py`
(`DEFAULT_COLUMNS`), `organize/statuses.py`, `organize/custom_lists.py`, `cli/tracking.py`, `cli/lists.py` (they name `v_tracked`), and the usage docs.

- [ ] **Step 1:** Failing test: `create_views` drops `v_owned`, `v_ignored`, `v_followed` and `v_tracked` from a database an older release wrote, and leaves the user's own views.
- [ ] **Step 2:** Failing test: `export v_games --preset Tracked` to CSV, then `tracking import` and `lists import`, changes nothing, an app no sync has fetched included.
- [ ] **Step 3:** Remove them, and what only they used. Task 5's comparison with the views now reads the notebook's, or the tables for *Tracked*.
- [ ] **Step 4:** `rg "v_owned|v_ignored|v_followed|v_tracked"` finds only the CHANGELOG, the plans, the notebook's fixture and its tests, the spec's history and the retired names.
- [ ] **Step 5:** CHANGELOG, *Removed*: each view, the preset that replaces it, and that a view of your own reading one needs `v_games` instead.
  Commit `feat!: replace four reports with presets of v_games`.

### Task 11: Check on a copy of the real profile

- [ ] Copy the profile to a scratch `STEAM_MANAGER_HOME` and open it there; `steam-manager db path` must print the scratch path first. Compare each built-in
  preset's count with its account table's. The real files' size and date don't change.
- [ ] Save the owner's two old filters (in the handoff file) as presets there and run both. Give the owner the two filters to save. They stay out of the repository.
- [ ] `just check`, `just docs`, pull request, review, merge. Update the roadmap, delete the ledger and the worktree.

## The release

- [ ] Prepare v0.4.0 as CONTRIBUTING says: the CHANGELOG's section, `uv version 0.4.0`, pull request.
- [ ] **Ask the owner before merging it and pushing the tag**, as both are public.

## Verification

- `just check` and `just docs` before each pull request, and green CI before each merge.
- Task 4's timings, Task 9's browser checks and Task 11's check on the real data, each reported with what it showed.
- One fresh Opus reviewer for each pull request. Findings are regraded by what a user would get.
