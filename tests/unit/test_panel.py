"""Tests of the admin panel dialog (aiogram-dialog test tools, no Telegram calls)."""
import re
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Dispatcher, Router
from aiogram.methods import TelegramMethod
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram_dialog.test_tools import BotClient, MockMessageManager
from aiogram_dialog.test_tools.bot_client import FakeBot
from aiogram_dialog.test_tools.keyboard import InlineButtonTextLocator
from aiogram_dialog.test_tools.memory_storage import JsonMemoryStorage

from bot.panel import create_panel_router
from bot.panel import windows
from bot.panel.storage import SharedTopicStorage
from database.models import GroupModel
from openai_client.prompts import DEFAULT_ANSWER_RULES, DEFAULT_PERSONA
from tests.unit.test_people_service import FakeRepos
from tests.unit.test_settings_service import FakeConfigRepo, _targets
from services.settings_service import SettingsService

ADMIN_ID = 1
GROUP_ID = -100500


class RecordingBot(FakeBot):
    """Fake bot that accepts every API call and records it."""

    def __init__(self):
        super().__init__()
        self.calls = []

    async def __call__(self, method: TelegramMethod, request_timeout=None):
        self.calls.append(method)
        return True


def button(text: str) -> InlineButtonTextLocator:
    return InlineButtonTextLocator(re.escape(text) + ".*")


def all_buttons(message: Message):
    return [b for row in message.reply_markup.inline_keyboard for b in row] if message.reply_markup else []


@pytest.fixture
def env():
    targets = _targets()
    repo = FakeConfigRepo()
    settings_service = SettingsService(repo, targets)
    config = targets.config
    config.admin_id = ADMIN_ID
    config.webapp_url = None
    config.debug_mode = False

    group = GroupModel(chat_id=GROUP_ID, title="Тестовая группа", is_enabled=True,
                       added_at=datetime(2024, 1, 1))
    admin_service = AsyncMock()
    admin_service.count_messages.return_value = 5
    admin_service.get_all_groups.return_value = [group]
    admin_service.get_group.return_value = group
    admin_service.is_group_enabled.return_value = True
    admin_service.get_stats.return_value = {
        "total_messages": 5, "oldest_message": None, "newest_message": None, "cache_entries": 0,
    }
    message_service = AsyncMock()
    message_service.get_available_chats.return_value = [{"chat_id": GROUP_ID, "message_count": 5}]
    alias_service = AsyncMock()
    alias_service.format_list.return_value = "Алиасы: нет"
    alias_service.handle_command.return_value = "Алиасы добавлены"
    gender_service = AsyncMock()
    gender_service.format_list.return_value = "Полы: нет"
    gender_service.handle_command.return_value = "Пол сохранён"

    people = FakeRepos(
        authors={10: ("@kate", 50), 20: ("Иван", 5)},
        aliases={10: ["Катя"]},
        genders={10: "f"},
    )

    mm = MockMessageManager()
    # Same storage wrapper as bot/main.py: one panel for all topics of the chat
    dp = Dispatcher(storage=SharedTopicStorage(JsonMemoryStorage()))
    dp.include_router(create_panel_router(config, message_manager=mm))

    # Records messages that passed through the panel (like the ask router would)
    passed = []
    fallback = Router()

    @fallback.message()
    async def catch_all(message: Message):
        passed.append(message.text)

    dp.include_router(fallback)
    dp.workflow_data.update(
        settings_service=settings_service, admin_service=admin_service,
        message_service=message_service, alias_service=alias_service,
        gender_service=gender_service, analysis_service=AsyncMock(), config=config,
        people_service=people.service(),
    )
    bot = RecordingBot()
    return SimpleNamespace(
        client=BotClient(dp, user_id=ADMIN_ID, chat_id=ADMIN_ID, bot=bot),
        stranger=BotClient(dp, user_id=2, chat_id=2, bot=bot),
        mm=mm, repo=repo, settings=settings_service, targets=targets,
        admin_service=admin_service, alias_service=alias_service,
        gender_service=gender_service, passed=passed, bot=bot, dp=dp, people=people,
    )


async def open_panel(env) -> Message:
    env.mm.reset_history()
    await env.client.send("/admin")
    return env.mm.last_message()


async def click_on(env, message: Message, text: str) -> Message:
    env.mm.reset_history()
    await env.client.click(message, button(text))
    return env.mm.last_message()


@pytest.mark.unit
class TestPanelNavigation:
    async def test_admin_opens_main_screen(self, env):
        message = await open_panel(env)
        assert "Панель управления" in message.text
        assert "env-model" in message.text
        texts = [b.text for b in all_buttons(message)]
        assert "🧠 Модели" in texts and "📊 Анализ" in texts and "✖️ Закрыть" in texts
        # Mini App button is hidden while it is not configured
        assert "🖥 Mini App" not in texts

    async def test_stranger_cannot_open_panel(self, env):
        await env.stranger.send("/admin")
        assert env.mm.sent_messages == []
        assert env.passed == ["/admin"]

    async def test_toggle_bool_setting_from_section(self, env):
        message = await open_panel(env)
        section = await click_on(env, message, "🖼️ Vision")
        toggle = next(b for b in all_buttons(section) if "Распознавание" in b.text)
        assert toggle.text.startswith("✅") and toggle.style == "success"

        updated = await click_on(env, section, "✅ Распознавание")
        assert env.targets.openai_client.vision_enabled is False
        assert env.repo.data["vision_enabled"] == "false"
        toggle = next(b for b in all_buttons(updated) if "Распознавание" in b.text)
        assert toggle.text.startswith("❌") and toggle.style == "danger"

    async def test_option_buttons_mark_current_value(self, env):
        message = await open_panel(env)
        section = await click_on(env, message, "📝 Анализ")
        setting = await click_on(env, section, "max_tokens: 4000")
        assert "Сейчас: <code>4000</code>" in setting.text
        current = next(b for b in all_buttons(setting) if b.text == "4000")
        assert current.disabled is not None and current.callback_data is None

        updated = await click_on(env, setting, "8000")
        assert env.targets.openai_client.get_max_tokens() == 8000
        assert env.repo.data["max_tokens"] == "8000"
        assert "Сохранено" in updated.text
        assert "В .env: <code>4000</code>" in updated.text

    async def test_text_input_validation_and_save(self, env):
        message = await open_panel(env)
        section = await click_on(env, message, "📝 Анализ")
        setting = await click_on(env, section, "max_tokens: 4000")
        prompt = await click_on(env, setting, "✏️ Ввести значение")
        assert "целое число" in prompt.text

        env.mm.reset_history()
        await env.client.send("много")
        assert "Нужно целое число" in env.mm.last_message().text
        assert "max_tokens" not in env.repo.data

        env.mm.reset_history()
        await env.client.send("3000")
        assert env.targets.openai_client.get_max_tokens() == 3000
        assert "Сохранено" in env.mm.last_message().text
        # Text that was consumed by the panel does not reach other handlers
        assert env.passed == []

    async def test_reset_to_env(self, env):
        await env.settings.set("openai_model", "panel-model")
        message = await open_panel(env)
        section = await click_on(env, message, "🧠 Модели")
        setting = await click_on(env, section, "Основная модель: panel-model")
        copy = next(b for b in all_buttons(setting) if b.copy_text)
        assert copy.copy_text.text == "panel-model"

        await click_on(env, setting, "↩️ Сбросить к .env")
        assert env.targets.openai_client.get_model() == "env-model"
        assert "openai_model" not in env.repo.data

    async def test_api_key_is_not_copyable(self, env):
        message = await open_panel(env)
        section = await click_on(env, message, "🔌 Подключение")
        setting = await click_on(env, section, "API-ключ")
        assert not any(b.copy_text for b in all_buttons(setting))
        assert "sk-env-key-1234567890" not in setting.text


@pytest.mark.unit
class TestPanelDoesNotSwallowMessages:
    async def test_plain_text_passes_when_panel_is_open(self, env):
        await open_panel(env)
        await env.client.send("бот, как дела?")
        assert env.passed == ["бот, как дела?"]

    async def test_commands_pass_in_input_state(self, env):
        message = await open_panel(env)
        section = await click_on(env, message, "🎭 Персона")
        persona = await click_on(env, section, "Основная")
        await click_on(env, persona, "✏️ Изменить")
        await env.client.send("/ask вопрос")
        assert env.passed == ["/ask вопрос"]
        assert env.targets.openai_client.get_persona() == DEFAULT_PERSONA


@pytest.mark.unit
class TestPanelScreens:
    async def test_persona_edit_and_reset(self, env):
        message = await open_panel(env)
        section = await click_on(env, message, "🎭 Персона")
        assert "Для анализа" in section.text and "Для общих вопросов" in section.text
        persona = await click_on(env, section, "Основная")
        assert "стандартная" in persona.text
        await click_on(env, persona, "✏️ Изменить")

        env.mm.reset_history()
        await env.client.send("Ты - ворчливый дед\nи <шутник>")
        updated = env.mm.last_message()
        assert env.targets.openai_client.get_persona() == "Ты - ворчливый дед\nи <шутник>"
        assert "своя" in updated.text and "&lt;шутник&gt;" in updated.text

        await click_on(env, updated, "↩️ Стандартная персона")
        assert env.targets.openai_client.get_persona() == DEFAULT_PERSONA
        assert "persona" not in env.repo.data
        # Back leads to the list of personas
        section = await click_on(env, env.mm.last_message(), "⬅️ Назад")
        assert "Для общих вопросов" in section.text

    async def test_analysis_and_simple_personas(self, env):
        message = await open_panel(env)
        section = await click_on(env, message, "🎭 Персона")
        persona = await click_on(env, section, "Для анализа")
        assert "СТИЛЬ СВОДОК" in persona.text
        await click_on(env, persona, "✏️ Изменить")
        await env.client.send("Ты - летописец")
        client = env.targets.openai_client
        assert client.get_analysis_persona() == "Ты - летописец"
        assert client.get_persona() == DEFAULT_PERSONA
        assert env.repo.data["analysis_persona"] == "Ты - летописец"

        section = await click_on(env, env.mm.last_message(), "⬅️ Назад")
        persona = await click_on(env, section, "Для общих вопросов")
        assert "как основная" in persona.text
        await click_on(env, persona, "✏️ Изменить")
        await env.client.send("Ты - справочник")
        assert client.get_simple_persona() == "Ты - справочник"
        await click_on(env, env.mm.last_message(), "↩️ Стандартная персона")
        assert client.get_simple_persona() == ""

    async def test_prompt_rules_edit_show_default_and_reset(self, env):
        message = await open_panel(env)
        section = await click_on(env, message, "🎭 Персона")
        rules = await click_on(env, section, "Правила ответов в группе")
        assert "стандартный" in rules.text and "НАЧАЛО ОТВЕТА" in rules.text
        # Nothing to compare with while the text is the default one
        assert "📄 Текст по умолчанию" not in [b.text for b in all_buttons(rules)]
        await click_on(env, rules, "✏️ Изменить")
        await env.client.send("Отвечай одним словом")
        updated = env.mm.last_message()
        client = env.targets.openai_client
        assert client.get_prompt_text("answer_rules") == "Отвечай одним словом"
        assert "свой" in updated.text and "НАЧАЛО ОТВЕТА" not in updated.text

        shown = await click_on(env, updated, "📄 Текст по умолчанию")
        assert "текст по умолчанию" in shown.text and "НАЧАЛО ОТВЕТА" in shown.text
        back = await click_on(env, shown, "📄 Показать текущий")
        assert "Отвечай одним словом" in back.text

        reset = await click_on(env, back, "↩️ Стандартный текст")
        assert "Возвращён стандартный текст" in reset.text
        assert client.get_prompt_text("answer_rules") == DEFAULT_ANSWER_RULES
        assert "answer_rules" not in env.repo.data

    async def test_analysis_starts_in_background(self, env, monkeypatch):
        started = MagicMock()
        monkeypatch.setattr(windows, "start_analysis_in_background", started)
        message = await open_panel(env)
        analysis = next(b for b in all_buttons(message) if b.text == "📊 Анализ")
        assert analysis.style is None
        chats = await click_on(env, message, "📊 Анализ")
        # Only real chats: analysis of all chats at once was removed
        assert [b.text for b in all_buttons(chats)] == ["Тестовая группа · 5", "⬅️ В меню"]
        periods = await click_on(env, chats, "Тестовая группа · 5")
        main = await click_on(env, periods, "6 ч")

        kwargs = started.call_args.kwargs
        assert kwargs["chat_id_to_analyze"] == GROUP_ID
        assert kwargs["hours"] == 6
        assert kwargs["target_chat_id"] == ADMIN_ID
        assert "Анализ запущен" in main.text

    async def test_group_toggle_and_leave(self, env):
        message = await open_panel(env)
        groups = await click_on(env, message, "👥 Группы")
        group = await click_on(env, groups, "✅ Тестовая группа")
        toggle = next(b for b in all_buttons(group) if "Выключить" in b.text)
        assert toggle.style == "danger"

        await click_on(env, group, "⏸ Выключить бота")
        env.admin_service.toggle_group.assert_awaited_once_with(GROUP_ID, enabled=False)

        group = env.mm.last_message()
        confirm = await click_on(env, group, "🚪 Покинуть группу")
        await click_on(env, confirm, "🚪 Да, выйти")
        env.admin_service.remove_group.assert_awaited_once_with(GROUP_ID)
        assert any(type(call).__name__ == "LeaveChat" for call in env.bot.calls)

    async def test_people_list_and_search(self, env):
        message = await open_panel(env)
        people = await click_on(env, message, "🏷️ Люди")
        texts = [b.text for b in all_buttons(people)]
        assert "♀ @kate · Катя" in texts and "· Иван" in texts
        # Most active first
        assert texts.index("♀ @kate · Катя") < texts.index("· Иван")

        env.mm.reset_history()
        await env.client.send("ива")
        found = env.mm.last_message()
        assert "«ива»: найдено 1" in found.text
        texts = [b.text for b in all_buttons(found)]
        assert "· Иван" in texts and "♀ @kate · Катя" not in texts
        # Search text is consumed by the panel
        assert env.passed == []

        cleared = await click_on(env, found, "✖️ Сбросить поиск")
        assert "♀ @kate · Катя" in [b.text for b in all_buttons(cleared)]

    async def test_username_opens_person_and_edit(self, env):
        message = await open_panel(env)
        await click_on(env, message, "🏷️ Люди")
        env.mm.reset_history()
        await env.client.send("@KATE")
        person = env.mm.last_message()
        assert "👤 <b>@kate</b>" in person.text and "Пол: женский" in person.text
        current = next(b for b in all_buttons(person) if b.text == "♀ Женский")
        assert current.disabled is not None

        person = await click_on(env, person, "♂ Мужской")
        assert env.people.genders[10] == "m"
        person = await click_on(env, person, "Не задан")
        assert 10 not in env.people.genders

        prompt = await click_on(env, person, "➕ Добавить алиасы")
        assert "через запятую" in prompt.text
        env.mm.reset_history()
        await env.client.send("Кети, катя")
        person = env.mm.last_message()
        assert env.people.aliases[10] == ["Катя", "Кети"]
        assert "Алиасы сохранены" in person.text

        person = await click_on(env, person, "✖ Катя")
        assert env.people.aliases[10] == ["Кети"]
        await click_on(env, person, "🧹 Удалить все алиасы")
        assert 10 not in env.people.aliases

    async def test_open_person_from_list(self, env):
        message = await open_panel(env)
        people = await click_on(env, message, "🏷️ Люди")
        person = await click_on(env, people, "· Иван")
        assert "👤 <b>Иван</b>" in person.text and "Алиасы: нет" in person.text
        assert not any("Удалить все" in b.text for b in all_buttons(person))
        back = await click_on(env, person, "⬅️ К списку")
        assert "🏷️ <b>Люди</b>" in back.text

    async def test_clear_db_needs_confirmation(self, env):
        message = await open_panel(env)
        stats = await click_on(env, message, "📈 Статистика")
        assert "Сообщений: <b>5</b>" in stats.text
        confirm = await click_on(env, stats, "🗑️ Очистить базу")
        env.admin_service.clear_database.assert_not_awaited()
        await click_on(env, confirm, "🗑️ Да, удалить всё")
        env.admin_service.clear_database.assert_awaited_once()

    async def test_stale_buttons_open_fresh_panel(self, env):
        message = await open_panel(env)
        stale_markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="old", callback_data="deadbeef\x1dsec:models"),
        ]])
        stale = message.model_copy(update={"reply_markup": stale_markup})
        env.mm.reset_history()
        await env.client.click(stale, InlineButtonTextLocator("old"))
        assert "Панель управления" in env.mm.last_message().text
