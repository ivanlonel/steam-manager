"""The table of the figures Augmented Steam's server gathers about an app beyond Steam."""

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.base import STRICT, SteamBase

__all__ = ["AugmentedApp"]


class AugmentedApp(SteamBase):
    """
    What Augmented Steam's server says about an app.

    HowLongToBeat's times, the player peaks, Metacritic's users' and OpenCritic's scores, and
    the Widescreen Gaming Forum's grades. A blank column is one the server didn't know.
    """

    __tablename__ = "augmented_app"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    hltb_story_minutes: Mapped[int | None]
    """HowLongToBeat's time for the main story, in whole minutes."""
    hltb_extras_minutes: Mapped[int | None]
    """HowLongToBeat's time for the main story and its extras, in whole minutes."""
    hltb_complete_minutes: Mapped[int | None]
    """HowLongToBeat's time to complete everything, in whole minutes."""
    hltb_url: Mapped[str | None]
    """HowLongToBeat's page about the app."""
    peak_players_today: Mapped[int | None]
    """The most who played it at once on the day it was asked."""
    peak_players_all_time: Mapped[int | None]
    """The most who ever played it at once."""
    wsgf_url: Mapped[str | None]
    """The Widescreen Gaming Forum's page about the app."""
    wsgf_widescreen: Mapped[str | None]
    """Its grade on a widescreen display, as the forum writes it."""
    wsgf_ultrawide: Mapped[str | None]
    """Its grade on an ultrawide display."""
    wsgf_multi_monitor: Mapped[str | None]
    """Its grade across several monitors."""
    wsgf_4k: Mapped[str | None]
    """Its grade at 4K."""
    metacritic_user_score: Mapped[int | None]
    """Metacritic's users' score, out of 100."""
    metacritic_user_verdict: Mapped[str | None]
    """Metacritic's word for the users' score."""
    metacritic_user_url: Mapped[str | None]
    """Metacritic's page of the users' reviews."""
    opencritic_score: Mapped[int | None]
    """OpenCritic's score, out of 100."""
    opencritic_verdict: Mapped[str | None]
    """OpenCritic's word for it, such as ``Strong``."""
    opencritic_url: Mapped[str | None]
    """OpenCritic's page about the app."""
