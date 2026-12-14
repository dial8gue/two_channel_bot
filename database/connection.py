"""
Database connection management for SQLite.
"""
import aiosqlite
import logging
from pathlib import Path
from typing import Optional


logger = logging.getLogger(__name__)


class DatabaseConnection:
    """Manages SQLite database connection and initialization."""
    
    def __init__(self, db_path: str):
        """
        Initialize database connection manager.
        
        Args:
            db_path: Path to the SQLite database file
        """
        self.db_path = db_path
        self._connection: Optional[aiosqlite.Connection] = None
        
    async def init_db(self) -> None:
        """
        Initialize database by creating tables and indexes if they don't exist.
        """
        # Ensure directory exists
        db_dir = Path(self.db_path).parent
        db_dir.mkdir(parents=True, exist_ok=True)
        
        conn = await self.get_connection()
        
        try:
            # Create messages table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    username TEXT NOT NULL,
                    text TEXT NOT NULL,
                    timestamp DATETIME NOT NULL,
                    reactions TEXT,
                    reply_to_message_id INTEGER,
                    UNIQUE(message_id, chat_id)
                )
            """)
            
            # Create indexes for messages table
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_timestamp 
                ON messages(timestamp)
            """)
            
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_chat_id 
                ON messages(chat_id)
            """)
            
            # Create config table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS config (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            
            # Create cache table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    created_at DATETIME NOT NULL,
                    expires_at DATETIME NOT NULL
                )
            """)
            
            # Create index for cache expiration
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_cache_expires 
                ON cache(expires_at)
            """)
            
            # Create debounce table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS debounce (
                    operation TEXT PRIMARY KEY,
                    last_execution DATETIME NOT NULL
                )
            """)
            
            # Create groups table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS groups (
                    chat_id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL,
                    is_enabled INTEGER NOT NULL DEFAULT 1,
                    added_at DATETIME NOT NULL
                )
            """)
            
            # Create user genders table (global, keyed by Telegram user id)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS user_genders (
                    user_id INTEGER PRIMARY KEY,
                    gender TEXT NOT NULL CHECK (gender IN ('f', 'm')),
                    username TEXT,
                    updated_at DATETIME NOT NULL
                )
            """)
            
            # Create user aliases table: names/nicknames used for a user in chats
            # (global, keyed by Telegram user id; aliases stored as a JSON list)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS user_aliases (
                    user_id INTEGER PRIMARY KEY,
                    aliases TEXT NOT NULL,
                    username TEXT,
                    updated_at DATETIME NOT NULL
                )
            """)

            # Per-group overrides of runtime settings (missing key = global value)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS group_settings (
                    chat_id INTEGER NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at DATETIME NOT NULL,
                    PRIMARY KEY (chat_id, key)
                )
            """)

            # Small key-value data of plugins (e.g. a user's choice); scope_id is
            # a user or chat id
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS plugin_data (
                    plugin TEXT NOT NULL,
                    scope_id INTEGER NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at DATETIME NOT NULL,
                    PRIMARY KEY (plugin, scope_id, key)
                )
            """)

            # Groups waiting for the admin's approval (the bot was added by someone else)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS group_requests (
                    chat_id INTEGER PRIMARY KEY,
                    requested_by INTEGER,
                    requested_at DATETIME NOT NULL
                )
            """)

            # Threads: topics of private chats with the bot, each one is a dialog
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS threads (
                    chat_id INTEGER NOT NULL,
                    thread_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    title TEXT,
                    title_is_implicit INTEGER NOT NULL DEFAULT 0,
                    auto_titled INTEGER NOT NULL DEFAULT 0,
                    created_at DATETIME NOT NULL,
                    last_activity_at DATETIME NOT NULL,
                    PRIMARY KEY (chat_id, thread_id)
                )
            """)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS thread_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    thread_id INTEGER NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    message_ids TEXT NOT NULL DEFAULT '',
                    created_at DATETIME NOT NULL
                )
            """)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_thread_messages_thread
                ON thread_messages(chat_id, thread_id, id)
            """)
            # Topics of a user (thread users list and card)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_threads_user ON threads(user_id)
            """)
            # Summary of the older part of a thread; messages with id <= until_id
            # are folded into it (they stay in thread_messages for quotes)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS thread_summaries (
                    chat_id INTEGER NOT NULL,
                    thread_id INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    until_id INTEGER NOT NULL,
                    updated_at DATETIME NOT NULL,
                    PRIMARY KEY (chat_id, thread_id)
                )
            """)
            # Summary of the earlier messages of a group chat (messages.id <= until_id)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS chat_summaries (
                    chat_id INTEGER PRIMARY KEY,
                    summary TEXT NOT NULL,
                    until_id INTEGER NOT NULL,
                    updated_at DATETIME NOT NULL
                )
            """)
            # Initiative schedule of a group: next attempt, the bot's own posts
            # today and the result of the last attempt (times are UTC ISO strings)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS initiative_state (
                    chat_id INTEGER PRIMARY KEY,
                    next_at TEXT,
                    since TEXT,
                    last_post_at TEXT,
                    day TEXT NOT NULL DEFAULT '',
                    day_count INTEGER NOT NULL DEFAULT 0,
                    last_result TEXT NOT NULL DEFAULT '',
                    last_run_at TEXT
                )
            """)
            # Reactions have their own schedule on top of the messages (added later)
            cursor = await conn.execute("PRAGMA table_info(initiative_state)")
            columns = {row[1] for row in await cursor.fetchall()}
            if "next_reaction_at" not in columns:
                await conn.execute("ALTER TABLE initiative_state ADD COLUMN next_reaction_at TEXT")
            if "reaction_count" not in columns:
                await conn.execute(
                    "ALTER TABLE initiative_state ADD COLUMN reaction_count INTEGER NOT NULL DEFAULT 0"
                )
            # History of initiative attempts that reached the model (sent, silent,
            # failed); trimmed to the newest rows by InitiativeRepository
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS initiative_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    result TEXT NOT NULL,
                    requested TEXT NOT NULL DEFAULT '',
                    score REAL,
                    reason TEXT NOT NULL DEFAULT '',
                    text TEXT NOT NULL DEFAULT '',
                    reply_to INTEGER,
                    message_id INTEGER,
                    forced INTEGER NOT NULL DEFAULT 0
                )
            """)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_initiative_log_chat ON initiative_log(chat_id, id)
            """)
            # Who may talk to the bot in threads (status: allowed | blocked | pending)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS thread_users (
                    user_id INTEGER PRIMARY KEY,
                    status TEXT NOT NULL CHECK (status IN ('allowed', 'blocked', 'pending')),
                    name TEXT,
                    updated_at DATETIME NOT NULL
                )
            """)
            # Daily usage per user; kept apart from the history, so deleting a
            # thread does not reset the limits
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS thread_usage (
                    user_id INTEGER NOT NULL,
                    day TEXT NOT NULL,
                    requests INTEGER NOT NULL DEFAULT 0,
                    tokens INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, day)
                )
            """)

            # Everyone who wrote to the bot in a private chat (broadcast recipients)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS private_users (
                    user_id INTEGER PRIMARY KEY,
                    name TEXT,
                    username TEXT,
                    first_seen DATETIME NOT NULL,
                    last_seen DATETIME NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1
                )
            """)
            # Users known from threads before this table existed. Users allowed
            # in advance by id may have never written, so only those with
            # topics or an access request count
            await conn.execute("""
                INSERT OR IGNORE INTO private_users (user_id, name, first_seen, last_seen)
                SELECT t.user_id, u.name, MIN(t.created_at), MAX(t.last_activity_at)
                FROM threads t LEFT JOIN thread_users u ON u.user_id = t.user_id
                GROUP BY t.user_id
            """)
            await conn.execute("""
                INSERT OR IGNORE INTO private_users (user_id, name, first_seen, last_seen)
                SELECT user_id, name, updated_at, updated_at FROM thread_users
                WHERE status = 'pending'
            """)

            # Broadcasts (announcements) and their delivery to each chat
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS broadcasts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at DATETIME NOT NULL,
                    kind TEXT NOT NULL,
                    audience TEXT NOT NULL,
                    status TEXT NOT NULL,
                    source_chat_id INTEGER,
                    source_message_ids TEXT NOT NULL DEFAULT '',
                    text TEXT,
                    preview TEXT NOT NULL DEFAULT '',
                    content_type TEXT NOT NULL DEFAULT 'text',
                    pin INTEGER NOT NULL DEFAULT 0,
                    total INTEGER NOT NULL DEFAULT 0,
                    finished_at DATETIME
                )
            """)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS broadcast_deliveries (
                    broadcast_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    target TEXT NOT NULL,
                    status TEXT NOT NULL,
                    message_ids TEXT NOT NULL DEFAULT '',
                    error TEXT,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (broadcast_id, chat_id)
                )
            """)

            await conn.commit()
            logger.info(f"Database initialized successfully at {self.db_path}")
            
        except Exception as e:
            logger.error(f"Failed to initialize database: {e}")
            raise
    
    async def get_connection(self) -> aiosqlite.Connection:
        """
        Get or create database connection.
        
        Returns:
            Active database connection
        """
        if self._connection is None:
            self._connection = await aiosqlite.connect(self.db_path)
            # Enable foreign keys and set row factory
            await self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.row_factory = aiosqlite.Row
            
        return self._connection
    
    async def close(self) -> None:
        """Close database connection."""
        if self._connection:
            await self._connection.close()
            self._connection = None
            logger.info("Database connection closed")
