"""
Repository layer for database operations.
"""
import logging
from datetime import datetime
from typing import List, Optional

from database.connection import DatabaseConnection
from database.models import MessageModel, ConfigModel, CacheModel, DebounceModel, GroupModel


logger = logging.getLogger(__name__)


class MessageRepository:
    """Repository for message-related database operations."""
    
    def __init__(self, db_connection: DatabaseConnection):
        """
        Initialize message repository.
        
        Args:
            db_connection: Database connection manager
        """
        self.db_connection = db_connection
    
    async def create(self, message: MessageModel) -> int:
        """
        Insert a new message into the database.
        
        Args:
            message: Message model to insert
            
        Returns:
            ID of the inserted message
        """
        conn = await self.db_connection.get_connection()
        
        try:
            logger.debug(
                "Attempting to save message to database",
                extra={
                    "message_id": message.message_id,
                    "chat_id": message.chat_id,
                    "user_id": message.user_id,
                    "username": message.username,
                    "text_length": len(message.text)
                }
            )
            
            cursor = await conn.execute(
                """
                INSERT INTO messages 
                (message_id, chat_id, user_id, username, text, timestamp, reactions, reply_to_message_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id, chat_id) DO UPDATE SET
                    text = excluded.text,
                    reactions = excluded.reactions
                """,
                (
                    message.message_id,
                    message.chat_id,
                    message.user_id,
                    message.username,
                    message.text,
                    message.timestamp,
                    message.reactions_to_json(),
                    message.reply_to_message_id
                )
            )
            await conn.commit()
            
            message_id = cursor.lastrowid
            logger.debug(
                "Message saved to database successfully",
                extra={
                    "db_id": message_id,
                    "message_id": message.message_id,
                    "chat_id": message.chat_id
                }
            )
            return message_id
            
        except Exception as e:
            logger.error(
                f"Failed to create message: {e}",
                extra={
                    "message_id": message.message_id,
                    "chat_id": message.chat_id,
                    "user_id": message.user_id
                },
                exc_info=True
            )
            await conn.rollback()
            raise
    
    async def update_reactions(self, message_id: int, chat_id: int, reactions: dict) -> None:
        """
        Update reactions for a specific message.
        
        Args:
            message_id: Telegram message ID
            chat_id: Telegram chat ID
            reactions: Dictionary of reactions
        """
        conn = await self.db_connection.get_connection()
        
        try:
            # Create a temporary MessageModel to use serialization
            temp_model = MessageModel(
                message_id=message_id,
                chat_id=chat_id,
                user_id=0,
                username="",
                text="",
                timestamp=datetime.now(),
                reactions=reactions
            )
            
            await conn.execute(
                """
                UPDATE messages 
                SET reactions = ?
                WHERE message_id = ? AND chat_id = ?
                """,
                (temp_model.reactions_to_json(), message_id, chat_id)
            )
            await conn.commit()
            logger.debug(f"Reactions updated for message {message_id}")
            
        except Exception as e:
            logger.error(
                f"Failed to update reactions: {e}",
                extra={
                    "message_id": message_id,
                    "chat_id": chat_id
                },
                exc_info=True
            )
            await conn.rollback()
            raise
    
    async def get_reactions(self, message_id: int, chat_id: int) -> dict:
        """
        Get reactions for a specific message.
        
        Args:
            message_id: Telegram message ID
            chat_id: Telegram chat ID
            
        Returns:
            Dictionary of reactions {emoji: count} or empty dict if not found
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                """
                SELECT reactions FROM messages 
                WHERE message_id = ? AND chat_id = ?
                """,
                (message_id, chat_id)
            )
            row = await cursor.fetchone()
            
            if row and row['reactions']:
                return MessageModel.reactions_from_json(row['reactions'])
            return {}
            
        except Exception as e:
            logger.error(
                f"Failed to get reactions: {e}",
                extra={
                    "message_id": message_id,
                    "chat_id": chat_id
                },
                exc_info=True
            )
            return {}
    
    async def get_by_period(self, start_time: datetime, chat_id: Optional[int] = None) -> List[MessageModel]:
        """
        Get messages from a specific time period.
        
        Args:
            start_time: Start of the time period
            chat_id: Optional chat ID to filter by
            
        Returns:
            List of message models
        """
        conn = await self.db_connection.get_connection()
        
        try:
            if chat_id:
                cursor = await conn.execute(
                    """
                    SELECT id, message_id, chat_id, user_id, username, text, 
                           timestamp, reactions, reply_to_message_id
                    FROM messages
                    WHERE timestamp >= ? AND chat_id = ?
                    ORDER BY timestamp ASC
                    """,
                    (start_time, chat_id)
                )
            else:
                cursor = await conn.execute(
                    """
                    SELECT id, message_id, chat_id, user_id, username, text, 
                           timestamp, reactions, reply_to_message_id
                    FROM messages
                    WHERE timestamp >= ?
                    ORDER BY timestamp ASC
                    """,
                    (start_time,)
                )
            
            rows = await cursor.fetchall()
            messages = []
            
            for row in rows:
                message = MessageModel(
                    id=row['id'],
                    message_id=row['message_id'],
                    chat_id=row['chat_id'],
                    user_id=row['user_id'],
                    username=row['username'],
                    text=row['text'],
                    timestamp=datetime.fromisoformat(row['timestamp']),
                    reactions=MessageModel.reactions_from_json(row['reactions']),
                    reply_to_message_id=row['reply_to_message_id']
                )
                messages.append(message)
            
            logger.debug(f"Retrieved {len(messages)} messages from period")
            return messages
            
        except Exception as e:
            logger.error(
                f"Failed to get messages by period: {e}",
                extra={
                    "start_time": start_time.isoformat(),
                    "chat_id": chat_id
                },
                exc_info=True
            )
            raise
    
    async def get_context_messages(
        self,
        chat_id: int,
        around: Optional[datetime],
        count: int,
    ) -> List[MessageModel]:
        """
        Get messages used as context for answering a question.

        With ``around`` set: the last message at or before that moment (the quoted
        one) plus ``count`` messages before it and ``count`` messages after it.
        Without ``around``: the last ``count`` messages of the chat.
        Selection is by position, not by time window, so quotes of any age work.

        Args:
            chat_id: Chat to read from
            around: Timestamp of the quoted message, or None
            count: Number of messages before and after (or last N when no quote)

        Returns:
            Messages sorted by timestamp ascending
        """
        columns = (
            "id, message_id, chat_id, user_id, username, text, "
            "timestamp, reactions, reply_to_message_id"
        )
        conn = await self.db_connection.get_connection()
        try:
            if around is None:
                cursor = await conn.execute(
                    f"SELECT {columns} FROM messages WHERE chat_id = ? "
                    "ORDER BY timestamp DESC, id DESC LIMIT ?",
                    (chat_id, count),
                )
                rows = list(await cursor.fetchall())
            else:
                # Stored timestamps are naive local time; convert aware values.
                if around.tzinfo is not None:
                    around = around.astimezone().replace(tzinfo=None)
                around_str = around.strftime("%Y-%m-%d %H:%M:%S")
                cursor = await conn.execute(
                    f"SELECT {columns} FROM messages WHERE chat_id = ? AND timestamp <= ? "
                    "ORDER BY timestamp DESC, id DESC LIMIT ?",
                    (chat_id, around_str, count + 1),
                )
                rows = list(await cursor.fetchall())
                cursor = await conn.execute(
                    f"SELECT {columns} FROM messages WHERE chat_id = ? AND timestamp > ? "
                    "ORDER BY timestamp ASC, id ASC LIMIT ?",
                    (chat_id, around_str, count),
                )
                rows.extend(await cursor.fetchall())

            messages = [
                MessageModel(
                    id=row["id"],
                    message_id=row["message_id"],
                    chat_id=row["chat_id"],
                    user_id=row["user_id"],
                    username=row["username"],
                    text=row["text"],
                    timestamp=datetime.fromisoformat(row["timestamp"]),
                    reactions=MessageModel.reactions_from_json(row["reactions"]),
                    reply_to_message_id=row["reply_to_message_id"],
                )
                for row in rows
            ]
            messages.sort(key=lambda m: (m.timestamp, m.id or 0))
            logger.debug(f"Retrieved {len(messages)} context messages")
            return messages
        except Exception as e:
            logger.error(
                f"Failed to get context messages: {e}",
                extra={"chat_id": chat_id, "count": count},
                exc_info=True,
            )
            raise

    async def get_by_user_and_period(self, user_id: int, start_time: datetime, chat_id: Optional[int] = None) -> List[MessageModel]:
        """
        Get messages from a specific user within a time period.
        
        Args:
            user_id: User ID to filter by
            start_time: Start of the time period
            chat_id: Optional chat ID to filter by
            
        Returns:
            List of message models from the specified user
        """
        conn = await self.db_connection.get_connection()
        
        try:
            if chat_id:
                cursor = await conn.execute(
                    """
                    SELECT id, message_id, chat_id, user_id, username, text, 
                           timestamp, reactions, reply_to_message_id
                    FROM messages
                    WHERE timestamp >= ? AND user_id = ? AND chat_id = ?
                    ORDER BY timestamp ASC
                    """,
                    (start_time, user_id, chat_id)
                )
            else:
                cursor = await conn.execute(
                    """
                    SELECT id, message_id, chat_id, user_id, username, text, 
                           timestamp, reactions, reply_to_message_id
                    FROM messages
                    WHERE timestamp >= ? AND user_id = ?
                    ORDER BY timestamp ASC
                    """,
                    (start_time, user_id)
                )
            
            rows = await cursor.fetchall()
            messages = []
            
            for row in rows:
                message = MessageModel(
                    id=row['id'],
                    message_id=row['message_id'],
                    chat_id=row['chat_id'],
                    user_id=row['user_id'],
                    username=row['username'],
                    text=row['text'],
                    timestamp=datetime.fromisoformat(row['timestamp']),
                    reactions=MessageModel.reactions_from_json(row['reactions']),
                    reply_to_message_id=row['reply_to_message_id']
                )
                messages.append(message)
            
            logger.debug(f"Retrieved {len(messages)} messages from user {user_id} for period")
            return messages
            
        except Exception as e:
            logger.error(
                f"Failed to get messages by user and period: {e}",
                extra={
                    "user_id": user_id,
                    "start_time": start_time.isoformat(),
                    "chat_id": chat_id
                },
                exc_info=True
            )
            raise
    
    async def delete_older_than(self, timestamp: datetime) -> int:
        """
        Delete messages older than specified timestamp.
        
        Args:
            timestamp: Cutoff timestamp
            
        Returns:
            Number of deleted messages
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                "DELETE FROM messages WHERE timestamp < ?",
                (timestamp,)
            )
            await conn.commit()
            
            deleted_count = cursor.rowcount
            logger.info(f"Deleted {deleted_count} old messages")
            return deleted_count
            
        except Exception as e:
            logger.error(
                f"Failed to delete old messages: {e}",
                extra={
                    "timestamp": timestamp.isoformat()
                },
                exc_info=True
            )
            await conn.rollback()
            raise
    
    async def clear_all(self) -> None:
        """Delete all messages from the database."""
        conn = await self.db_connection.get_connection()
        
        try:
            await conn.execute("DELETE FROM messages")
            await conn.commit()
            logger.info("All messages cleared from database")
            
        except Exception as e:
            logger.error(f"Failed to clear all messages: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def count(self) -> int:
        """
        Get total count of messages.
        
        Returns:
            Total number of messages
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute("SELECT COUNT(*) as count FROM messages")
            row = await cursor.fetchone()
            return row['count'] if row else 0
            
        except Exception as e:
            logger.error(f"Failed to count messages: {e}", exc_info=True)
            raise
    
    async def find_user_by_name(self, name: str) -> Optional[tuple[int, str]]:
        """
        Find a user by the display name stored with their messages.
        
        Matches case-insensitively both "@nick" and legacy rows stored as "nick".
        The most recent message wins if several users ever had the same name.
        
        Args:
            name: "@nick", "nick" or a first name as shown in chat
            
        Returns:
            (user_id, display_name) or None if not found
        """
        bare = name.strip().lstrip("@")
        if not bare:
            return None
        conn = await self.db_connection.get_connection()
        try:
            cursor = await conn.execute(
                """
                SELECT user_id, username FROM messages
                WHERE user_id != 0
                  AND (LOWER(username) = LOWER(?) OR LOWER(username) = LOWER(?))
                ORDER BY timestamp DESC
                LIMIT 1
                """,
                (f"@{bare}", bare),
            )
            row = await cursor.fetchone()
            return (row["user_id"], row["username"]) if row else None
        except Exception as e:
            logger.error(f"Failed to find user by name: {e}", exc_info=True)
            raise
    
    async def get_last_display_names(self, user_ids: List[int]) -> dict:
        """
        Get the latest stored display name for each user.
        
        Args:
            user_ids: Telegram user IDs
            
        Returns:
            Dict {user_id: display_name} for users that have messages
        """
        if not user_ids:
            return {}
        conn = await self.db_connection.get_connection()
        try:
            placeholders = ",".join("?" for _ in user_ids)
            cursor = await conn.execute(
                f"""
                SELECT m.user_id, m.username FROM messages m
                JOIN (
                    SELECT user_id, MAX(timestamp) AS ts FROM messages
                    WHERE user_id IN ({placeholders}) GROUP BY user_id
                ) last ON last.user_id = m.user_id AND last.ts = m.timestamp
                """,
                tuple(user_ids),
            )
            return {row["user_id"]: row["username"] for row in await cursor.fetchall()}
        except Exception as e:
            logger.error(f"Failed to get display names: {e}", exc_info=True)
            raise
    
    async def get_distinct_chats(self) -> List[dict]:
        """
        Get list of distinct chats with message counts.
        
        Returns:
            List of dicts with chat_id and message_count
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                """
                SELECT chat_id, COUNT(*) as message_count
                FROM messages
                GROUP BY chat_id
                ORDER BY message_count DESC
                """
            )
            rows = await cursor.fetchall()
            
            chats = [
                {"chat_id": row["chat_id"], "message_count": row["message_count"]}
                for row in rows
            ]
            
            logger.debug(f"Found {len(chats)} distinct chats")
            return chats
            
        except Exception as e:
            logger.error(f"Failed to get distinct chats: {e}", exc_info=True)
            raise
    
    async def delete_by_chat_id(self, chat_id: int) -> int:
        """
        Delete all messages for a specific chat.
        
        Args:
            chat_id: Telegram chat ID
            
        Returns:
            Number of deleted messages
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                "DELETE FROM messages WHERE chat_id = ?",
                (chat_id,)
            )
            await conn.commit()
            
            deleted_count = cursor.rowcount
            logger.info(f"Deleted {deleted_count} messages for chat {chat_id}")
            return deleted_count
            
        except Exception as e:
            logger.error(f"Failed to delete messages for chat {chat_id}: {e}", exc_info=True)
            await conn.rollback()
            raise
    async def delete_by_chat_id(self, chat_id: int) -> int:
        """
        Delete all messages for a specific chat.

        Args:
            chat_id: Telegram chat ID

        Returns:
            Number of deleted messages
        """
        conn = await self.db_connection.get_connection()

        try:
            cursor = await conn.execute(
                "DELETE FROM messages WHERE chat_id = ?",
                (chat_id,)
            )
            await conn.commit()

            deleted_count = cursor.rowcount
            logger.info(f"Deleted {deleted_count} messages for chat {chat_id}")
            return deleted_count

        except Exception as e:
            logger.error(f"Failed to delete messages for chat {chat_id}: {e}", exc_info=True)
            await conn.rollback()
            raise


class ConfigRepository:
    """Repository for configuration-related database operations."""
    
    def __init__(self, db_connection: DatabaseConnection):
        """
        Initialize config repository.
        
        Args:
            db_connection: Database connection manager
        """
        self.db_connection = db_connection
    
    async def get(self, key: str) -> Optional[str]:
        """
        Get configuration value by key.
        
        Args:
            key: Configuration key
            
        Returns:
            Configuration value or None if not found
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                "SELECT value FROM config WHERE key = ?",
                (key,)
            )
            row = await cursor.fetchone()
            
            if row:
                logger.debug(f"Config retrieved: {key}")
                return row['value']
            return None
            
        except Exception as e:
            logger.error(f"Failed to get config: {e}", exc_info=True)
            raise
    
    async def set(self, key: str, value: str) -> None:
        """
        Set configuration value.
        
        Args:
            key: Configuration key
            value: Configuration value
        """
        conn = await self.db_connection.get_connection()
        
        try:
            await conn.execute(
                """
                INSERT INTO config (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value)
            )
            await conn.commit()
            logger.debug(f"Config set: {key}")
            
        except Exception as e:
            logger.error(f"Failed to set config: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def delete(self, key: str) -> None:
        """
        Delete configuration by key.
        
        Args:
            key: Configuration key
        """
        conn = await self.db_connection.get_connection()
        
        try:
            await conn.execute("DELETE FROM config WHERE key = ?", (key,))
            await conn.commit()
            logger.debug(f"Config deleted: {key}")
            
        except Exception as e:
            logger.error(f"Failed to delete config: {e}", exc_info=True)
            await conn.rollback()
            raise


class CacheRepository:
    """Repository for cache-related database operations."""
    
    def __init__(self, db_connection: DatabaseConnection):
        """
        Initialize cache repository.
        
        Args:
            db_connection: Database connection manager
        """
        self.db_connection = db_connection
    
    async def get(self, key: str) -> Optional[str]:
        """
        Get cached value by key, checking expiration.
        
        Args:
            key: Cache key
            
        Returns:
            Cached value or None if not found or expired
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                """
                SELECT value, expires_at FROM cache 
                WHERE key = ? AND expires_at > ?
                """,
                (key, datetime.now())
            )
            row = await cursor.fetchone()
            
            if row:
                logger.debug(f"Cache hit: {key}")
                return row['value']
            
            logger.debug(f"Cache miss: {key}")
            return None
            
        except Exception as e:
            logger.error(f"Failed to get cache: {e}", exc_info=True)
            raise
    
    async def set(self, key: str, value: str, ttl_minutes: int) -> None:
        """
        Set cached value with TTL.
        
        Args:
            key: Cache key
            value: Value to cache
            ttl_minutes: Time to live in minutes
        """
        conn = await self.db_connection.get_connection()
        
        try:
            from datetime import timedelta
            
            created_at = datetime.now()
            expires_at = created_at + timedelta(minutes=ttl_minutes)
            
            await conn.execute(
                """
                INSERT INTO cache (key, value, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (key, value, created_at, expires_at)
            )
            await conn.commit()
            logger.debug(f"Cache set: {key} (TTL: {ttl_minutes}m)")
            
        except Exception as e:
            logger.error(f"Failed to set cache: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def cleanup_expired(self) -> None:
        """Delete expired cache entries."""
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                "DELETE FROM cache WHERE expires_at <= ?",
                (datetime.now(),)
            )
            await conn.commit()
            
            deleted_count = cursor.rowcount
            if deleted_count > 0:
                logger.info(f"Cleaned up {deleted_count} expired cache entries")
            
        except Exception as e:
            logger.error(f"Failed to cleanup expired cache: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def clear_all(self) -> None:
        """Delete all cache entries."""
        conn = await self.db_connection.get_connection()
        
        try:
            await conn.execute("DELETE FROM cache")
            await conn.commit()
            logger.info("All cache entries cleared")
            
        except Exception as e:
            logger.error(f"Failed to clear cache: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def count(self) -> int:
        """
        Get count of non-expired cache entries.
        
        Returns:
            Number of cache entries that haven't expired
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                "SELECT COUNT(*) as count FROM cache WHERE expires_at > ?",
                (datetime.now(),)
            )
            row = await cursor.fetchone()
            count = row['count'] if row else 0
            logger.debug(f"Cache count: {count}")
            return count
            
        except Exception as e:
            logger.error(f"Failed to count cache entries: {e}")
            return 0


class DebounceRepository:
    """Repository for debounce-related database operations."""
    
    def __init__(self, db_connection: DatabaseConnection):
        """
        Initialize debounce repository.
        
        Args:
            db_connection: Database connection manager
        """
        self.db_connection = db_connection
    
    async def get_last_execution(self, operation: str) -> Optional[datetime]:
        """
        Get last execution time for an operation.
        
        Args:
            operation: Operation name
            
        Returns:
            Last execution datetime or None if not found
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                "SELECT last_execution FROM debounce WHERE operation = ?",
                (operation,)
            )
            row = await cursor.fetchone()
            
            if row:
                return datetime.fromisoformat(row['last_execution'])
            return None
            
        except Exception as e:
            logger.error(f"Failed to get last execution: {e}", exc_info=True)
            raise
    
    async def update_execution(self, operation: str) -> None:
        """
        Update execution time for an operation.
        
        Args:
            operation: Operation name
        """
        conn = await self.db_connection.get_connection()
        
        try:
            now = datetime.now()
            
            await conn.execute(
                """
                INSERT INTO debounce (operation, last_execution)
                VALUES (?, ?)
                ON CONFLICT(operation) DO UPDATE SET last_execution = excluded.last_execution
                """,
                (operation, now)
            )
            await conn.commit()
            logger.debug(f"Debounce updated for operation: {operation}")
            
        except Exception as e:
            logger.error(f"Failed to update execution: {e}", exc_info=True)
            await conn.rollback()
            raise



class GroupRepository:
    """Repository for group-related database operations."""
    
    def __init__(self, db_connection: DatabaseConnection):
        """
        Initialize group repository.
        
        Args:
            db_connection: Database connection manager
        """
        self.db_connection = db_connection
    
    async def add_or_update(self, group: GroupModel) -> None:
        """
        Add or update group information.
        
        Args:
            group: Group model to add or update
        """
        conn = await self.db_connection.get_connection()
        
        try:
            added_at = group.added_at or datetime.now()
            
            await conn.execute(
                """
                INSERT INTO groups (chat_id, title, is_enabled, added_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    title = excluded.title,
                    is_enabled = excluded.is_enabled
                """,
                (group.chat_id, group.title, 1 if group.is_enabled else 0, added_at)
            )
            await conn.commit()
            logger.debug(f"Group {group.chat_id} added/updated")
            
        except Exception as e:
            logger.error(f"Failed to add/update group: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def get(self, chat_id: int) -> Optional[GroupModel]:
        """
        Get group by chat ID.
        
        Args:
            chat_id: Telegram chat ID
            
        Returns:
            Group model or None if not found
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                "SELECT chat_id, title, is_enabled, added_at FROM groups WHERE chat_id = ?",
                (chat_id,)
            )
            row = await cursor.fetchone()
            
            if row:
                return GroupModel(
                    chat_id=row['chat_id'],
                    title=row['title'],
                    is_enabled=bool(row['is_enabled']),
                    added_at=datetime.fromisoformat(row['added_at']) if row['added_at'] else None
                )
            return None
            
        except Exception as e:
            logger.error(f"Failed to get group: {e}", exc_info=True)
            return None
    
    async def get_all(self) -> List[GroupModel]:
        """
        Get all groups.
        
        Returns:
            List of all group models
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                "SELECT chat_id, title, is_enabled, added_at FROM groups ORDER BY title"
            )
            rows = await cursor.fetchall()
            
            groups = []
            for row in rows:
                group = GroupModel(
                    chat_id=row['chat_id'],
                    title=row['title'],
                    is_enabled=bool(row['is_enabled']),
                    added_at=datetime.fromisoformat(row['added_at']) if row['added_at'] else None
                )
                groups.append(group)
            
            logger.debug(f"Retrieved {len(groups)} groups")
            return groups
            
        except Exception as e:
            logger.error(f"Failed to get all groups: {e}", exc_info=True)
            return []
    
    async def set_enabled(self, chat_id: int, enabled: bool) -> None:
        """
        Enable or disable a group.
        
        Args:
            chat_id: Telegram chat ID
            enabled: True to enable, False to disable
        """
        conn = await self.db_connection.get_connection()
        
        try:
            await conn.execute(
                "UPDATE groups SET is_enabled = ? WHERE chat_id = ?",
                (1 if enabled else 0, chat_id)
            )
            await conn.commit()
            logger.debug(f"Group {chat_id} enabled status set to {enabled}")
            
        except Exception as e:
            logger.error(f"Failed to set group enabled status: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def delete(self, chat_id: int) -> None:
        """
        Delete group from database.
        
        Args:
            chat_id: Telegram chat ID
        """
        conn = await self.db_connection.get_connection()
        
        try:
            await conn.execute("DELETE FROM groups WHERE chat_id = ?", (chat_id,))
            await conn.commit()
            logger.debug(f"Group {chat_id} deleted")
            
        except Exception as e:
            logger.error(f"Failed to delete group: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def is_enabled(self, chat_id: int) -> bool:
        """
        Check if group is enabled.
        
        Args:
            chat_id: Telegram chat ID
            
        Returns:
            True if enabled or not found (default), False if disabled
        """
        conn = await self.db_connection.get_connection()
        
        try:
            cursor = await conn.execute(
                "SELECT is_enabled FROM groups WHERE chat_id = ?",
                (chat_id,)
            )
            row = await cursor.fetchone()
            
            if row:
                return bool(row['is_enabled'])
            # Default to enabled if group not in database
            return True
            
        except Exception as e:
            logger.error(f"Failed to check if group is enabled: {e}", exc_info=True)
            # Default to enabled on error
            return True


class UserGenderRepository:
    """Repository for user genders set by the admin (global for all chats)."""
    
    VALID_GENDERS = ("m", "f")
    
    def __init__(self, db_connection: DatabaseConnection):
        """
        Initialize user gender repository.
        
        Args:
            db_connection: Database connection manager
        """
        self.db_connection = db_connection
    
    async def set(self, user_id: int, gender: str) -> None:
        """
        Set gender for a user.
        
        Args:
            user_id: Telegram user ID
            gender: "m" or "f"
        """
        if gender not in self.VALID_GENDERS:
            raise ValueError(f"gender must be one of {self.VALID_GENDERS}")
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                """
                INSERT INTO user_genders (user_id, gender, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    gender = excluded.gender,
                    updated_at = excluded.updated_at
                """,
                (user_id, gender, datetime.now()),
            )
            await conn.commit()
            logger.debug(f"Gender set for user {user_id}: {gender}")
        except Exception as e:
            logger.error(f"Failed to set gender: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def delete(self, user_id: int) -> bool:
        """
        Remove gender for a user.
        
        Args:
            user_id: Telegram user ID
            
        Returns:
            True if a record was deleted
        """
        conn = await self.db_connection.get_connection()
        try:
            cursor = await conn.execute(
                "DELETE FROM user_genders WHERE user_id = ?", (user_id,)
            )
            await conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Failed to delete gender: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def get_many(self, user_ids: List[int]) -> dict:
        """
        Get genders for several users.
        
        Args:
            user_ids: Telegram user IDs
            
        Returns:
            Dict {user_id: "m" | "f"} only for users with a gender set
        """
        ids = [uid for uid in set(user_ids) if uid]
        if not ids:
            return {}
        conn = await self.db_connection.get_connection()
        try:
            placeholders = ",".join("?" for _ in ids)
            cursor = await conn.execute(
                f"SELECT user_id, gender FROM user_genders WHERE user_id IN ({placeholders})",
                tuple(ids),
            )
            return {row["user_id"]: row["gender"] for row in await cursor.fetchall()}
        except Exception as e:
            logger.error(f"Failed to get genders: {e}", exc_info=True)
            raise
    
    async def get_all(self) -> dict:
        """
        Get all stored genders.
        
        Returns:
            Dict {user_id: "m" | "f"}
        """
        conn = await self.db_connection.get_connection()
        try:
            cursor = await conn.execute(
                "SELECT user_id, gender FROM user_genders ORDER BY updated_at DESC"
            )
            return {row["user_id"]: row["gender"] for row in await cursor.fetchall()}
        except Exception as e:
            logger.error(f"Failed to get all genders: {e}", exc_info=True)
            raise
