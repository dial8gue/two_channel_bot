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
class ThreadUserModel:
    """Access status of a user in threads."""
    user_id: int
    status: str  # allowed | blocked | pending
    name: Optional[str] = None
    updated_at: Optional[datetime] = None
