"""Key-value data of plugins (table plugin_data)."""
import logging
from datetime import datetime
from typing import Optional

from database.connection import DatabaseConnection


logger = logging.getLogger(__name__)


class PluginDataRepository:
    """One row per (plugin, scope id, key); scope id is a user or chat id."""

    def __init__(self, db_connection: DatabaseConnection):
        self.db_connection = db_connection

    async def get(self, plugin: str, scope_id: int, key: str) -> Optional[str]:
        conn = await self.db_connection.get_connection()
        cursor = await conn.execute(
            "SELECT value FROM plugin_data WHERE plugin = ? AND scope_id = ? AND key = ?",
            (plugin, scope_id, key),
        )
        row = await cursor.fetchone()
        return row["value"] if row else None

    async def set(self, plugin: str, scope_id: int, key: str, value: str) -> None:
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                """
                INSERT INTO plugin_data (plugin, scope_id, key, value, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(plugin, scope_id, key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (plugin, scope_id, key, value, datetime.now()),
            )
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to save plugin data: {e}", exc_info=True)
            await conn.rollback()
            raise

    async def delete(self, plugin: str, scope_id: int, key: str) -> None:
        conn = await self.db_connection.get_connection()
        try:
            await conn.execute(
                "DELETE FROM plugin_data WHERE plugin = ? AND scope_id = ? AND key = ?",
                (plugin, scope_id, key),
            )
            await conn.commit()
        except Exception as e:
            logger.error(f"Failed to delete plugin data: {e}", exc_info=True)
            await conn.rollback()
            raise
