"""Helpers for building a user's display name."""
from typing import Any, Optional


def get_user_display_name(user: Any, default: str = "Unknown") -> str:
    """Return "@username" if the user has a username, else first name.

    The "@" prefix is added only for real Telegram usernames so that
    plain first names are not rendered as broken mentions.
    """
    if user is None:
        return default
    username: Optional[str] = getattr(user, "username", None)
    if username:
        return f"@{username}"
    first_name: Optional[str] = getattr(user, "first_name", None)
    return first_name or default
