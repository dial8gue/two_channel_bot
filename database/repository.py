"""
Repository layer for database operations.
"""
import json
import logging
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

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

    async def get_authors(
        self,
        chat_id: int,
        message_ids: Iterable[int]
    ) -> Dict[int, Tuple[int, str]]:
        """
        Return authors of the given messages of a chat.

        Used to label replies whose target is outside the selected messages.

        Args:
            chat_id: Chat the messages belong to
            message_ids: Telegram message ids

        Returns:
            {message_id: (user_id, username)} for the messages found in the DB
        """
        ids = list(set(message_ids))
        result: Dict[int, Tuple[int, str]] = {}
        if not ids:
            return result
        conn = await self.db_connection.get_connection()
        # SQLite limits the number of bound variables, so chunk the IN (...) list
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            placeholders = ",".join("?" * len(chunk))
            cursor = await conn.execute(
                f"SELECT message_id, user_id, username FROM messages "
                f"WHERE chat_id = ? AND message_id IN ({placeholders})",
                [chat_id, *chunk]
            )
            for row in await cursor.fetchall():
                result[row['message_id']] = (row['user_id'], row['username'])
        return result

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
            # Chat summaries not refreshed within the storage period go too
            await conn.execute(
                "DELETE FROM chat_summaries WHERE updated_at < ?",
                (timestamp,)
            )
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
            await conn.execute("DELETE FROM chat_summaries")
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
    
    async def get_user_directory(self) -> List[dict]:
        """
        Get every message author with the latest display name and activity.

        Returns:
            List of dicts with user_id, username (latest), message_count, last_seen
        """
        conn = await self.db_connection.get_connection()
        # With a single max() aggregate SQLite takes bare columns (username)
        # from the row holding the maximum, i.e. the latest message
        cursor = await conn.execute(
            """
            SELECT user_id, username, MAX(timestamp) AS last_seen, COUNT(*) AS message_count
            FROM messages
            GROUP BY user_id
            """
        )
        return [
            {
                "user_id": row["user_id"],
                "username": row["username"],
                "message_count": row["message_count"],
                "last_seen": self._parse_timestamp(row["last_seen"]),
            }
            for row in await cursor.fetchall()
        ]

    @staticmethod
    def _parse_timestamp(value) -> Optional[datetime]:
        if value is None or isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(str(value))
        except ValueError:
            return None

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
            await conn.execute(
                "DELETE FROM chat_summaries WHERE chat_id = ?",
                (chat_id,)
            )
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

    async def move_to_chat(self, old_chat_id: int, new_chat_id: int) -> int:
        """
        Move all messages from one chat_id to another.

        Used when Telegram migrates a group to a supergroup and the chat
        gets a new id. Messages whose (message_id, new_chat_id) already
        exist in the target chat are dropped instead of overwriting.

        Args:
            old_chat_id: Previous Telegram chat ID
            new_chat_id: New Telegram chat ID

        Returns:
            Number of moved messages
        """
        conn = await self.db_connection.get_connection()

        try:
            cursor = await conn.execute(
                "UPDATE OR IGNORE messages SET chat_id = ? WHERE chat_id = ?",
                (new_chat_id, old_chat_id)
            )
            moved_count = cursor.rowcount
            # Leftovers are duplicates of messages already in the new chat
            await conn.execute(
                "DELETE FROM messages WHERE chat_id = ?",
                (old_chat_id,)
            )
            # The summary follows its messages; one already made for the new id wins
            await conn.execute(
                "UPDATE OR IGNORE chat_summaries SET chat_id = ? WHERE chat_id = ?",
                (new_chat_id, old_chat_id)
            )
            await conn.execute(
                "DELETE FROM chat_summaries WHERE chat_id = ?",
                (old_chat_id,)
            )
            await conn.commit()

            logger.info(
                f"Moved {moved_count} messages from chat {old_chat_id} to {new_chat_id}"
            )
            return moved_count

        except Exception as e:
            logger.error(
                f"Failed to move messages from chat {old_chat_id} to {new_chat_id}: {e}",
                exc_info=True
            )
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
    
    async def add_request(self, chat_id: int, requested_by: Optional[int]) -> None:
        """Mark the group as waiting for the admin's approval."""
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                """
                INSERT INTO group_requests (chat_id, requested_by, requested_at) VALUES (?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    requested_by = excluded.requested_by, requested_at = excluded.requested_at
                """,
                (chat_id, requested_by, datetime.now())
            )
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to save group request: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def remove_request(self, chat_id: int) -> None:
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute("DELETE FROM group_requests WHERE chat_id = ?", (chat_id,))
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to remove group request: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def pending_ids(self) -> set:
        """Chat ids of groups waiting for approval."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute("SELECT chat_id FROM group_requests")
        return {row['chat_id'] for row in await cursor.fetchall()}

    async def is_pending(self, chat_id: int) -> bool:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute("SELECT 1 FROM group_requests WHERE chat_id = ?", (chat_id,))
        return await cursor.fetchone() is not None

    async def delete(self, chat_id: int) -> None:
        """
        Delete group from database.
        
        Args:
            chat_id: Telegram chat ID
        """
        conn = await self.db_connection.get_connection()
        
        try:
            await conn.execute("DELETE FROM groups WHERE chat_id = ?", (chat_id,))
            await conn.execute("DELETE FROM group_requests WHERE chat_id = ?", (chat_id,))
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
    """Repository for global user gender storage ('f' or 'm', keyed by user id)."""
    
    # SQLite limits the number of bound variables, so IN (...) queries are chunked
    _CHUNK_SIZE = 500
    
    def __init__(self, db_connection: DatabaseConnection):
        """
        Initialize user gender repository.
        
        Args:
            db_connection: Database connection manager
        """
        self.db_connection = db_connection
    
    async def get(self, user_id: int) -> Optional[str]:
        """Return gender ('f' or 'm') of the user or None if not set."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT gender FROM user_genders WHERE user_id = ?",
            (user_id,)
        )
        row = await cursor.fetchone()
        return row['gender'] if row else None
    
    async def get_many(self, user_ids: Iterable[int]) -> Dict[int, str]:
        """Return {user_id: gender} for the given users that have a gender set."""
        ids = list(set(user_ids))
        result: Dict[int, str] = {}
        if not ids:
            return result
        
        conn = await self.db_connection.get_connection()
        for i in range(0, len(ids), self._CHUNK_SIZE):
            chunk = ids[i:i + self._CHUNK_SIZE]
            placeholders = ",".join("?" * len(chunk))
            cursor = await conn.execute(
                f"SELECT user_id, gender FROM user_genders WHERE user_id IN ({placeholders})",
                chunk
            )
            for row in await cursor.fetchall():
                result[row['user_id']] = row['gender']
        return result
    
    async def set(self, user_id: int, gender: str, username: Optional[str] = None) -> None:
        """
        Save gender for the user (overwrites the previous value).
        
        Args:
            user_id: Telegram user id
            gender: 'f' or 'm'
            username: Display name at the time of saving (used to resolve @username later)
        """
        if gender not in ("f", "m"):
            raise ValueError(f"Invalid gender: {gender!r}")
        
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                """
                INSERT INTO user_genders (user_id, gender, username, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    gender = excluded.gender,
                    username = COALESCE(excluded.username, user_genders.username),
                    updated_at = excluded.updated_at
                """,
                (user_id, gender, username, datetime.now())
            )
            await conn.commit()
            logger.debug(f"User gender set: user_id={user_id}")
        except Exception as e:
            logger.error(f"Failed to set user gender: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def get_all(self) -> List[dict]:
        """Return all saved genders as [{'user_id', 'gender', 'username'}], ordered by username."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT user_id, gender, username FROM user_genders "
            "ORDER BY LOWER(COALESCE(username, '')), user_id"
        )
        return [
            {"user_id": r["user_id"], "gender": r["gender"], "username": r["username"]}
            for r in await cursor.fetchall()
        ]
    
    async def delete(self, user_id: int) -> None:
        """Remove gender of the user."""
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute("DELETE FROM user_genders WHERE user_id = ?", (user_id,))
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to delete user gender: {e}", exc_info=True)
            await conn.rollback()
            raise
    
    async def find_user_id_by_username(self, username: str) -> Optional[int]:
        """
        Resolve @username to a Telegram user id.
        
        Looks at the latest saved message with this username first, then at
        usernames stored together with genders.
        
        Args:
            username: Username with or without leading '@'
            
        Returns:
            User id or None if the user is unknown
        """
        bare = username.lstrip("@").lower()
        if not bare:
            return None
        # Older rows store usernames without the leading '@', so match both forms
        names = ("@" + bare, bare)
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT user_id FROM messages WHERE LOWER(username) IN (?, ?) "
            "ORDER BY timestamp DESC LIMIT 1",
            names
        )
        row = await cursor.fetchone()
        if row:
            return row['user_id']
        for table in ("user_genders", "user_aliases"):
            cursor = await conn.execute(
                f"SELECT user_id FROM {table} WHERE LOWER(username) IN (?, ?) "
                "ORDER BY updated_at DESC LIMIT 1",
                names
            )
            row = await cursor.fetchone()
            if row:
                return row['user_id']
        return None


class UserAliasRepository:
    """Repository for names/nicknames of users (global, keyed by user id)."""

    # SQLite limits the number of bound variables, so IN (...) queries are chunked
    _CHUNK_SIZE = 500

    def __init__(self, db_connection: DatabaseConnection):
        """
        Initialize user alias repository.

        Args:
            db_connection: Database connection manager
        """
        self.db_connection = db_connection

    @staticmethod
    def _decode(value: Optional[str]) -> List[str]:
        """Decode the JSON list stored in the aliases column."""
        if not value:
            return []
        try:
            data = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
        if not isinstance(data, list):
            return []
        return [str(a) for a in data if str(a).strip()]

    async def get(self, user_id: int) -> List[str]:
        """Return aliases of the user (empty list if none)."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT aliases FROM user_aliases WHERE user_id = ?",
            (user_id,)
        )
        row = await cursor.fetchone()
        return self._decode(row['aliases']) if row else []

    async def get_many(self, user_ids: Iterable[int]) -> Dict[int, List[str]]:
        """Return {user_id: aliases} for the given users that have aliases."""
        ids = list(set(user_ids))
        result: Dict[int, List[str]] = {}
        if not ids:
            return result
        conn = await self.db_connection.get_connection()
        for i in range(0, len(ids), self._CHUNK_SIZE):
            chunk = ids[i:i + self._CHUNK_SIZE]
            placeholders = ",".join("?" * len(chunk))
            cursor = await conn.execute(
                f"SELECT user_id, aliases FROM user_aliases WHERE user_id IN ({placeholders})",
                chunk
            )
            for row in await cursor.fetchall():
                aliases = self._decode(row['aliases'])
                if aliases:
                    result[row['user_id']] = aliases
        return result

    async def set(self, user_id: int, aliases: List[str], username: Optional[str] = None) -> None:
        """
        Save the full list of aliases for the user (overwrites the previous list).

        An empty list removes the record.

        Args:
            user_id: Telegram user id
            aliases: Names/nicknames used for the user in chats
            username: Display name at the time of saving (used to resolve @username later)
        """
        if not aliases:
            await self.delete(user_id)
            return
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                """
                INSERT INTO user_aliases (user_id, aliases, username, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    aliases = excluded.aliases,
                    username = COALESCE(excluded.username, user_aliases.username),
                    updated_at = excluded.updated_at
                """,
                (user_id, json.dumps(aliases, ensure_ascii=False), username, datetime.now())
            )
            await conn.commit()
            logger.debug(f"User aliases set: user_id={user_id}, count={len(aliases)}")
        except Exception as e:
            logger.error(f"Failed to set user aliases: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def get_all(self) -> List[dict]:
        """Return all aliases as [{'user_id', 'aliases', 'username'}], ordered by username."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT user_id, aliases, username FROM user_aliases "
            "ORDER BY LOWER(COALESCE(username, '')), user_id"
        )
        return [
            {"user_id": r["user_id"], "aliases": self._decode(r["aliases"]), "username": r["username"]}
            for r in await cursor.fetchall()
        ]

    async def delete(self, user_id: int) -> None:
        """Remove all aliases of the user."""
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute("DELETE FROM user_aliases WHERE user_id = ?", (user_id,))
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to delete user aliases: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def find_user(self, username: str) -> Optional[Tuple[int, str]]:
        """
        Resolve a username to (user_id, display name).

        Looks at the latest saved message first (stored names may be with or
        without a leading '@'), then at usernames saved with aliases and genders.

        Args:
            username: Username with or without leading '@'

        Returns:
            (user_id, display name) or None if the user is unknown
        """
        bare = username.lstrip("@").lower()
        if not bare:
            return None
        names = ("@" + bare, bare)
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT user_id, username FROM messages WHERE LOWER(username) IN (?, ?) "
            "ORDER BY timestamp DESC LIMIT 1",
            names
        )
        row = await cursor.fetchone()
        if row:
            return row['user_id'], row['username']
        for table in ("user_aliases", "user_genders"):
            cursor = await conn.execute(
                f"SELECT user_id, username FROM {table} WHERE LOWER(username) IN (?, ?) "
                "ORDER BY updated_at DESC LIMIT 1",
                names
            )
            row = await cursor.fetchone()
            if row and row['username']:
                return row['user_id'], row['username']
        return None


class GroupSettingsRepository:
    """
    Per-group overrides of runtime settings.

    One row per (chat_id, setting key). A missing row means the group uses
    the global value of the setting.
    """

    def __init__(self, db_connection: DatabaseConnection):
        self.db_connection = db_connection

    async def get_all(self) -> List[Tuple[int, str, str]]:
        """All saved overrides as (chat_id, key, value)."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT chat_id, key, value FROM group_settings ORDER BY chat_id, key"
        )
        rows = await cursor.fetchall()
        return [(row['chat_id'], row['key'], row['value']) for row in rows]

    async def set(self, chat_id: int, key: str, value: str) -> None:
        """Save one override."""
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                """
                INSERT INTO group_settings (chat_id, key, value, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id, key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (chat_id, key, value, datetime.now())
            )
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to save group setting: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def delete(self, chat_id: int, key: str) -> None:
        """Remove one override (the group goes back to the global value)."""
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                "DELETE FROM group_settings WHERE chat_id = ? AND key = ?", (chat_id, key)
            )
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to delete group setting: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def delete_chat(self, chat_id: int) -> int:
        """Remove all overrides of a group. Returns the number of removed rows."""
        conn = await self.db_connection.get_connection()
        try:
            cursor = await conn.execute("DELETE FROM group_settings WHERE chat_id = ?", (chat_id,))
            await conn.commit()
            return cursor.rowcount
        except Exception as e:
            logger.error(f"Failed to delete group settings: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def move_chat(self, old_chat_id: int, new_chat_id: int) -> int:
        """
        Move overrides to a new chat id (group -> supergroup migration).

        Values already saved for the new id win. Returns the number of moved rows.
        """
        conn = await self.db_connection.get_connection()
        try:
            cursor = await conn.execute(
                "UPDATE OR IGNORE group_settings SET chat_id = ? WHERE chat_id = ?",
                (new_chat_id, old_chat_id)
            )
            moved = cursor.rowcount
            await conn.execute("DELETE FROM group_settings WHERE chat_id = ?", (old_chat_id,))
            await conn.commit()
            return moved
        except Exception as e:
            logger.error(
                f"Failed to move group settings {old_chat_id} -> {new_chat_id}: {e}",
                exc_info=True
            )
            await conn.rollback()
            raise
