"""
Rebuild group chat summaries ("chat memory") from all stored messages.

Uses the same settings as the bot (.env + values saved in the DB, per-group
overrides) and the same summary code. Telegram is not contacted.

Usage (from the project root, inside the container: venv/bin/python):
    python scripts/rebuild_chat_summaries.py --dry-run --out summaries.txt
    python scripts/rebuild_chat_summaries.py                 # all chats with memory on
    python scripts/rebuild_chat_summaries.py --chat -100123  # one chat

Without --dry-run the DB is backed up first (sqlite backup API) next to it.
The bot may keep running: if it updates a chat's summary while that chat
is being rebuilt, the rebuild of the chat is repeated (up to 3 attempts).
"""
import argparse
import asyncio
import logging
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import Config  # noqa: E402
from database.connection import DatabaseConnection  # noqa: E402
from database.repository import (  # noqa: E402
    ConfigRepository, GroupRepository, GroupSettingsRepository, MessageRepository,
    UserAliasRepository, UserGenderRepository,
)
from database.summary_repository import ChatSummaryRepository  # noqa: E402
from openai_client.client import OpenAIClient  # noqa: E402
from services.analysis_service import AnalysisService  # noqa: E402
from services.chat_summary_service import ChatSummaryService  # noqa: E402
from services.message_service import MessageService  # noqa: E402
from services.settings_service import SettingsService, SettingsTargets  # noqa: E402


def backup(db_path: str) -> str:
    target = f"{db_path}.bak_before_summary_rebuild_{datetime.now():%Y%m%d_%H%M%S}"
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


async def run(args) -> int:
    config = Config.from_env()
    db_path = args.db or config.db_path
    if not os.path.exists(db_path):
        print(f"DB not found: {db_path}")
        return 1
    if not args.dry_run:
        print(f"Backup: {backup(db_path)}")

    db = DatabaseConnection(db_path)
    await db.init_db()
    try:
        client = OpenAIClient(
            api_key=config.openai_api_key,
            base_url=config.openai_base_url,
            model=config.openai_model,
            classifier_model=config.classifier_model,
            max_tokens=config.max_tokens,
            inline_max_tokens=config.inline_max_tokens,
            timezone=config.timezone,
            reasoning_effort=config.reasoning_effort,
            inline_reasoning_effort=config.inline_reasoning_effort,
            inline_context_messages=config.inline_context_messages,
            temperature=config.temperature,
            inline_temperature=config.inline_temperature,
            providers=config.openrouter_providers,
        )
        # The bot's id is the first part of its token (as aiogram's Bot.id)
        try:
            client.bot_user_id = int(str(config.bot_token).split(":")[0])
        except ValueError:
            client.bot_user_id = None
        messages = MessageRepository(db)
        analysis = AnalysisService(
            message_repository=messages, openai_client=client, cache_manager=None,
            debounce_manager=None, debounce_interval_seconds=0, cache_ttl_minutes=0,
            analysis_period_hours=config.analysis_period_hours,
            user_gender_repository=UserGenderRepository(db),
            user_alias_repository=UserAliasRepository(db),
        )
        settings = SettingsService(
            ConfigRepository(db),
            SettingsTargets(
                openai_client=client, analysis_service=analysis,
                message_service=MessageService(messages, None, config.storage_period_hours),
                config=config,
            ),
            group_repository=GroupSettingsRepository(db),
        )
        await settings.load_all()
        summaries = ChatSummaryRepository(db)
        service = ChatSummaryService(summaries, client, config, people_loader=analysis.prompt_people)

        if args.chat:
            chats = args.chat
        else:
            groups = await GroupRepository(db).get_all()
            chats = [g.chat_id for g in groups if g.is_enabled]
        titles = {g.chat_id: g.title for g in await GroupRepository(db).get_all()}

        out = open(args.out, "w", encoding="utf-8") if args.out else None
        failed = 0
        for chat_id in chats:
            overrides = settings.group_overrides(chat_id)
            if not args.chat and not service.enabled(overrides):
                print(f"{chat_id} {titles.get(chat_id, '')}: memory off, skipped")
                continue
            window = overrides.get("inline_context_messages") or client.get_inline_context_messages()
            print(f"{chat_id} {titles.get(chat_id, '')}: rebuilding (window {window})", flush=True)
            result = None
            for attempt in range(3):
                before = await summaries.get(chat_id)
                stamp = (before.until_id, before.updated_at) if before else None
                result = await service.rebuild(
                    chat_id, window, overrides, save=False,
                    progress=lambda line: print("  " + line, flush=True),
                )
                if result is None or args.dry_run:
                    break
                after = await summaries.get(chat_id)
                if ((after.until_id, after.updated_at) if after else None) == stamp:
                    await summaries.save(chat_id, result.summary, result.until_id)
                    break
                print("  the bot updated the summary meanwhile, repeating", flush=True)
            else:
                print("  gave up: the summary kept changing")
                result = None
            if result is None:
                failed += 1
                print("  FAILED or nothing to fold, the old summary is kept")
                continue
            print(f"  done: {len(result.summary.split())} words, until_id={result.until_id}")
            if out:
                out.write(f"===== {chat_id} {titles.get(chat_id, '')} until_id={result.until_id}\n")
                out.write(result.summary + "\n\n")
        if out:
            out.close()
        return 1 if failed else 0
    finally:
        await db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--chat", type=int, action="append", help="chat id (repeatable); default: all groups with memory on")
    parser.add_argument("--dry-run", action="store_true", help="do not save, only print/write the summaries")
    parser.add_argument("--out", help="write the new summaries to this file")
    parser.add_argument("--db", help="DB path (default: DB_PATH)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
