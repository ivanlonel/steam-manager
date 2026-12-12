# IsThereAnyDeal's Prices (milestone 2, part 5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: `superpowers:executing-plans`, inline, with test-driven
> development (the roadmap's step 3). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a profile that turns on the `itad` setting and keeps an IsThereAnyDeal key asks IsThereAnyDeal,
in each sync, for the account apps' prices in the home country. The reports show three things beside
Steam's own price: the best price now at any store, the historical low with its store and date, and the
1-year and 3-month lows. Milestone 2 then closes with every deferred minor of parts 3 and 4 paid down.

**Architecture:** a new source, `itad`, asks three IsThereAnyDeal endpoints per batch of appids:

1. the lookup from Steam appids to IsThereAnyDeal game ids;
1. the prices of the games found;
1. their historical lows.

Each appid's share of the three answers is archived as one answer of the new kind `itad_app`, keyed by
appid in the home country. The loader turns each into at most one row of a new Steam table, `itad_app`.
The reports join it by appid and home country. The key is kept per profile in the system's credential
store by a new `itad keep` command. A new setting, `itad`, turns the step on: a sync asks only when
both are there. A live spike comes first. Three pull requests:

- **A**, the storage side: the kind, the table, the loader and the reports;
- **B**, the fetch side: the source, the key, the setting, the commands and the sync;
- **C**, every deferred minor of parts 3 and 4.

**Tech stack:** nothing new. The JSON bodies go through `Transport.post`'s existing `content=` with a
`Content-Type: application/json` header. The rest is the existing transport, keyring, Pydantic and
SQLAlchemy.

**Spec:** `docs/superpowers/specs/2026-11-14-steam-manager-design.md`, sections *Profiles and settings*
(92), *Sources* (132: IGDB's bullets are the model), *Commands* (380), *Transport* (717), *Raw archive*
(778), *Database* (816), *Reports* (928), *Loader* (989) and *Sync* (1133). Glossary: **Source**, **Account
apps**, **Twitch app**, **Home country**. ADR 0002. Roadmap: `docs/superpowers/plans/README.md`. The model
stage is part 4 (`2026-12-09-m2-part4-igdb-time-to-beat.md`), whose files to copy are:

- `src/steam_manager/igdb.py`, `credentials.py`'s Twitch app entry and `cli/igdb.py`;
- the sync's `igdb` step, and `_finish` in `cli/sync.py`;
- `loader/igdb.py`, `db/schema/igdb.py`, and `outside_columns` in `db/reports/store_columns.py`.

## Context

Part 4 is merged (#53–#55), and its live check passed on 2026-12-10. Part 5 is the last part of milestone
2 in the owner's order of 2026-12-01. IsThereAnyDeal's prices at other stores and historical lows, with
the user's own key, were the owner's choice of 2026-11-30.

**The owner's decisions (2026-12-11):**

- **Key and opt-in:** the key lives in the system's credential store, one entry per profile, kept by a
  command that reads it unseen. A new profile setting, `itad`, turns the step on or off. A sync asks
  IsThereAnyDeal only when the setting is on *and* a key is kept.

- **Apps:** the account apps (`_ACCOUNT` in `sync.py`: wishlist, followed, library, ignored,
  tracked, custom lists). For the owner that is about 100 requests per refresh. It shows IsThereAnyDeal,
  under the user's own key, which apps the account cares about. The docs say so.

- **Figures**, in the home country's currency:

  - the best price now: its store, price, regular price, cut, and IsThereAnyDeal's link, kept as sent;
  - the historical low: its price, regular price, cut, store and date;
  - the 1-year and 3-month lows, amounts only.

  Not every store's price.

- **Reports:** beside Steam's own price in `v_games`, the account reports and `v_tracked`.

- **A live spike first,** with a key the owner registers at <https://isthereanydeal.com/apps/my/> and
  adds to this repository's git-ignored `.env` as `ITAD_API_KEY`.

- **Minors:** part 5 pays down every deferred minor of part 3 (due now) and of part 4. Part 4's minors
  were due by a part 6 that milestone 2 doesn't have.

**Verified while planning (2026-12-11), from the OpenAPI document behind docs.isthereanydeal.com (API
2.11.0) and its GitHub repository:**

- **Server:** `https://api.isthereanydeal.com`.

- **Key:** an endpoint marked for an API key takes it either as the query parameter `key` or as the
  header `ITAD-API-Key` (added in 2.9.0). This application sends the header only, so the key never sits
  in a URL. The handoff's worry about a query-string key is moot.

- **Lookup:** `POST /lookup/id/shop/{shopId}/v1` takes a JSON array of the shop's ids, such as
  `["app/220"]` (`minItems` 1, no `maxItems` given). It answers an object mapping each id asked to an
  IsThereAnyDeal game id (a UUID) or `null`. Steam is shop 61 in the docs' examples; the spike confirms it.

- **Prices:** `POST /games/prices/v3` with a JSON array of 1–200 game ids, and these query parameters:

  - `country` (ISO 3166-1 alpha-2, default `US`);
  - `deals` (only deals with a cut);
  - `vouchers`;
  - `capacity` (prices per game);
  - `shops`.

  It answers a list of `{id, historyLow: {all, y1, m3}, deals: [...]}`. Each low is a price or `null`.
  A deal is `{shop: {id, name}, price, regular, cut, voucher, storeLow, flag, drm, platforms, timestamp, expiry, url}`. A price is `{amount, amountInt, currency}`.

- **Historical low:** `POST /games/historylow/v1` with 1–200 game ids and `country` answers a list of
  `{id, low: {shop, price, regular, cut, timestamp}}`.

- **Rate limit:** 1,000 requests in a 5-minute window for an account with a verified email, then 429 with
  `Retry-After`. The docs add: "You should not be constantly maxing out your usage, implement proper
  caching."

- **Terms:** personal use is allowed. An app SHOULD link to IsThereAnyDeal.com or mention its API. It
  MUST NOT imply affiliation, MUST NOT change the data ("you can't remove affiliate tags from the URLs,
  change prices"), and MUST NOT compete with IsThereAnyDeal. Storing part of the data is allowed.

- **Registering:** an app at <https://isthereanydeal.com/apps/my/> gets an API key (and OAuth
  credentials, unused here).

**Builder's calls** (the spec records each one, dated 2026-12-11):

- **Names:** the source `itad`; the kind and the table `itad_app`; the setting `itad`; the commands
  `itad keep` and `itad forget`; the step `itad`. IsThereAnyDeal abbreviates itself so, as in
  `ITAD-API-Key`. The docs spell out the name.

- **One answer per appid, built from three:**
  `{"game": <uuid or null>, "prices": <the game's item of prices/v3, or null>, "history_low": <its item of historylow/v1, or null>}`. Each item stays as IsThereAnyDeal sent it. It is keyed by appid, with the home
  country as the answer's country. An appid IsThereAnyDeal doesn't know archives as
  `{"game": null, "prices": null, "history_low": null}`, so its staleness holds. Several appids naming one
  game each get a copy.

- **A batch** is 200 appids, the prices' `maxItems`; the spike can lower it. It runs three requests:

  1. `POST /lookup/id/shop/61/v1` with `["app/620", …]`;
  1. `POST /games/prices/v3?country=<home>` with the distinct game ids found;
  1. `POST /games/historylow/v1?country=<home>` with the same ids.

  A batch naming no game skips the last two requests. Other parameters take their defaults, which the
  spike records (vouchers among them). These answers are rejected, retried like a failed request, and
  never archived:

  - a lookup answer that isn't an object with exactly the ids asked;
  - a prices or historical-low answer that isn't a list of objects whose `id` was asked.

- **Pacing:** `ITAD_INTERVAL = 0.5` s, 600 requests in five minutes, which leaves room under the limit for
  other tools sharing the key. A 429 goes through the transport's usual `Retry-After` handling. A pause
  longer than the transport waits stops the host for the run. The batches already archived stay, and the
  next sync asks the rest.

- **The step** runs after `apps`, so an app tracked before any sync is asked once it is fetched. It asks
  the account apps that are in `app`, which the table's foreign key needs. The order becomes
  `lookups`, …, `catalog`, `apps`, `itad`, `igdb`, `reviews`.

- **Maximum age 1 day**, as `store_item`'s: prices change with each sale. A profile can set its own in
  `max_ages`.

- **The row:** `appid` (the primary key and a foreign key to `app`), `country` (the home country
  asked), `itad_game_id` and `itad_currency`, then the figures:

  - `itad_best_*`: the deal with the lowest `price.amountInt`; a tie goes to the lowest shop id.
  - `itad_low_*`: from `history_low.low`.
  - `itad_low_1y_amount_int` and `itad_low_3m_amount_int`: from `historyLow.y1` and `.m3`.

  Amounts are `amountInt` as sent: cents for most currencies, but whole yen, won and rupiah, where
  Steam's `*_in_cents` are still hundredths (the spike's finding). A blank means IsThereAnyDeal
  sent none. Prices in two currencies in one answer make it malformed. Not stored, each named in the
  loader: `amount`, which `amountInt` repeats; `storeLow`, `flag`, `drm`, `platforms`,
  `timestamp` and `expiry` of the deals; and the historical low's `all` amount, which `history_low`
  repeats with its store and date.

- **Columns**, in this order, after Steam's price columns:

  - after `combined_discount_pct` in the account reports and `v_tracked` (`store_columns`);
  - after `price` in `v_games`.

  They are `itad_currency`, then `itad_best_price_amount_int`, `itad_best_regular_amount_int`,
  `itad_best_cut`, `itad_best_shop` and `itad_best_url`, then
  `itad_low_price_amount_int`, `itad_low_regular_amount_int`, `itad_low_cut`, `itad_low_shop` and
  `itad_low_at` (the timestamp as sent), then `itad_low_1y_amount_int` and `itad_low_3m_amount_int`.
  The reports join on `ItadApp.appid` and `ItadApp.country == home_country`, so rows from a former home
  country stay hidden until the next sync replaces them. `itad_game_id` stays in the table only: a UUID
  tells a reader nothing.

- **The store entry:** service `steam-manager-itad`, user name the SteamID64, holding the bare key. A
  blank entry is damaged: an error names the profile and says to run `itad keep`, and never quotes the
  entry.

- **The setting and the key together:**

  - The setting is off: the step is left out, and the store isn't read.
  - The setting is on and a key is kept: the step runs.
  - The setting is on and no key is kept, or the store failed, or there is no store: a plain `sync`
    runs the rest and ends with an `IsThereAnyDeal:` line, with code 1, since the user asked for
    prices.
  - Naming `itad` exits 1 before any request, when the setting is off (naming the setting, as
    `augmented` does) and when no key can be read.

- **Commands:**

  - `itad keep` reads the key unseen through `Context.read_secret` (without a terminal, the first line of
    standard input). It checks the key with one lookup of `["app/620"]`, which tells IsThereAnyDeal nothing
    about the account, then keeps it. When the setting is off, it says how to turn it on.
  - `itad forget` forgets the key. When the setting is on, it says to turn it off too.
  - `profile show` adds one line after `IGDB:`: `IsThereAnyDeal: on`, `IsThereAnyDeal: off`,
    `IsThereAnyDeal: off, a key is kept`, `IsThereAnyDeal: on, but no key is kept: run steam-manager itad keep`,
    or `IsThereAnyDeal: unknown, <why>`.
  - `profile add --itad` sets the setting.
  - `profile remove` forgets the key in the same `try` as the sign-out and the Twitch app.
  - The key is never printed.

- **A refused key** ends the step and lets the other steps run. The summary prints, after the `IGDB:` line
  and before `Sign-in:`, `IsThereAnyDeal: the key was refused (HTTP <status>); run steam-manager itad keep.`,
  with code 1.

- **Attribution:** `docs/usage/itad.md` names and links IsThereAnyDeal as the prices' source, and says
  that the deal links are IsThereAnyDeal's, kept as sent.

- **Glossary:**

  - **IsThereAnyDeal key**: "The API key of the app a user registers with IsThereAnyDeal, which a profile
    keeps in the system's credential store to ask prices." *Avoid:* token, sign-in, Twitch app.
  - **Historical low**: "The lowest price IsThereAnyDeal has recorded for a game across the stores it
    follows, in the home country's currency." *Avoid:* all-time low, ATL, record low.
  - **Source** gains IsThereAnyDeal.

**Minor fixes** (builder's calls, pull request C):

- **Exports:** XLSX stops turning text that starts with `=` into formulas (xlsxwriter's
  `strings_to_formulas` option, off). CSV stays as it is, since `lists import` reads it back. The docs
  say what a spreadsheet does with such a cell, and that *Data, From Text/CSV* keeps it as text.
- **`refusing`** catches only a new `UserDataError(ValueError)`, defined in
  `src/steam_manager/organize/__init__.py`. Every error its docstring lists derives from it or is raised as
  it: an unknown status or list, a name taken, an argument that names no app, a file that can't be
  imported.
- **Control characters:** a status or list name holding a character of category `Cc` is refused when it
  is created, renamed or imported. The error quotes it with `repr`.
- **`Context.today`** reads a `zone: tzinfo | None = None` field of `Context` (`None`: the system's),
  so a test can pin the local date.
- **IGDB's tokens** are revoked once the `igdb` step ends, and once `igdb keep` has checked the
  credentials. The request is `POST https://id.twitch.tv/oauth2/revoke` with `client_id` and `token` as a
  form body; re-verify it in Twitch's docs first (rule 12). A failed revocation is a WARNING log line
  naming the endpoint, never a failure.
- **IGDB's unmatched rows:** an `external_games` row whose `uid` wasn't asked, or a time whose
  `game_id` wasn't asked, rejects the answer in its `check`. It is retried and never archived.
- **One appid with 500 rows** fails alone: `igdb_apps` returns `(answers, failures)`, and the step
  archives the answers and reports each failure.

## Global Constraints

- **A running sync** (CLAUDE.md, *Known constraints*): Task 0 checks. While one runs, work in a worktree
  with its own `.venv` and a scratch `STEAM_MANAGER_HOME`. The spike reads the real profile read-only and
  writes only to the scratchpad.
- **Secrets never leak** (rule 2):
  - The key appears in no log line, message, `repr`, archived answer, fixture or output.
  - It travels in the `ITAD-API-Key` header only, never as `key=` in a URL.
  - `ItadKey` hides it with `field(repr=False)`.
  - Test keys carry the `secret-` prefix (CLAUDE.md's Hypothesis note).
- **Fixtures** (rule 3) are recorded in the spike for public appids only (620, 440, 1145360, 292030, and one
  IsThereAnyDeal doesn't know), with `country=US`: nothing about the owner's country or account.
- **Report, don't drop** (rule 4): each answer's undeclared fields are counted (`Findings.rest`). A new
  model field's test also asserts `unknown_fields(model) == []`. Fields declared but not stored are named in
  the loader's docstring.
- **Data as sent** (IsThereAnyDeal's terms): amounts are `amountInt` unchanged; the deal URL is stored
  as sent, affiliate tag included.
- **CLAUDE.md's rules:**
  - Each test is seen failing first.
  - Full typing, and Sphinx docstrings with an attribute docstring for each field.
  - `__all__` in every new module, and the packages' `__all__` list the new submodules
    (`db/schema/__init__.py`, `loader/__init__.py`, `cli/__init__.py`).
  - Lines up to 99 characters.
  - Conventional Commits, each with a body.
  - A new view column's `func.*` call gets a `type_=`.
- **Pydantic:** IsThereAnyDeal's camelCase fields (`amountInt`, `historyLow`, `storeLow`) and `all`
  take snake-case names with `Field(alias=…)` (`amount_int`, `history_low`, `store_low`, `all_time`).
  A test proves an aliased field validates and `unknown_fields` stays empty.
- **Each pull request:**
  - Never a draft. `just check` and `just docs` pass first.
  - Under 150,000 diff characters (`git diff main...HEAD | wc -c` in Git Bash).
  - One fresh reviewer on Opus. Its findings are regraded: Critical and Important ones are fixed, each
    seen failing first, and Minor ones go in the ledger.
  - Sourcery's threads are answered. Merged by rebase on green CI.
- **Commits:**
  - Give `git commit` a 10-minute timeout: its hooks take about two minutes.
  - After a pull or a merge, look for an orphaned prek `hook-impl` (`Get-CimInstance Win32_Process`
    filtered on `steam.manager`).

## Review Focus

1. **The key in any output, or in a URL:** a message, a log line, a `repr`, an archived body, the summary,
   `profile show`, or a request URL carrying `key=`. Task 6
   `test_the_key_travels_in_a_header_and_reaches_no_message_log_or_archive` (Hypothesis, prefixed keys,
   with a MockTransport asserting `"key" not in request.url.params`); Task 10
   `test_itad_keep_never_prints_the_key`.

1. **A key IsThereAnyDeal refuses** (a typo, or a key regenerated since): `itad keep` keeps nothing and
   names the status; a sync runs its other steps and ends with the `IsThereAnyDeal:` line and code 1. Task
   10 `test_a_refused_key_is_not_kept`; Task 9 `test_a_sync_whose_key_is_refused_runs_the_rest_and_exits_1`.

1. **IsThereAnyDeal's data at its edges:**

   - an appid it doesn't know gets no row;
   - a game with no deals has blank best columns; one with no historical low, blank low columns;
   - two appids naming one game each get the game's figures;
   - a tie goes to the lowest shop id;
   - two currencies in one answer make it malformed, and the app keeps its previous row.

   Task 3 `test_the_best_deal_is_the_lowest_price_then_the_lowest_shop` and its neighbours.

1. **An answer that isn't whole:**

   - a lookup missing an id asked, or naming one not asked;
   - a prices list holding an id not asked;
   - a failed second or third request after the first succeeded.

   Each archives nothing of its batch, which is reported by endpoint while the step goes on. Task 6
   `test_a_lookup_missing_an_id_is_rejected` and `test_a_failed_price_request_archives_nothing_of_the_batch`.

1. **The setting and the key out of step, or a new home country:**

   - setting off: a plain `sync` skips without touching the store;
   - setting on with no key: the `IsThereAnyDeal:` line and code 1;
   - `sync itad` exits 1 before any request in both cases;
   - after the home country changes, old rows don't show, and the next sync asks again.

   Task 9 `test_sync_with_itad_off_never_reads_the_store`, `test_sync_with_itad_on_and_no_key_exits_1`;
   Task 4 `test_prices_from_another_country_dont_show`.

______________________________________________________________________

### Task 0: Where to work, and this plan in the repository

**Files:** Create `docs/superpowers/plans/2026-12-11-m2-part5-itad-prices.md` (this plan). Modify
`docs/superpowers/plans/README.md` (the decisions' paragraph).

- [ ] Check that no sync runs (`Get-CimInstance Win32_Process` for `steam-manager` or `steam_manager`),
  and that no orphaned prek `hook-impl` is left.
  - If a sync runs: `git -c core.hooksPath=/dev/null worktree add .claude/worktrees/itad -b feat/itad-storage main`,
    then `uv sync --locked` there, and `uv run` for everything.
  - Otherwise: `git switch -c feat/itad-storage` in the main checkout.
- [ ] Baseline: `just test` passes.
- [ ] Copy this plan in, and add the owner's decisions of 2026-12-11 to the README as a paragraph after part
  4's. Commit `docs(plans): plan part 5, IsThereAnyDeal's prices`.

### Task 1: Live spike (gate)

Before it starts, the owner has added `ITAD_API_KEY` to `.env`; stop and ask if it is missing. The spike
is a throwaway script in the session's scratchpad, never committed. It runs with
`uv run python -I <script>` from the checkout, and uses plain httpx.

- **Key:** parsed out of `.env` and asserted non-empty. It is never printed, logged or written, and is
  sent only in the `ITAD-API-Key` header.

- **Apps:**

  - the public sample: 620, 440, 1145360, 292030, and a soundtrack IsThereAnyDeal is unlikely to know;
  - 195 account apps drawn with a fixed seed from the real profile's database, read-only
    (`sqlite3.connect("file:…?mode=ro", uri=True)`);
  - for the batch-limit probe only, 1,000 catalog appids.

  The output names no appid outside the public sample.

- **Pacing:** 0.5 s between requests. It stops at a 429 and records `Retry-After`.

- **Output:** `findings.json` in the scratchpad: statuses, field names, counts, header names and timings
  only.

- [ ] **I1** `GET /service/shops/v1?country=US` (no key): Steam's shop id.

- [ ] **I2** Lookup of the 200 appids. Record:

  - the status and the answer's shape;
  - whether every id asked comes back, and nothing else;
  - the share of `null`s;
  - how many game ids are shared by several appids.

  Then probe 500 and 1,000 catalog ids: record the status, or the error body's field names.

- [ ] **I3** `prices/v3` for the game ids found, with `country=US`, then with the home country from the
  real profile's settings. Record:

  - the currencies per country, and whether one answer ever mixes two;
  - whether `amountInt == round(amount * 100)`;
  - deals per game (minimum, median, maximum);
  - whether vouchers appear by default;
  - games with no deals, and `null` lows;
  - games asked but missing from the answer;
  - any undeclared field.

- [ ] **I4** `historylow/v1` for the same ids. Record games missing from the answer, `low`'s shape, and
  any undeclared field.

- [ ] **I5** Refusals: the lookup with `ITAD-API-Key: secret-wrong`, then with no key. Record each status
  and the body's field names. Also record the rate-limit headers' names on a normal answer, if any.

- [ ] **I6** Sanitized fixtures under `tests/fixtures/itad/`, from a separate I2–I4 run on the public
  sample alone, with `country=US`:

  - `lookup.json`, `prices.json`, `historylow.json` and `refused.json`;
  - `itad_app-620.json` and `itad_app-unknown.json`, built in the answer's shape.

  Read every file before `git add`.

- [ ] Record the findings in this plan, dated, and choose each branch:

| What the spike finds                          | What the code does                                                     |
| --------------------------------------------- | ---------------------------------------------------------------------- |
| Steam isn't shop 61                           | `STEAM_SHOP` takes the id found                                        |
| The lookup refuses 200 ids                    | `ITAD_BATCH` becomes the largest size accepted                         |
| A refused key gets status S (and no key T)    | `REFUSED = frozenset({S, T})`                                          |
| An answer mixes currencies                    | Pass `shops` or keep a currency per column: back to the owner          |
| `amountInt` isn't cents for the home currency | Rename the `*_in_cents` columns `*_amount_int` and say why             |
| Vouchers come by default                      | Keep them: `itad_best_voucher` shows the code to use                   |
| A game asked is missing from an answer        | Its `prices` or `history_low` is `null`; the check allows a missing id |

**Findings (2026-12-12),** on the second machine, with its copy of the profile (synced 2026-12-07), in
16 requests plus 7 for currencies, none refused for pace:

- **I1:** Steam is shop 61 (36 shops for US).
- **I2:** the lookup answered 200 ids with exactly those ids, all known to IsThereAnyDeal, no game shared
  by two. It took 500 and 1,000 ids too. Portal 2's soundtrack (323180) is known; Steamworks Common
  Redistributables (228980) is not, and is the fixtures' unknown app.
- **I3:** `prices/v3` left out every game with no deal (20 of 200 for US, 22 for the home country), so no
  game came with an empty `deals`. No answer mixed currencies. `amountInt` was `amount` × 100 for USD,
  BRL, GBP and INR, but equal to `amount` for JPY, KRW and IDR; Steam sends ¥1,400 as 140000. Chile and
  Vietnam come in USD. Deals per game: 1, median 3.5–4, at most 24. No vouchers by default. Lows were
  `null` for 3–6 games. 43 of 180 games tie at the best price. No undeclared field, and every declared
  key was sent. Deal URLs are `itad.link` redirects tagged with the key's app (`?app=…`), which the
  fixtures replace with `fixture`. 201 ids get 400.
- **I4:** `historylow/v1` left out 11 of 200 games; `low` was always an object.
- **I5:** a wrong key and no key both get 403 from `prices/v3`, with `{status_code, reason_phrase}`. The
  lookup answers 200 to either. No rate-limit headers on any answer.

**Branches chosen:**

- `STEAM_SHOP = 61` and `ITAD_BATCH = 200` stay.
- `REFUSED = frozenset({403})`, read from the prices request, since the lookup takes any key.
  `check_key` looks up app/620, then asks its prices.
- The `*_in_cents` columns become `*_amount_int`: in yen, won and rupiah they would be 100 times off
  Steam's `*_in_cents`.
- No vouchers by default, and the owner's figures don't name one: `itad_best_voucher` is dropped,
  leaving 13 columns.
- A game missing from an answer gets `null` there; the check allows a missing id.

Commit the plan's findings and the fixtures: `test(itad): record IsThereAnyDeal's answers for public apps`.

## Pull request A: the storage side

### Task 2: The kind and the answer's models

**Files:** Create `src/steam_manager/itad.py`. Modify `answers.py` (`Kind`) and `profiles.py`
(`MAX_AGES`). Test `tests/steam_manager/test_itad.py`, `test_profiles.py`, and `test_answers.py` (its
pinned list of every `Kind` gains `itad_app`).

**Interfaces, produces:**

```text
itad.py     ITAD: Final = "itad"   # the source
            class ItadAmount(SteamModel):   amount: float; amount_int: int (alias amountInt); currency: str
            class ItadNamed(SteamModel):    id: int; name: str          # a shop, a DRM, a platform
            class ItadDeal(SteamModel):     shop: ItadNamed; price, regular: ItadAmount; cut: int
                                            voucher: str | None = None; store_low: ItadAmount | None = None (alias storeLow)
                                            flag: str | None = None; drm, platforms: tuple[ItadNamed, ...] = ()
                                            timestamp: str; expiry: str | None = None; url: str
            class ItadLows(SteamModel):     all_time (alias all), y1, m3: ItadAmount | None = None
            class ItadPrices(SteamModel):   id: str; history_low: ItadLows (alias historyLow); deals: tuple[ItadDeal, ...] = ()
            class ItadLow(SteamModel):      shop: ItadNamed; price, regular: ItadAmount; cut: int; timestamp: str
            class ItadHistoryLow(SteamModel): id: str; low: ItadLow
            class ItadAppAnswer(SteamModel): game: str | None; prices: ItadPrices | None; history_low: ItadHistoryLow | None
answers.py  Kind.ITAD_APP = "itad_app"   # one app's IsThereAnyDeal game, its prices and its historical low
profiles.py MAX_AGES[Kind.ITAD_APP] = timedelta(days=1)
```

`ItadAppAnswer`'s three keys are required, `null` allowed: an answer missing one is malformed.

- [ ] Tests:
  - `test_an_itad_answer_reads_every_field`: the 620 fixture's game, best-deal fields, lows and
    historical low, and `unknown_fields(...) == []`.
  - `test_an_unknown_app_reads_as_no_game`.
  - `test_an_answer_missing_a_key_is_malformed`: `{"game": null, "prices": null}` raises `ValidationError`.
  - `test_itad_answers_age_one_day`.
- [ ] See them fail; implement; see them pass.
- [ ] Commit `feat(itad): describe IsThereAnyDeal's answer about an app`.

### Task 3: The table and the load

**Files:** Create `src/steam_manager/db/schema/itad.py` and `src/steam_manager/loader/itad.py`. Modify
`db/schema/__init__.py` and `loader/__init__.py` (the submodule lists, and `_itad()` after `_igdb()`).
Test `tests/steam_manager/db/schema/test_itad.py`, `db/schema/test_base.py` (`STEAM_TABLES` gains
`itad_app`), `loader/test_itad.py` and `loader/test___init__.py`.

**Interfaces:**

- Consumes: Task 2's models, `ITAD` and `Kind.ITAD_APP`.
- Produces:
  - `class ItadApp(SteamBase)`, `__tablename__ = "itad_app"`, STRICT, with:
    - `appid`, the primary key and a foreign key to `App.appid`;
    - `country: str`, `itad_game_id: str`;
    - `itad_currency: str | None`;
    - the best, low and period columns of the builder's call: `int | None` for amounts and cuts,
      `str | None` for shops, URL and `itad_low_at`.
  - In `loader/itad.py`:
    `prices(appid: int, country: str, answer: ItadAppAnswer, rows: Rows, findings: Findings) -> None`.
    It raises `MalformedAnswerError` on two currencies.

`_itad()` copies `_igdb()` (`loader/__init__.py:1079`), passing `stamp.country` to `prices`. `prices`
calls `findings.rest` under the paths `itad_app`, `itad_app.prices`, `itad_app.prices.deals[]`,
`itad_app.prices.history_low`, `itad_app.history_low` and `itad_app.history_low.low`, and on the nested
amounts and shops.

- [ ] Schema test: the table's DDL, as `test_igdb.py` pins `igdb_app`'s.
- [ ] Loader tests, calling `prices` directly:
  - `test_an_itad_answer_becomes_the_apps_row`: 620's row from the fixture.
  - `test_an_appid_itad_doesnt_know_gets_no_row`.
  - `test_the_best_deal_is_the_lowest_price_then_the_lowest_shop`.
  - `test_a_game_without_deals_has_blank_best_columns` and `test_a_game_without_a_low_has_blank_low_columns`.
  - `test_two_currencies_make_the_answer_malformed`.
  - `test_itad_fields_nothing_stores_are_reported`: an extra field on a deal counts under
    `itad_app.prices.deals[].extra`.
- [ ] Through an archive, beside IGDB's: `test_a_newer_itad_answer_replaces_the_row`,
  `test_a_newer_itad_answer_naming_no_game_deletes_the_row` and `test_a_malformed_itad_answer_keeps_the_row`.
- [ ] See them fail; implement; see them pass. Then `just test`.
- [ ] Commit `feat(loader): keep IsThereAnyDeal's prices in itad_app`.

### Task 4: The reports

**Files:** Modify `src/steam_manager/db/reports/store_columns.py` (a new `itad_columns()`, spliced after
`combined_discount_pct` in `store_columns`; `Store.report` joins `ItadApp`) and `games.py` (spliced
after `price`, same join). Test `tests/steam_manager/db/reports/_samples.py`, `test_games.py`,
`test_store_columns.py`, `test_tracked.py`, and the parity tests that pin column order
(`test_followed.py`, `test_ignored.py`, `test_library.py`, `test_wishlist.py`).

**Interfaces, produces:** `itad_columns() -> dict[str, SQLColumnExpression[Any]]`, the 13 columns of
the builder's call, in its order. Each report joins
`ItadApp` with `and_(ItadApp.appid == <appid>, ItadApp.country == home_country)` as an outer join, so no
report gains a row. Samples: `ITAD_COLUMNS` and `ITAD: Final[Sample]`, one row for 620 in the sample's home
country.

- [ ] Tests:
  - `test_games_shows_itads_prices_after_steams`.
  - `test_the_lists_show_itads_prices`, for every account report and `v_tracked`: 620 shows them, and
    other apps show blanks.
  - `test_prices_from_another_country_dont_show`: a row with `country="US"` under a BR home shows blanks.
  - The parity tests' expected columns gain `ITAD_COLUMNS` after Steam's price columns.
- [ ] See them fail; implement; see them pass.
- [ ] Commit `feat(reports): show IsThereAnyDeal's prices beside Steam's`.

### Task 5: Docs, then pull request A

- [ ] Spec, dated 2026-12-11, with the owner's and the builder's calls marked:
  - *Database*: the table, and that this release's first open rebuilds the Steam tables once.
  - *Reports*: the columns and their place.
  - *Loader*: the best deal's choice, the fields not stored, and no row for an unknown appid.
- [ ] `docs/usage/reports.md`: a section *IsThereAnyDeal's prices*, its columns, what a blank means, and
  that amounts are `amountInt` in `itad_currency`: cents, except whole yen, won and rupiah.
- [ ] CHANGELOG *Added*: the table, the report columns, and the one rebuild.
- [ ] `just check`, `just docs`, then the diff's size. Open pull request A, then follow *Global
  Constraints*' review, regrade and merge steps.

## Pull request B: the fetch side

Branch `feat/itad-sync`, from the merged `main`.

### Task 6: Ask IsThereAnyDeal

**Files:** Modify `src/steam_manager/itad.py`. Test `tests/steam_manager/test_itad.py`, with
`httpx.MockTransport` as `test_igdb.py` does.

**Interfaces, produces:**

```text
API: Final = "https://api.isthereanydeal.com";  STEAM_SHOP: Final = 61;  ITAD_BATCH: Final = 200
ITAD_INTERVAL: Final = 0.5;  KEY_HEADER: Final = "ITAD-API-Key";  REFUSED: Final = frozenset({403})  # from I5
@dataclass(frozen=True, slots=True) class ItadKey:  key: str = field(repr=False)
class ItadRefusedError(Exception):  status: int   # "IsThereAnyDeal refused the API key (HTTP {status})"
async def check_key(transport: Transport, key: ItadKey) -> None                     # app/620's lookup, then its prices
async def itad_apps(transport: Transport, key: ItadKey, appids: Sequence[int], *, country: str) -> list[Answer]
```

`itad_apps` raises `ItadRefusedError` on a refused status from the prices request (`allow=REFUSED`;
the lookup takes any key), and
`RequestFailedError` otherwise. It returns one answer per appid, in the order given, or none at all.

- [ ] Tests:
  - `test_a_batch_becomes_one_answer_per_appid`: the fixtures served by URL path; 620's answer equals
    `itad_app-620.json`, and the unknown app's `itad_app-unknown.json`.
  - `test_a_batch_naming_no_game_sends_one_request`.
  - `test_the_country_is_asked_and_kept`: `country=BR` in the prices' and lows' query, and on each answer.
  - `test_a_lookup_missing_an_id_is_rejected`, and one naming an id not asked.
  - `test_a_failed_price_request_archives_nothing_of_the_batch`.
  - `test_a_refused_key_raises_itad_refused`, and `check_key`'s two outcomes.
  - `test_the_key_travels_in_a_header_and_reaches_no_message_log_or_archive` (Hypothesis).
- [ ] See them fail; implement; see them pass.
- [ ] Commit `feat(itad): ask IsThereAnyDeal for an app's prices`.

### Task 7: Keep the key in the credential store

**Files:** Modify `src/steam_manager/credentials.py`. Test `tests/steam_manager/test_credentials.py`.

**Interfaces, produces:** `ITAD_SERVICE: Final = "steam-manager-itad"`;
`class DamagedItadKeyError(CredentialStoreError)`, whose message is
`the IsThereAnyDeal key kept for {steamid} is damaged: run steam-manager itad keep`;
`remember_itad_key(store, steamid, key: ItadKey) -> None`; `recall_itad_key(store, steamid) -> ItadKey | None`;
`forget_itad_key(store, steamid) -> bool`. All three pass `"an IsThereAnyDeal key"` to `_using`.

- [ ] Tests, beside the Twitch app's: `remember` then `recall` round-trips; a blank entry is damaged;
  `forget` says whether one was kept; a failing store raises `CredentialStoreError` that quotes nothing.
- [ ] See them fail; implement; see them pass.
- [ ] Commit `feat(credentials): keep a profile's IsThereAnyDeal key`.

### Task 8: The setting, and the profile commands

**Files:** Modify `src/steam_manager/profiles.py` (`Settings.itad: bool = False`) and
`src/steam_manager/cli/profile.py` (`add --itad`, the `show` line, `remove`). Test
`tests/steam_manager/test_profiles.py` and `tests/steam_manager/cli/test_profile.py`.

- [ ] Tests:
  - `test_itad_is_off_by_default`.
  - `test_profile_add_itad_sets_it`.
  - `test_profile_show_says_whether_it_asks_itad`, with the five lines of the builder's call.
  - `test_profile_remove_forgets_the_itad_key`.
  - `test_profile_remove_keeps_the_profile_when_forgetting_fails_after_the_signout`, for the Twitch app
    and for the key. This is part 4's minor.
- [ ] See them fail; implement; see them pass.
- [ ] Commit `feat(profile): turn IsThereAnyDeal on, and show and forget its key`.

### Task 9: The sync's `itad` step

**Files:** Modify `src/steam_manager/sync.py` and `src/steam_manager/cli/sync.py`. Test
`tests/steam_manager/test_sync.py` and `tests/steam_manager/cli/test_sync.py`.

**Interfaces:**

- `Step.ITAD = "itad"`, between `APPS` and `IGDB`.

- `SyncReport.itad_refused: str = ""`.

- `sync(..., itad: ItadKey | None = None)` adds the step only when `itad` is given and
  `profile.settings.itad` is on.

- `_Sync.itad(self, key: ItadKey) -> None`:

  - asks `select(App.appid).where(App.appid.in_(_ACCOUNT))`, made stale by `_stale(Kind.ITAD_APP, …, country=home, source=ITAD)`;
  - takes the batches of `ITAD_BATCH` through `_one`;
  - catches `ItadRefusedError` around it, as the `igdb` step does.

- In `cli/sync.py`:

  - the key is read only when the setting is on and the steps include `itad`;
  - the gating and the summary line follow the builder's call;
  - `_finish` gains a parameter for why the key couldn't be read.

- [ ] Tests:

  - `test_the_itad_step_asks_the_stale_account_apps_in_the_home_country`: a fresh answer isn't asked
    again, an answer from another country is.
  - `test_a_sync_whose_key_is_refused_runs_the_rest_and_exits_1`, with the exact line.
  - `test_sync_with_itad_off_never_reads_the_store`.
  - `test_sync_with_itad_on_and_no_key_exits_1`, for a plain `sync` (the line) and for `sync itad`
    (before any request).
  - `test_sync_itad_with_the_setting_off_exits_1_naming_it`.
  - The step order's test gains `itad`.

- [ ] See them fail; implement; see them pass.

- [ ] Commit `feat(sync): ask IsThereAnyDeal for the account apps' prices`.

### Task 10: The `itad` commands

**Files:** Create `src/steam_manager/cli/itad.py`. Modify `cli/__init__.py` (register; `__all__`). Test
`tests/steam_manager/cli/test_itad.py`.

**Interfaces, produces:** `KEY: Final = "IsThereAnyDeal API key: "` (with `# noqa: S105` and a reason);
`register(app: App, context: Context) -> None`. Messages:

- `Kept the IsThereAnyDeal key for {steamid}.`, followed when the setting is off by
  ` Set "itad": true in the profile's settings.json to have each sync ask for prices.`;

- `Forgot the IsThereAnyDeal key kept for {steamid}.`, followed when the setting is on by
  ` Set "itad": false too, or each sync exits 1 asking for one.`;

- `No IsThereAnyDeal key was kept for {steamid}.`;

- the failures: `no key was given`, `<ItadRefusedError>: nothing was kept`, and
  `IsThereAnyDeal didn't answer (<error>): nothing was kept`.

- [ ] Tests: `test_itad_keep_checks_then_keeps_the_key`, `test_a_refused_key_is_not_kept`,
  `test_itad_keep_reads_the_key_from_standard_input`, `test_itad_keep_never_prints_the_key`,
  `test_itad_keep_says_how_to_turn_it_on`, `test_itad_forget_says_whether_one_was_kept`.

- [ ] See them fail; implement; see them pass.

- [ ] Commit `feat(cli): keep and forget an IsThereAnyDeal key`.

### Task 11: Docs, then pull request B

- [ ] `docs/usage/itad.md` (in `docs/index.md`'s toctree after `usage/igdb`):
  - registering an app, `itad keep` (and piped), the setting, and `itad forget`;
  - what each sync asks, and what it tells IsThereAnyDeal;
  - the step's place and the `IsThereAnyDeal:` lines;
  - the terms and the attribution.
- [ ] `docs/usage/profiles.md`: the setting, `--itad`, the `show` line, and the `itad_app` `P1D` row.
  `docs/usage/sync.md`: the step.
- [ ] Spec, dated 2026-12-11: *Sources* (an IsThereAnyDeal bullet with the verified facts, the spike's
  findings and the owner's decisions), *Profiles and settings*, *Commands*, *Sync*.
- [ ] GLOSSARY: the two terms, and **Source**. CHANGELOG *Added*. The README's roadmap marks part 5's pull
  requests.
- [ ] `just check`, `just docs`, the diff's size; pull request B as A.

## Pull request C: the deferred minors of parts 3 and 4

Branch `fix/m2-minors`, from the merged `main`. Each fix is seen failing first.

### Task 12: Part 3's minors (pull request #51)

**Files:** `src/steam_manager/cli/common.py`, `cli/lists.py`, `cli/tracking.py`, `steam/store.py`,
`organize/__init__.py` (and the modules raising its errors), `export.py`; their tests.

- [ ] `lists add`: `1 app was` / `2 apps were in it already`. `report_unknown`: `the next sync fetches it: 5803660` for one app.
- [ ] `lists import`'s question counts distinct apps, not memberships.
- [ ] Delete `_NONE`. Define `NOT_FETCHED: Final = "(not fetched yet)"` in `cli/common.py`, and use it in
  both command modules.
- [ ] `appid_from`:
  - more digits than an appid can have gets its own message, not Python's integer-limit one;
  - a URL's id is `[0-9]+`, not `\d`;
  - the error drops a URL's `user:password@`.
- [ ] `refusing` catches `UserDataError` only. Test that a plain `ValueError` from a load propagates as a
  traceback.
- [ ] Refuse control characters in status and list names, created, renamed or imported.
- [ ] XLSX: `strings_to_formulas` off. Test that `=1+1` stays text. `docs/usage/tracking.md` gains a
  note on such cells in CSV.
- [ ] `Context.zone`. Test: at 2027-01-01T01:00Z with zone UTC−3, `today()` is 2026-12-31.
- [ ] Commit per group: `fix(cli): …`, `fix(store): …`, `fix(export): …`, each with a body.

### Task 13: Part 4's minors (pull requests #53–#55)

**Files:** `src/steam_manager/igdb.py`, `loader/igdb.py`, `sync.py`, `cli/igdb.py`, `cli/sync.py`,
`credentials.py`; `docs/superpowers/plans/2026-12-09-m2-part4-igdb-time-to-beat.md` and the README;
their tests.

- [ ] The loader checks each `external_games` row's `uid` against the appid: a mismatch is malformed.
- [ ] Unmatched rows reject the answer in its `check` (builder's call).
- [ ] One appid's full answer fails alone (builder's call). The step test shows the other answers archived.
- [ ] Revoke app tokens (builder's call): once the step ends, early or not, with a token in hand, and after `igdb keep`'s
  check. Test that the revocation is sent, and that a failed one only logs.
- [ ] An archive-level test: a newer `igdb_app` answer naming no game deletes the row. Narrow
  `test_igdb.py`'s unknown-appid docstring to what it checks.
- [ ] Twitch app entries:
  - a damaged entry: `sync igdb` says only `the Twitch app kept for … is damaged: run steam-manager igdb keep`;
  - an entry with a blank client ID or secret is damaged.
- [ ] Docs: the part 4 plan and the README's 2026-12-09 paragraph no longer name a local path or the sibling
  project. They say the spike read the credentials from this repository's git-ignored `.env`.
- [ ] Commits: `fix(igdb): …`, `fix(credentials): …`, `docs(plans): …`.

### Task 14: Part 2's loose pins, pull request C, and the wrap-up

**Files:** `tests/steam_manager/steam/test_signin.py` and `tests/steam_manager/cli/test_signin.py`
(find the three tests with `rg "password.*limit|EResult.*5|confirmation" tests/steam_manager`).

- [ ] The password-length test refuses the limit plus one byte, and accepts the limit.
- [ ] A test: EResult 5 on a code keeps `Steam refused the code`.
- [ ] The no-confirmation test keeps an earlier sign-in first, and checks that it wasn't revoked.
- [ ] Commit `test(signin): pin part 2's fixes at their edges`.
- [ ] `just check`, `just docs`, the diff's size; pull request C as A.
- [ ] Wrap-up:
  - the README's roadmap marks part 5's three pull requests;
  - the deferred lists of parts 3 and 4 are deleted;
  - part 5's own minors are carried in;
  - every ruling, with its cost if wrong, and every deferred minor are reported to the owner;
  - the ledger is deleted.

## Verification

- Each task: its tests seen failing, then passing; `just check` before each pull request; `just docs` when
  docs or docstrings changed.
- **Live check after pull request B**, on a copy of the real profile in a scratch home, per the memory note
  `real-profile-copy-check` (raise `max_ages` for the other kinds so only `itad` asks):
  1. `itad keep`, with the key piped from `.env` (the owner runs it with `!`, as for IGDB). Then set
     `"itad": true`.
  1. `profile show` shows `IsThereAnyDeal: on`.
  1. `sync itad`: record the requests, the time taken, the apps matched and the rows with a best price and
     a historical low.
  1. `export v_wishlist`: the columns sit after Steam's prices, in the home currency.
  1. A second `sync itad` asks nothing.
  1. `db check` passes, and the real profile's files are unchanged.
- **The minors:** `lists add` and `lists import` on a scratch profile show the new wording, and an XLSX
  export of a name starting with `=` opens as text in LibreOffice (memory note `no-excel-on-this-machine`).
