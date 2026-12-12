"""
Repository of group chat summaries ("chat memory").

The summary covers the chat messages with ``messages.id <= until_id``;
the answers see the messages after it, newer ones are folded in lazily
when someone asks the bot a question.
The rows are removed together with the chat's messages (see
MessageRepository: clear_all, delete_by_chat_id, delete_older_than,
move_to_chat).
"""
import logging
from datetime import datetime
from typing import List, Optional

from database.connection import DatabaseConnection
from database.models import MessageModel, SummaryModel


logger = logging.getLogger(__name__)

_MESSAGE_COLUMNS = (
    "id, message_id, chat_id, user_id, username, text, timestamp, reactions, reply_to_message_id"
)


def _dt(value) -> Optional[datetime]:
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


class ChatSummaryRepository:
    """Summaries of group chats and the message ranges they are built from."""

    def __init__(self, db_connection: DatabaseConnection):
        self.db_connection = db_connection

    async def get(self, chat_id: int) -> Optional[SummaryModel]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT summary, until_id, updated_at FROM chat_summaries WHERE chat_id = ?", (chat_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return SummaryModel(summary=row["summary"], until_id=row["until_id"],
                            updated_at=_dt(row["updated_at"]))

    async def save(self, chat_id: int, summary: str, until_id: int) -> None:
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                """
                INSERT INTO chat_summaries (chat_id, summary, until_id, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    summary = excluded.summary,
                    until_id = excluded.until_id,
                    updated_at = excluded.updated_at
                """,
                (chat_id, summary, until_id, datetime.now()),
            )
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to save chat summary: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def delete(self, chat_id: int) -> None:
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute("DELETE FROM chat_summaries WHERE chat_id = ?", (chat_id,))
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to delete chat summary: {e}", exc_info=True)
            await conn.rollback()
            raise

    # ------------------------------------------------------------------ #
    # Messages to fold                                                   #
    # ------------------------------------------------------------------ #

    async def count_after(self, chat_id: int, after_id: int) -> int:
        """Messages of the chat with ``id > after_id``."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE chat_id = ? AND id > ?",
            (chat_id, after_id),
        )
        row = await cursor.fetchone()
        return row["n"]

    async def messages_after(self, chat_id: int, after_id: int, limit: int) -> List[MessageModel]:
        """The newest ``limit`` messages with ``id > after_id``, oldest first."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE chat_id = ? AND id > ? "
            "ORDER BY id DESC LIMIT ?",
            (chat_id, after_id, limit),
        )
        rows = await cursor.fetchall()
        return [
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
            for row in reversed(rows)
        ]
