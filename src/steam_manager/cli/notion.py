"""The ``notion`` commands: keep and forget the token a profile reaches Notion with."""

from typing import TYPE_CHECKING, Final

from cyclopts import App

from steam_manager.actions.keys import KeyRefusedError, keep_notion_token, notion_token_store
from steam_manager.cli.common import fail
from steam_manager.credentials import CredentialStoreError, forget_notion_token
from steam_manager.profiles import read_settings

if TYPE_CHECKING:
    from steam_manager.actions.context import Context

__all__ = ["PROMPT", "register"]

PROMPT: Final = "Notion token: "
"""What ``notion keep`` asks, unseen."""


class _Notion:
    """The ``notion`` commands, as methods sharing their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    async def keep(self, *, profile: str | None = None) -> int:
        """
        Keep the token a profile reaches its cloud copies in Notion with.

        An internal connection's token and a personal access token both serve. It asks for the
        token, typed unseen; it is never an argument. Notion checks it before it is kept, in the
        system's credential store, nowhere else. Without a terminal, it is the first line of
        standard input.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        settings = read_settings(self._context.profile(profile))
        try:
            # A store that can't keep the token fails before it is asked.
            notion_token_store(self._context, settings.steamid)
            token = self._context.read_secret(PROMPT)
            workspace = await keep_notion_token(self._context, settings.steamid, token)
        except (KeyRefusedError, CredentialStoreError) as error:
            return fail(str(error))
        reaches = f", which reaches the workspace {workspace}" if workspace else ""
        print(f"Kept the Notion token for {settings.steamid}{reaches}.")
        return 0

    def forget(self, *, profile: str | None = None) -> int:
        """
        Forget a profile's Notion token.

        Notion accepts it until you revoke it there.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        settings = read_settings(self._context.profile(profile))
        try:
            forgot = forget_notion_token(self._context.credentials(), settings.steamid)
        except CredentialStoreError as error:
            return fail(str(error))
        if not forgot:
            print(f"No Notion token was kept for {settings.steamid}.")
            return 0
        print(
            f"Forgot the Notion token kept for {settings.steamid}. Notion still accepts it until "
            "you revoke it."
        )
        return 0


def register(app: App, context: Context) -> None:
    """
    Add the ``notion`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    notion = _Notion(context)
    commands = App(name="notion", help="Keep or forget the token a profile reaches Notion with.")
    commands.command(notion.keep)
    commands.command(notion.forget)
    app.command(commands)
