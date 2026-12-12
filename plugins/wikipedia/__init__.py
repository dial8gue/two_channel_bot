"""
Wikipedia plugin: a random Wikipedia article on /wiki.

Private chats and groups are switched on separately. In a private chat every
user picks the article language (/wiki_lang or the button under an article);
in groups the language is a setting of the plugin (Russian by default) that
the admin can change for a single group.
"""
from plugins.base import Plugin, PluginCommand, plugin_setting
from services.settings_spec import KIND_BOOL, KIND_CHOICE, KIND_INT, Section


PLUGIN_ID = "wikipedia"
PRIVATE_KEY = "wikipedia_private_enabled"
GROUP_KEY = "wikipedia_group_enabled"
GUEST_KEY = "wikipedia_guest_enabled"
PRIVATE_COOLDOWN_KEY = "wikipedia_private_cooldown_seconds"
GROUP_COOLDOWN_KEY = "wikipedia_group_cooldown_seconds"
GUEST_COOLDOWN_KEY = "wikipedia_guest_cooldown_seconds"
MAX_COOLDOWN_SECONDS = 3600
LANGUAGE_KEY = "wikipedia_group_language"

DEFAULT_LANGUAGE = "ru"
# Wikipedia language editions offered in the pickers, with native names
LANGUAGES = (
    ("ru", "Русский"),
    ("uk", "Українська"),
    ("be", "Беларуская"),
    ("en", "English"),
    ("de", "Deutsch"),
    ("fr", "Français"),
    ("es", "Español"),
    ("it", "Italiano"),
    ("pl", "Polski"),
    ("pt", "Português"),
    ("ja", "日本語"),
    ("zh", "中文"),
)
LANGUAGE_NAMES = dict(LANGUAGES)


def _create_router(context):
    # Imported here: plugin discovery must not pull in aiogram handlers
    from plugins.wikipedia.router import create_wikipedia_router
    return create_wikipedia_router(context)


plugin = Plugin(
    id=PLUGIN_ID,
    section=Section(
        PLUGIN_ID, "📖 Википедия",
        "Случайная статья из Википедии по команде /wiki.",
        primary=PRIVATE_KEY, plugin=True,
    ),
    settings=(
        plugin_setting(
            PLUGIN_ID, "private_enabled", False,
            label="В личке", kind=KIND_BOOL,
            help="Команды /wiki и /wiki_lang в личном чате с ботом для всех пользователей. "
                 "Язык статей каждый выбирает себе сам.",
        ),
        plugin_setting(
            PLUGIN_ID, "private_cooldown_seconds", 3,
            label="Антиспам в личке", kind=KIND_INT, unit="сек",
            presets=(0, 3, 10, 30), min_value=0, max_value=MAX_COOLDOWN_SECONDS,
            help="Пауза между статьями для одного пользователя в личке. "
                 "На админа не действует. 0 — без паузы.",
        ),
        plugin_setting(
            PLUGIN_ID, "group_enabled", False,
            label="В группах", kind=KIND_BOOL, per_group=True,
            help="Команда /wiki в группах. Для отдельной группы можно задать своё значение "
                 "в её настройках.",
        ),
        plugin_setting(
            PLUGIN_ID, "group_language", DEFAULT_LANGUAGE,
            label="Язык в группах", kind=KIND_CHOICE, per_group=True,
            choices=LANGUAGES, native_choices=True,
            help="Язык статей в группах. Статью на другом языке участник получит командой "
                 "/wiki с кодом языка, например /wiki en. В личке каждый выбирает язык сам.",
        ),
        plugin_setting(
            PLUGIN_ID, "group_cooldown_seconds", 3,
            label="Антиспам в группах", kind=KIND_INT, unit="сек", per_group=True,
            presets=(0, 3, 10, 30, 60), min_value=0, max_value=MAX_COOLDOWN_SECONDS,
            help="Не чаще одной статьи за столько секунд на всю группу: и /wiki, и кнопка "
                 "«Ещё». Действует на всех, включая админа. 0 — без паузы.",
        ),
        plugin_setting(
            PLUGIN_ID, "guest_enabled", False,
            label="В Guest Mode", kind=KIND_BOOL,
            help="«@бот /wiki» в чатах, где бота нет. Работает, только если включён Guest Mode. "
                 "Язык — выбранный в личке через /wiki_lang, или разовый: /wiki en. "
                 "Статья приходит без кнопок.",
        ),
        plugin_setting(
            PLUGIN_ID, "guest_cooldown_seconds", 10,
            label="Антиспам в Guest Mode", kind=KIND_INT, unit="сек",
            presets=(0, 10, 30, 60), min_value=0, max_value=MAX_COOLDOWN_SECONDS,
            help="Пауза между статьями для одного пользователя в Guest Mode. Заменяет общий "
                 "антиспам Guest Mode: статьи не расходуют лимит вопросов к модели. "
                 "На админа не действует. 0 — без паузы.",
        ),
    ),
    create_router=_create_router,
    commands=(
        PluginCommand("wiki", "Случайная статья из Википедии",
                      private_key=PRIVATE_KEY, group_key=GROUP_KEY),
        PluginCommand("wiki_lang", "Язык статей Википедии", private_key=PRIVATE_KEY),
    ),
)
