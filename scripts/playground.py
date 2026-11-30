"""
Интерактивная песочница для проверки LLM-моделей на реальных сообщениях из
локальной БД, без Telegram.

Что умеет:
  - выбрать чат из БД (название берётся из таблицы groups);
  - показать последние 25 сообщений (с постраничным просмотром);
  - анализ чата за период (как /analyze) - analyze_messages;
  - имитация ответа на сообщение с вопросом (как /ask в reply) - answer_question;
  - вопрос без reply (классификатор CHAT/GENERAL + ответ);
  - запуск одного и того же сценария на нескольких моделях параллельно
    с выводом времени, токенов (включая reasoning) и цены.

Используются реальные методы OpenAIClient, поэтому промпты и пост-обработка
совпадают с боем. БД открывается только на чтение, в Telegram ничего не уходит.
Изображения (vision) не поддерживаются.

Использование:
    python scripts/playground.py
    python scripts/playground.py --db data/bot.db
    python scripts/playground.py --chat -1004449029490
"""
import argparse
import asyncio
import logging
import os
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
import httpx  # noqa: E402

from database.models import MessageModel  # noqa: E402
from openai_client.client import OpenAIClient, OpenAIClientError  # noqa: E402
from openai_client.prompts import (  # noqa: E402
    ANALYSIS_SYSTEM_PROMPT,
    QUESTION_WITH_CONTEXT_SYSTEM_PROMPT,
    build_analysis_user_prompt,
    build_question_user_prompt,
)

PAGE_SIZE = 25
LINE = "-" * 78
BIG_LINE = "=" * 78


# --------------------------------------------------------------------------- #
# Работа с БД (только чтение)                                                 #
# --------------------------------------------------------------------------- #

def resolve_db_path(cli_path: Optional[str]) -> Path:
    """
    Найти файл БД: аргумент --db, затем data/bot.db в корне проекта, затем DB_PATH.

    DB_PATH стоит последним: в .env там обычно путь Docker (/app/data/bot.db),
    который на локальной машине указывает на другое место.
    """
    candidates = []
    if cli_path:
        candidates.append(Path(cli_path))
    candidates.append(ROOT / "data" / "bot.db")
    env_path = os.getenv("DB_PATH")
    if env_path:
        candidates.append(Path(env_path))
    for path in candidates:
        if not path.is_absolute():
            path = ROOT / path
        if path.exists():
            return path
    raise SystemExit(
        "Не найден файл БД. Укажите путь через --db (проверялись: "
        + ", ".join(str(c) for c in candidates) + ")"
    )


class ReadOnlyDb:
    """Минимальный доступ к таблицам messages и groups без изменения данных."""

    def __init__(self, path: Path):
        self.conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        self.conn.row_factory = sqlite3.Row

    def list_chats(self) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT chat_id, COUNT(*) AS cnt, MIN(timestamp) AS first_ts,
                   MAX(timestamp) AS last_ts
            FROM messages GROUP BY chat_id ORDER BY last_ts DESC
            """
        ).fetchall()
        titles: dict[int, str] = {}
        try:
            for r in self.conn.execute("SELECT chat_id, title FROM groups"):
                titles[r["chat_id"]] = r["title"]
        except sqlite3.Error:
            pass  # таблицы groups может не быть в старых БД
        return [
            {
                "chat_id": r["chat_id"],
                "title": titles.get(r["chat_id"], "(без названия)"),
                "count": r["cnt"],
                "first_ts": r["first_ts"],
                "last_ts": r["last_ts"],
            }
            for r in rows
        ]

    def load_messages(
        self,
        chat_id: int,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
    ) -> list[MessageModel]:
        """Сообщения чата по возрастанию времени, опционально в диапазоне."""
        sql = (
            "SELECT id, message_id, chat_id, user_id, username, text, timestamp, "
            "reactions, reply_to_message_id FROM messages WHERE chat_id = ?"
        )
        params: list = [chat_id]
        if start is not None:
            sql += " AND timestamp >= ?"
            params.append(start.strftime("%Y-%m-%d %H:%M:%S"))
        if end is not None:
            sql += " AND timestamp <= ?"
            params.append(end.strftime("%Y-%m-%d %H:%M:%S"))
        sql += " ORDER BY timestamp ASC"
        return [self._row_to_model(r) for r in self.conn.execute(sql, params)]

    @staticmethod
    def _row_to_model(row: sqlite3.Row) -> MessageModel:
        return MessageModel(
            id=row["id"],
            message_id=row["message_id"],
            chat_id=row["chat_id"],
            user_id=row["user_id"],
            username=row["username"],
            text=row["text"],
            timestamp=datetime.fromisoformat(row["timestamp"]),
            reactions=MessageModel.reactions_from_json(row["reactions"]),
            reply_to_message_id=row["reply_to_message_id"],
        )


# --------------------------------------------------------------------------- #
# Учёт токенов и цены                                                         #
# --------------------------------------------------------------------------- #

@dataclass
class CallStat:
    model: str
    prompt_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    finish_reason: Optional[str]
    latency: float


def attach_usage_recorder(client: OpenAIClient) -> list[CallStat]:
    """Обернуть chat.completions.create, чтобы собирать usage каждого вызова."""
    stats: list[CallStat] = []
    completions = client.client.chat.completions
    original = completions.create

    async def wrapped(*args, **kwargs):
        started = time.perf_counter()
        response = await original(*args, **kwargs)
        usage = getattr(response, "usage", None)
        details = getattr(usage, "completion_tokens_details", None)
        stats.append(
            CallStat(
                model=kwargs.get("model", "?"),
                prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
                reasoning_tokens=getattr(details, "reasoning_tokens", 0) or 0,
                finish_reason=(
                    response.choices[0].finish_reason if response.choices else None
                ),
                latency=time.perf_counter() - started,
            )
        )
        return response

    completions.create = wrapped  # type: ignore[method-assign]
    return stats


async def fetch_pricing(base_url: Optional[str]) -> dict[str, tuple[float, float]]:
    """Цены OpenRouter: model_id -> (цена входа, цена выхода) за токен."""
    if not base_url or "openrouter" not in base_url:
        return {}
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            resp = await http.get("https://openrouter.ai/api/v1/models")
            resp.raise_for_status()
            return {
                m["id"]: (float(m["pricing"]["prompt"]), float(m["pricing"]["completion"]))
                for m in resp.json()["data"]
                if m.get("pricing")
            }
    except Exception as exc:
        print(f"(не удалось получить цены OpenRouter: {exc})")
        return {}


def base_model_id(model: str) -> str:
    """'z-ai/glm-4.7:nitro' -> 'z-ai/glm-4.7' (суффиксы не меняют id в каталоге)."""
    return model.split(":", 1)[0]


def calc_cost(stats: list[CallStat], pricing: dict[str, tuple[float, float]]) -> Optional[float]:
    total = 0.0
    for s in stats:
        price = pricing.get(s.model) or pricing.get(base_model_id(s.model))
        if price is None:
            return None
        total += s.prompt_tokens * price[0] + s.completion_tokens * price[1]
    return total


# --------------------------------------------------------------------------- #
# Настройки сессии                                                            #
# --------------------------------------------------------------------------- #

@dataclass
class Settings:
    api_key: str
    base_url: Optional[str]
    timezone: Optional[str]
    model: str
    classifier_model: str
    max_tokens: int
    inline_max_tokens: int
    web_search: bool
    ctx_messages: int = 10        # сообщений до/после цитаты для /ask, как в боте
    show_prompt: bool = False
    reasoning_effort: Optional[str] = None  # None = по умолчанию у провайдера
    run_models: list[str] = field(default_factory=list)  # пусто = текущая модель

    @classmethod
    def from_env(cls) -> "Settings":
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise SystemExit("OPENAI_API_KEY не задан в .env")
        return cls(
            api_key=api_key,
            base_url=os.getenv("OPENAI_BASE_URL") or None,
            timezone=os.getenv("TIMEZONE") or None,
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            classifier_model=os.getenv("CLASSIFIER_MODEL", "google/gemini-2.5-flash-lite"),
            max_tokens=int(os.getenv("MAX_TOKENS", "4000")),
            inline_max_tokens=int(os.getenv("INLINE_MAX_TOKENS", "500")),
            web_search=os.getenv("WEB_SEARCH_ENABLED", "false").lower() in ("1", "true", "yes"),
            reasoning_effort=os.getenv("REASONING_EFFORT") or None,
            ctx_messages=int(os.getenv("INLINE_CONTEXT_MESSAGES", "10")),
        )

    def make_client(self, model: str, reasoning_effort: Optional[str] = None) -> OpenAIClient:
        """Клиент для модели; reasoning_effort переопределяет общую настройку."""
        return OpenAIClient(
            api_key=self.api_key,
            base_url=self.base_url,
            model=model,
            classifier_model=self.classifier_model,
            max_tokens=self.max_tokens,
            inline_max_tokens=self.inline_max_tokens,
            inline_context_messages=self.ctx_messages,
            timezone=self.timezone,
            vision_enabled=False,
            web_search_enabled=self.web_search,
            web_search_engine=os.getenv("WEB_SEARCH_ENGINE", "exa"),
            web_search_max_results=int(os.getenv("WEB_SEARCH_MAX_RESULTS", "3")),
            web_search_max_total_results=int(os.getenv("WEB_SEARCH_MAX_TOTAL_RESULTS", "3")),
            web_search_context_size=os.getenv("WEB_SEARCH_CONTEXT_SIZE", "low"),
            # Одна настройка для анализа и /ask: в playground режимы запускаются по отдельности
            reasoning_effort=reasoning_effort or self.reasoning_effort,
            inline_reasoning_effort=reasoning_effort or self.reasoning_effort,
        )


# --------------------------------------------------------------------------- #
# Ввод/вывод                                                                  #
# --------------------------------------------------------------------------- #

def ask(prompt: str, default: Optional[str] = None) -> str:
    suffix = f" [{default}]" if default not in (None, "") else ""
    value = input(f"{prompt}{suffix}: ").strip()
    return value if value else (default or "")


def ask_int(prompt: str, default: Optional[int] = None) -> Optional[int]:
    raw = ask(prompt, str(default) if default is not None else None)
    try:
        return int(raw)
    except ValueError:
        return None


def short(text: str, limit: int = 200) -> str:
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"


def format_message_line(index: int, msg: MessageModel) -> str:
    reactions = ""
    if msg.reactions:
        reactions = "  [" + ", ".join(f"{e}:{c}" for e, c in msg.reactions.items()) + "]"
    ts = msg.timestamp.strftime("%m-%d %H:%M")
    return f"{index:>3}. {ts} {msg.username}: {short(msg.text)}{reactions}"


def print_messages_page(messages: list[MessageModel], page: int) -> list[MessageModel]:
    """Показать страницу (0 = самые свежие). Возвращает показанные сообщения."""
    end = len(messages) - page * PAGE_SIZE
    start = max(0, end - PAGE_SIZE)
    shown = messages[start:end]
    print(f"\n{LINE}\nСообщения {start + 1}-{end} из {len(messages)} (старые сверху)\n{LINE}")
    for i, msg in enumerate(shown, start=1):
        print(format_message_line(i, msg))
    print(LINE)
    return shown


# --------------------------------------------------------------------------- #
# Выбор чата и сообщения                                                      #
# --------------------------------------------------------------------------- #

def choose_chat(db: ReadOnlyDb, preset: Optional[int]) -> Optional[dict]:
    chats = db.list_chats()
    if not chats:
        print("В БД нет сообщений.")
        return None
    if preset is not None:
        for chat in chats:
            if chat["chat_id"] == preset:
                return chat
        print(f"Чат {preset} не найден, показываю список.")
    print(f"\n{BIG_LINE}\nЧаты в БД\n{BIG_LINE}")
    for i, c in enumerate(chats, start=1):
        print(f"{i:>2}. {c['title']}  (id {c['chat_id']}, сообщений: {c['count']}, "
              f"последнее: {c['last_ts']})")
    while True:
        raw = ask("Номер чата (q - выход)")
        if raw.lower() in ("q", "й"):
            return None
        if raw.isdigit() and 1 <= int(raw) <= len(chats):
            return chats[int(raw) - 1]
        print("Некорректный номер.")


def pick_message(messages: list[MessageModel]) -> Optional[MessageModel]:
    """Выбор сообщения для reply. o - старее, n - новее, Enter - отмена."""
    page = 0
    while True:
        shown = print_messages_page(messages, page)
        raw = ask("Номер сообщения для reply (o - старее, n - новее, Enter - отмена)")
        if not raw:
            return None
        if raw.lower() == "o":
            if (page + 1) * PAGE_SIZE < len(messages):
                page += 1
            continue
        if raw.lower() == "n":
            page = max(0, page - 1)
            continue
        if raw.isdigit() and 1 <= int(raw) <= len(shown):
            return shown[int(raw) - 1]
        print("Некорректный номер.")


# --------------------------------------------------------------------------- #
# Сценарии                                                                    #
# --------------------------------------------------------------------------- #

Scenario = Callable[[OpenAIClient], Awaitable[str]]


@dataclass
class RunResult:
    model: str
    text: str
    error: Optional[str]
    wall_time: float
    stats: list[CallStat]


def split_model_spec(spec: str) -> tuple[str, Optional[str]]:
    """'deepseek/deepseek-v4-pro@none' -> ('deepseek/deepseek-v4-pro', 'none')."""
    model, sep, effort = spec.partition("@")
    return model.strip(), (effort.strip() or None) if sep else None


async def run_one(settings: Settings, spec: str, scenario: Scenario) -> RunResult:
    model, effort = split_model_spec(spec)
    client = settings.make_client(model, effort)
    stats = attach_usage_recorder(client)
    started = time.perf_counter()
    try:
        text = await scenario(client)
        error = None
    except OpenAIClientError as exc:
        text, error = "", str(exc)
    except Exception as exc:  # неожиданные ошибки тоже показываем, не роняя сессию
        text, error = "", f"{type(exc).__name__}: {exc}"
    return RunResult(spec, text, error, time.perf_counter() - started, stats)


def print_result(res: RunResult, pricing: dict[str, tuple[float, float]]) -> None:
    prompt_t = sum(s.prompt_tokens for s in res.stats)
    compl_t = sum(s.completion_tokens for s in res.stats)
    reason_t = sum(s.reasoning_tokens for s in res.stats)
    finish = ",".join(str(s.finish_reason) for s in res.stats) or "-"
    cost = calc_cost(res.stats, pricing)
    cost_str = f"${cost:.5f}" if cost is not None else "н/д"

    print(f"\n{BIG_LINE}\nМОДЕЛЬ: {res.model}\n{BIG_LINE}")
    if res.error:
        print(f"ОШИБКА: {res.error}")
    else:
        print(res.text)
    print(
        f"{LINE}\n"
        f"время: {res.wall_time:.1f} с | вход: {prompt_t} | выход: {compl_t} "
        f"(из них reasoning: {reason_t}) | finish: {finish} | цена: {cost_str}"
    )
    if len(res.stats) > 1:
        calls = "; ".join(f"{s.model}: {s.latency:.1f}с" for s in res.stats)
        print(f"вызовы: {calls}")
    if cost:
        print(f"~ ${cost * 1000:.2f} за 1000 таких запросов")


def models_to_run(settings: Settings) -> list[str]:
    current = ", ".join(settings.run_models) if settings.run_models else settings.model
    print("Формат: модель или модель@effort (none/low/high/...), например "
          "deepseek/deepseek-v4-pro@none")
    raw = ask(f"Модели через запятую (Enter = {current})")
    if raw:
        settings.run_models = [m.strip() for m in raw.split(",") if m.strip()]
    return settings.run_models or [settings.model]


async def execute(settings: Settings, scenario: Scenario, pricing: dict) -> None:
    models = models_to_run(settings)
    print(f"\nЗапускаю на {len(models)} мод.: {', '.join(models)} ...")
    results = await asyncio.gather(*(run_one(settings, m, scenario) for m in models))
    for res in results:
        print_result(res, pricing)


def estimate_tokens(text: str) -> int:
    return len(text) // 3  # грубо для русского текста


async def scenario_analysis(
    db: ReadOnlyDb, chat: dict, settings: Settings, pricing: dict
) -> None:
    last_ts = datetime.fromisoformat(chat["last_ts"])
    print(f"Последнее сообщение в чате: {last_ts}. Период отсчитывается назад от него "
          f"(в боте - от текущего момента).")
    hours = ask_int("Период анализа, часов", 24)
    if not hours or hours <= 0:
        print("Некорректный период.")
        return
    messages = db.load_messages(chat["chat_id"], start=last_ts - timedelta(hours=hours))
    if not messages:
        print("В этом периоде нет сообщений.")
        return

    sample = OpenAIClient._format_messages_for_prompt(settings.make_client(settings.model), messages)
    print(f"Сообщений: {len(messages)} ({messages[0].timestamp} - {messages[-1].timestamp}), "
          f"вход ~{estimate_tokens(sample)} токенов на модель.")
    if ask("Продолжить? (y/n)", "y").lower() not in ("y", "д", "да"):
        return

    if settings.show_prompt:
        print(f"\n--- SYSTEM ---\n{ANALYSIS_SYSTEM_PROMPT}\n--- USER ---\n"
              f"{build_analysis_user_prompt(sample)}\n")

    await execute(settings, lambda c: c.analyze_messages(messages), pricing)


async def scenario_question(
    db: ReadOnlyDb, chat: dict, settings: Settings, pricing: dict, with_reply: bool
) -> None:
    all_messages = db.load_messages(chat["chat_id"])
    reply_context = None
    reply_ts = None

    if with_reply:
        target = pick_message(all_messages)
        if target is None:
            return
        reply_context = f"{target.username}: {target.text}"
        reply_ts = target.timestamp
        print(f"\nReply на: {reply_context[:200]}")

    question = ask("Вопрос")
    if not question:
        return
    asking_user = ask("Кто спрашивает (username)", "tester")

    # Как в боте: клиент сам берёт N сообщений до и после цитаты (без цитаты -
    # последние N). В боте их выбирает SQL-запрос, результат тот же.
    context_messages = all_messages
    n = settings.ctx_messages
    print(f"Контекст: {n} сообщ. до и после цитаты" if with_reply
          else f"Контекст: последние {n} сообщений чата")

    if settings.show_prompt:
        helper = settings.make_client(settings.model)
        ctx_text = helper._get_context_messages_text(context_messages, reply_ts)
        print(f"\n--- SYSTEM (с контекстом) ---\n{QUESTION_WITH_CONTEXT_SYSTEM_PROMPT}\n"
              f"--- USER ---\n"
              f"{build_question_user_prompt(question, ctx_text, reply_context, asking_user)}\n"
              "(если классификатор решит, что вопрос общий, уйдёт простой промпт без контекста)\n")

    await execute(
        settings,
        lambda c: c.answer_question(
            question=question,
            messages=context_messages,
            reply_context=reply_context,
            reply_timestamp=reply_ts,
            asking_user=asking_user,
        ),
        pricing,
    )


def settings_menu(settings: Settings) -> None:
    while True:
        print(f"\n{LINE}\nНастройки\n{LINE}")
        print(f" 1. Основная модель:      {settings.model}")
        print(f" 2. Модель классификатора: {settings.classifier_model}")
        print(f" 3. MAX_TOKENS (анализ):   {settings.max_tokens}")
        print(f" 4. INLINE_MAX_TOKENS:     {settings.inline_max_tokens}")
        print(f" 5. Веб-поиск:             {'вкл' if settings.web_search else 'выкл'}")
        print(f" 6. Контекст /ask (N):     {settings.ctx_messages} сообщ. до и после цитаты")
        print(f" 7. Показывать промпт:     {'да' if settings.show_prompt else 'нет'}")
        print(f" 8. Список моделей для запуска: "
              f"{', '.join(settings.run_models) or '(текущая основная)'}")
        print(f" 9. Reasoning effort:      {settings.reasoning_effort or 'по умолчанию'}")
        choice = ask("Что изменить (Enter - назад)")
        if not choice:
            return
        if choice == "1":
            settings.model = ask("Модель", settings.model)
        elif choice == "2":
            settings.classifier_model = ask("Модель", settings.classifier_model)
        elif choice == "3":
            settings.max_tokens = ask_int("Значение", settings.max_tokens) or settings.max_tokens
        elif choice == "4":
            settings.inline_max_tokens = (
                ask_int("Значение", settings.inline_max_tokens) or settings.inline_max_tokens
            )
        elif choice == "5":
            settings.web_search = not settings.web_search
        elif choice == "6":
            settings.ctx_messages = ask_int("N", settings.ctx_messages) or settings.ctx_messages
        elif choice == "7":
            settings.show_prompt = not settings.show_prompt
        elif choice == "8":
            raw = ask("Модели через запятую (пусто - сбросить)")
            settings.run_models = [m.strip() for m in raw.split(",") if m.strip()]
        elif choice == "9":
            raw = ask("none/minimal/low/medium/high/xhigh/max (пусто - по умолчанию)")
            try:
                settings.reasoning_effort = OpenAIClient._normalize_reasoning_effort(raw)
            except ValueError as exc:
                print(exc)


MENU = """
{line}
 1. Анализ чата за период
 2. Ответ на сообщение (reply + вопрос)
 3. Вопрос без reply (с классификатором)
 4. Настройки (модели, токены, веб-поиск, промпты)
 5. Показать последние сообщения чата
 6. Сменить чат
 q. Выход
{line}"""


async def main_async(args: argparse.Namespace) -> None:
    load_dotenv(ROOT / ".env")
    logging.disable(logging.WARNING)  # клиент пишет много INFO-логов, они мешают

    settings = Settings.from_env()
    db_path = resolve_db_path(args.db)
    db = ReadOnlyDb(db_path)
    print(f"БД: {db_path}\nAPI: {settings.base_url or 'OpenAI (по умолчанию)'}")
    pricing = await fetch_pricing(settings.base_url)

    chat = choose_chat(db, args.chat)
    if chat is None:
        return
    show_chat = True

    while True:
        if show_chat:
            print(f"\n{BIG_LINE}\nЧат: {chat['title']} (id {chat['chat_id']})\n{BIG_LINE}")
            print_messages_page(db.load_messages(chat["chat_id"]), 0)
            show_chat = False
        print(MENU.format(line=LINE))
        choice = ask("Выбор").lower()
        if choice in ("q", "й"):
            return
        elif choice == "1":
            await scenario_analysis(db, chat, settings, pricing)
        elif choice == "2":
            await scenario_question(db, chat, settings, pricing, with_reply=True)
        elif choice == "3":
            await scenario_question(db, chat, settings, pricing, with_reply=False)
        elif choice == "4":
            settings_menu(settings)
        elif choice == "5":
            show_chat = True
        elif choice == "6":
            new_chat = choose_chat(db, None)
            if new_chat:
                chat, show_chat = new_chat, True


def main() -> None:
    for stream in (sys.stdout, sys.stdin):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Песочница LLM-моделей на сообщениях из БД")
    parser.add_argument("--db", help="Путь к SQLite-файлу (по умолчанию из DB_PATH или data/bot.db)")
    parser.add_argument("--chat", type=int, help="chat_id, чтобы пропустить выбор чата")
    args = parser.parse_args()
    try:
        asyncio.run(main_async(args))
    except (KeyboardInterrupt, EOFError):
        print("\nВыход.")


if __name__ == "__main__":
    main()
