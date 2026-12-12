"""
One admin panel per private chat, whatever topic the admin writes in.

aiogram-dialog keeps its stacks and contexts per topic (thread id in the
storage key). In the private chat with the bot topics are on, and the
Telegram client opens a new topic for every message typed in the main input.
The panel then could not see its own open window: the text for an input
(e.g. a broadcast announcement) went to the thread dialogs instead. These
wrappers drop the thread id from aiogram-dialog keys of private chats, so all
topics share one panel; new windows are still sent to the topic of the event.
"""
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, AsyncGenerator, Dict, Mapping, Optional

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseEventIsolation, BaseStorage, StorageKey

DIALOG_DESTINY_PREFIX = "aiogd:"


def shared_key(key: StorageKey) -> StorageKey:
    """The key without the topic for aiogram-dialog data of a private chat."""
    if key.thread_id is not None and key.chat_id > 0 and key.destiny.startswith(DIALOG_DESTINY_PREFIX):
        return replace(key, thread_id=None)
    return key


class SharedTopicStorage(BaseStorage):
    """FSM storage wrapper: aiogram-dialog data of a private chat ignores topics."""

    def __init__(self, inner: BaseStorage):
        self.inner = inner

    async def set_state(self, key: StorageKey, state: Optional[State | str] = None) -> None:
        await self.inner.set_state(shared_key(key), state)

    async def get_state(self, key: StorageKey) -> Optional[str]:
        return await self.inner.get_state(shared_key(key))

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        await self.inner.set_data(shared_key(key), data)

    async def get_data(self, key: StorageKey) -> Dict[str, Any]:
        return await self.inner.get_data(shared_key(key))

    async def get_value(self, storage_key: StorageKey, dict_key: str, default: Any = None) -> Any:
        return await self.inner.get_value(shared_key(storage_key), dict_key, default)

    async def update_data(self, key: StorageKey, data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.inner.update_data(shared_key(key), data)

    async def close(self) -> None:
        await self.inner.close()


class SharedTopicIsolation(BaseEventIsolation):
    """Event isolation with the same keys, so one panel is never updated twice at once."""

    def __init__(self, inner: BaseEventIsolation):
        self.inner = inner

    @asynccontextmanager
    async def lock(self, key: StorageKey) -> AsyncGenerator[None, None]:
        async with self.inner.lock(shared_key(key)):
            yield

    async def close(self) -> None:
        await self.inner.close()
