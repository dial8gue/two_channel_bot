"""Plugin system (plugins/) and the Wikipedia plugin."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.enums import ParseMode
from aiogram.filters import CommandObject
from aiogram.types import Chat, Message, User

import bot.commands as commands
from database.connection import DatabaseConnection
from database.plugin_repository import PluginDataRepository
from plugins import PLUGINS, validate
from plugins.base import Plugin, PluginContext, PluginStorage, plugin_setting
from plugins.wikipedia import (
    GROUP_COOLDOWN_KEY, GROUP_KEY, GUEST_COOLDOWN_KEY, GUEST_KEY, LANGUAGE_KEY,
    PRIVATE_COOLDOWN_KEY, PRIVATE_KEY,
)
from plugins.wikipedia import router as wiki
from plugins.wikipedia.service import WikipediaArticle, WikipediaService
from services.settings_service import (
    SETTINGS_BY_KEY, SettingsService, group_sections, main_sections, plugin_sections,
)
from services.settings_spec import KIND_BOOL, Section
from tests.unit.test_panel import all_buttons, click_on, env, open_panel  # noqa: F401
from tests.unit.test_settings_service import FakeConfigRepo, _targets
from tests.unit.test_webapp import app_env, auth  # noqa: F401
from utils.i18n import LANG_EN

USER_ID = 501
GROUP = -100777
OTHER_GROUP = -100888


class FakeGroupRepo:
    def __init__(self):
        self.data = {}

    async def get_all(self):
        return [(c, k, v) for (c, k), v in sorted(self.data.items())]

    async def set(self, chat_id, key, value):
        self.data[(chat_id, key)] = value

    async def delete(self, chat_id, key):
        self.data.pop((chat_id, key), None)


class FakePluginRepo:
    def __init__(self):
        self.data = {}

    async def get(self, plugin, scope_id, key):
        return self.data.get((plugin, scope_id, key))

    async def set(self, plugin, scope_id, key, value):
        self.data[(plugin, scope_id, key)] = value

    async def delete(self, plugin, scope_id, key):
        self.data.pop((plugin, scope_id, key), None)


def _settings():
    return SettingsService(FakeConfigRepo(), _targets(), group_repository=FakeGroupRepo())


def _storage():
    repo = FakePluginRepo()
    return PluginStorage(repo, "wikipedia"), repo


def _chat(chat_id=USER_ID, kind="private"):
    return Chat(id=chat_id, type=kind)


def _user(language_code=None):
    return User(id=USER_ID, is_bot=False, first_name="Alice", language_code=language_code)


def _message(chat=None, user=None):
    message = MagicMock(spec=Message)
    message.chat = chat or _chat()
    message.from_user = user or _user()
    message.message_thread_id = None
    message.is_topic_message = None
    message.answer = AsyncMock()
    message.edit_text = AsyncMock()
    message.bot = MagicMock(send_chat_action=AsyncMock())
    return message


def _callback(data, message):
    callback = MagicMock()
    callback.data = data
    callback.message = message
    callback.from_user = message.from_user
    callback.answer = AsyncMock()
    return callback


ARTICLE = WikipediaArticle(title="A & B", extract="Text <i>", url="https://ru.wikipedia.org/wiki/A")


def _handlers(article=ARTICLE):
    service = MagicMock(get_random_article=AsyncMock(return_value=article))
    storage, repo = _storage()
    return wiki.WikipediaHandlers(service, storage), service, repo


# ---------------------------------------------------------------------- #
# Loader and registry                                                    #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestPluginRegistry:
    def test_wikipedia_is_discovered(self):
        assert [p.id for p in PLUGINS] == ["wikipedia"]
        assert [s.id for s in plugin_sections()] == ["wikipedia"]
        assert "wikipedia" not in [s.id for s in main_sections()]
        assert "wikipedia" in [s.id for s in group_sections()]
        assert {PRIVATE_KEY, GROUP_KEY, LANGUAGE_KEY} <= set(SETTINGS_BY_KEY)

    def test_validate_rejects_bad_declarations(self):
        def make(section=None, settings=()):
            return Plugin(id="demo", section=section or Section("demo", "Demo", plugin=True),
                          settings=settings, create_router=lambda ctx: None)

        validate(make(settings=(plugin_setting("demo", "on", False, label="On", kind=KIND_BOOL),)))
        with pytest.raises(ValueError):
            validate(make(section=Section("demo", "Demo")))
        with pytest.raises(ValueError):
            validate(make(settings=(plugin_setting("other", "on", False, label="On", kind=KIND_BOOL),)))

    async def test_defaults_and_group_override(self):
        settings = _settings()
        assert settings.get(PRIVATE_KEY) is False
        assert settings.get(GROUP_KEY, GROUP) is False
        assert settings.get(LANGUAGE_KEY, GROUP) == "ru"

        await settings.set(GROUP_KEY, True)
        await settings.set(LANGUAGE_KEY, "en", chat_id=GROUP)
        await settings.set(GROUP_KEY, False, chat_id=OTHER_GROUP)
        assert settings.get(GROUP_KEY, GROUP) is True
        assert settings.get(GROUP_KEY, OTHER_GROUP) is False
        assert settings.get(LANGUAGE_KEY, GROUP) == "en"
        assert settings.get(LANGUAGE_KEY, OTHER_GROUP) == "ru"
        assert settings.config_repository.data[GROUP_KEY] == "true"

    async def test_saved_values_load_and_reset_to_code_default(self):
        repo = FakeConfigRepo()
        repo.data[PRIVATE_KEY] = "true"
        settings = SettingsService(repo, _targets())
        await settings.load_all()
        assert settings.get(PRIVATE_KEY) is True
        assert await settings.reset(PRIVATE_KEY) is False

    def test_language_names_are_not_translated(self):
        info = _settings().describe(LANGUAGE_KEY, lang=LANG_EN)
        assert info["display"] == "Русский"
        assert info["label"] == "Language in groups"
        assert info["plugin"] is True
        assert "English" in [o["text"] for o in info["options"]]

    async def test_plugin_storage_table(self, tmp_path):
        db = DatabaseConnection(str(tmp_path / "bot.db"))
        await db.init_db()
        try:
            storage = PluginStorage(PluginDataRepository(db), "wikipedia")
            assert await storage.get(USER_ID, "language") is None
            await storage.set(USER_ID, "language", "de")
            await storage.set(USER_ID, "language", "en")
            assert await storage.get(USER_ID, "language") == "en"
            # Data of another plugin is separate
            assert await PluginStorage(PluginDataRepository(db), "other").get(USER_ID, "language") is None
            await storage.delete(USER_ID, "language")
            assert await storage.get(USER_ID, "language") is None
        finally:
            await db.close()

    async def test_router_registers_shutdown(self):
        context = PluginContext(config=SimpleNamespace(), storage=_storage()[0])
        router = PLUGINS[0].create_router(context)
        assert router.name == "plugin_wikipedia"
        assert len(context.shutdown_callbacks) == 1
        await context.shutdown_callbacks[0]()


# ---------------------------------------------------------------------- #
# Command menus                                                          #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestPluginMenus:
    @pytest.fixture(autouse=True)
    def _reset_getter(self):
        yield
        commands.use_settings(None)

    def test_hidden_without_settings_and_when_off(self):
        assert [c.command for c in commands.private_commands()] == ["clear", "delete"]
        values = {PRIVATE_KEY: False, GROUP_KEY: False}
        commands.use_settings(values.get)
        assert commands.plugin_commands(commands.PRIVATE_SCOPE) == []
        assert commands.plugin_commands(commands.GROUP_SCOPE) == []

    def test_shown_by_scope(self):
        values = {PRIVATE_KEY: True, GROUP_KEY: False}
        commands.use_settings(values.get)
        assert [c.command for c in commands.private_commands()] == ["clear", "delete", "wiki"]
        assert "wiki" not in [c.command for c in commands.group_commands()]
        values[GROUP_KEY] = True
        assert [c.command for c in commands.group_commands()][-1] == "wiki"
        admin = {c.command: c.description for c in commands.admin_private_commands(LANG_EN)}
        assert admin["wiki"] == "Random Wikipedia article"
        assert "wiki" in [c.command for c in commands.admin_group_commands()]
        assert commands.plugin_menu_keys() == {PRIVATE_KEY, GROUP_KEY}

    async def test_set_all_commands_includes_plugins(self):
        commands.use_settings({PRIVATE_KEY: True, GROUP_KEY: True}.get)
        bot = MagicMock(set_my_commands=AsyncMock())
        await commands.set_all_commands(bot, 1, [], "ru")
        first, second = bot.set_my_commands.await_args_list[:2]
        assert "wiki" in [c.command for c in first.kwargs["commands"]]
        assert "wiki" in [c.command for c in second.kwargs["commands"]]


# ---------------------------------------------------------------------- #
# Wikipedia plugin                                                       #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestWikipediaLogic:
    async def test_is_enabled_per_chat_type(self):
        settings = _settings()
        assert not wiki.is_enabled(_chat(), settings)
        assert not wiki.is_enabled(_chat(GROUP, "supergroup"), settings)
        await settings.set(PRIVATE_KEY, True)
        assert wiki.is_enabled(_chat(), settings)
        assert not wiki.is_enabled(_chat(GROUP, "supergroup"), settings)
        await settings.set(GROUP_KEY, True, chat_id=GROUP)
        assert wiki.is_enabled(_chat(GROUP, "supergroup"), settings)
        assert not wiki.is_enabled(_chat(OTHER_GROUP, "group"), settings)
        assert not wiki.is_enabled(_chat(-100, "channel"), settings)
        assert not wiki.is_enabled(_chat(), None)

    async def test_user_language(self):
        storage, _ = _storage()
        assert await wiki.user_language(storage, _user()) == "ru"
        assert await wiki.user_language(storage, _user("de")) == "de"
        assert await wiki.user_language(storage, _user("pt-BR")) == "pt"
        assert await wiki.user_language(storage, _user("xx")) == "ru"
        await storage.set(USER_ID, wiki.LANGUAGE_STORAGE_KEY, "ja")
        assert await wiki.user_language(storage, _user("de")) == "ja"

    async def test_chat_language_in_group_uses_setting(self):
        settings = _settings()
        storage, _ = _storage()
        await storage.set(USER_ID, wiki.LANGUAGE_STORAGE_KEY, "ja")
        group = _chat(GROUP, "supergroup")
        assert await wiki.chat_language(group, _user(), settings, storage) == "ru"
        await settings.set(LANGUAGE_KEY, "fr", chat_id=GROUP)
        assert await wiki.chat_language(group, _user(), settings, storage) == "fr"
        assert await wiki.chat_language(_chat(), _user(), settings, storage) == "ja"

    def test_article_text_escapes_html(self):
        text = wiki.article_text(ARTICLE)
        assert text.startswith("<b>A &amp; B</b>")
        assert "Text &lt;i&gt;" in text
        assert '<a href="https://ru.wikipedia.org/wiki/A">' in text

    def test_service_parse(self):
        data = {"title": "T", "extract": "E", "content_urls": {"desktop": {"page": "https://x"}}}
        assert WikipediaService.parse(data) == WikipediaArticle("T", "E", "https://x")
        assert WikipediaService.parse({"title": "T"}) is None


@pytest.mark.unit
class TestWikipediaHandlers:
    async def test_wiki_in_private_uses_user_language(self):
        handlers, service, repo = _handlers()
        repo.data[("wikipedia", USER_ID, "language")] = "en"
        message = _message()
        await handlers.wiki(message, _settings())
        service.get_random_article.assert_awaited_once_with("en")
        kwargs = message.answer.await_args.kwargs
        assert kwargs["parse_mode"] == ParseMode.HTML
        assert kwargs["link_preview_options"].is_disabled is False
        buttons = [b.callback_data for b in kwargs["reply_markup"].inline_keyboard[0]]
        assert buttons == [wiki.CALLBACK_MORE, wiki.CALLBACK_LANGUAGES]

    async def test_wiki_in_group_has_no_language_button(self):
        handlers, service, _ = _handlers()
        settings = _settings()
        await settings.set(LANGUAGE_KEY, "de", chat_id=GROUP)
        message = _message(chat=_chat(GROUP, "supergroup"))
        await handlers.wiki(message, settings)
        service.get_random_article.assert_awaited_once_with("de")
        buttons = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0]
        assert [b.callback_data for b in buttons] == [wiki.CALLBACK_MORE]

    async def test_wiki_with_language_in_group(self):
        handlers, service, repo = _handlers()
        settings = _settings()
        message = _message(chat=_chat(GROUP, "supergroup"))
        await handlers.wiki(message, settings, CommandObject(command="wiki", args="EN"))
        service.get_random_article.assert_awaited_once_with("en")
        # "More" keeps the asked language; nothing is saved
        buttons = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0]
        assert [b.callback_data for b in buttons] == ["wiki:more:en"]
        assert repo.data == {} and settings.get(LANGUAGE_KEY, GROUP) == "ru"

        await handlers.wiki(message, settings, CommandObject(command="wiki", args="xx"))
        assert "Неизвестный язык" in message.answer.await_args.args[0]
        assert service.get_random_article.await_count == 1

    async def test_more_with_fixed_language(self):
        handlers, service, _ = _handlers()
        settings = _settings()
        await settings.set(GROUP_KEY, True)
        message = _message(chat=_chat(GROUP, "supergroup"))
        await handlers.more(_callback("wiki:more:ja", message), settings)
        service.get_random_article.assert_awaited_once_with("ja")
        buttons = message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0]
        assert buttons[0].callback_data == "wiki:more:ja"

    async def test_group_article_shows_who_asked(self):
        handlers, service, _ = _handlers()
        settings = _settings()
        await settings.set(GROUP_KEY, True)
        bot_user = User(id=999, is_bot=True, first_name="Bot")
        message = _message(chat=_chat(GROUP, "supergroup"), user=bot_user)
        callback = _callback(wiki.CALLBACK_MORE, message)
        callback.from_user = User(id=USER_ID, is_bot=False, first_name="Bob", last_name="<x>")
        await handlers.more(callback, settings)
        text = message.answer.await_args.args[0]
        # The presser, not the author of the bot's message; plain escaped name, no mention link
        assert text.endswith(
            "Text &lt;i&gt;\n\n🙋 По запросу Bob &lt;x&gt;\n"
            '<a href="https://ru.wikipedia.org/wiki/A">Читать полностью</a>'
        )
        assert "tg://" not in text

        group_message = _message(chat=_chat(OTHER_GROUP, "group"))
        await handlers.wiki(group_message, settings)
        assert "\n🙋 По запросу Alice\n<a " in group_message.answer.await_args.args[0]
        private = _message()
        await handlers.wiki(private, settings)
        assert "По запросу" not in private.answer.await_args.args[0]

    async def test_group_fetch_error_shows_who_asked(self):
        handlers, _, _ = _handlers(article=None)
        message = _message(chat=_chat(GROUP, "supergroup"))
        await handlers.wiki(message, _settings())
        assert message.answer.await_args.args[0] == (
            wiki.TEXT_FETCH_ERROR + "\n🙋 По запросу Alice"
        )

    def test_parse_more(self):
        assert wiki.parse_more("wiki:more") == (True, None)
        assert wiki.parse_more("wiki:more:de") == (True, "de")
        # An unknown code falls back to the chat's language
        assert wiki.parse_more("wiki:more:zz") == (True, None)
        assert wiki.parse_more("wiki:langs") == (False, None)
        assert wiki.parse_more(None) == (False, None)

    async def test_fetch_error(self):
        handlers, _, _ = _handlers(article=None)
        message = _message()
        await handlers.wiki(message, _settings())
        assert message.answer.await_args.args[0] == wiki.TEXT_FETCH_ERROR

    def test_no_wiki_lang_command(self):
        # The language is picked with the button under an article
        assert [c.command for c in PLUGINS[0].commands] == ["wiki"]
        assert not hasattr(wiki.WikipediaHandlers, "wiki_language")

    @staticmethod
    def _topic(title, needs_title=True):
        thread_service = MagicMock(
            needs_title=AsyncMock(return_value=needs_title),
            get_thread=AsyncMock(return_value=SimpleNamespace(title=title)),
            set_title=AsyncMock(),
        )
        message = _message()
        message.message_thread_id = 42
        message.bot.edit_forum_topic = AsyncMock()
        return thread_service, message

    @pytest.mark.parametrize("title", ["/wiki", "/wiki en", "/WIKI", "/wiki@SomeBot"])
    async def test_topic_opened_by_command_is_renamed(self, title):
        handlers, _, _ = _handlers()
        thread_service, message = self._topic(title)
        await handlers.name_topic(message, thread_service)
        message.bot.edit_forum_topic.assert_awaited_once_with(
            chat_id=USER_ID, message_thread_id=42, name=wiki.TOPIC_TITLE,
        )
        thread_service.set_title.assert_awaited_once_with(USER_ID, 42, wiki.TOPIC_TITLE, auto=True)

    @pytest.mark.parametrize("title, needs_title", [
        ("/wikipedia", True),         # another command
        ("/wiki_lang", True),         # removed command
        ("Вопрос про /wiki", True),   # the topic began with something else
        ("/wiki", False),             # named by the user, already renamed or titles off
    ])
    async def test_other_topics_keep_their_name(self, title, needs_title):
        handlers, _, _ = _handlers()
        thread_service, message = self._topic(title, needs_title)
        await handlers.name_topic(message, thread_service)
        message.bot.edit_forum_topic.assert_not_awaited()
        thread_service.set_title.assert_not_awaited()

    async def test_no_rename_outside_private_topics(self):
        handlers, _, _ = _handlers()
        thread_service, message = self._topic("/wiki")
        message.message_thread_id = None
        await handlers.name_topic(message, thread_service)
        group_service, group_message = self._topic("/wiki")
        group_message.chat = _chat(GROUP, "supergroup")
        await handlers.name_topic(group_message, group_service)
        await handlers.name_topic(message, None)
        thread_service.needs_title.assert_not_awaited()
        group_service.needs_title.assert_not_awaited()

    async def test_rename_failure_is_only_logged(self):
        handlers, _, _ = _handlers()
        thread_service, message = self._topic("/wiki")
        message.bot.edit_forum_topic.side_effect = RuntimeError("topic gone")
        await handlers.name_topic(message, thread_service)
        thread_service.set_title.assert_not_awaited()

    async def test_language_button(self):
        handlers, _, repo = _handlers()
        settings = _settings()
        await settings.set(PRIVATE_KEY, True)
        message = _message()
        await handlers.set_language(_callback(f"{wiki.CALLBACK_LANGUAGE}fr", message), settings)
        assert repo.data[("wikipedia", USER_ID, "language")] == "fr"
        message.edit_text.assert_awaited_once()
        # Unknown codes are ignored
        await handlers.set_language(_callback(f"{wiki.CALLBACK_LANGUAGE}zz", message), settings)
        assert repo.data[("wikipedia", USER_ID, "language")] == "fr"

    async def test_buttons_do_nothing_when_plugin_is_off(self):
        handlers, service, repo = _handlers()
        settings = _settings()
        message = _message()
        await handlers.more(_callback(wiki.CALLBACK_MORE, message), settings)
        await handlers.set_language(_callback(f"{wiki.CALLBACK_LANGUAGE}fr", message), settings)
        service.get_random_article.assert_not_awaited()
        assert repo.data == {}

    async def test_more_in_group_respects_disabled_group_and_cooldown(self):
        handlers, service, _ = _handlers()
        settings = _settings()
        await settings.set(GROUP_KEY, True)
        message = _message(chat=_chat(GROUP, "supergroup"))
        admin_service = AsyncMock()
        admin_service.is_group_enabled.return_value = False
        await handlers.more(_callback(wiki.CALLBACK_MORE, message), settings, admin_service)
        service.get_random_article.assert_not_awaited()

        admin_service.is_group_enabled.return_value = True
        await handlers.more(_callback(wiki.CALLBACK_MORE, message), settings, admin_service)
        assert service.get_random_article.await_count == 1
        callback = _callback(wiki.CALLBACK_MORE, message)
        await handlers.more(callback, settings, admin_service)
        assert service.get_random_article.await_count == 1
        callback.answer.assert_awaited_once_with(wiki.TEXT_COOLDOWN.format(seconds=3))


# ---------------------------------------------------------------------- #
# Admin panel and Mini App                                               #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestPluginScreens:
    async def test_panel_plugins_screen(self, env):
        main = await open_panel(env)
        texts = [b.text for b in all_buttons(main)]
        assert "🧩 Плагины" in texts
        # Plugin sections are not in the main settings menu
        assert "📖 Википедия" not in texts

        plugins = await click_on(env, main, "🧩 Плагины")
        assert "Википедия" in plugins.text
        section = await click_on(env, plugins, "📖 Википедия")
        assert "Язык в группах" in section.text
        assert "⬅️ Плагины" in [b.text for b in all_buttons(section)]

        await click_on(env, section, "❌ В личке")
        assert env.settings.get(PRIVATE_KEY) is True
        assert env.repo.data[PRIVATE_KEY] == "true"

        back = await click_on(env, section, "⬅️ Плагины")
        assert "Плагины" in back.text and "В личке ✅" in back.text

    async def test_webapp_state_marks_plugin_sections(self, app_env):
        response = await app_env.client.get("/api/state", headers=auth())
        sections = {s["id"]: s for s in (await response.json())["sections"]}
        assert sections["wikipedia"]["plugin"] is True
        assert sections["wikipedia"]["primary"] == PRIVATE_KEY
        assert sections["models"]["plugin"] is False

        response = await app_env.client.post(
            f"/api/settings/{GROUP_KEY}", json={"value": True}, headers=auth(),
        )
        assert response.status == 200
        assert (await response.json())["value"] is True

@pytest.mark.unit
class TestWikipediaRouting:
    async def test_wiki_goes_through_the_router_only_when_enabled(self, monkeypatch):
        from aiogram import Dispatcher, Router
        from aiogram.methods import SendMessage
        from aiogram_dialog.test_tools import BotClient
        from tests.unit.test_panel import RecordingBot

        monkeypatch.setattr(WikipediaService, "get_random_article", AsyncMock(return_value=ARTICLE))
        settings = _settings()
        context = PluginContext(config=SimpleNamespace(), storage=_storage()[0])
        passed = []
        fallback = Router()

        @fallback.message()
        async def catch_all(message: Message):
            passed.append(message.text)

        dp = Dispatcher()
        dp.include_router(PLUGINS[0].create_router(context))
        dp.include_router(fallback)
        dp.workflow_data.update(settings_service=settings)
        bot = RecordingBot()
        client = BotClient(dp, user_id=USER_ID, chat_id=USER_ID, bot=bot)

        # Off: the command goes on to the other routers as before
        await client.send("/wiki")
        assert passed == ["/wiki"]

        await settings.set(PRIVATE_KEY, True)
        await settings.set(PRIVATE_COOLDOWN_KEY, 0)
        await client.send("/wiki")
        assert passed == ["/wiki"]
        sent = [c for c in bot.calls if isinstance(c, SendMessage)]
        assert len(sent) == 1 and "<b>A &amp; B</b>" in sent[0].text

        # The language argument reaches the handler through CommandObject
        await client.send("/wiki de")
        assert WikipediaService.get_random_article.await_args.args[-1] == "de"

@pytest.mark.unit
class TestWikipediaGuest:
    @staticmethod
    def _guest_message(language_code=None):
        message = MagicMock(spec=Message)
        message.from_user = _user(language_code)
        message.guest_bot_caller_user = None
        message.answer_guest_query = AsyncMock()
        return message

    @staticmethod
    def _content(message):
        return message.answer_guest_query.await_args.kwargs["result"].input_message_content

    async def test_off_by_default_and_only_for_wiki_commands(self):
        handlers, service, _ = _handlers()
        settings = _settings()
        message = self._guest_message()
        assert await handlers.guest(message, "/wiki", settings) is False
        await settings.set(GUEST_KEY, True)
        assert await handlers.guest(message, "what is wiki?", settings) is False
        assert await handlers.guest(message, "/wikipedia", settings) is False
        service.get_random_article.assert_not_awaited()
        message.answer_guest_query.assert_not_awaited()

    async def test_article_without_buttons_in_users_language(self):
        handlers, service, repo = _handlers()
        settings = _settings()
        await settings.set(GUEST_KEY, True)
        repo.data[("wikipedia", USER_ID, "language")] = "de"
        message = self._guest_message()
        assert await handlers.guest(message, "/wiki", settings) is True
        service.get_random_article.assert_awaited_once_with("de")
        result = message.answer_guest_query.await_args.kwargs["result"]
        assert result.reply_markup is None
        content = result.input_message_content
        assert content.parse_mode == ParseMode.HTML and "<b>A &amp; B</b>" in content.message_text
        assert content.link_preview_options.is_disabled is False

    async def test_one_off_language_and_errors(self):
        handlers, service, repo = _handlers()
        settings = _settings()
        await settings.set(GUEST_KEY, True)
        await settings.set(GUEST_COOLDOWN_KEY, 0)
        message = self._guest_message("en")
        await handlers.guest(message, "/wiki@mybot JA", settings)
        service.get_random_article.assert_awaited_once_with("ja")
        assert repo.data == {}

        await handlers.guest(message, "/wiki xx", settings)
        assert "Неизвестный язык" in self._content(message).message_text
        # Not a plugin query any more: it goes on to the model
        assert await handlers.guest(message, "/wiki_lang", settings) is False
        assert service.get_random_article.await_count == 1

        handlers.service.get_random_article.return_value = None
        await handlers.guest(message, "/wiki", settings)
        assert self._content(message).message_text == wiki.TEXT_FETCH_ERROR

    async def test_router_registers_guest_handler(self):
        context = PluginContext(config=SimpleNamespace(), storage=_storage()[0])
        PLUGINS[0].create_router(context)
        assert len(context.guest_handlers) == 1
        await context.shutdown_callbacks[0]()

class _FakeResponse:
    def __init__(self, status, headers=None, data=None):
        self.status = status
        self.headers = headers or {}
        self._data = data

    async def json(self):
        return self._data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def get(self, url):
        self.calls += 1
        return self.responses.pop(0)


@pytest.mark.unit
class TestWikipediaRateLimit:
    def _service(self, responses):
        service = WikipediaService()
        session = _FakeSession(responses)
        service._get_session = AsyncMock(return_value=session)
        return service, session

    def test_user_agent_has_contact(self):
        assert "(https://github.com/" in WikipediaService.USER_AGENT

    async def test_429_pauses_requests_for_retry_after(self):
        data = {"title": "T", "content_urls": {"desktop": {"page": "https://x"}}}
        service, session = self._service([
            _FakeResponse(429, {"Retry-After": "33"}),
            _FakeResponse(200, data=data),
        ])
        assert await service.get_random_article("ru") is None
        # No retry after a 429, and no requests during the pause
        assert session.calls == 1
        assert 30 <= service.retry_after() <= 33
        assert await service.get_random_article("en") is None
        assert session.calls == 1

        service._blocked_until = 0
        assert (await service.get_random_article("ru")).title == "T"
        assert service.retry_after() == 0

    async def test_429_without_header_uses_default(self):
        service, _ = self._service([_FakeResponse(429, {"Retry-After": "soon"})])
        await service.get_random_article("ru")
        assert 0 < service.retry_after() <= WikipediaService.DEFAULT_RETRY_AFTER_SECONDS

    async def test_other_errors_are_retried(self):
        service, session = self._service([_FakeResponse(503), _FakeResponse(503)])
        service.RETRY_DELAY_SECONDS = 0
        assert await service.get_random_article("ru") is None
        assert session.calls == 2 and service.retry_after() == 0

    async def test_user_sees_the_pause(self):
        handlers, service, _ = _handlers(article=None)
        service.retry_after = MagicMock(return_value=25)
        message = _message()
        await handlers.wiki(message, _settings())
        assert message.answer.await_args.args[0] == wiki.TEXT_RATE_LIMITED.format(seconds=25)

@pytest.mark.unit
class TestWikipediaCooldowns:
    def test_cooldowns_hit(self, monkeypatch):
        now = [1000.0]
        monkeypatch.setattr(wiki.time, "monotonic", lambda: now[0])
        cooldowns = wiki.Cooldowns()
        assert cooldowns.hit(("p", 1), 10) == 0
        now[0] += 4
        assert cooldowns.hit(("p", 1), 10) == 6
        # Other keys and a zero limit are independent
        assert cooldowns.hit(("p", 2), 10) == 0
        assert cooldowns.hit(("p", 1), 0) == 0
        now[0] += 6
        assert cooldowns.hit(("p", 1), 10) == 0

    async def test_private_per_user_and_admin_is_exempt(self):
        handlers, service, _ = _handlers()
        handlers.admin_id = 999
        settings = _settings()
        await settings.set(PRIVATE_COOLDOWN_KEY, 30)
        message = _message()
        await handlers.wiki(message, settings)
        await handlers.wiki(message, settings)
        assert service.get_random_article.await_count == 1
        assert message.answer.await_args.args[0].startswith("⏳ Подожди")

        admin = _message(user=User(id=999, is_bot=False, first_name="Admin"))
        await handlers.wiki(admin, settings)
        await handlers.wiki(admin, settings)
        assert service.get_random_article.await_count == 3

    async def test_group_limit_is_per_chat_and_per_group_setting(self):
        handlers, service, _ = _handlers()
        settings = _settings()
        await settings.set(GROUP_COOLDOWN_KEY, 0, chat_id=OTHER_GROUP)
        group = _message(chat=_chat(GROUP, "supergroup"))
        await handlers.wiki(group, settings)
        # Another member of the same group waits too
        other_member = _message(chat=_chat(GROUP, "supergroup"),
                                user=User(id=777, is_bot=False, first_name="Bob"))
        await handlers.wiki(other_member, settings)
        assert service.get_random_article.await_count == 1
        # A group with the limit off
        free = _message(chat=_chat(OTHER_GROUP, "supergroup"))
        await handlers.wiki(free, settings)
        await handlers.wiki(free, settings)
        assert service.get_random_article.await_count == 3

    async def test_guest_limit(self):
        handlers, service, _ = _handlers()
        settings = _settings()
        await settings.set(GUEST_KEY, True)
        message = TestWikipediaGuest._guest_message(None)
        assert await handlers.guest(message, "/wiki", settings) is True
        assert await handlers.guest(message, "/wiki", settings) is True
        assert service.get_random_article.await_count == 1
        content = message.answer_guest_query.await_args.kwargs["result"].input_message_content
        assert content.message_text.startswith("⏳ Подожди")
        await settings.set(GUEST_COOLDOWN_KEY, 0)
        await handlers.guest(message, "/wiki", settings)
        assert service.get_random_article.await_count == 2

    def test_defaults(self):
        settings = _settings()
        assert settings.get(PRIVATE_COOLDOWN_KEY) == 3
        assert settings.get(GROUP_COOLDOWN_KEY, GROUP) == 3
        assert settings.get(GUEST_COOLDOWN_KEY) == 10