"""
What Steam tells its own client about each app: its app info.

It comes from archived answers like the rest of the Steam tables, so it is dropped, recreated and
rebuilt with them.
"""

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.base import STRICT, SteamBase

__all__ = ["AppInfo"]


class AppInfo(SteamBase):
    """
    What Steam tells its client of an app: how large it is, how it starts, where its saves are.

    An app that Steam wasn't asked about yet, or told nothing of, has no row.
    """

    __tablename__ = "app_info"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    change_number: Mapped[int | None]
    """Steam's number for the last change made to it."""
    name: Mapped[str | None]
    """Its name, which an app that has no store page can have too."""
    type: Mapped[int | None]
    """
    What it is, as the store's number: see :attr:`steam_manager.db.schema.apps.App.type`.

    The client is told a word, and ``Config``, an app of settings alone, has no such number.
    """
    install_bytes: Mapped[int | None]
    """
    How many bytes Steam would install for it on Windows, in English.

    For an app that isn't for Windows they are Linux's, or else macOS's. An app without files of
    its own has none, as most DLC: Steam lists those files under the game. One whose files depend
    on the package it came with, such as a region's, has the size of all of them.
    """
    download_bytes: Mapped[int | None]
    """
    How many bytes Steam would download for that.

    It is blank when Steam's own figure can't be true: for older files it is often 0, or far more
    than they install.
    """
    missing_token: Mapped[bool]
    """Whether Steam held a part back, as it does of an app it tells whole to its owners alone."""
    contents: Mapped[str]
    """
    All that Steam told, as a JSON object of texts and of other such objects.

    A name that comes again in the same block has a list of its values.
    """
