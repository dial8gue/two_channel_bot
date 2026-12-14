"""
Repository of the initiative schedule (the bot's own messages in groups)
and the chat-activity queries it needs.

Schedule times are stored as UTC ISO strings. ``messages.timestamp`` is
naive local time (see MessageRepository), so activity queries convert.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from database.connection import DatabaseConnection
from database.models import InitiativeLogModel, InitiativeStateModel


logger = logging.getLogger(__name__)

_COLUMNS = ("chat_id, next_at, since, last_post_at, day, day_count, last_result, last_run_at, "
            "next_reaction_at, reaction_count")


def _to_text(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat()


def _from_text(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _local_naive(value: datetime) -> str:
    """Aware time as the naive local text of messages.timestamp."""
    return value.astimezone().replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")


def _from_local(value) -> Optional[datetime]:
    """messages.timestamp (naive local) as an aware UTC time."""
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc)


def _row(row) -> InitiativeStateModel:
    return InitiativeStateModel(
        chat_id=row["chat_id"],
        next_at=_from_text(row["next_at"]),
        since=_from_text(row["since"]),
        last_post_at=_from_text(row["last_post_at"]),
        day=row["day"] or "",
        day_count=row["day_count"] or 0,
        last_result=row["last_result"] or "",
        last_run_at=_from_text(row["last_run_at"]),
        next_reaction_at=_from_text(row["next_reaction_at"]),
        reaction_count=row["reaction_count"] or 0,
    )


class InitiativeRepository:
    """Schedule rows of groups and activity of their chats."""

    def __init__(self, db_connection: DatabaseConnection):
        self.db_connection = db_connection

    async def get_all(self) -> List[InitiativeStateModel]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(f"SELECT {_COLUMNS} FROM initiative_state")
        return [_row(row) for row in await cursor.fetchall()]

    async def save(self, state: InitiativeStateModel) -> None:
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                f"""
                INSERT INTO initiative_state ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    next_at = excluded.next_at,
                    since = excluded.since,
                    last_post_at = excluded.last_post_at,
                    day = excluded.day,
                    day_count = excluded.day_count,
                    last_result = excluded.last_result,
                    last_run_at = excluded.last_run_at,
                    next_reaction_at = excluded.next_reaction_at,
                    reaction_count = excluded.reaction_count
                """,
                (
                    state.chat_id, _to_text(state.next_at), _to_text(state.since),
                    _to_text(state.last_post_at), state.day, state.day_count,
                    state.last_result, _to_text(state.last_run_at),
                    _to_text(state.next_reaction_at), state.reaction_count,
                ),
            )
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to save initiative state: {e}", exc_info=True)
            await conn.rollback()
            raise

    # ------------------------------------------------------------------ #
    # History of attempts                                                #
    # ------------------------------------------------------------------ #

    # Rows kept in initiative_log (all groups together)
    LOG_LIMIT = 1000

    async def add_log(self, entry: InitiativeLogModel) -> None:
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                "INSERT INTO initiative_log (chat_id, created_at, result, requested, score, "
                "reason, text, reply_to, message_id, forced) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (entry.chat_id, _to_text(entry.created_at), entry.result, entry.requested,
                 entry.score, entry.reason, entry.text, entry.reply_to, entry.message_id,
                 int(entry.forced)),
            )
            await conn.execute(
                "DELETE FROM initiative_log WHERE id <= "
                "(SELECT MAX(id) FROM initiative_log) - ?",
                (self.LOG_LIMIT,),
            )
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to save the initiative log: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def recent_log(self, chat_id: Optional[int] = None,
                         limit: int = 10) -> List[InitiativeLogModel]:
        """Newest attempts first, of one group or of all groups."""
        conn = await self.db_connection.get_connection()
        query = ("SELECT id, chat_id, created_at, result, requested, score, reason, text, "
                 "reply_to, message_id, forced FROM initiative_log")
        params: list = []
        if chat_id is not None:
            query += " WHERE chat_id = ?"
            params.append(chat_id)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        cursor = await conn.execute(query, params)
        return [
            InitiativeLogModel(
                id=row["id"], chat_id=row["chat_id"], created_at=_from_text(row["created_at"]),
                result=row["result"], requested=row["requested"] or "", score=row["score"],
                reason=row["reason"] or "", text=row["text"] or "", reply_to=row["reply_to"],
                message_id=row["message_id"], forced=bool(row["forced"]),
            )
            for row in await cursor.fetchall()
        ]

    async def messages_info(self, chat_id: int, message_ids) -> Dict[int, Dict[str, Any]]:
        """
        {message_id: {"user_id", "username", "text", "reactions", "replies"}} of saved
        messages of the chat; "replies" = how many messages answer it.
        """
        ids = sorted({int(i) for i in message_ids if i is not None})
        if not ids:
            return {}
        conn = await self.db_connection.get_connection()
        marks = ",".join("?" * len(ids))
        cursor = await conn.execute(
            f"SELECT message_id, user_id, username, text, reactions FROM messages "
            f"WHERE chat_id = ? AND message_id IN ({marks})",
            (chat_id, *ids),
        )
        result: Dict[int, Dict[str, Any]] = {}
        for row in await cursor.fetchall():
            try:
                reactions = json.loads(row["reactions"]) if row["reactions"] else {}
            except ValueError:
                reactions = {}
            result[row["message_id"]] = {
                "user_id": row["user_id"], "username": row["username"], "text": row["text"],
                "reactions": reactions if isinstance(reactions, dict) else {}, "replies": 0,
            }
        cursor = await conn.execute(
            f"SELECT reply_to_message_id AS id, COUNT(*) AS n FROM messages "
            f"WHERE chat_id = ? AND reply_to_message_id IN ({marks}) GROUP BY reply_to_message_id",
            (chat_id, *ids),
        )
        for row in await cursor.fetchall():
            if row["id"] in result:
                result[row["id"]]["replies"] = row["n"]
        return result

    # ------------------------------------------------------------------ #
    # Chat activity                                                      #
    # ------------------------------------------------------------------ #

    async def last_message_at(self, chat_id: int, user_id: int) -> Optional[datetime]:
        """Time of the last saved message of ``user_id`` (the bot) in the chat."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT MAX(timestamp) AS ts FROM messages WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        row = await cursor.fetchone()
        return _from_local(row["ts"]) if row else None

    async def last_other_message_at(self, chat_id: int, user_id: Optional[int]) -> Optional[datetime]:
        """Time of the last message written by someone other than ``user_id``."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT MAX(timestamp) AS ts FROM messages WHERE chat_id = ? AND user_id != ?",
            (chat_id, user_id if user_id is not None else 0),
        )
        row = await cursor.fetchone()
        return _from_local(row["ts"]) if row else None

    async def count_others_after(self, chat_id: int, user_id: Optional[int],
                                 after: Optional[datetime]) -> int:
        """Messages of people other than ``user_id`` after ``after`` (all when None)."""
        conn = await self.db_connection.get_connection()
        query = "SELECT COUNT(*) AS n FROM messages WHERE chat_id = ? AND user_id != ?"
        params: list = [chat_id, user_id if user_id is not None else 0]
        if after is not None:
            query += " AND timestamp > ?"
            params.append(_local_naive(after))
        cursor = await conn.execute(query, params)
        row = await cursor.fetchone()
        return row["n"] if row else 0
