"""
Admin service for administrative operations.

Runtime settings (models, limits, toggles) live in services/settings_service.py.
This service covers database maintenance, statistics and group management.
"""
import logging
from datetime import datetime, timedelta
from typing import Dict, Any, Optional

from database.repository import MessageRepository, ConfigRepository, CacheRepository, GroupRepository


logger = logging.getLogger(__name__)


class AdminService:
    """Service for database maintenance, statistics and group management."""
    
    # Config keys read by the guest router (written by SettingsService)
    CONFIG_GUEST_MODE_ENABLED = "guest_mode_enabled"
    CONFIG_GUEST_DEBOUNCE_SECONDS = "guest_debounce_seconds"
    
    def __init__(
        self,
        message_repository: MessageRepository,
        config_repository: ConfigRepository,
        cache_repository: CacheRepository,
        group_repository: GroupRepository,
        timezone: Optional[str] = None
    ):
        """
        Initialize admin service.
        
        Args:
            message_repository: Repository for message operations
            config_repository: Repository for configuration operations
            cache_repository: Repository for cache operations
            group_repository: Repository for group operations
            timezone: IANA timezone identifier for timestamp formatting (optional)
        """
        self.message_repository = message_repository
        self.config_repository = config_repository
        self.cache_repository = cache_repository
        self.group_repository = group_repository
        self.timezone = timezone
    
    async def clear_database(self) -> None:
        """
        Clear all messages from the database.
        
        This operation also clears the cache to ensure consistency.
        """
        try:
            logger.info("Starting database clear operation")
            await self.message_repository.clear_all()
            await self.cache_repository.clear_all()
            logger.info("Database cleared successfully")
        except Exception as e:
            logger.error(f"Failed to clear database: {e}", exc_info=True)
            raise
    
    async def is_guest_mode_enabled(self) -> Optional[bool]:
        """
        Return persisted guest_mode_enabled override, or None if not set.
        
        None means "use the env default from Config".
        """
        try:
            value = await self.config_repository.get(self.CONFIG_GUEST_MODE_ENABLED)
            if value is None:
                return None
            return value.lower() == "true"
        except Exception as e:
            logger.error(f"Failed to read guest_mode_enabled: {e}", exc_info=True)
            return None
    
    async def get_guest_debounce_seconds(self) -> Optional[int]:
        """Return persisted guest_debounce_seconds override, or None if not set."""
        try:
            value = await self.config_repository.get(self.CONFIG_GUEST_DEBOUNCE_SECONDS)
            if value is None:
                return None
            return int(value)
        except (TypeError, ValueError):
            logger.warning("Invalid integer stored for guest_debounce_seconds")
            return None
        except Exception as e:
            logger.error(f"Failed to read guest_debounce_seconds: {e}", exc_info=True)
            return None
    
    async def get_stats(self) -> Dict[str, Any]:
        """
        Get database statistics.
        
        Returns:
            Dictionary with:
                - total_messages: Total number of messages
                - oldest_message: Formatted timestamp of the oldest message (or None)
                - newest_message: Formatted timestamp of the newest message (or None)
                - cache_entries: Number of cache entries (or "Error")
        """
        try:
            logger.info("Gathering database statistics")
            
            stats: Dict[str, Any] = {}
            stats['total_messages'] = await self.message_repository.count()
            stats['oldest_message'] = None
            stats['newest_message'] = None
            
            if stats['total_messages'] > 0:
                from utils.timezone_helper import format_datetime
                
                all_messages = await self.message_repository.get_by_period(
                    start_time=datetime.now() - timedelta(days=365 * 10)  # 10 years back
                )
                if all_messages:
                    timestamps = [msg.timestamp for msg in all_messages]
                    stats['oldest_message'] = format_datetime(min(timestamps), self.timezone)
                    stats['newest_message'] = format_datetime(max(timestamps), self.timezone)
            
            try:
                stats['cache_entries'] = await self.cache_repository.count()
            except Exception as e:
                logger.error(f"Failed to count cache entries: {e}", exc_info=True)
                stats['cache_entries'] = "Error"
            
            logger.info(
                "Statistics gathered successfully",
                extra={"total_messages": stats['total_messages']}
            )
            return stats
            
        except Exception as e:
            logger.error(f"Failed to get statistics: {e}", exc_info=True)
            raise
    
    async def get_all_groups(self) -> list:
        """
        Get all groups from database.
        
        Returns:
            List of group models
        """
        try:
            groups = await self.group_repository.get_all()
            logger.info(f"Retrieved {len(groups)} groups")
            return groups
        except Exception as e:
            logger.error(f"Failed to get all groups: {e}", exc_info=True)
            raise
    
    async def get_group(self, chat_id: int):
        """Return one group model or None."""
        return await self.group_repository.get(chat_id)
    
    async def count_messages(self) -> int:
        """Total number of stored messages (cheap, for summaries)."""
        return await self.message_repository.count()
    
    async def add_or_update_group(self, chat_id: int, title: str, enabled: Optional[bool] = None) -> None:
        """
        Add or update group information.
        
        Args:
            chat_id: Telegram chat ID
            title: Group title
            enabled: New on/off state; None keeps the state of a known group
                (a title change must not switch a disabled group back on)
                and enables a new one
        """
        try:
            from database.models import GroupModel
            
            if enabled is None:
                existing = await self.group_repository.get(chat_id)
                enabled = existing.is_enabled if existing is not None else True
            group = GroupModel(
                chat_id=chat_id,
                title=title,
                is_enabled=enabled,
                added_at=datetime.now()
            )
            await self.group_repository.add_or_update(group)
            logger.info(f"Group {chat_id} ({title}) added/updated")
        except Exception as e:
            logger.error(f"Failed to add/update group: {e}", exc_info=True)
            raise
    
    async def toggle_group(self, chat_id: int, enabled: bool) -> None:
        """
        Enable or disable a group.
        
        Args:
            chat_id: Telegram chat ID
            enabled: True to enable, False to disable
        """
        try:
            await self.group_repository.set_enabled(chat_id, enabled)
            if enabled:
                # Switching the bot on is the approval of a waiting group
                await self.group_repository.remove_request(chat_id)
            status = "enabled" if enabled else "disabled"
            logger.info(f"Group {chat_id} {status}")
        except Exception as e:
            logger.error(f"Failed to toggle group: {e}", exc_info=True)
            raise

    async def request_group_approval(self, chat_id: int, title: str, requested_by: Optional[int]) -> None:
        """Register a group added by someone else: switched off until the admin approves it."""
        await self.add_or_update_group(chat_id, title, enabled=False)
        await self.group_repository.add_request(chat_id, requested_by)
        logger.info(f"Group {chat_id} waits for approval")

    async def is_group_pending(self, chat_id: int) -> bool:
        try:
            return await self.group_repository.is_pending(chat_id)
        except Exception as e:
            logger.error(f"Failed to check group request: {e}", exc_info=True)
            return False

    async def pending_group_ids(self) -> set:
        try:
            return await self.group_repository.pending_ids()
        except Exception as e:
            logger.error(f"Failed to read group requests: {e}", exc_info=True)
            return set()
    
    async def is_group_enabled(self, chat_id: int) -> bool:
        """
        Check if group is enabled.
        
        Args:
            chat_id: Telegram chat ID
            
        Returns:
            True if enabled, False if disabled
        """
        try:
            return await self.group_repository.is_enabled(chat_id)
        except Exception as e:
            logger.error(f"Failed to check if group is enabled: {e}", exc_info=True)
            return True
    
    async def remove_group(self, chat_id: int) -> None:
        """
        Remove group from database and clear its messages.
        
        Args:
            chat_id: Telegram chat ID
        """
        try:
            deleted_count = await self.message_repository.delete_by_chat_id(chat_id)
            logger.info(f"Deleted {deleted_count} messages for group {chat_id}")
            await self.group_repository.delete(chat_id)
            logger.info(f"Group {chat_id} removed from database")
        except Exception as e:
            logger.error(f"Failed to remove group: {e}", exc_info=True)
            raise

    async def migrate_group(self, old_chat_id: int, new_chat_id: int, title: str) -> None:
        """
        Move a group to a new chat_id after Telegram's group -> supergroup migration.

        Transfers messages and the enabled/disabled state to the new id and
        removes the old group record. Safe to call more than once (Telegram
        sends both migrate_to and migrate_from service messages).

        Args:
            old_chat_id: Chat ID of the original group
            new_chat_id: Chat ID of the new supergroup
            title: Group title
        """
        try:
            from database.models import GroupModel

            old_group = await self.group_repository.get(old_chat_id)
            new_group = await self.group_repository.get(new_chat_id)

            moved = await self.message_repository.move_to_chat(old_chat_id, new_chat_id)

            if old_group is not None:
                is_enabled = old_group.is_enabled
                added_at = old_group.added_at
            elif new_group is not None:
                is_enabled = new_group.is_enabled
                added_at = new_group.added_at
            else:
                is_enabled = True
                added_at = datetime.now()

            await self.group_repository.add_or_update(GroupModel(
                chat_id=new_chat_id,
                title=title,
                is_enabled=is_enabled,
                added_at=added_at,
            ))

            if old_group is not None:
                await self.group_repository.delete(old_chat_id)

            logger.info(
                f"Group migrated {old_chat_id} -> {new_chat_id} ({title}), "
                f"messages moved: {moved}, enabled: {is_enabled}"
            )

        except Exception as e:
            logger.error(f"Failed to migrate group {old_chat_id} -> {new_chat_id}: {e}", exc_info=True)
            raise
