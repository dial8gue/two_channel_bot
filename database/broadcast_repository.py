"""
Repositories of broadcasts: private chat users (recipients) and the
history of sent announcements with their delivery to every chat.
"""
import logging
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

from database.connection import DatabaseConnection
from database.models import BroadcastDeliveryModel, BroadcastModel, PrivateUserModel


logger = logging.getLogger(__name__)


def _dt(value) -> Optional[datetime]:
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def ids_to_db(message_ids: Iterable[int]) -> str:
    return ",".join(str(int(i)) for i in message_ids)


def ids_from_db(raw: Optional[str]) -> List[int]:
    return [int(item) for item in (raw or "").split(",") if item.strip().lstrip("-").isdigit()]


class _Repository:
    def __init__(self, db_connection: DatabaseConnection):
        self.db_connection = db_connection

    async def _execute(self, sql: str, params: tuple = ()) -> int:
        conn = await self.db_connection.get_connection()
        try:
            cursor = await conn.execute(sql, params)
            await conn.commit()
            return cursor.rowcount
        except Exception as e:
            logger.error(f"Broadcast repository write failed: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def _fetchall(self, sql: str, params: tuple = ()):
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(sql, params)
        return await cursor.fetchall()


class PrivateUserRepository(_Repository):
    """People who wrote to the bot in a private chat."""

    @staticmethod
    def _user(row) -> PrivateUserModel:
        return PrivateUserModel(
            user_id=row["user_id"], name=row["name"], username=row["username"],
            first_seen=_dt(row["first_seen"]), last_seen=_dt(row["last_seen"]),
            is_active=bool(row["is_active"]),
        )

    async def touch(self, user_id: int, name: Optional[str], username: Optional[str]) -> None:
        """Remember a message from the user: they can receive broadcasts again."""
        now = datetime.now()
        await self._execute(
            """
            INSERT INTO private_users (user_id, name, username, first_seen, last_seen, is_active)
            VALUES (?, ?, ?, ?, ?, 1)
            ON CONFLICT(user_id) DO UPDATE SET
                name = COALESCE(excluded.name, private_users.name),
                username = excluded.username,
                last_seen = excluded.last_seen,
                is_active = 1
            """,
            (user_id, name, username, now, now),
        )

    async def set_active(self, user_id: int, active: bool) -> None:
        await self._execute(
            "UPDATE private_users SET is_active = ? WHERE user_id = ?", (int(active), user_id)
        )

    async def get_all(self) -> List[PrivateUserModel]:
        rows = await self._fetchall("SELECT * FROM private_users ORDER BY last_seen DESC")
        return [self._user(row) for row in rows]


class BroadcastRepository(_Repository):
    """Broadcasts and their deliveries."""

    @staticmethod
    def _broadcast(row) -> BroadcastModel:
        return BroadcastModel(
            id=row["id"], created_at=_dt(row["created_at"]), kind=row["kind"],
            audience=row["audience"], status=row["status"],
            source_chat_id=row["source_chat_id"],
            source_message_ids=ids_from_db(row["source_message_ids"]),
            text=row["text"], preview=row["preview"] or "", content_type=row["content_type"],
            pin=bool(row["pin"]), total=row["total"], finished_at=_dt(row["finished_at"]),
        )

    @staticmethod
    def _delivery(row) -> BroadcastDeliveryModel:
        return BroadcastDeliveryModel(
            broadcast_id=row["broadcast_id"], chat_id=row["chat_id"], title=row["title"],
            target=row["target"], status=row["status"],
            message_ids=ids_from_db(row["message_ids"]), error=row["error"],
            pinned=bool(row["pinned"]),
        )

    async def create(self, broadcast: BroadcastModel, targets: List[Tuple[int, str, str]]) -> int:
        """Save a broadcast with all its deliveries queued; returns its id."""
        conn = await self.db_connection.get_connection()
        try:
            cursor = await conn.execute(
                """
                INSERT INTO broadcasts (created_at, kind, audience, status, source_chat_id,
                                        source_message_ids, text, preview, content_type, pin, total)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (broadcast.created_at, broadcast.kind, broadcast.audience, broadcast.status,
                 broadcast.source_chat_id, ids_to_db(broadcast.source_message_ids),
                 broadcast.text, broadcast.preview, broadcast.content_type,
                 int(broadcast.pin), len(targets)),
            )
            broadcast_id = cursor.lastrowid
            await conn.executemany(
                """
                INSERT INTO broadcast_deliveries (broadcast_id, chat_id, title, target, status)
                VALUES (?, ?, ?, ?, 'queued')
                """,
                [(broadcast_id, chat_id, title, target) for chat_id, title, target in targets],
            )
            await conn.commit()
            return broadcast_id
        except Exception as e:
            logger.error(f"Failed to save broadcast: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def get(self, broadcast_id: int) -> Optional[BroadcastModel]:
        rows = await self._fetchall("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,))
        return self._broadcast(rows[0]) if rows else None

    async def list_recent(self, limit: int) -> List[BroadcastModel]:
        rows = await self._fetchall("SELECT * FROM broadcasts ORDER BY id DESC LIMIT ?", (limit,))
        return [self._broadcast(row) for row in rows]

    async def set_status(self, broadcast_id: int, status: str, finished: bool = False) -> None:
        if finished:
            await self._execute(
                "UPDATE broadcasts SET status = ?, finished_at = ? WHERE id = ?",
                (status, datetime.now(), broadcast_id),
            )
        else:
            await self._execute("UPDATE broadcasts SET status = ? WHERE id = ?", (status, broadcast_id))

    async def interrupt_unfinished(self) -> int:
        """After a restart: broadcasts that were being sent stop for good."""
        await self._execute("UPDATE broadcasts SET status = 'done' WHERE status = 'deleting'")
        return await self._execute(
            "UPDATE broadcasts SET status = 'interrupted', finished_at = ? WHERE status = 'sending'",
            (datetime.now(),),
        )

    async def deliveries(self, broadcast_id: int) -> List[BroadcastDeliveryModel]:
        rows = await self._fetchall(
            "SELECT * FROM broadcast_deliveries WHERE broadcast_id = ? ORDER BY rowid",
            (broadcast_id,),
        )
        return [self._delivery(row) for row in rows]

    async def counts(self, broadcast_id: int) -> Dict[str, int]:
        rows = await self._fetchall(
            "SELECT status, COUNT(*) AS n FROM broadcast_deliveries WHERE broadcast_id = ? GROUP BY status",
            (broadcast_id,),
        )
        return {row["status"]: row["n"] for row in rows}

    async def update_delivery(
        self,
        broadcast_id: int,
        chat_id: int,
        status: str,
        message_ids: Optional[List[int]] = None,
        error: Optional[str] = None,
        pinned: Optional[bool] = None,
    ) -> None:
        await self._execute(
            """
            UPDATE broadcast_deliveries SET
                status = ?,
                message_ids = COALESCE(?, message_ids),
                error = ?,
                pinned = COALESCE(?, pinned)
            WHERE broadcast_id = ? AND chat_id = ?
            """,
            (status, ids_to_db(message_ids) if message_ids is not None else None, error,
             int(pinned) if pinned is not None else None, broadcast_id, chat_id),
        )
