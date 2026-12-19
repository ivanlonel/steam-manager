"""What the cloud copies share, whatever the platform."""

from steam_manager.organize.common import UserDataError

__all__ = ["CloudError"]


class CloudError(UserDataError):
    """A cloud copy can't be read or written as asked; nothing in the message is a secret."""
