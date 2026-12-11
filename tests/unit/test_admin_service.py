"""
Unit tests for AdminService.

Runtime settings are tested in test_settings_service.py.
"""
import pytest
from unittest.mock import AsyncMock
from datetime import datetime

from services.admin_service import AdminService
from database.models import MessageModel


@pytest.fixture
def mock_message_repository():
    return AsyncMock()


@pytest.fixture
def mock_config_repository():
    return AsyncMock()


@pytest.fixture
def mock_cache_repository():
    return AsyncMock()


@pytest.fixture
def mock_group_repository():
    return AsyncMock()


@pytest.fixture
def admin_service(
    mock_message_repository,
    mock_config_repository,
    mock_cache_repository,
    mock_group_repository,
):
    return AdminService(
        message_repository=mock_message_repository,
        config_repository=mock_config_repository,
        cache_repository=mock_cache_repository,
        group_repository=mock_group_repository,
    )


def _messages():
    return [
        MessageModel(
            message_id=1, chat_id=-100123456789, user_id=111, username="user1",
            text="First message", timestamp=datetime(2024, 1, 15, 10, 0, 0),
            reactions=None, reply_to_message_id=None,
        ),
        MessageModel(
            message_id=2, chat_id=-100123456789, user_id=222, username="user2",
            text="Second message", timestamp=datetime(2024, 1, 15, 14, 0, 0),
            reactions=None, reply_to_message_id=None,
        ),
    ]


@pytest.mark.unit
class TestAdminService:

    async def test_clear_database(self, admin_service, mock_message_repository, mock_cache_repository):
        await admin_service.clear_database()
        mock_message_repository.clear_all.assert_called_once()
        mock_cache_repository.clear_all.assert_called_once()

    async def test_count_messages(self, admin_service, mock_message_repository):
        mock_message_repository.count.return_value = 7
        assert await admin_service.count_messages() == 7

    async def test_get_stats_with_cache_count(
        self, admin_service, mock_message_repository, mock_cache_repository
    ):
        mock_message_repository.count.return_value = 10
        mock_message_repository.get_by_period.return_value = []
        mock_cache_repository.count.return_value = 5

        stats = await admin_service.get_stats()

        assert stats['total_messages'] == 10
        assert stats['cache_entries'] == 5
        assert stats['oldest_message'] is None
        mock_cache_repository.count.assert_called_once()

    async def test_get_stats_cache_count_error(
        self, admin_service, mock_message_repository, mock_cache_repository
    ):
        mock_message_repository.count.return_value = 10
        mock_message_repository.get_by_period.return_value = []
        mock_cache_repository.count.side_effect = Exception("Database error")

        stats = await admin_service.get_stats()

        assert stats['total_messages'] == 10
        assert stats['cache_entries'] == "Error"

    async def test_get_stats_has_only_database_fields(
        self, admin_service, mock_message_repository, mock_cache_repository
    ):
        mock_message_repository.count.return_value = 0
        mock_cache_repository.count.return_value = 0

        stats = await admin_service.get_stats()

        assert set(stats) == {"total_messages", "oldest_message", "newest_message", "cache_entries"}

    async def test_get_stats_formats_timestamps_with_timezone(
        self, mock_message_repository, mock_config_repository,
        mock_cache_repository, mock_group_repository,
    ):
        admin_service = AdminService(
            message_repository=mock_message_repository,
            config_repository=mock_config_repository,
            cache_repository=mock_cache_repository,
            group_repository=mock_group_repository,
            timezone="Europe/Moscow"
        )
        mock_message_repository.count.return_value = 2
        mock_message_repository.get_by_period.return_value = _messages()
        mock_cache_repository.count.return_value = 0

        stats = await admin_service.get_stats()

        # Moscow is UTC+3, so 10:00 UTC = 13:00 MSK, 14:00 UTC = 17:00 MSK
        assert stats['oldest_message'] == "2024-01-15 13:00:00"
        assert stats['newest_message'] == "2024-01-15 17:00:00"

    async def test_get_stats_uses_utc_when_timezone_is_none(
        self, admin_service, mock_message_repository, mock_cache_repository
    ):
        mock_message_repository.count.return_value = 2
        mock_message_repository.get_by_period.return_value = _messages()
        mock_cache_repository.count.return_value = 0

        stats = await admin_service.get_stats()

        assert stats['oldest_message'] == "2024-01-15 10:00:00"
        assert stats['newest_message'] == "2024-01-15 14:00:00"


@pytest.mark.unit
class TestAdminServiceGuestMode:
    """Guest router reads these overrides (written by SettingsService)."""

    async def test_is_guest_mode_enabled_true(self, admin_service, mock_config_repository):
        mock_config_repository.get.return_value = "true"
        assert await admin_service.is_guest_mode_enabled() is True

    async def test_is_guest_mode_enabled_false(self, admin_service, mock_config_repository):
        mock_config_repository.get.return_value = "false"
        assert await admin_service.is_guest_mode_enabled() is False

    async def test_is_guest_mode_enabled_unset_returns_none(self, admin_service, mock_config_repository):
        """'Not set' must differ from 'false' so callers fall back to the env default."""
        mock_config_repository.get.return_value = None
        assert await admin_service.is_guest_mode_enabled() is None

    async def test_get_guest_debounce_seconds_roundtrip(self, admin_service, mock_config_repository):
        mock_config_repository.get.return_value = "90"
        assert await admin_service.get_guest_debounce_seconds() == 90

    async def test_get_guest_debounce_seconds_unset(self, admin_service, mock_config_repository):
        mock_config_repository.get.return_value = None
        assert await admin_service.get_guest_debounce_seconds() is None

    async def test_get_guest_debounce_seconds_invalid_db_value(self, admin_service, mock_config_repository):
        mock_config_repository.get.return_value = "not-a-number"
        assert await admin_service.get_guest_debounce_seconds() is None
