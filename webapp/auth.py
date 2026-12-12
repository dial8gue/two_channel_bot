"""Authentication of Mini App requests by Telegram initData."""
from datetime import datetime, timedelta, timezone
from typing import Optional

from aiogram.utils.web_app import WebAppInitData, WebAppUser, safe_parse_webapp_init_data

# initData older than this is rejected (protects against replay of leaked data)
MAX_INIT_DATA_AGE = timedelta(hours=24)


class AuthError(Exception):
    """Request is not authenticated (status 401) or not allowed (status 403)."""

    def __init__(self, message: str, status: int = 401, user: Optional[WebAppUser] = None):
        super().__init__(message)
        self.status = status
        # Verified user of a valid initData (403), to answer in their language
        self.user = user


def authenticate(
    init_data: str,
    bot_token: str,
    admin_id: int,
    now: Optional[datetime] = None,
) -> WebAppInitData:
    """
    Validate initData signature (HMAC by the bot token), freshness and the user.

    Raises:
        AuthError: if the data is missing, forged, expired or not from the admin.
    """
    if not init_data:
        raise AuthError("initData is missing")
    try:
        data = safe_parse_webapp_init_data(token=bot_token, init_data=init_data)
    except ValueError:
        raise AuthError("initData signature is invalid")

    now = now or datetime.now(timezone.utc)
    auth_date = data.auth_date
    if auth_date.tzinfo is None:
        auth_date = auth_date.replace(tzinfo=timezone.utc)
    if now - auth_date > MAX_INIT_DATA_AGE:
        raise AuthError("initData is expired")

    if data.user is None or data.user.id != admin_id:
        raise AuthError("Only the bot admin can use this app", status=403, user=data.user)
    return data
