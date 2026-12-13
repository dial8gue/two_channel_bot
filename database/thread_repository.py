"""
Repositories of threads: dialogs with the LLM in topics of private chats.
"""
import logging
from datetime import datetime
from typing import Dict, List, Optional

from database.connection import DatabaseConnection
from database.models import SummaryModel, ThreadMessageModel, ThreadModel, ThreadUserModel


logger = logging.getLogger(__name__)


def _dt(value) -> Optional[datetime]:
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _ids_to_db(message_ids: List[int]) -> str:
    # Commas on both ends make "message is in the list" a simple LIKE
    return "," + ",".join(str(i) for i in message_ids) + "," if message_ids else ""


def _ids_from_db(raw: str) -> List[int]:
    return [int(item) for item in (raw or "").split(",") if item.strip().lstrip("-").isdigit()]


class ThreadRepository:
    """Threads and their messages."""

    def __init__(self, db_connection: DatabaseConnection):
        self.db_connection = db_connection

    async def _execute(self, sql: str, params: tuple = ()) -> int:
        conn = await self.db_connection.get_connection()
        try:
            cursor = await conn.execute(sql, params)
            await conn.commit()
            return cursor.rowcount
        except Exception as e:
            logger.error(f"Thread repository write failed: {e}", exc_info=True)
            await conn.rollback()
            raise

    @staticmethod
    def _thread(row) -> ThreadModel:
        keys = row.keys()
        return ThreadModel(
            chat_id=row["chat_id"],
            thread_id=row["thread_id"],
            user_id=row["user_id"],
            title=row["title"],
            title_is_implicit=bool(row["title_is_implicit"]),
            auto_titled=bool(row["auto_titled"]),
            created_at=_dt(row["created_at"]),
            last_activity_at=_dt(row["last_activity_at"]),
            message_count=row["message_count"] if "message_count" in keys else 0,
        )

    # ------------------------------------------------------------------ #
    # Threads                                                            #
    # ------------------------------------------------------------------ #

    async def get(self, chat_id: int, thread_id: int) -> Optional[ThreadModel]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT * FROM threads WHERE chat_id = ? AND thread_id = ?", (chat_id, thread_id)
        )
        row = await cursor.fetchone()
        return self._thread(row) if row else None

    async def upsert(
        self,
        chat_id: int,
        thread_id: int,
        user_id: int,
        title: Optional[str] = None,
        title_is_implicit: Optional[bool] = None,
    ) -> None:
        """Register a thread; a known one keeps its data unless new values are given."""
        now = datetime.now()
        await self._execute(
            """
            INSERT INTO threads (chat_id, thread_id, user_id, title, title_is_implicit,
                                 auto_titled, created_at, last_activity_at)
            VALUES (?, ?, ?, ?, ?, 0, ?, ?)
            ON CONFLICT(chat_id, thread_id) DO UPDATE SET
                title = COALESCE(excluded.title, threads.title),
                title_is_implicit = CASE WHEN ? IS NULL THEN threads.title_is_implicit
                                         ELSE excluded.title_is_implicit END
            """,
            (chat_id, thread_id, user_id, title, int(bool(title_is_implicit)), now, now,
             title_is_implicit),
        )

    async def touch(self, chat_id: int, thread_id: int) -> None:
        await self._execute(
            "UPDATE threads SET last_activity_at = ? WHERE chat_id = ? AND thread_id = ?",
            (datetime.now(), chat_id, thread_id),
        )

    async def set_title(self, chat_id: int, thread_id: int, title: str, auto: bool = False) -> None:
        await self._execute(
            """
            UPDATE threads SET title = ?, title_is_implicit = 0,
                               auto_titled = CASE WHEN ? THEN 1 ELSE auto_titled END
            WHERE chat_id = ? AND thread_id = ?
            """,
            (title, int(auto), chat_id, thread_id),
        )

    async def list_for_user(self, user_id: int) -> List[ThreadModel]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            """
            SELECT t.*, (SELECT COUNT(*) FROM thread_messages m
                         WHERE m.chat_id = t.chat_id AND m.thread_id = t.thread_id) AS message_count
            FROM threads t WHERE t.user_id = ?
            ORDER BY t.last_activity_at DESC
            """,
            (user_id,),
        )
        return [self._thread(row) for row in await cursor.fetchall()]

    async def delete(self, chat_id: int, thread_id: int) -> None:
        """Forget a thread and its history."""
        conn = await self.db_connection.get_connection()
        try:
            for table in ("thread_messages", "thread_summaries", "threads"):
                await conn.execute(
                    f"DELETE FROM {table} WHERE chat_id = ? AND thread_id = ?", (chat_id, thread_id)
                )
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to delete thread: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def delete_for_user(self, user_id: int) -> int:
        """Forget all threads of a user (private chat id = user id). Returns their number."""
        conn = await self.db_connection.get_connection()
        try:
            for table in ("thread_messages", "thread_summaries"):
                await conn.execute(
                    f"DELETE FROM {table} WHERE chat_id IN "
                    "(SELECT chat_id FROM threads WHERE user_id = ?) OR chat_id = ?",
                    (user_id, user_id),
                )
            cursor = await conn.execute("DELETE FROM threads WHERE user_id = ?", (user_id,))
            await conn.commit()
            return cursor.rowcount
        except Exception as e:
            logger.error(f"Failed to delete threads of user {user_id}: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def delete_inactive(self, before: datetime) -> int:
        """Forget threads without activity since ``before``. Returns their number."""
        conn = await self.db_connection.get_connection()
        try:
            for table in ("thread_messages", "thread_summaries"):
                await conn.execute(
                    f"""
                    DELETE FROM {table} WHERE EXISTS (
                        SELECT 1 FROM threads t
                        WHERE t.chat_id = {table}.chat_id
                          AND t.thread_id = {table}.thread_id
                          AND t.last_activity_at < ?)
                    """,
                    (before,),
                )
            cursor = await conn.execute("DELETE FROM threads WHERE last_activity_at < ?", (before,))
            await conn.commit()
            return cursor.rowcount
        except Exception as e:
            logger.error(f"Failed to delete inactive threads: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def stats(self) -> Dict[str, int]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT COUNT(*) AS threads, COUNT(DISTINCT user_id) AS users FROM threads"
        )
        row = await cursor.fetchone()
        cursor = await conn.execute("SELECT COUNT(*) AS messages FROM thread_messages")
        messages = await cursor.fetchone()
        return {"threads": row["threads"], "users": row["users"], "messages": messages["messages"]}

    # ------------------------------------------------------------------ #
    # Messages                                                           #
    # ------------------------------------------------------------------ #

    async def add_message(
        self, chat_id: int, thread_id: int, role: str, content: str, message_ids: List[int]
    ) -> None:
        await self._execute(
            """
            INSERT INTO thread_messages (chat_id, thread_id, role, content, message_ids, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (chat_id, thread_id, role, content, _ids_to_db(message_ids), datetime.now()),
        )

    async def last_messages(self, chat_id: int, thread_id: int, limit: int,
                            after_id: int = 0) -> List[ThreadMessageModel]:
        """The last ``limit`` messages of a thread (only with id > ``after_id``), oldest first."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            """
            SELECT id, role, content, message_ids, created_at FROM thread_messages
            WHERE chat_id = ? AND thread_id = ? AND id > ?
            ORDER BY id DESC LIMIT ?
            """,
            (chat_id, thread_id, after_id, limit),
        )
        rows = await cursor.fetchall()
        return [
            ThreadMessageModel(
                id=row["id"], role=row["role"], content=row["content"],
                message_ids=_ids_from_db(row["message_ids"]), created_at=_dt(row["created_at"]),
            )
            for row in reversed(rows)
        ]

    async def find_by_message_id(
        self, chat_id: int, thread_id: int, message_id: int
    ) -> Optional[ThreadMessageModel]:
        """The history entry that contains the Telegram message ``message_id``."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            """
            SELECT id, role, content, message_ids, created_at FROM thread_messages
            WHERE chat_id = ? AND thread_id = ? AND message_ids LIKE ?
            ORDER BY id DESC LIMIT 1
            """,
            (chat_id, thread_id, f"%,{int(message_id)},%"),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return ThreadMessageModel(
            id=row["id"], role=row["role"], content=row["content"],
            message_ids=_ids_from_db(row["message_ids"]), created_at=_dt(row["created_at"]),
        )

    async def messages_around(
        self, chat_id: int, thread_id: int, entry_id: int, before: int, after: int
    ) -> List[ThreadMessageModel]:
        """The entry with ``before`` messages before it and ``after`` after it, oldest first."""
        conn = await self.db_connection.get_connection()
        columns = "id, role, content, message_ids, created_at"
        cursor = await conn.execute(
            f"SELECT {columns} FROM thread_messages WHERE chat_id = ? AND thread_id = ? AND id < ? "
            "ORDER BY id DESC LIMIT ?",
            (chat_id, thread_id, entry_id, before),
        )
        rows = list(reversed(await cursor.fetchall()))
        cursor = await conn.execute(
            f"SELECT {columns} FROM thread_messages WHERE chat_id = ? AND thread_id = ? AND id >= ? "
            "ORDER BY id ASC LIMIT ?",
            (chat_id, thread_id, entry_id, after + 1),
        )
        rows += await cursor.fetchall()
        return [
            ThreadMessageModel(
                id=row["id"], role=row["role"], content=row["content"],
                message_ids=_ids_from_db(row["message_ids"]), created_at=_dt(row["created_at"]),
            )
            for row in rows
        ]

    async def count_after(self, chat_id: int, thread_id: int, after_id: int) -> int:
        """Number of messages of a thread with id > ``after_id``."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT COUNT(*) AS n FROM thread_messages WHERE chat_id = ? AND thread_id = ? AND id > ?",
            (chat_id, thread_id, after_id),
        )
        row = await cursor.fetchone()
        return row["n"]

    async def clear_messages(self, chat_id: int, thread_id: int) -> int:
        """Forget the history (and its summary) of a thread but keep the thread."""
        await self._execute(
            "DELETE FROM thread_summaries WHERE chat_id = ? AND thread_id = ?", (chat_id, thread_id)
        )
        return await self._execute(
            "DELETE FROM thread_messages WHERE chat_id = ? AND thread_id = ?", (chat_id, thread_id)
        )

    # ------------------------------------------------------------------ #
    # Summaries                                                          #
    # ------------------------------------------------------------------ #

    async def get_summary(self, chat_id: int, thread_id: int) -> Optional[SummaryModel]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT summary, until_id, updated_at FROM thread_summaries "
            "WHERE chat_id = ? AND thread_id = ?",
            (chat_id, thread_id),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return SummaryModel(summary=row["summary"], until_id=row["until_id"],
                            updated_at=_dt(row["updated_at"]))

    async def save_summary(self, chat_id: int, thread_id: int, summary: str, until_id: int) -> bool:
        """
        Store the summary of a thread. Skipped (False) when the thread was
        forgotten meanwhile, so a late summary does not outlive its thread.
        """
        changed = await self._execute(
            """
            INSERT INTO thread_summaries (chat_id, thread_id, summary, until_id, updated_at)
            SELECT ?, ?, ?, ?, ? WHERE EXISTS (
                SELECT 1 FROM threads WHERE chat_id = ? AND thread_id = ?)
            ON CONFLICT(chat_id, thread_id) DO UPDATE SET
                summary = excluded.summary,
                until_id = excluded.until_id,
                updated_at = excluded.updated_at
            """,
            (chat_id, thread_id, summary, until_id, datetime.now(), chat_id, thread_id),
        )
        return changed > 0


class ThreadUserRepository:
    """Access list and daily usage of thread users."""

    def __init__(self, db_connection: DatabaseConnection):
        self.db_connection = db_connection

    async def _execute(self, sql: str, params: tuple = ()) -> int:
        conn = await self.db_connection.get_connection()
        try:
            cursor = await conn.execute(sql, params)
            await conn.commit()
            return cursor.rowcount
        except Exception as e:
            logger.error(f"Thread user repository write failed: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def get(self, user_id: int) -> Optional[ThreadUserModel]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute("SELECT * FROM thread_users WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
        if row is None:
            return None
        return ThreadUserModel(
            user_id=row["user_id"], status=row["status"], name=row["name"],
            updated_at=_dt(row["updated_at"]),
        )

    async def get_all(self) -> List[ThreadUserModel]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute("SELECT * FROM thread_users ORDER BY updated_at DESC")
        return [
            ThreadUserModel(
                user_id=row["user_id"], status=row["status"], name=row["name"],
                updated_at=_dt(row["updated_at"]),
            )
            for row in await cursor.fetchall()
        ]

    async def set_status(self, user_id: int, status: str, name: Optional[str] = None) -> None:
        await self._execute(
            """
            INSERT INTO thread_users (user_id, status, name, updated_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                status = excluded.status,
                name = COALESCE(excluded.name, thread_users.name),
                updated_at = excluded.updated_at
            """,
            (user_id, status, name, datetime.now()),
        )

    async def delete(self, user_id: int) -> None:
        await self._execute("DELETE FROM thread_users WHERE user_id = ?", (user_id,))

    async def directory(self, day: str, user_id: Optional[int] = None) -> List[Dict]:
        """
        Everyone known to threads in one query: users with a status, owners of
        topics and everyone who wrote to the bot in a private chat (private_users).

        Rows carry the status, both known names, the number of topics, the usage
        of ``day`` and the last activity; waiting users first, then the most
        recently active. ``user_id`` limits the result to one user.
        """
        where = "WHERE k.user_id = ?" if user_id is not None else ""
        params = (day, user_id) if user_id is not None else (day,)
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            f"""
            WITH known AS (
                SELECT user_id FROM thread_users
                UNION SELECT user_id FROM threads
                UNION SELECT user_id FROM private_users
            ),
            owned AS (
                SELECT user_id, COUNT(*) AS threads, MAX(last_activity_at) AS last_thread
                FROM threads GROUP BY user_id
            )
            SELECT k.user_id, u.status, u.name AS list_name, p.name AS chat_name, p.username,
                   COALESCE(o.threads, 0) AS threads,
                   COALESCE(g.requests, 0) AS requests_today,
                   COALESCE(g.tokens, 0) AS tokens_today,
                   NULLIF(MAX(COALESCE(o.last_thread, ''), COALESCE(p.last_seen, ''),
                              COALESCE(u.updated_at, '')), '') AS last_activity
            FROM known k
            LEFT JOIN thread_users u ON u.user_id = k.user_id
            LEFT JOIN private_users p ON p.user_id = k.user_id
            LEFT JOIN owned o ON o.user_id = k.user_id
            LEFT JOIN thread_usage g ON g.user_id = k.user_id AND g.day = ?
            {where}
            ORDER BY CASE WHEN u.status = 'pending' THEN 0 ELSE 1 END,
                     last_activity IS NULL, last_activity DESC, k.user_id
            """,
            params,
        )
        return [
            {
                "user_id": row["user_id"], "status": row["status"],
                "list_name": row["list_name"], "chat_name": row["chat_name"],
                "username": row["username"], "threads": row["threads"],
                "requests_today": row["requests_today"], "tokens_today": row["tokens_today"],
                "last_activity": _dt(row["last_activity"]),
            }
            for row in await cursor.fetchall()
        ]

    async def find_by_username(self, username: str) -> Optional[int]:
        """Id of the private chat user with this @username (case-insensitive)."""
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT user_id FROM private_users WHERE lower(username) = lower(?) "
            "ORDER BY last_seen DESC LIMIT 1",
            (username,),
        )
        row = await cursor.fetchone()
        return row["user_id"] if row else None

    async def get_usage(self, user_id: int, day: str) -> Dict[str, int]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT requests, tokens FROM thread_usage WHERE user_id = ? AND day = ?", (user_id, day)
        )
        row = await cursor.fetchone()
        return {"requests": row["requests"], "tokens": row["tokens"]} if row else {"requests": 0, "tokens": 0}

    async def add_usage(self, user_id: int, day: str, requests: int, tokens: int) -> None:
        await self._execute(
            """
            INSERT INTO thread_usage (user_id, day, requests, tokens) VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, day) DO UPDATE SET
                requests = thread_usage.requests + excluded.requests,
                tokens = thread_usage.tokens + excluded.tokens
            """,
            (user_id, day, requests, tokens),
        )

    async def usage_for_day(self, day: str) -> Dict[str, int]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT COALESCE(SUM(requests), 0) AS requests, COALESCE(SUM(tokens), 0) AS tokens "
            "FROM thread_usage WHERE day = ?",
            (day,),
        )
        row = await cursor.fetchone()
        return {"requests": row["requests"], "tokens": row["tokens"]}

    async def delete_usage_before(self, day: str) -> None:
        await self._execute("DELETE FROM thread_usage WHERE day < ?", (day,))
