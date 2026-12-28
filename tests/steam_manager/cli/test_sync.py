"""Tests for the commands that talk to Steam, and how they show their progress."""

# pylint: disable=too-many-lines  # one test module per source module; the sync has many cases

import asyncio
import io
import json
from datetime import timedelta
from typing import TYPE_CHECKING, Final, NoReturn, override

import httpx2
import pytest
from sqlalchemy import func, select

from steam_manager.actions.summaries import HEALTHY
from steam_manager.actions.sync import SyncOutcome, run_sync
from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.cli.output import PlainProgress
from steam_manager.credentials import (
    ACCESS_SERVICE,
    IGDB_SERVICE,
    ITAD_SERVICE,
    MACHINE_SERVICE,
    SERVICE,
    SignIn,
    remember,
    remember_itad_key,
    remember_twitch_app,
)
from steam_manager.db.schema.app_info import AppInfo
from steam_manager.db.schema.licenses import License, PackageApp
from steam_manager.igdb import TwitchApp
from steam_manager.itad import ItadKey
from steam_manager.kaggle import RAW_FILE
from steam_manager.profiles import ARCHIVE_FILE, open_profile
from steam_manager.sync import Step
from tests._fakes import FailingWrites, LockedServiceStore, MemoryStore
from tests.steam_manager._accounts import (
    ACCESS,
    GABEN,
    NO_STORE,
    NOW,
    REPLACEMENT,
    Auth,
    add_profile,
    fake_context,
)
from tests.steam_manager._cm import LOGON
from tests.steam_manager._kaggle import write_notebook
from tests.steam_manager._steam import IGDB_FIXTURES, FakeSteam, refused_by_itad, sold
from tests.steam_manager._steam_folder import keep_file
from tests.steam_manager._tokens import MOBILE, fake_token
from tests.steam_manager.cli.conftest import itad_on
from tests.steam_manager.loader._archive import put, recorded

if TYPE_CHECKING:
    from pathlib import Path

    from steam_manager.credentials import Credentials
    from tests.steam_manager.cli.conftest import Run


def test_sync_runs_the_steps_named(run: Run, home: Path) -> None:
    """Naming steps runs only those: no lookup, listing or review is asked."""
    add_profile(home)
    steam = FakeSteam()

    assert run("sync", "wishlist", "apps", steam=steam) == 0

    asked = set(steam.methods())
    assert {"GetWishlist", "GetItems"} <= asked
    assert not {"GetStoreCategories", "GetTagList", "Query", "appreviewhistogram"} & asked


def test_run_sync_returns_its_summary_without_printing(
    run: Run, home: Path, tmp_path: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run prints nothing: its outcome holds the lines the command prints, and its code."""
    add_profile(home)
    assert run("sync", "lookups", steam=FakeSteam()) == 0
    printed = capsys.readouterr().out.splitlines()
    other = tmp_path / "other"
    context = fake_context(other, FakeSteam(), store)

    outcome = asyncio.run(
        run_sync(
            context,
            add_profile(other),
            steps=[Step.LOOKUPS],
            progress=PlainProgress(io.StringIO()),
        )
    )

    assert capsys.readouterr() == ("", "")
    assert outcome == SyncOutcome(0, printed, [])


def test_sync_exits_1_when_it_stopped(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host that keeps failing stops the sync: code 1, and the reason is printed."""
    add_profile(home)

    def fail(request: httpx2.Request) -> int | None:
        return 503 if request.url.path.endswith("/GetItems/v1/") else None

    steam = FakeSteam(wishlist=range(1, 1201), followed=[], fail=fail)

    assert run("sync", "wishlist", "apps", steam=steam) == 1
    assert "Stopped: " in capsys.readouterr().out


def test_sync_augmented_without_consent_exits_1(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Naming the step on a profile that hasn't opted in names the setting and asks nothing."""
    add_profile(home)
    steam = FakeSteam()

    assert run("sync", "augmented", steam=steam) == 1
    assert "augmented_steam" in capsys.readouterr().err
    assert not steam.asked


def test_sync_augmented_all_without_consent_exits_1(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The paced mode on a profile that hasn't opted in names the setting and asks nothing."""
    add_profile(home)
    steam = FakeSteam()

    assert run("sync", "wishlist", "--augmented-all", steam=steam) == 1
    assert "augmented_steam" in capsys.readouterr().err
    assert not steam.asked


def test_sync_augmented_all_asks_every_stale_app(run: Run) -> None:
    """On a profile that opted in, the paced mode asks about every account app and ends 0."""
    assert run("profile", "add", str(GABEN), "--country", "BR", "--augmented-steam") == 0
    steam = FakeSteam(wishlist=[620, 400], followed=[70])
    assert run("sync", "wishlist", "followed", steam=steam) == 0

    assert run("sync", "augmented", "--augmented-all", steam=steam) == 0
    assert steam.augmented_asked() == [70, 400, 620]


def test_sync_augmented_all_runs_the_step_with_the_steps_named(run: Run) -> None:
    """The paced mode runs the step it paces, whatever other steps are named."""
    assert run("profile", "add", str(GABEN), "--country", "BR", "--augmented-steam") == 0
    steam = FakeSteam(wishlist=[620, 400], followed=[70])

    assert run("sync", "wishlist", "followed", "--augmented-all", steam=steam) == 0
    assert steam.augmented_asked() == [70, 400, 620]


def test_failed_requests_are_listed_by_endpoint(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A request that failed is listed by its endpoint, never its query string; the sync ends 0."""
    add_profile(home)

    def fail(request: httpx2.Request) -> int | None:
        return 400 if request.url.path.endswith("/GetWishlist/v1/") else None

    assert run("sync", "wishlist", steam=FakeSteam(fail=fail)) == 0
    output = capsys.readouterr()
    assert "Failed: " in output.out
    assert "GetWishlist" in output.out
    assert "?" not in output.out + output.err


def test_an_empty_first_listing_warns(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A country whose store lists nothing is named, with a hint at its code."""
    add_profile(home)

    assert run("sync", "catalog", steam=FakeSteam(listings={"BR": [620]})) == 0

    warnings = [line for line in capsys.readouterr().err.splitlines() if "warning" in line]
    assert len(warnings) == 1
    assert "US" in warnings[0]
    assert "GB" in warnings[0]


def test_sync_reports_what_opening_loaded(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Answers an interrupted sync archived are loaded on open, and what they hold is reported."""
    folder = add_profile(home)
    body = json.loads(recorded("store_item/620-BR.json")) | {"a_field_nothing_declares": 1}
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", json.dumps(body))

    assert run("sync", "lookups") == 0
    assert "Unknown field a_field_nothing_declares: 1" in capsys.readouterr().out


def test_catalog_fetch_needs_full(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The whole catalog takes hours, so it must be asked for, and the listing comes first."""
    add_profile(home)
    steam = FakeSteam()

    assert run("catalog", "fetch", steam=steam) == 1
    assert "sync catalog" in capsys.readouterr().err
    assert not steam.asked


def test_catalog_fetch_asks_every_listed_app(run: Run, home: Path) -> None:
    """With --full, every app the catalog lists gets a full entry."""
    add_profile(home)
    steam = FakeSteam(listings={"BR": [620, 400]})
    run("sync", "catalog", steam=steam)

    assert run("catalog", "fetch", "--full", steam=steam) == 0
    assert steam.items_asked("BR") == [400, 620]


def test_catalog_fetch_full_force(run: Run, home: Path) -> None:
    """With --force, the full catalog asks the apps whose full entries are fresh too."""
    add_profile(home)
    steam = FakeSteam(listings={"BR": [620, 400]})
    run("sync", "catalog", steam=steam)
    run("catalog", "fetch", "--full", steam=steam)
    run("catalog", "fetch", "--full", steam=steam)

    assert run("catalog", "fetch", "--full", "--force", steam=steam) == 0
    assert steam.items_asked("BR") == [400, 620, 400, 620]


def test_catalog_fetch_shows_the_opening_as_a_part(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The full catalog shows opening the profile as a part before its own, as a sync does."""
    add_profile(home)
    steam = FakeSteam(listings={"BR": [620]})
    run("sync", "catalog", steam=steam)
    capsys.readouterr()

    assert run("catalog", "fetch", "--full", steam=steam) == 0
    assert capsys.readouterr().err.splitlines()[0] == "opening: done"


def test_catalog_import_shows_the_opening_as_a_part(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An import shows opening the profile as a part before its own, as a sync does."""
    add_profile(home)

    assert run("catalog", "import", str(write_notebook(tmp_path / "kaggle"))) == 0
    assert capsys.readouterr().err.splitlines()[0] == "opening: done"


def test_sync_force(run: Run, home: Path) -> None:
    """With --force, a sync asks the apps whose full entries are fresh too."""
    add_profile(home)
    steam = FakeSteam(wishlist=[620], followed=[])
    run("sync", "wishlist", "apps", steam=steam)
    run("sync", "apps", steam=steam)
    fresh = steam.items_asked("BR")

    assert run("sync", "apps", "--force", steam=steam) == 0
    assert steam.items_asked("BR") == fresh * 2


def test_sync_catalog_reviews(run: Run, home: Path) -> None:
    """With --catalog-reviews, an app outside the account's lists gets exact totals too."""
    folder = add_profile(home)
    reviews = {"summary_filtered": {"review_count": 5000, "percent_positive": 90}}
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM_LIGHT, "2", "BR", json.dumps(sold(2, reviews=reviews)))
    steam = FakeSteam(wishlist=[], followed=[], reviews={2: (5000, 0)})
    run("sync", "reviews", steam=steam)
    account_only = steam.methods()

    assert run("sync", "reviews", "--catalog-reviews", steam=steam) == 0
    assert "GetAppReviews" not in account_only
    assert steam.methods()[len(account_only) :] == ["GetAppReviews"]


def test_catalog_import_imports_and_summarizes(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The notebook's files are imported and loaded, and what came in is summarized."""
    add_profile(home)

    assert run("catalog", "import", str(write_notebook(tmp_path / "kaggle"))) == 0

    output = capsys.readouterr()
    lines = output.out.splitlines()
    assert (
        lines[0] == "Imported 4 of 4 answers: review_totals 1, store_item BR 2, store_item US 1."
    )
    assert lines[1].startswith("Loaded ")
    assert "Kaggle" not in output.out
    assert "Kaggle store items" in output.err


def test_catalog_import_of_a_folder_without_the_files_exits_1(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A folder without the raw file is an error that names the file."""
    add_profile(home)

    assert run("catalog", "import", str(tmp_path / "nowhere")) == 1
    assert RAW_FILE in capsys.readouterr().err


def test_catalog_import_reports_what_opening_loaded(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Answers an interrupted run archived are loaded on open, and what they hold is reported."""
    # An app the notebook's files lack: the import's own load would read 620's answer again.
    folder = add_profile(home)
    body = json.loads(recorded("store_item/108600-BR.json")) | {"a_field_nothing_declares": 1}
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "108600", "BR", json.dumps(body))

    assert run("catalog", "import", str(write_notebook(tmp_path / "kaggle"))) == 0
    assert "Unknown field a_field_nothing_declares: 1" in capsys.readouterr().out


def test_piped_sync_prints_plain_ascii(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Output that isn't a terminal gets plain ASCII lines, a part each, with no escape code."""
    add_profile(home)

    assert run("sync", steam=FakeSteam(listings={"BR": [620]})) == 0

    output = capsys.readouterr()
    text = output.out + output.err
    assert text.isascii()
    assert "\x1b" not in text
    assert "wishlist: 1 of 1" in output.err.splitlines()


def test_a_listing_that_failed_says_so_on_a_pipe(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A listing whose first page failed says so on its line, beside the summary's failures."""
    add_profile(home)

    def fail(request: httpx2.Request) -> int | None:
        return 500 if request.url.path.endswith("/Query/v1/") else None

    run("sync", "catalog", steam=FakeSteam(fail=fail))

    output = capsys.readouterr()
    assert "catalog BR: failed" in output.err.splitlines()
    assert "Failed: " in output.out


def test_an_unreadable_listing_still_gets_the_summary(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A listing that isn't valid, which the load reports, doesn't stop the sync's summary."""
    folder = add_profile(home)
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.LISTING, "", "BR", '{"appids": "not a list"}')

    assert run("sync", "lookups") == 0
    assert capsys.readouterr().out


def test_fetch_full_on_a_never_listed_profile_says_to_list_first(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A catalog fetch before any listing would fetch nothing: it says what to run first."""
    add_profile(home)
    steam = FakeSteam()

    assert run("catalog", "fetch", "--full", steam=steam) == 1

    error = "error: the catalog isn't listed yet: run steam-manager sync catalog first\n"
    assert capsys.readouterr().err == f"opening: done\n{error}"
    assert not steam.asked


def test_the_renewal_shows_as_a_part(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Renewing the sign-in, a request of its own, shows as a part."""
    add_profile(home)
    auth = Auth()
    remember(store, GABEN, auth.sign_in)

    assert run("sync", "library", steam=FakeSteam(auth=auth, token=ACCESS)) == 0

    assert "sign-in: done" in capsys.readouterr().err.splitlines()


def test_opening_the_profile_shows_as_a_part_before_the_steps(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Opening the profile, which can load the whole archive, shows as a part before the steps."""
    add_profile(home)

    assert run("sync", "lookups", steam=FakeSteam()) == 0

    lines = capsys.readouterr().err.splitlines()
    assert lines[0] == "opening: done"
    assert lines[1].startswith("lookups: ")


def test_a_failing_open_ends_its_part_failed(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An open that fails ends its part failed, before the error reaches the user."""
    add_profile(home)

    def broken(*_args: object, **_kwargs: object) -> NoReturn:
        message = "the load broke"
        raise RuntimeError(message)

    monkeypatch.setattr("steam_manager.profiles.load", broken)

    with pytest.raises(RuntimeError, match="the load broke"):
        run("sync", "lookups", steam=FakeSteam())

    assert capsys.readouterr().err.splitlines() == ["opening: failed"]


def test_a_signed_in_profile_syncs_its_library(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sync renews the profile's sign-in, then runs the steps that need it."""
    add_profile(home)
    auth = Auth()
    remember(store, GABEN, auth.sign_in)
    steam = FakeSteam(auth=auth, token=ACCESS)

    assert run("sync", "ignored", "library", steam=steam) == 0

    assert auth.logons == [(GABEN, auth.refresh)]
    assert {"userdata", "GetOwnedGames"} <= set(steam.methods())
    assert "Sign-in" not in capsys.readouterr().out


def test_an_expired_sign_in_still_syncs_the_public_steps(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sign-in that can't serve leaves the public steps to run; the summary says why, exit 1."""
    add_profile(home)
    remember(store, GABEN, SignIn(fake_token(GABEN, NOW - timedelta(hours=1)), renewable=False))
    steam = FakeSteam()

    assert run("sync", "wishlist", "library", steam=steam) == 1

    assert steam.methods() == ["GetWishlist"]
    assert not any("access_token" in params for _, params in steam.asked)
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith("Sign-in: the token expired at ")
    assert last.endswith("; run steam-manager signin.")


def test_a_renewal_steam_doesnt_answer_still_syncs_the_public_steps(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Steam failing to renew the sign-in is the sign-in's failure: public steps run, exit 1."""
    add_profile(home)
    remember(store, GABEN, Auth().sign_in)
    steam = FakeSteam(auth=lambda _received: [None])

    assert run("sync", "wishlist", "library", steam=steam) == 1

    assert "GetWishlist" in steam.methods()
    output = capsys.readouterr()
    assert "sign-in: failed" in output.err.splitlines()
    assert output.out.splitlines()[-1] == (
        "Sign-in: CALL Authentication.GenerateAccessTokenForApp failed: "
        "ConnectionClosedError after 3 attempts."
    )


def test_a_replacement_the_store_cant_keep_still_syncs_the_public_steps(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A new refresh token nothing can keep is ended at Steam; the summary says so, exit 1."""
    add_profile(home)
    auth = Auth()
    auth.replacement = REPLACEMENT
    store = FailingWrites()
    store.entries[SERVICE, str(GABEN)] = json.dumps(
        {"token": auth.refresh, "renewable": True, "account_name": auth.account_name}
    )
    store.entries[MACHINE_SERVICE, str(GABEN)] = "this computer"
    steam = FakeSteam(auth=auth, token=ACCESS)

    assert run("sync", "wishlist", "library", steam=steam, credentials=store) == 1

    assert "GetWishlist" in steam.methods()
    assert "GetOwnedGames" not in steam.methods()
    assert auth.revoked == [REPLACEMENT]
    output = capsys.readouterr()
    assert "sign-in: failed" in output.err.splitlines()
    assert output.out.splitlines()[-1] == (
        "Sign-in: the system's credential store failed (RuntimeError); "
        "the sign-in was ended at Steam."
    )


def test_naming_a_signed_in_step_without_a_credential_store_fails(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no store there is no sign-in, so a named signed-in step ends 1 before any request."""
    add_profile(home)
    steam = FakeSteam()

    assert run("sync", "library", steam=steam, credentials=NO_STORE) == 1

    assert not steam.asked
    assert capsys.readouterr().err == (
        "error: library needs a sign-in, and this system has no credential store "
        "steam-manager can use, so it can't keep a sign-in\n"
    )


def test_sync_without_a_credential_store_runs_the_public_steps(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no store, no sign-in can have been kept: the public steps run, and the sync ends 0."""
    add_profile(home)
    steam = FakeSteam()

    assert run("sync", "wishlist", steam=steam, credentials=NO_STORE) == 0

    assert steam.methods() == ["GetWishlist"]
    assert capsys.readouterr().out.splitlines()[-1] == (
        "Sign-in: this system has no credential store steam-manager can use, so it can't keep "
        "a sign-in."
    )


def test_naming_a_signed_in_step_needs_a_sign_in(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A step that needs a sign-in, named on a profile without one, ends 1 before any request."""
    add_profile(home)
    steam = FakeSteam()

    assert run("sync", "wishlist", "library", steam=steam) == 1

    assert not steam.asked
    assert capsys.readouterr().err == "error: library needs a sign-in: run steam-manager signin\n"


def test_a_sync_that_reads_no_account_list_doesnt_sign_in(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Steps that use no token leave the sign-in alone: an expired one doesn't fail them."""
    add_profile(home)
    remember(store, GABEN, SignIn(fake_token(GABEN, NOW - timedelta(hours=1)), renewable=False))

    assert run("sync", "lookups", steam=FakeSteam()) == 0
    assert "Sign-in" not in capsys.readouterr().out


class LockedStore(MemoryStore):
    """A credential store that fails, as a keychain locked from a remote shell does."""

    @override
    def get_password(self, service: str, username: str) -> NoReturn:
        """
        Fail.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :raise RuntimeError: Always.
        """
        raise RuntimeError


def test_a_failed_store_doesnt_advise_signin(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A credential store that failed is no sign-in's fault: signing in again wouldn't help."""
    add_profile(home)

    assert run("sync", "wishlist", credentials=LockedStore()) == 1

    last = capsys.readouterr().out.splitlines()[-1]
    assert last == "Sign-in: the system's credential store failed (RuntimeError)."


def test_an_expired_sign_in_says_to_sign_in_once(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sign-in Steam no longer logs on says to sign in again, once."""
    add_profile(home)
    auth = Auth()
    auth.logon_eresult = 5
    remember(store, GABEN, auth.sign_in)

    assert run("sync", "wishlist", steam=FakeSteam(auth=auth)) == 1

    assert capsys.readouterr().out.splitlines()[-1] == (
        "Sign-in: Steam no longer accepts this sign-in, which expired or was revoked; "
        "run steam-manager signin."
    )


def test_an_old_sign_in_says_to_sign_in_again(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sync after an upgrade reads the public steps, sends the old sign-in nowhere, and says."""
    add_profile(home)
    old = fake_token(GABEN, NOW + timedelta(days=200), audience=MOBILE)
    remember(store, GABEN, SignIn(old, renewable=True))
    steam = FakeSteam()

    assert run("sync", "wishlist", steam=steam) == 1

    assert steam.methods() == ["GetWishlist"]
    assert capsys.readouterr().out.splitlines()[-1] == (
        "Sign-in: the sign-in kept is an earlier version's, which steam-manager no longer uses; "
        "run steam-manager signin."
    )


def test_a_locked_account_still_syncs_the_public_steps(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sync of an account Steam has locked reads what needs no sign-in, and says why no more."""
    add_profile(home)
    auth = Auth()
    auth.locked = True
    remember(store, GABEN, auth.sign_in)
    steam = FakeSteam(auth=auth, token=ACCESS)

    assert run("sync", "wishlist", "library", steam=steam) == 1

    assert "GetWishlist" in steam.methods()
    assert "GetOwnedGames" not in steam.methods()
    assert not any("access_token" in params for _, params in steam.asked)
    assert capsys.readouterr().out.splitlines()[-1] == (
        "Sign-in: Steam has locked this account, as the Steam client explains."
    )


def test_a_logon_refused_for_now_doesnt_advise_signin(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refusal that isn't the sign-in's fault, such as too many logons, says only that."""
    add_profile(home)
    auth = Auth()
    auth.logon_eresult = 84
    remember(store, GABEN, auth.sign_in)

    assert run("sync", "wishlist", steam=FakeSteam(auth=auth)) == 1

    last = capsys.readouterr().out.splitlines()[-1]
    assert last == "Sign-in: Steam refused the logon after too many attempts (EResult 84)."


def test_a_sync_gathers_the_licenses_and_their_packages(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The sign-in's renewal brings the licenses, whose packages are asked with their tokens."""
    folder = add_profile(home)
    auth = Auth()
    remember(store, GABEN, auth.sign_in)

    assert run("sync", "licenses", steam=FakeSteam(auth=auth, token=ACCESS)) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Fetched 2 answers: licenses 1, package_info 1."
    assert lines[-1] == HEALTHY
    assert auth.packages_asked == [{17906: 2**63 + 5}]
    with open_profile(folder) as opened, opened.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(License)) == 2
        assert set(connection.scalars(select(PackageApp.appid))) == {90, 205}


def test_a_second_sync_asks_for_no_license_and_no_package(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """While the access token serves, nobody logs on: what the packages hold is fresh."""
    add_profile(home)
    auth = Auth()
    remember(store, GABEN, auth.sign_in)
    steam = FakeSteam(auth=auth, token=ACCESS)
    assert run("sync", "licenses", steam=steam) == 0
    capsys.readouterr()

    assert run("sync", "licenses", steam=steam) == 0

    assert capsys.readouterr().out.splitlines()[0] == "Fetched 0 answers."
    assert steam.servers.numbers.count(LOGON) == 2  # the first sync's: the account, and nobody
    assert len(auth.packages_asked) == 1


def test_licenses_that_havent_come_yet_are_no_failure(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A kept access token that serves brings none: the summary says when they come, code 0."""
    add_profile(home)
    remember(store, GABEN, Auth().sign_in)
    store.entries[ACCESS_SERVICE, str(GABEN)] = ACCESS

    assert run("sync", "licenses", steam=FakeSteam(token=ACCESS)) == 0

    assert capsys.readouterr().out.splitlines()[-1] == (
        "Licenses: Steam sends them when the sign-in is next renewed, within a day."
    )


def test_a_pasted_token_brings_no_licenses(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """It logs nobody on, which the step's summary says, code 0; other steps say nothing of it."""
    add_profile(home)
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    steam = FakeSteam(token=ACCESS)

    assert run("sync", "wishlist", steam=steam) == 0
    assert "Licenses" not in capsys.readouterr().out

    assert run("sync", "licenses", steam=steam) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "Licenses: a pasted token brings none."


def test_the_licenses_need_a_sign_in(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Naming the step for a profile that isn't signed in ends 1 before any request."""
    add_profile(home)
    steam = FakeSteam()

    assert run("sync", "licenses", steam=steam) == 1

    assert not steam.asked
    assert capsys.readouterr().err == "error: licenses needs a sign-in: run steam-manager signin\n"


def test_a_sync_says_when_it_finds_no_collections(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Where Steam keeps no file for the account, a sync says that it found none, and ends 0."""
    add_profile(home)

    for steps in ([], ["collections"]):
        assert run("sync", *steps) == 0

        assert capsys.readouterr().out.splitlines()[-1] == (
            "Library collections: found none of this account's in a Steam client on this computer."
        )


def test_a_sync_says_which_file_it_cant_read(
    run: Run, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file cut short is named, without its folder, and the sync ends 0, as when a host fails."""
    add_profile(home)
    keep_file(tmp_path / "steam", GABEN, "[[")

    assert run("sync", "collections", steam_folders=[tmp_path / "steam"]) == 0

    out = capsys.readouterr().out
    assert "Failed: cloud-storage-namespace-1.json: answer: json_invalid" in out.splitlines()
    assert "Library collections:" not in out


def test_app_info_needs_no_sign_in(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nobody but the anonymous user logs on, and the next sync within the week asks nothing."""
    folder = add_profile(home)
    steam = FakeSteam(wishlist=[620], followed=[620, 400])

    assert run("sync", "wishlist", "followed", "app-info", steam=steam) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Fetched 4 answers: app_info 2, followed_apps 1, wishlist 1."
    assert lines[-1] == HEALTHY
    with open_profile(folder) as opened, opened.engine.connect() as connection:
        assert set(connection.scalars(select(AppInfo.appid))) == {400, 620}

    assert run("sync", "app-info", steam=steam) == 0

    assert capsys.readouterr().out.splitlines()[0] == "Fetched 0 answers."
    assert steam.servers.numbers.count(LOGON) == 1


TWITCH: Final = TwitchApp("secret-id", "secret-client")
"""A Twitch app a profile keeps."""
NO_TWITCH_APP: Final = "error: the profile has no Twitch app for IGDB"
"""How naming the igdb step for a profile without a Twitch app begins its error."""


class TwitchLockedStore(MemoryStore):
    """A store that keeps sign-ins but fails at every Twitch app."""

    @override
    def get_password(self, service: str, username: str) -> str | None:
        """
        Read a sign-in, or fail at a Twitch app.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :return: The sign-in's entry, or ``None``.
        :raise RuntimeError: For a Twitch app.
        """
        if service == IGDB_SERVICE:
            raise RuntimeError
        return super().get_password(service, username)


def refused_by_twitch(request: httpx2.Request) -> httpx2.Response | None:
    """
    Refuse the Twitch app's credentials, as Twitch refuses a wrong secret.

    :param request: The request.
    :return: The refusal, for a token request.
    """
    if request.url.path == "/oauth2/token":
        return httpx2.Response(
            403, json=json.loads((IGDB_FIXTURES / "refused_token.json").read_bytes())
        )
    return None


def test_sync_without_a_twitch_app_skips_igdb(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A plain sync without a Twitch app, or on a system with no store, skips IGDB silently."""
    add_profile(home)
    steam = FakeSteam()

    assert run("sync", steam=steam) == 0
    assert run("sync", steam=steam, credentials=NO_STORE) == 0

    assert not {"token", "external_games"} & set(steam.methods())
    assert "IGDB" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("credentials", "why"),
    [
        (None, ": run steam-manager igdb keep"),
        (
            NO_STORE,
            (
                ", and this system has no credential store steam-manager can use, so it can't "
                "keep a Twitch app"
            ),
        ),
        (TwitchLockedStore(), ", and the system's credential store failed (RuntimeError)"),
    ],
)
def test_sync_igdb_without_a_twitch_app_exits_1(
    run: Run,
    home: Path,
    capsys: pytest.CaptureFixture[str],
    credentials: Credentials | None,
    why: str,
) -> None:
    """Naming the step for a profile that keeps no Twitch app ends 1 before any request."""
    add_profile(home)
    steam = FakeSteam()

    assert run("sync", "igdb", steam=steam, credentials=credentials) == 1

    assert not steam.asked
    assert capsys.readouterr().err == f"{NO_TWITCH_APP}{why}\n"


def test_sync_igdb_with_a_damaged_twitch_app_says_only_that(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A damaged entry is named as damaged, without claiming the profile keeps no Twitch app."""
    add_profile(home)
    store.entries[IGDB_SERVICE, str(GABEN)] = "{}"

    assert run("sync", "igdb", steam=FakeSteam()) == 1

    assert capsys.readouterr().err == (
        f"error: the Twitch app kept for {GABEN} is damaged: run steam-manager igdb keep\n"
    )


def test_igdb_named_is_checked_before_the_sign_in_renews(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A signed-in profile naming igdb without a Twitch app sends nothing, not even a renewal."""
    add_profile(home)
    remember(store, GABEN, Auth().sign_in)
    steam = FakeSteam(auth=Auth())

    assert run("sync", "wishlist", "igdb", steam=steam) == 1

    assert not steam.asked
    assert capsys.readouterr().err.startswith(NO_TWITCH_APP)


def test_a_sync_with_a_twitch_app_asks_igdb(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile keeping a Twitch app asks IGDB about its listed catalog, and the sync ends 0."""
    add_profile(home)
    remember_twitch_app(store, GABEN, TWITCH)
    steam = FakeSteam(wishlist=[620], followed=[], listings={"BR": [400, 620], "US": [400]})

    assert run("sync", "wishlist", "catalog", "igdb", steam=steam) == 0

    assert steam.igdb_asked() == [[400, 620]]
    assert "IGDB" not in capsys.readouterr().out


def test_igdb_waits_for_the_catalogs_listing(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Before any listing, IGDB would learn the account's apps alone: it waits, and says so."""
    add_profile(home)
    remember_twitch_app(store, GABEN, TWITCH)
    steam = FakeSteam(wishlist=[620], followed=[])

    assert run("sync", "wishlist", "igdb", steam=steam) == 0

    assert not {"token", "external_games"} & set(steam.methods())
    assert capsys.readouterr().out.splitlines()[-1] == (
        "IGDB: the catalog isn't listed yet; run steam-manager sync catalog."
    )


def test_a_sync_refused_by_twitch_runs_the_rest_and_exits_1(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Credentials Twitch refuses end the step; the others run, and the summary says what to do."""
    add_profile(home)
    remember_twitch_app(store, GABEN, TWITCH)
    steam = FakeSteam(
        wishlist=[620], followed=[], listings={"BR": [620], "US": []}, fail=refused_by_twitch
    )

    assert run("sync", "wishlist", "catalog", "igdb", "reviews", steam=steam) == 1

    assert steam.methods()[-1] == "appreviewhistogram"
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == (
        "IGDB: Twitch refused the client ID and secret (HTTP 403); run steam-manager igdb keep."
    )
    assert "secret-" not in out


def test_the_igdb_line_comes_before_the_sign_in_line(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """With both failing, the IGDB line comes first and the sign-in's ends the summary."""
    add_profile(home)
    remember(store, GABEN, SignIn(fake_token(GABEN, NOW - timedelta(hours=1)), renewable=False))
    remember_twitch_app(store, GABEN, TWITCH)
    steam = FakeSteam(
        wishlist=[620], followed=[], listings={"BR": [620], "US": []}, fail=refused_by_twitch
    )

    assert run("sync", "wishlist", "catalog", "igdb", steam=steam) == 1

    last_two = capsys.readouterr().out.splitlines()[-2:]
    assert last_two[0].startswith("IGDB: Twitch refused")
    assert last_two[1].startswith("Sign-in: ")


def test_the_lines_about_the_steps_follow_their_order(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """What a step has to say comes in the summary where the step comes in the sync."""
    add_profile(home)
    remember(store, GABEN, SignIn(ACCESS, renewable=False))
    remember_twitch_app(store, GABEN, TWITCH)

    assert run("sync", "igdb", "collections", "licenses", steam=FakeSteam(token=ACCESS)) == 0

    lines = capsys.readouterr().out.splitlines()
    said = [line.partition(":")[0] for line in lines[-3:]]
    assert said == ["Licenses", "Library collections", "IGDB"]


def test_a_failed_store_ends_the_summary_with_igdb_why(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store that fails at the Twitch app skips the step, says why, and the sync ends 1."""
    add_profile(home)
    steam = FakeSteam(wishlist=[620], followed=[])

    assert run("sync", steam=steam, credentials=TwitchLockedStore()) == 1

    assert steam.igdb_asked() == []
    assert capsys.readouterr().out.splitlines()[-1] == (
        "IGDB: the system's credential store failed (RuntimeError)."
    )


ITAD_KEY: Final = ItadKey("secret-itad")
"""The IsThereAnyDeal key a profile keeps."""
NO_ITAD_KEY: Final = "the profile has no IsThereAnyDeal key"
"""How an error and the summary begin to say the profile keeps no key."""


def test_sync_with_itad_off_never_reads_the_store(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the setting off, a plain sync skips the step without reading the key, and ends 0."""
    add_profile(home)
    steam = FakeSteam(wishlist=[620], followed=[])

    assert run("sync", steam=steam, credentials=LockedServiceStore(ITAD_SERVICE)) == 0

    assert steam.itad_asked() == []
    assert "IsThereAnyDeal" not in capsys.readouterr().out


def test_steps_without_itad_never_read_the_key(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the setting on, steps named without itad leave the key unread, and end 0."""
    itad_on(add_profile(home))
    steam = FakeSteam(wishlist=[620], followed=[])

    assert run("sync", "wishlist", steam=steam, credentials=LockedServiceStore(ITAD_SERVICE)) == 0

    assert "IsThereAnyDeal" not in capsys.readouterr().out


def test_a_sync_with_itad_on_and_a_key_asks_it(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the setting on and a key kept, a plain sync asks the account apps' prices, ending 0."""
    itad_on(add_profile(home))
    remember_itad_key(store, GABEN, ITAD_KEY)
    steam = FakeSteam(wishlist=[620], followed=[])

    assert run("sync", steam=steam) == 0

    assert steam.itad_asked() == [[620]]
    assert all(request_params.get("key") is None for _path, request_params in steam.asked)
    assert "IsThereAnyDeal" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("credentials", "why"),
    [
        (None, ": run steam-manager itad keep"),
        (
            NO_STORE,
            (
                ", and this system has no credential store steam-manager can use, so it can't "
                "keep an IsThereAnyDeal key"
            ),
        ),
        (
            LockedServiceStore(ITAD_SERVICE),
            ", and the system's credential store failed (KeyringLocked)",
        ),
    ],
)
def test_sync_with_itad_on_and_no_key_exits_1(
    run: Run,
    home: Path,
    capsys: pytest.CaptureFixture[str],
    credentials: Credentials | None,
    why: str,
) -> None:
    """A plain sync runs the rest and ends with the line; naming itad ends 1 before any request."""
    itad_on(add_profile(home))
    steam = FakeSteam(wishlist=[620], followed=[])

    assert run("sync", steam=steam, credentials=credentials) == 1
    plain = capsys.readouterr().out.splitlines()
    asked_by_plain = bool(steam.asked)
    steam.asked.clear()
    assert run("sync", "itad", steam=steam, credentials=credentials) == 1

    assert asked_by_plain
    assert f"IsThereAnyDeal: {NO_ITAD_KEY}{why}." in plain
    assert steam.itad_asked() == []
    assert not steam.asked
    assert capsys.readouterr().err == f"error: {NO_ITAD_KEY}{why}\n"


def test_sync_itad_with_a_damaged_key_says_only_that(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blank entry is named as damaged, without claiming the profile keeps no key."""
    itad_on(add_profile(home))
    store.entries[ITAD_SERVICE, str(GABEN)] = " "

    assert run("sync", "itad", steam=FakeSteam()) == 1

    assert capsys.readouterr().err == (
        f"error: the IsThereAnyDeal key kept for {GABEN} is damaged: run steam-manager itad keep\n"
    )


def test_sync_itad_with_the_setting_off_exits_1_naming_it(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Naming the step for a profile not asking IsThereAnyDeal names the setting."""
    folder = add_profile(home)
    remember_itad_key(store, GABEN, ITAD_KEY)
    steam = FakeSteam()

    assert run("sync", "itad", steam=steam) == 1

    assert not steam.asked
    assert capsys.readouterr().err == (
        'error: the profile doesn\'t ask IsThereAnyDeal: set "itad": true in '
        f"{folder / 'settings.json'}\n"
    )


def test_a_sync_whose_key_is_refused_runs_the_rest_and_exits_1(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused key ends the step; the others run, and the summary says what to do."""
    itad_on(add_profile(home))
    remember_itad_key(store, GABEN, ITAD_KEY)
    steam = FakeSteam(wishlist=[620], followed=[], fail=refused_by_itad)

    assert run("sync", "wishlist", "itad", "reviews", steam=steam) == 1

    assert steam.methods()[-1] == "appreviewhistogram"
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == (
        "IsThereAnyDeal: the key was refused (HTTP 403); run steam-manager itad keep."
    )
    assert "secret-" not in out


def test_the_itad_line_comes_between_igdb_and_the_sign_in(
    run: Run, home: Path, store: MemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """With all three failing, IGDB's line comes first, then IsThereAnyDeal's, then the sign-in."""
    itad_on(add_profile(home))
    remember(store, GABEN, SignIn(fake_token(GABEN, NOW - timedelta(hours=1)), renewable=False))
    remember_twitch_app(store, GABEN, TWITCH)
    remember_itad_key(store, GABEN, ITAD_KEY)

    def refusing(request: httpx2.Request) -> httpx2.Response | None:
        return refused_by_twitch(request) or refused_by_itad(request)

    steam = FakeSteam(wishlist=[620], followed=[], listings={"BR": [620], "US": []}, fail=refusing)

    assert run("sync", "wishlist", "catalog", "itad", "igdb", steam=steam) == 1

    last_three = capsys.readouterr().out.splitlines()[-3:]
    assert last_three[0].startswith("IGDB: Twitch refused")
    assert last_three[1].startswith("IsThereAnyDeal: the key was refused")
    assert last_three[2].startswith("Sign-in: ")
