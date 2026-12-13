"""
Automatic values of the summary ("memory") settings.

The compression step and "messages per compression" of threads and group
chats default to 0 = auto: they follow the history window (threads) or
the context window (groups), so changing those keeps the memory settings
sensible. A value set in .env or the admin panel wins over auto.
"""

AUTO = 0

# Limits of the settings (also used by the settings registry)
THREADS_BATCH_LIMITS = (2, 500)
THREADS_MAX_MESSAGES_LIMITS = (10, 2000)
CHAT_BATCH_LIMITS = (1, 5000)
CHAT_MAX_MESSAGES_LIMITS = (10, 5000)


def _clamp(value: int, limits) -> int:
    low, high = limits
    return max(low, min(high, int(value)))


def _even(value: float) -> int:
    """Whole number rounded up to even (a thread grows by question + answer)."""
    number = max(2, int(-(-value // 1)))
    return number + number % 2


def threads_batch(history: int) -> int:
    """Step for the thread history window ``history``: half of it, even."""
    return _clamp(_even(int(history) / 2), THREADS_BATCH_LIMITS)


def chat_batch(context: int) -> int:
    """Step for the chat context window ``context``: twice the window, at least 20."""
    return _clamp(max(int(context) * 2, 20), CHAT_BATCH_LIMITS)


def threads_max_messages(batch: int) -> int:
    return _clamp(max(100, int(batch) * 5), THREADS_MAX_MESSAGES_LIMITS)


def chat_max_messages(batch: int) -> int:
    return _clamp(max(300, int(batch) * 5), CHAT_MAX_MESSAGES_LIMITS)


def chat_slack(batch: int) -> int:
    """
    Extra messages an answer may see past N + step. The summary is updated
    in the background after the answer; messages written meanwhile stay
    visible, so the update does not have to block the answer.
    """
    return max(5, int(batch) // 4)


def resolve_threads(history: int, batch: int, max_messages: int) -> tuple:
    """(step, messages per compression) with auto values filled in."""
    batch = int(batch) or threads_batch(history)
    return batch, int(max_messages) or threads_max_messages(batch)


def resolve_chat(context: int, batch: int, max_messages: int) -> tuple:
    """(step, messages per update) with auto values filled in."""
    batch = int(batch) or chat_batch(context)
    return batch, int(max_messages) or chat_max_messages(batch)
