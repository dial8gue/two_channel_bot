"""
Data models for the Telegram analytics bot.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
import json


@dataclass
class MessageModel:
    """Model for storing Telegram messages."""
    message_id: int
    chat_id: int
    user_id: int
    username: str
    text: str
    timestamp: datetime
    reactions: dict = field(default_factory=dict)
    reply_to_message_id: Optional[int] = None
    id: Optional[int] = None
    
    def reactions_to_json(self) -> str:
        """Serialize reactions dict to JSON string."""
        return json.dumps(self.reactions, ensure_ascii=False)
    
    @staticmethod
    def reactions_from_json(json_str: Optional[str]) -> dict:
        """Deserialize reactions from JSON string to dict."""
        if not json_str:
            return {}
        try:
            return json.loads(json_str)
        except (json.JSONDecodeError, TypeError):
            return {}
    
    def to_dict(self) -> dict:
        """Convert model to dictionary."""
        return {
            'id': self.id,
            'message_id': self.message_id,
            'chat_id': self.chat_id,
            'user_id': self.user_id,
            'username': self.username,
            'text': self.text,
            'timestamp': self.timestamp.isoformat(),
            'reactions': self.reactions,
            'reply_to_message_id': self.reply_to_message_id
        }


@dataclass
class ConfigModel:
    """Model for storing configuration key-value pairs."""
    key: str
    value: str
    
    def to_dict(self) -> dict:
        """Convert model to dictionary."""
        return {
            'key': self.key,
            'value': self.value
        }


@dataclass
class CacheModel:
    """Model for storing cached analysis results."""
    key: str
    value: str
    created_at: datetime
    expires_at: datetime
    
    def to_dict(self) -> dict:
        """Convert model to dictionary."""
        return {
            'key': self.key,
            'value': self.value,
            'created_at': self.created_at.isoformat(),
            'expires_at': self.expires_at.isoformat()
        }


@dataclass
class DebounceModel:
    """Model for tracking operation execution times."""
    operation: str
    last_execution: datetime
    
    def to_dict(self) -> dict:
        """Convert model to dictionary."""
        return {
            'operation': self.operation,
            'last_execution': self.last_execution.isoformat()
        }


@dataclass
class GroupModel:
    """Model for storing group information and settings."""
    chat_id: int
    title: str
    is_enabled: bool = True
    added_at: Optional[datetime] = None
    
    def to_dict(self) -> dict:
        """Convert model to dictionary."""
        return {
            'chat_id': self.chat_id,
            'title': self.title,
            'is_enabled': self.is_enabled,
            'added_at': self.added_at.isoformat() if self.added_at else None
        }


@dataclass
class ThreadModel:
    """A topic of a private chat with the bot: one dialog with the LLM."""
    chat_id: int
    thread_id: int
    user_id: int
    title: Optional[str] = None
    # The name was given by Telegram (from the first message), not by the user
    title_is_implicit: bool = False
    # The bot has already renamed the topic
    auto_titled: bool = False
    created_at: Optional[datetime] = None
    last_activity_at: Optional[datetime] = None
    message_count: int = 0


@dataclass
class ThreadMessageModel:
    """One turn of a thread dialog."""
    role: str  # user | assistant
    content: str
    message_ids: list = field(default_factory=list)
    created_at: Optional[datetime] = None
    id: Optional[int] = None


@dataclass
class SummaryModel:
    """Summary of the older part of a thread or a group chat."""
    summary: str
    # Last message id folded into the summary (thread_messages.id or messages.id)
    until_id: int
    updated_at: Optional[datetime] = None


@dataclass
class InitiativeStateModel:
    """Initiative schedule of a group. Times are timezone-aware (UTC)."""
    chat_id: int
    # Next attempt; None = not scheduled (initiative off or just switched on)
    next_at: Optional[datetime] = None
    # When the schedule started: new messages are counted from here before the first post
    since: Optional[datetime] = None
    last_post_at: Optional[datetime] = None
    # Local date (group time zone) of day_count, "YYYY-MM-DD"
    day: str = ""
    day_count: int = 0
    # Result code of the last attempt (see services/initiative_service.py)
    last_result: str = ""
    last_run_at: Optional[datetime] = None
    # Reactions: own schedule on top of the messages; reaction_count is of ``day``
    next_reaction_at: Optional[datetime] = None
    reaction_count: int = 0


@dataclass
class InitiativeLogModel:
    """One initiative attempt that reached the model."""
    chat_id: int
    created_at: datetime  # timezone-aware (UTC)
    result: str  # result code, see services/initiative_service.py
    requested: str = ""  # reply | post: what kind of message was asked for
    score: Optional[float] = None
    reason: str = ""
    text: str = ""
    reply_to: Optional[int] = None
    message_id: Optional[int] = None  # the sent message; None in debug mode / not sent
    forced: bool = False  # "write now" from the admin panel
    id: Optional[int] = None


@dataclass
class ThreadUserModel:
    """Access status of a user in threads."""
    user_id: int
    status: str  # allowed | blocked | pending
    name: Optional[str] = None
    updated_at: Optional[datetime] = None


@dataclass
class PrivateUserModel:
    """Someone who wrote to the bot in a private chat (a broadcast recipient)."""
    user_id: int
    name: Optional[str] = None
    username: Optional[str] = None
    first_seen: Optional[datetime] = None
    last_seen: Optional[datetime] = None
    # False once the user blocked the bot
    is_active: bool = True


@dataclass
class BroadcastModel:
    """One announcement sent to groups or private chats."""
    id: int
    created_at: datetime
    kind: str  # copy (a message from the admin's chat) | text
    audience: str  # all_groups | groups | all_users | users
    status: str  # sending | done | interrupted | deleting | deleted
    source_chat_id: Optional[int] = None
    source_message_ids: list = field(default_factory=list)
    text: Optional[str] = None
    preview: str = ""
    content_type: str = "text"
    pin: bool = False
    total: int = 0
    finished_at: Optional[datetime] = None


@dataclass
class BroadcastDeliveryModel:
    """Delivery of a broadcast to one chat."""
    broadcast_id: int
    chat_id: int
    title: str
    target: str  # group | user
    status: str  # queued | sent | failed | blocked | deleted
    message_ids: list = field(default_factory=list)
    error: Optional[str] = None
    pinned: bool = False
