"""Tests for the lines that tell the user what a load or a sync did and found."""

from collections import Counter

import pytest

from steam_manager.actions.summaries import HEALTHY, import_summary, load_summary, sync_summary
from steam_manager.kaggle import ImportReport
from steam_manager.loader import LoadReport, Malformed
from steam_manager.sync import SyncReport


def test_a_healthy_load_says_so() -> None:
    """Rows loaded, then the one line that says nothing needs a look."""
    report = LoadReport(loaded=Counter({"app": 2, "app_tag": 10}), mismatches=Counter({"x": 0}))

    assert load_summary(report) == ["Loaded 12 rows into 2 tables.", HEALTHY]


def test_load_summary_lists_unknown_fields_and_mismatches() -> None:
    """Each unknown field, each mismatch that happened and each skipped answer has its line."""
    report = LoadReport(
        unknown=Counter({"extra_details.new_field": 3}),
        mismatches=Counter({"offer.visible": 2, "offer.item_type": 0}),
        malformed=[Malformed("steam", "store_item", "620", "BR", "damaged")],
    )

    assert load_summary(report) == [
        "Loaded 0 rows into 0 tables.",
        "Unknown field extra_details.new_field: 3",
        "Mismatch offer.visible: 2",
        "Skipped store_item 620 BR: damaged",
    ]


def test_sync_summary_lists_each_stopped_host() -> None:
    """What was fetched, each failure, each host that stopped, then what the loads found."""
    report = SyncReport(
        fetched=Counter({"wishlist": 1, "store_item": 2}),
        failed=["GetItems on api.steampowered.com: 400"],
        stopped=[
            "api.steampowered.com failed 10 requests in a row",
            "api.augmentedsteam.com failed 10 requests in a row",
        ],
    )

    assert sync_summary(report) == [
        "Fetched 3 answers: store_item 2, wishlist 1.",
        "Failed: GetItems on api.steampowered.com: 400",
        "Stopped: api.steampowered.com failed 10 requests in a row",
        "Stopped: api.augmentedsteam.com failed 10 requests in a row",
        "Loaded 0 rows into 0 tables.",
        HEALTHY,
    ]


@pytest.mark.parametrize(
    ("waiting", "line"),
    [
        (2857, "Augmented Steam: 2857 stale apps wait for the next sync."),
        (1, "Augmented Steam: 1 stale app waits for the next sync."),
    ],
)
def test_sync_summary_says_how_many_apps_wait(waiting: int, line: str) -> None:
    """The apps Augmented Steam wasn't asked about are counted after the hosts that stopped."""
    report = SyncReport(
        stopped=["api.steampowered.com failed 10 requests in a row"], waiting=waiting
    )

    assert sync_summary(report)[1:3] == [
        "Stopped: api.steampowered.com failed 10 requests in a row",
        line,
    ]


def test_a_sync_of_chosen_apps_says_they_wait_for_their_own_sync() -> None:
    """Chosen apps that wait are asked by a sync of those apps, not by a whole one."""
    report = SyncReport(waiting=3, chosen=True)

    assert sync_summary(report)[1] == (
        "Augmented Steam: 3 stale apps wait for the next sync of these apps."
    )


def test_sync_summary_says_why_a_pause_ended_the_step() -> None:
    """A pause the server asked for, longer than its hour, is named beside the apps that wait."""
    report = SyncReport(waiting=3, paused=7200)

    assert sync_summary(report)[1] == (
        "Augmented Steam: 3 stale apps wait for the next sync; its server asked for a pause of"
        " 120 min, longer than its hour."
    )


def test_sync_summary_with_no_app_waiting_says_nothing_of_it() -> None:
    """A sync that asked every stale app adds no line about Augmented Steam."""
    assert not any("Augmented Steam" in line for line in sync_summary(SyncReport()))


def test_import_summary_caps_the_skipped_lines() -> None:
    """What was imported, ten skipped lines and how many more, then what the load found."""
    skipped = [f"steam_games_raw.jsonl.gz line {n}: not JSON" for n in range(1, 13)]
    report = ImportReport(
        imported=Counter({"store_item BR": 2, "review_totals": 1}),
        archived=3,
        skipped=skipped,
        csv=True,
    )

    assert import_summary(report) == [
        "Imported 3 of 3 answers: review_totals 1, store_item BR 2.",
        *(f"Skipped {line}" for line in skipped[:10]),
        "...and 2 more skipped",
        "Loaded 0 rows into 0 tables.",
        HEALTHY,
    ]


def test_import_summary_says_the_table_was_missing() -> None:
    """Without the notebook's table, no exact totals came in, and the summary says so."""
    report = ImportReport(imported=Counter({"store_item BR": 1}), archived=1)

    assert import_summary(report) == [
        "Imported 1 of 1 answers: store_item BR 1.",
        "No steam_games.csv: no exact review totals imported.",
        "Loaded 0 rows into 0 tables.",
        HEALTHY,
    ]


@pytest.mark.parametrize(
    ("nameless", "line"),
    [
        (1, "1 review total is for apps that no store item names"),
        (2, "2 review totals are for apps that no store item names"),
    ],
)
def test_import_summary_says_what_the_archive_kept(nameless: int, line: str) -> None:
    """Answers the archive held newer, and totals for apps without a store item, are said."""
    report = ImportReport(
        imported=Counter({"store_item BR": 2, "review_totals": 2}),
        archived=1,
        nameless=nameless,
        csv=True,
    )

    assert import_summary(report)[:3] == [
        "Imported 1 of 4 answers: review_totals 2, store_item BR 2.",
        "The archive held answers as new or newer for the rest.",
        f"{line}: they show without a name until a sync fetches them.",
    ]
