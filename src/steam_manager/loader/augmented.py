"""Turn Augmented Steam's answer about an app into the app's row of figures."""

from typing import TYPE_CHECKING

from steam_manager.db.schema.augmented import AugmentedApp

if TYPE_CHECKING:
    from steam_manager.augmented_steam import AugmentedAppAnswer
    from steam_manager.loader.rows import Findings, Rows

__all__ = ["augmented"]


def augmented(appid: int, answer: AugmentedAppAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn the server's answer about an app into its one row; a section it lacks stays blank.

    :param appid: The app.
    :param answer: The server's answer.
    :param rows: Where the row goes.
    :param findings: Where fields nothing stores are counted.
    """
    # family_sharing is true for every app the server doesn't know; Steam's store category
    # says it. Skipped, as is players.recent: Steam's own count is app.current_players.
    findings.rest(
        answer, "augmented_app", {"family_sharing", "players", "wsgf", "hltb", "reviews"}
    )
    players, wsgf, hltb, reviews = answer.players, answer.wsgf, answer.hltb, answer.reviews
    findings.rest(players, "augmented_app.players", {"recent", "peak_today", "peak_all"})
    findings.rest(
        wsgf, "augmented_app.wsgf", {"url", "wide", "ultrawide", "multi_monitor", "four_k"}
    )
    findings.rest(hltb, "augmented_app.hltb", {"story", "extras", "complete", "url"})
    findings.rest(reviews, "augmented_app.reviews", {"metauser", "opencritic"})
    metauser = reviews.metauser if reviews else None
    opencritic = reviews.opencritic if reviews else None
    for score, path in ((metauser, "metauser"), (opencritic, "opencritic")):
        findings.rest(score, f"augmented_app.reviews.{path}", {"score", "verdict", "url"})
    rows.add(
        AugmentedApp,
        appid=appid,
        hltb_story_minutes=hltb.story if hltb else None,
        hltb_extras_minutes=hltb.extras if hltb else None,
        hltb_complete_minutes=hltb.complete if hltb else None,
        hltb_url=hltb.url if hltb else None,
        peak_players_today=players.peak_today if players else None,
        peak_players_all_time=players.peak_all if players else None,
        wsgf_url=wsgf.url if wsgf else None,
        wsgf_widescreen=wsgf.wide if wsgf else None,
        wsgf_ultrawide=wsgf.ultrawide if wsgf else None,
        wsgf_multi_monitor=wsgf.multi_monitor if wsgf else None,
        wsgf_4k=wsgf.four_k if wsgf else None,
        metacritic_user_score=metauser.score if metauser else None,
        metacritic_user_verdict=metauser.verdict if metauser else None,
        metacritic_user_url=metauser.url if metauser else None,
        opencritic_score=opencritic.score if opencritic else None,
        opencritic_verdict=opencritic.verdict if opencritic else None,
        opencritic_url=opencritic.url if opencritic else None,
    )
