"""
Broadcasts: announcements from the admin to groups and private chats.

The service picks recipients, keeps the history and paces the sending. It
knows nothing about Telegram: the actual sending and deleting are passed in
as callables (see bot/broadcast_sender.py).
"""
import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional

from database.models import BroadcastModel
from utils.i18n import LocalizedError


logger = logging.getLogger(__name__)

# Who receives a broadcast
AUDIENCE_ALL_GROUPS = "all_groups"
AUDIENCE_GROUPS = "groups"
AUDIENCE_ALL_USERS = "all_users"
AUDIENCE_USERS = "users"
AUDIENCES = (AUDIENCE_ALL_GROUPS, AUDIENCE_GROUPS, AUDIENCE_ALL_USERS, AUDIENCE_USERS)
GROUP_AUDIENCES = (AUDIENCE_ALL_GROUPS, AUDIENCE_GROUPS)

TARGET_GROUP = "group"
TARGET_USER = "user"

KIND_COPY = "copy"
KIND_TEXT = "text"

# Delivery statuses
QUEUED = "queued"
SENT = "sent"
FAILED = "failed"
BLOCKED = "blocked"  # the user blocked the bot / the bot was removed from the group
DELETED = "deleted"

# Broadcast statuses
SENDING = "sending"
DONE = "done"
INTERRUPTED = "interrupted"
DELETING = "deleting"
REMOVED = "deleted"

# Telegram message length limit
MAX_TEXT_LENGTH = 4096
PREVIEW_LENGTH = 80
# Pause between two sends: well under the ~30 messages per second limit
SEND_INTERVAL_SECONDS = 0.05
# A private user's last message is written to the database at most this often
TOUCH_INTERVAL_SECONDS = 600
HISTORY_LIMIT = 10
PROBLEMS_LIMIT = 20

# Thread access statuses that keep a user out of "all users"
EXCLUDED_ACCESS = ("blocked", "pending")


@dataclass
class Target:
    chat_id: int
    title: str
    target: str  # TARGET_GROUP | TARGET_USER


@dataclass
class DeliveryResult:
    status: str  # SENT | FAILED | BLOCKED
    message_ids: List[int] = field(default_factory=list)
    error: Optional[str] = None
    pinned: bool = False


@dataclass
class Draft:
    """What to send: a message of the admin's chat to copy, or plain text."""
    kind: str
    source_chat_id: Optional[int] = None
    source_message_ids: List[int] = field(default_factory=list)
    text: Optional[str] = None
    preview: str = ""
    content_type: str = "text"


Deliver = Callable[[Target, Draft, bool], Awaitable[DeliveryResult]]
# Delete messages in a chat; returns an error text or None
Remove = Callable[[int, List[int]], Awaitable[Optional[str]]]
OnDone = Callable[[int], Awaitable[None]]


def make_preview(text: Optional[str]) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= PREVIEW_LENGTH else text[: PREVIEW_LENGTH - 1] + "…"


def text_draft(text: str) -> Draft:
    """Draft of a plain text broadcast (Mini App)."""
    text = (text or "").strip()
    if not text:
        raise LocalizedError("Напиши текст объявления.")
    if len(text) > MAX_TEXT_LENGTH:
        raise LocalizedError("Слишком длинный текст: максимум {max} символов.", max=MAX_TEXT_LENGTH)
    return Draft(kind=KIND_TEXT, text=text, preview=make_preview(text), content_type="text")


def _name(name: Optional[str], username: Optional[str], user_id: int) -> str:
    if name and username and f"@{username}" not in name:
        return f"{name} (@{username})"
    if name:
        return name
    return f"@{username}" if username else str(user_id)


class BroadcastService:
    """Recipients, history and pacing of broadcasts."""

    def __init__(self, private_users, broadcasts, admin_service, thread_users, config,
                 send_interval: float = SEND_INTERVAL_SECONDS):
        self.private_users = private_users
        self.broadcasts = broadcasts
        self.admin_service = admin_service
        self.thread_users = thread_users
        self.config = config
        self.send_interval = send_interval
        self._touched: Dict[int, float] = {}
        self._task: Optional[asyncio.Task] = None
        self._tasks: set = set()

    # ------------------------------------------------------------------ #
    # Private users                                                      #
    # ------------------------------------------------------------------ #

    def _is_admin(self, user_id: int) -> bool:
        return user_id == getattr(self.config, "admin_id", None)

    async def record_user(self, user_id: int, name: Optional[str], username: Optional[str]) -> None:
        """A message in a private chat: the user is a recipient (throttled)."""
        if self._is_admin(user_id):
            return
        now = time.monotonic()
        last = self._touched.get(user_id)
        if last is not None and now - last < TOUCH_INTERVAL_SECONDS:
            return
        self._touched[user_id] = now
        await self.private_users.touch(user_id, name, username)

    async def set_user_active(self, user_id: int, active: bool) -> None:
        """The user blocked (False) or unblocked (True) the bot."""
        self._touched.pop(user_id, None)
        await self.private_users.set_active(user_id, active)
        logger.info("Private user availability changed", extra={"user_id": user_id, "active": active})

    # ------------------------------------------------------------------ #
    # Recipients                                                         #
    # ------------------------------------------------------------------ #

    async def groups(self) -> List[Dict[str, Any]]:
        """All groups; ``default`` marks those in "all groups" (enabled, not pending)."""
        groups = await self.admin_service.get_all_groups()
        pending = await self.admin_service.pending_group_ids()
        if not isinstance(pending, set):
            pending = set()
        return [
            {
                "chat_id": g.chat_id,
                "title": g.title,
                "enabled": bool(g.is_enabled),
                "pending": g.chat_id in pending,
                "default": bool(g.is_enabled) and g.chat_id not in pending,
            }
            for g in groups
        ]

    async def users(self) -> List[Dict[str, Any]]:
        """
        Private chat users, latest first; ``default`` marks those in "all users":
        the bot is not blocked by them and they are not blocked or waiting in threads.
        """
        users = await self.private_users.get_all()
        access = {u.user_id: u.status for u in await self.thread_users.get_all()}
        result = []
        for user in users:
            if self._is_admin(user.user_id):
                continue
            status = access.get(user.user_id)
            result.append({
                "user_id": user.user_id,
                "name": _name(user.name, user.username, user.user_id),
                "username": user.username,
                "last_seen": user.last_seen,
                "active": user.is_active,
                "access": status,
                "default": user.is_active and status not in EXCLUDED_ACCESS,
            })
        return result

    async def resolve(self, audience: str, ids: Iterable[int] = ()) -> List[Target]:
        """Recipients of a broadcast; ``ids`` are used for the "selected" audiences."""
        if audience not in AUDIENCES:
            raise LocalizedError("Неизвестные получатели.")
        selected = {int(i) for i in ids or ()}
        if audience in GROUP_AUDIENCES:
            items = await self.groups()
            chosen = [g for g in items if g["default"]] if audience == AUDIENCE_ALL_GROUPS \
                else [g for g in items if g["chat_id"] in selected]
            targets = [Target(g["chat_id"], g["title"], TARGET_GROUP) for g in chosen]
        else:
            items = await self.users()
            chosen = [u for u in items if u["default"]] if audience == AUDIENCE_ALL_USERS \
                else [u for u in items if u["user_id"] in selected]
            targets = [Target(u["user_id"], u["name"], TARGET_USER) for u in chosen]
        if not targets:
            raise LocalizedError("Некому отправлять: список получателей пуст.")
        return targets

    # ------------------------------------------------------------------ #
    # Sending                                                            #
    # ------------------------------------------------------------------ #

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(
        self,
        audience: str,
        ids: Iterable[int],
        draft: Draft,
        pin: bool,
        deliver: Deliver,
        on_done: Optional[OnDone] = None,
    ) -> int:
        """Save the broadcast and send it in the background; returns its id."""
        if self.running:
            raise LocalizedError("Предыдущая рассылка ещё отправляется, дождись её окончания.")
        targets = await self.resolve(audience, ids)
        pin = bool(pin) and audience in GROUP_AUDIENCES
        broadcast = BroadcastModel(
            id=0, created_at=datetime.now(), kind=draft.kind, audience=audience, status=SENDING,
            source_chat_id=draft.source_chat_id, source_message_ids=list(draft.source_message_ids),
            text=draft.text, preview=draft.preview, content_type=draft.content_type, pin=pin,
        )
        broadcast_id = await self.broadcasts.create(
            broadcast, [(t.chat_id, t.title, t.target) for t in targets]
        )
        logger.info(
            "Broadcast started",
            extra={"broadcast_id": broadcast_id, "audience": audience, "recipients": len(targets)},
        )
        self._task = self._spawn(self._send_all(broadcast_id, targets, draft, pin, deliver, on_done))
        return broadcast_id

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def wait(self) -> None:
        """Wait for the background work to finish (tests, shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def _send_all(self, broadcast_id: int, targets: List[Target], draft: Draft, pin: bool,
                        deliver: Deliver, on_done: Optional[OnDone]) -> None:
        try:
            for index, target in enumerate(targets):
                if index and self.send_interval:
                    await asyncio.sleep(self.send_interval)
                try:
                    result = await deliver(target, draft, pin)
                except Exception as e:
                    logger.error(f"Broadcast {broadcast_id}: delivery to {target.chat_id} failed: {e}",
                                 exc_info=True)
                    result = DeliveryResult(FAILED, error=str(e) or type(e).__name__)
                await self.broadcasts.update_delivery(
                    broadcast_id, target.chat_id, result.status,
                    message_ids=result.message_ids, error=result.error, pinned=result.pinned,
                )
                if result.status == BLOCKED and target.target == TARGET_USER:
                    await self.set_user_active(target.chat_id, False)
            await self.broadcasts.set_status(broadcast_id, DONE, finished=True)
        except Exception as e:
            logger.error(f"Broadcast {broadcast_id} stopped: {e}", exc_info=True)
            await self.broadcasts.set_status(broadcast_id, INTERRUPTED, finished=True)
        logger.info("Broadcast finished", extra={"broadcast_id": broadcast_id})
        if on_done is not None:
            try:
                await on_done(broadcast_id)
            except Exception as e:
                logger.warning(f"Broadcast {broadcast_id}: report failed: {e}")

    async def interrupt_unfinished(self) -> None:
        """At startup: broadcasts cut off by a restart are marked interrupted."""
        count = await self.broadcasts.interrupt_unfinished()
        if count:
            logger.warning(f"Broadcasts interrupted by a restart: {count}")

    # ------------------------------------------------------------------ #
    # History                                                            #
    # ------------------------------------------------------------------ #

    async def history(self, limit: int = HISTORY_LIMIT) -> List[Dict[str, Any]]:
        result = []
        for broadcast in await self.broadcasts.list_recent(limit):
            counts = await self.broadcasts.counts(broadcast.id)
            result.append(self._summary(broadcast, counts))
        return result

    @staticmethod
    def _summary(broadcast: BroadcastModel, counts: Dict[str, int]) -> Dict[str, Any]:
        return {
            "id": broadcast.id,
            "created_at": broadcast.created_at,
            "finished_at": broadcast.finished_at,
            "kind": broadcast.kind,
            "audience": broadcast.audience,
            "status": broadcast.status,
            "preview": broadcast.preview,
            "content_type": broadcast.content_type,
            "pin": broadcast.pin,
            "total": broadcast.total,
            "queued": counts.get(QUEUED, 0),
            "sent": counts.get(SENT, 0),
            "failed": counts.get(FAILED, 0),
            "blocked": counts.get(BLOCKED, 0),
            "deleted": counts.get(DELETED, 0),
        }

    async def card(self, broadcast_id: int) -> Optional[Dict[str, Any]]:
        """Everything about one broadcast, None if unknown."""
        broadcast = await self.broadcasts.get(broadcast_id)
        if broadcast is None:
            return None
        deliveries = await self.broadcasts.deliveries(broadcast_id)
        counts: Dict[str, int] = {}
        for delivery in deliveries:
            counts[delivery.status] = counts.get(delivery.status, 0) + 1
        card = self._summary(broadcast, counts)
        card["text"] = broadcast.text
        card["pinned"] = sum(1 for d in deliveries if d.pinned)
        card["problems"] = [
            {"chat_id": d.chat_id, "title": d.title, "status": d.status, "error": d.error}
            for d in deliveries if d.error
        ][:PROBLEMS_LIMIT]
        card["problems_total"] = sum(1 for d in deliveries if d.error)
        card["can_delete"] = broadcast.status in (DONE, INTERRUPTED) and counts.get(SENT, 0) > 0
        return card

    async def delete(self, broadcast_id: int, remove: Remove) -> None:
        """Delete the delivered messages everywhere, in the background."""
        broadcast = await self.broadcasts.get(broadcast_id)
        if broadcast is None:
            raise LocalizedError("Рассылка не найдена.")
        if broadcast.status in (SENDING, DELETING):
            raise LocalizedError("Рассылка ещё идёт, дождись её окончания.")
        sent = [d for d in await self.broadcasts.deliveries(broadcast_id)
                if d.status == SENT and d.message_ids]
        if not sent:
            raise LocalizedError("Удалять нечего: доставленных сообщений нет.")
        await self.broadcasts.set_status(broadcast_id, DELETING)
        logger.info("Broadcast deletion started", extra={"broadcast_id": broadcast_id, "chats": len(sent)})
        self._spawn(self._delete_all(broadcast_id, sent, remove))

    async def _delete_all(self, broadcast_id: int, deliveries, remove: Remove) -> None:
        left = 0
        try:
            for index, delivery in enumerate(deliveries):
                if index and self.send_interval:
                    await asyncio.sleep(self.send_interval)
                try:
                    error = await remove(delivery.chat_id, delivery.message_ids)
                except Exception as e:
                    error = str(e) or type(e).__name__
                if error is None:
                    await self.broadcasts.update_delivery(broadcast_id, delivery.chat_id, DELETED)
                else:
                    left += 1
                    await self.broadcasts.update_delivery(
                        broadcast_id, delivery.chat_id, SENT, error=error,
                    )
        except Exception as e:
            logger.error(f"Broadcast {broadcast_id}: deletion stopped: {e}", exc_info=True)
            left += 1
        await self.broadcasts.set_status(broadcast_id, DONE if left else REMOVED)
        logger.info("Broadcast deletion finished", extra={"broadcast_id": broadcast_id, "left": left})
