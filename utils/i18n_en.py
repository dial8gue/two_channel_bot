"""
English translations of the admin interface (panel, group panel, Mini App,
admin command menus).

Keys are the Russian source strings used in the code, values keep the same
{placeholders} and HTML tags. tests/unit/test_i18n.py checks that every
source string has a translation and that no translation is unused.
"""

EN = {
    # ------------------------------------------------------------------ #
    # Common words and buttons                                           #
    # ------------------------------------------------------------------ #
    "вкл": "on",
    "выкл": "off",
    "нет": "none",
    "Сохранено": "Saved",
    "Отмена": "Cancel",
    "Обновлено": "Refreshed",
    "⬅️ Назад": "⬅️ Back",
    "⬅️ Отмена": "⬅️ Cancel",
    "⬅️ В меню": "⬅️ Menu",
    "✖️ Закрыть": "✖️ Close",
    "📊 Анализ": "📊 Analysis",
    "📈 Статистика": "📈 Statistics",
    "👥 Группы": "👥 Groups",
    "🏷️ Люди": "🏷️ People",
    "{hours} ч": "{hours} h",
    "✅ работает": "✅ running",
    "⛔ выключен": "⛔ disabled",
    "своя": "custom",
    "стандартная": "default",
    "своя для группы": "custom for the group",
    "как в глобальных": "same as global",
    " (как в глобальных)": " (same as global)",
    "Как в глобальных": "Same as global",
    "↩️ Как в глобальных": "↩️ Same as global",
    "Бот выключен в группе": "Bot disabled in the group",
    "Бот включён в группе": "Bot enabled in the group",
    "Бот покинул группу": "The bot left the group",
    "Не удалось покинуть группу": "Could not leave the group",
    "Сброшено настроек: {count}": "Settings reset: {count}",
    "Не удалось сохранить, подробности в логах.": "Could not save, see the logs for details.",
    "Не удалось сбросить, подробности в логах.": "Could not reset, see the logs for details.",
    "❌ Не удалось сохранить": "❌ Could not save",
    "⏳ Анализ запущен": "⏳ Analysis started",
    "Группа не найдена.": "Group not found.",
    "Группа не найдена": "Group not found",
    "Пол сохранён": "Gender saved",
    "Пол сброшен": "Gender cleared",
    "Алиасы сохранены": "Aliases saved",
    "Все алиасы удалены": "All aliases removed",
    "🎛️ Настройки группы": "🎛️ Group settings",
    "🚪 Покинуть группу": "🚪 Leave the group",
    "♻️ Сбросить все": "♻️ Reset all",
    "♻️ Да, сбросить": "♻️ Yes, reset",
    "Настройки группы сброшены": "Group settings reset",
    "<b>Своё в группе</b>": "<b>Set for this group</b>",
    "Своих настроек нет, всё как в глобальных.": "No own settings, everything is as in the global ones.",
    "↩️ Группа снова использует глобальное значение": "↩️ The group uses the global value again",

    # ------------------------------------------------------------------ #
    # Panel: main screen and sections                                    #
    # ------------------------------------------------------------------ #
    "⚙️ <b>Панель управления</b>\n\n"
    "🧠 Модель: <code>{model}</code>\n"
    "📥 Сбор сообщений {collection} · 🖼️ Vision {vision}\n"
    "🌐 Web Search {web} · 👤 Guest {guest}\n"
    "💬 В базе: {total} сообщ.":
        "⚙️ <b>Control panel</b>\n\n"
        "🧠 Model: <code>{model}</code>\n"
        "📥 Message collection {collection} · 🖼️ Vision {vision}\n"
        "🌐 Web Search {web} · 👤 Guest {guest}\n"
        "💬 In the database: {total} msgs",
    "✎ — задано в панели, остальное из .env": "✎ — set in the panel, the rest comes from .env",
    "✎ — своё значение группы, остальное как в глобальных настройках":
        "✎ — the group's own value, the rest is as in the global settings",
    "⬅️ Настройки группы": "⬅️ Group settings",
    "📈 Статистика и очистка": "📈 Statistics and cleanup",

    # ------------------------------------------------------------------ #
    # Panel: one setting and input                                       #
    # ------------------------------------------------------------------ #
    "<i>Группа «{title}»</i>": "<i>Group “{title}”</i>",
    "Сейчас: <code>{value}</code>": "Current: <code>{value}</code>",
    "В .env: <code>{value}</code>": "In .env: <code>{value}</code>",
    "Глобально: <code>{value}</code>": "Global: <code>{value}</code>",
    "↩️ Сбросить к .env": "↩️ Reset to .env",
    "↩️ Возвращено значение из .env": "↩️ The value from .env is back",
    "✏️ Ввести значение": "✏️ Enter a value",
    "📋 Скопировать": "📋 Copy",
    "целое число от {min} до {max}": "a whole number from {min} to {max}",
    "целое число": "a whole number",
    "число от {min} до {max}, например <code>0.8</code>":
        "a number from {min} to {max}, for example <code>0.8</code>",
    "название модели, например <code>google/gemini-2.5-flash</code>":
        "a model name, for example <code>google/gemini-2.5-flash</code>",
    "URL, например <code>https://openrouter.ai/api/v1</code>, "
    "или <code>-</code> для стандартного OpenAI":
        "a URL, for example <code>https://openrouter.ai/api/v1</code>, "
        "or <code>-</code> for the standard OpenAI",
    "провайдеров через запятую, например <code>deepinfra, together</code>, "
    "или <code>-</code> без ограничений":
        "providers separated by commas, for example <code>deepinfra, together</code>, "
        "or <code>-</code> for no restriction",
    "новый ключ. Сообщение с ключом я сразу удалю":
        "a new key. I will delete the message with the key right away",
    "новый текст, до {limit} символов, можно в несколько строк":
        "a new text, up to {limit} characters, multiple lines are fine",
    "новое значение": "a new value",
    "Пришли {hint}.\nСейчас: <code>{value}</code>": "Send {hint}.\nCurrent: <code>{value}</code>",

    # ------------------------------------------------------------------ #
    # Panel: persona                                                     #
    # ------------------------------------------------------------------ #
    "({status}, {count} симв.)": "({status}, {count} chars)",
    "↩️ Стандартная персона": "↩️ Default persona",
    "↩️ Возвращена стандартная персона": "↩️ The default persona is back",
    "↩️ Группа снова использует глобальную персону": "↩️ The group uses the global persona again",
    "✏️ Изменить": "✏️ Edit",

    # ------------------------------------------------------------------ #
    # Panel: analysis                                                    #
    # ------------------------------------------------------------------ #
    "📊 <b>Анализ</b>\n\nВыбери чат. Число на кнопке — сообщений в базе.":
        "📊 <b>Analysis</b>\n\nPick a chat. The number on a button is the message count in the database.",
    "📊 <b>Анализ</b>\n\nВ базе пока нет сообщений.":
        "📊 <b>Analysis</b>\n\nThere are no messages in the database yet.",
    "📊 <b>Анализ: {title}</b>\n\n"
    "За сколько часов? Результат придёт отдельным сообщением.":
        "📊 <b>Analysis: {title}</b>\n\n"
        "For how many hours? The result will come as a separate message.",
    "⏳ Анализ запущен, результат придёт отдельным сообщением.":
        "⏳ Analysis started, the result will come as a separate message.",

    # ------------------------------------------------------------------ #
    # Panel: groups                                                      #
    # ------------------------------------------------------------------ #
    "👥 <b>Группы</b> ({count})\n\n✅ — бот работает, ⛔ — выключен.":
        "👥 <b>Groups</b> ({count})\n\n✅ — the bot is running, ⛔ — disabled.",
    "👥 <b>Группы</b>\n\nНет зарегистрированных групп.":
        "👥 <b>Groups</b>\n\nNo registered groups.",
    "ID: <code>{chat_id}</code>\n"
    "Бот: {status}\n"
    "Сообщений в базе: {count}\n"
    "Добавлена: {added}\n"
    "Свои настройки: {own}":
        "ID: <code>{chat_id}</code>\n"
        "Bot: {status}\n"
        "Messages in the database: {count}\n"
        "Added: {added}\n"
        "Own settings: {own}",
    "нет, всё как в глобальных": "none, everything is as in the global ones",
    "⏸ Выключить бота": "⏸ Disable the bot",
    "▶️ Включить бота": "▶️ Enable the bot",
    "📊 Анализ группы": "📊 Analyze the group",
    "⬅️ Группы": "⬅️ Groups",
    "🚪 Да, выйти": "🚪 Yes, leave",
    "⬅️ К группе": "⬅️ To the group",
    "🎛️ <b>Настройки группы «{title}»</b>": "🎛️ <b>Settings of the group “{title}”</b>",
    "Действуют только в этой группе. Что не задано здесь, "
    "берётся из глобальных настроек.":
        "They apply only in this group. Anything not set here "
        "comes from the global settings.",
    "♻️ <b>Сбросить настройки «{title}»?</b>\n\n"
    "Своих значений: {count}. Группа снова будет работать по глобальным настройкам.":
        "♻️ <b>Reset the settings of “{title}”?</b>\n\n"
        "Own values: {count}. The group will use the global settings again.",
    "группа": "group",
    "🚪 <b>Выйти из «{title}»?</b>\n\n"
    "Бот напишет прощание, покинет группу и удалит её сообщения из базы.":
        "🚪 <b>Leave “{title}”?</b>\n\n"
        "The bot will say goodbye, leave the group and delete its messages from the database.",

    # ------------------------------------------------------------------ #
    # Panel: people                                                      #
    # ------------------------------------------------------------------ #
    "♀ Женский": "♀ Female",
    "♂ Мужской": "♂ Male",
    "Не задан": "Not set",
    "женский": "female",
    "мужской": "male",
    "не задан": "not set",
    "🏷️ <b>Люди</b> ({count})\n"
    "Алиасы помогают боту понять, о ком речь, пол — правильно склонять.\n\n"
    "Выбери человека из списка или пришли @username, id, часть имени или алиаса.\n"
    "<i>♀/♂ — пол задан, после точки — алиасы.</i>":
        "🏷️ <b>People</b> ({count})\n"
        "Aliases help the bot understand who is meant, gender helps it use the right grammatical forms.\n\n"
        "Pick a person from the list or send @username, id, part of a name or an alias.\n"
        "<i>♀/♂ — gender is set, after the dot — aliases.</i>",
    "🔎 «{query}»: найдено {count}": "🔎 “{query}”: found {count}",
    "ID: <code>{user_id}</code> · сообщений: {count} · последнее: {last_seen}\n\n"
    "Пол: {gender}\n"
    "Алиасы: {aliases}":
        "ID: <code>{user_id}</code> · messages: {count} · last: {last_seen}\n\n"
        "Gender: {gender}\n"
        "Aliases: {aliases}",
    "<i>Нажми на алиас ниже, чтобы удалить его.</i>": "<i>Tap an alias below to remove it.</i>",
    "🗑️ Удалён алиас «{alias}»": "🗑️ Alias “{alias}” removed",
    "➕ <b>Алиасы для {name}</b>\n\n"
    "Пришли имена или прозвища через запятую:\n<code>Алиса, Элис, Лиса</code>\n"
    "Сейчас: {aliases}":
        "➕ <b>Aliases for {name}</b>\n\n"
        "Send names or nicknames separated by commas:\n<code>Alice, Ali, Lissy</code>\n"
        "Current: {aliases}",
    "✖️ Сбросить поиск": "✖️ Clear the search",
    "➕ Добавить алиасы": "➕ Add aliases",
    "🧹 Удалить все алиасы": "🧹 Remove all aliases",
    "⬅️ К списку": "⬅️ To the list",

    # ------------------------------------------------------------------ #
    # Panel: statistics and maintenance                                  #
    # ------------------------------------------------------------------ #
    "📈 <b>Статистика</b>\n": "📈 <b>Statistics</b>\n",
    "• Сообщений: <b>{count}</b>": "• Messages: <b>{count}</b>",
    "• Самое старое: {value}": "• Oldest: {value}",
    "• Самое новое: {value}": "• Newest: {value}",
    "• Записей в кеше анализа: {count}": "• Analysis cache entries: {count}",
    "<b>По чатам</b>": "<b>By chat</b>",
    "🧹 Кеш описаний стикеров и GIF очищен (записей: {count})":
        "🧹 Sticker and GIF description cache cleared (entries: {count})",
    "База данных очищена": "Database cleared",
    "Не удалось очистить базу": "Could not clear the database",
    "🔄 Обновить": "🔄 Refresh",
    "🧹 Кеш стикеров и GIF": "🧹 Sticker and GIF cache",
    "🗑️ Очистить базу": "🗑️ Clear the database",
    "🗑️ Да, удалить всё": "🗑️ Yes, delete everything",
    "🗑️ <b>Очистить базу?</b>\n\n"
    "Будут удалены все сохранённые сообщения и кеш анализа. "
    "Настройки, группы, алиасы и полы останутся. Действие необратимо.":
        "🗑️ <b>Clear the database?</b>\n\n"
        "All saved messages and the analysis cache will be deleted. "
        "Settings, groups, aliases and genders stay. This cannot be undone.",
    "Панель устарела, открываю новую": "The panel is outdated, opening a new one",

    # ------------------------------------------------------------------ #
    # Group panel (ephemeral)                                            #
    # ------------------------------------------------------------------ #
    "⚙️ <b>Панель группы «{title}»</b>\n"
    "Видна только тебе.\n\n"
    "Бот в группе: {status}\n"
    "Сбор сообщений: {collection}\n"
    "Сообщений в базе: {count}":
        "⚙️ <b>Panel of the group “{title}”</b>\n"
        "Only you can see it.\n\n"
        "Bot in the group: {status}\n"
        "Message collection: {collection}\n"
        "Messages in the database: {count}",
    "⏸ Выключить бота здесь": "⏸ Disable the bot here",
    "▶️ Включить бота здесь": "▶️ Enable the bot here",
    "⚙️ Полная панель в личке": "⚙️ Full panel in private chat",
    "📊 <b>Анализ</b>\n\nЗа сколько часов?": "📊 <b>Analysis</b>\n\nFor how many hours?",
    "📊 <b>Анализ за {hours} ч</b>\n\nКуда отправить результат?":
        "📊 <b>Analysis for {hours} h</b>\n\nWhere should the result go?",
    "📢 В группу": "📢 To the group",
    "🔒 Мне в личку": "🔒 To my private chat",
    "Действуют только здесь. Что не задано, берётся из глобальных настроек.":
        "They apply only here. Anything not set comes from the global settings.",
    "🖥 Открыть в Mini App": "🖥 Open in the Mini App",
    "✎ — своё значение группы, остальное как в глобальных":
        "✎ — the group's own value, the rest is as in the global ones",
    "Сейчас ({status}, {size}):": "Current ({status}, {size}):",
    "✏️ Ввести значение в личке": "✏️ Enter a value in private chat",
    "♻️ <b>Сбросить настройки группы?</b>\n\n"
    "Своих значений: {count}. Группа снова будет работать по глобальным настройкам.":
        "♻️ <b>Reset the group settings?</b>\n\n"
        "Own values: {count}. The group will use the global settings again.",
    "Эта панель только для администратора бота": "This panel is for the bot admin only",
    "⏳ Анализ за {hours} ч запущен, результат придёт в группу.":
        "⏳ Analysis for {hours} h started, the result will come to the group.",
    "⏳ Анализ за {hours} ч запущен, результат придёт тебе в личку.":
        "⏳ Analysis for {hours} h started, the result will come to your private chat.",
    "❌ Ошибка, подробности в логах": "❌ Error, see the logs for details",

    # ------------------------------------------------------------------ #
    # /analyze in the private chat                                       #
    # ------------------------------------------------------------------ #
    "❌ Период должен быть положительным числом от 1 до 24.":
        "❌ The period must be a positive number from 1 to 24.",
    "❌ Неверный формат. Используй: /analyze [часы]": "❌ Invalid format. Use: /analyze [hours]",
    "❌ Нет доступных чатов с сообщениями.": "❌ No chats with messages available.",
    "{title} ({count} сообщ.)": "{title} ({count} msgs)",
    "Выбери чат для анализа:": "Pick a chat to analyze:",
    "❌ Произошла ошибка при выполнении команды.": "❌ An error occurred while running the command.",
    "❌ Ошибка при анализе сообщений. Проверь логи для деталей.":
        "❌ Message analysis failed. Check the logs for details.",
    "❌ Произошла ошибка": "❌ An error occurred",

    # ------------------------------------------------------------------ #
    # Command menus and the Mini App menu button                         #
    # ------------------------------------------------------------------ #
    "Панель управления": "Control panel",
    "Анализ сообщений": "Message analysis",
    "Статистика базы": "Database statistics",
    "Задать вопрос боту": "Ask the bot a question",
    "Указать свой пол (f или m)": "Set your gender (f or m)",
    "Панель группы (видна только тебе)": "Group panel (visible only to you)",
    "Анализ этой группы": "Analyze this group",
    "Админка": "Admin",

    # ------------------------------------------------------------------ #
    # Settings registry: sections                                        #
    # ------------------------------------------------------------------ #
    "🧠 Модели": "🧠 Models",
    "Какие модели использует бот.": "Which models the bot uses.",
    "🔌 Подключение": "🔌 Connection",
    "API-ключ, endpoint и провайдеры OpenRouter.": "API key, endpoint and OpenRouter providers.",
    "📝 Анализ": "📝 Analysis",
    "Параметры /analyze и /anal.": "Parameters of /analyze and /anal.",
    "💬 Ответы": "💬 Answers",
    "Параметры ответов на вопросы и упоминания.": "Parameters of answers to questions and mentions.",
    "Распознавание картинок, стикеров и GIF.": "Recognition of images, stickers and GIFs.",
    "Поиск в интернете через OpenRouter.": "Web search via OpenRouter.",
    "Ответы в чатах, где бота нет.": "Answers in chats the bot is not a member of.",
    "🎭 Персона": "🎭 Persona",
    "🎭 Персона и правила": "🎭 Persona and rules",
    "Роль, стиль и правила бота в системных промптах. Технические части промптов (формат лога, язык, упоминания) бот добавляет сам.":
        "The bot's role, style and rules in system prompts. Technical parts of the prompts (log format, language, mentions) are added by the bot.",
    "🗄️ Данные": "🗄️ Data",
    "Сбор и хранение сообщений.": "Message collection and storage.",
    "🌍 Язык": "🌍 Language",
    "Язык панели, Mini App и меню команд админа.": "Language of the panel, Mini App and admin command menu.",

    # ------------------------------------------------------------------ #
    # Settings registry: settings                                        #
    # ------------------------------------------------------------------ #
    "Основная модель": "Main model",
    "Модель для /analyze, /anal и ответов /ask.": "Model for /analyze, /anal and /ask answers.",
    "Классификатор /ask": "/ask classifier",
    "Решает, нужен ли вопросу контекст чата. Подойдёт быстрая и дешёвая модель.":
        "Decides whether a question needs the chat context. A fast and cheap model is enough.",
    "Vision-модель": "Vision model",
    "Описывает картинки, стикеры и GIF.": "Describes images, stickers and GIFs.",
    "API-ключ": "API key",
    "Сообщение с ключом бот удалит сразу после сохранения.":
        "The bot deletes the message with the key right after saving.",
    "Endpoint OpenAI-совместимого API. Пустое значение — стандартный OpenAI.":
        "Endpoint of an OpenAI-compatible API. Empty means the standard OpenAI.",
    "Провайдеры": "Providers",
    "Список провайдеров OpenRouter через запятую (provider.only). "
    "Действует только на основную модель.":
        "Comma-separated list of OpenRouter providers (provider.only). "
        "Applies only to the main model.",
    "Период анализа": "Analysis period",
    "Сколько часов истории берёт /analyze по умолчанию.": "How many hours of history /analyze takes by default.",
    "ч": "h",
    "Лимит токенов ответа при анализе.": "Response token limit for analysis.",
    "0.3 — сдержанно, 0.8 — стандартно, 1.1 — смелее, от 1.4 — риск бреда.":
        "0.3 — restrained, 0.8 — standard, 1.1 — bolder, 1.4 and above — risk of nonsense.",
    "default — параметр не передаётся, none — без рассуждений. "
    "Набор уровней зависит от модели: если API вернёт ошибку, верни default.":
        "default — the parameter is not sent, none — no reasoning. "
        "Available levels depend on the model: if the API returns an error, switch back to default.",
    "Лимит токенов ответа. Reasoning-моделям нужен запас.":
        "Response token limit. Reasoning models need extra room.",
    "Контекст": "Context",
    "Сколько сообщений брать до и после цитаты (без цитаты — последние N).":
        "How many messages to take before and after the quote (without a quote, the last N).",
    "сообщ.": "msgs",
    "Антиспам": "Anti-spam",
    "Пауза между вопросами одного пользователя.": "Pause between questions from one user.",
    "сек": "s",
    "Лимит перепалки": "Flame limit",
    "Имя в начале": "Name first",
    "Ответ может начаться с имени собеседника не чаще одного раза за N ответов бота в чате. 1 — без ограничений, 0 — никогда.":
        "An answer may start with the addressee's name at most once in N bot answers in the chat. 1 — no limit, 0 — never.",
    "Сколько раз бот отвечает одному участнику за окно перепалки. Дальше он молчит и ставит реакцию 🥱, пока окно не пройдёт. Админа не касается. 0 — без лимита.":
        "How many times the bot answers one member within the flame window. After that it stays silent and puts a 🥱 reaction until the window passes. Does not apply to the admin. 0 — no limit.",
    "ответов": "answers",
    "Окно перепалки": "Flame window",
    "За какой период считаются ответы одному участнику для лимита перепалки.":
        "Period in which answers to one member are counted for the flame limit.",
    "Распознавание": "Recognition",
    "Описывать картинки, стикеры и GIF для анализа и ответов.":
        "Describe images, stickers and GIFs for analysis and answers.",
    "Лимит токенов на одно описание.": "Token limit per description.",
    "Работает только через OpenRouter (Base URL https://openrouter.ai/api/v1).":
        "Works only via OpenRouter (Base URL https://openrouter.ai/api/v1).",
    "Движок": "Engine",
    "exa — универсальный, native — поиск провайдера, auto — native, если есть, "
    "perplexity — Perplexity Search ($0.005 за запрос). firecrawl требует BYOK. "
    "Можно ввести своё имя движка OpenRouter.":
        "exa — general purpose, native — the provider's own search, auto — native if available, "
        "perplexity — Perplexity Search ($0.005 per request). firecrawl requires BYOK. "
        "You can enter your own OpenRouter engine name.",
    "Нужно имя движка латиницей без пробелов, например exa или perplexity.":
        "Enter an engine name in Latin letters without spaces, e.g. exa or perplexity.",
    "Результатов на поиск": "Results per search",
    "Сколько результатов возвращает один поиск.": "How many results one search returns.",
    "Результатов всего": "Results in total",
    "Потолок результатов на один вопрос (защита от агентских петель).":
        "Result cap per question (protection against agent loops).",
    "Размер фрагмента": "Snippet size",
    "Сколько текста из каждого результата попадает в промпт. low — дешевле всего.":
        "How much text of each result goes into the prompt. low is the cheapest.",
    "Guest Mode должен быть включён и в @BotFather, иначе Telegram "
    "не присылает гостевые запросы.":
        "Guest Mode must also be enabled in @BotFather, otherwise Telegram "
        "does not send guest requests.",
    "Пауза между гостевыми ответами одному пользователю.": "Pause between guest answers to one user.",
    "Основная": "Main",
    "Характер и стиль бота в ответах на вопросы и в тредах. Длина и правила ответов задаются отдельно.":
        "The bot's character and style in answers and threads. Answer length and rules are set separately.",
    "Для анализа": "For analysis",
    "Характер и стиль сводок /analyze. Структура сводки задаётся отдельно.":
        "Character and style of /analyze summaries. The summary structure is set separately.",
    "Правила ответов в группе": "Group answer rules",
    "Задача и правила ответов на вопросы, упоминания и реплаи в группе: длина, поведение в перепалке, повторы, начало ответа. Идут после основной персоны.":
        "Task and rules of answers to questions, mentions and replies in a group: length, behavior in a quarrel, repeats, how an answer starts. They follow the main persona.",
    "Формат сводки": "Summary format",
    "Структура сводки /analyze: разделы, число тем, вайб-чек. Заголовки разделов выделяй *жирным*, как в тексте по умолчанию: бот отправляет сводку с Markdown.":
        "Structure of the /analyze summary: sections, number of topics, vibe check. Make section titles *bold* as in the default text: the bot sends the summary with Markdown.",
    "Правила общих вопросов": "General question rules",
    "Правила ответов без контекста чата: общие вопросы в группах, личка и Guest Mode.":
        "Rules of answers without the chat context: general questions in groups, private chat and Guest Mode.",
    "Правила тредов": "Thread rules",
    "Задача и правила ответов в личных темах (тредах): длина, стиль, цитаты.":
        "Task and rules of answers in private topics (threads): length, style, quotes.",
    "Правила": "Rules",
    "Задача и правила сообщений, которые бот пишет сам: длина, темы, повторы. Формат ответа модели (JSON), выбор действия и молчание бот добавляет сам.":
        "Task and rules of the messages the bot writes on its own: length, topics, repeats. The model's answer format (JSON), the choice of action and silence are added by the bot.",
    "Промпт резюме": "Summary prompt",
    "Что модель записывает в резюме чата и как. {words} — размер резюме в словах, его бот подставляет сам; не удаляй его.":
        "What the model writes into the chat summary and how. {words} is the summary size in words, the bot fills it in; do not remove it.",
    "В тексте должен остаться {placeholder}: туда бот подставляет число.":
        "The text must keep {placeholder}: the bot puts a number there.",
    "свой": "custom",
    "стандартный": "default",
    "текст по умолчанию": "default text",
    "глобальный текст": "global text",
    "Глобальный текст ({count} симв.):": "Global text ({count} chars):",
    "↩️ Стандартный текст": "↩️ Default text",
    "↩️ Возвращён стандартный текст": "↩️ Default text restored",
    "↩️ Снова используется глобальный текст": "↩️ The global text is used again",
    "📄 Текст по умолчанию": "📄 Default text",
    "📄 Глобальный текст": "📄 Global text",
    "📄 Показать текущий": "📄 Show current",
    "Подставить в редактор": "Put into the editor",
    "Вернуть глобальный текст?": "Restore the global text?",
    "Вернуть стандартный текст?": "Restore the default text?",
    "Сохранить для тредов": "Save for threads",
    "Сохранить для Guest Mode": "Save for Guest Mode",
    "Сохранить для группы": "Save for the group",
    "Для общих вопросов": "For general questions",
    "Ответы на вопросы без контекста чата: общие вопросы в группах, личка и Guest Mode. "
    "Пусто — как основная персона.":
        "Answers to questions without chat context: general questions in groups, the private "
        "chat and Guest Mode. Empty = the main persona.",
    "Сбор сообщений": "Message collection",
    "Сохранять ли новые сообщения групп в базу.": "Whether to save new group messages to the database.",
    "Хранение": "Retention",
    "Сообщения старше этого срока удаляются при очистке.":
        "Messages older than this are deleted during cleanup.",
    "Язык интерфейса": "Interface language",
    "Язык панели /admin, панели в группах, Mini App и меню команд админа. "
    "Авто — как в Telegram (русский для русского интерфейса, иначе английский). "
    "Ответы бота в чатах не меняются.":
        "Language of the /admin panel, the group panel, the Mini App and the admin command menu. "
        "Auto follows Telegram (Russian for a Russian interface, English otherwise). "
        "The bot's answers in chats do not change.",
    "Авто": "Auto",
    # Language names in the picker stay native ("Русский", "English")

    # ------------------------------------------------------------------ #
    # Settings: values and validation errors                             #
    # ------------------------------------------------------------------ #
    "стандартный OpenAI": "standard OpenAI",
    "без ограничений": "no restriction",
    "{count} симв.": "{count} chars",
    "Нужно значение вкл или выкл.": "The value must be on or off.",
    "Нужно целое число.": "A whole number is required.",
    "Нужно число, например 0.8.": "A number is required, for example 0.8.",
    "Минимум: {value}.": "Minimum: {value}.",
    "Максимум: {value}.": "Maximum: {value}.",
    "Допустимые значения: {values}.": "Allowed values: {values}.",
    "URL должен начинаться с http:// или https://.": "The URL must start with http:// or https://.",
    "Некорректный URL.": "Invalid URL.",
    "Значение не может быть пустым.": "The value cannot be empty.",
    "Слишком длинно, максимум {limit} символов.": "Too long, {limit} characters at most.",
    "Значение не должно содержать пробелов.": "The value must not contain spaces.",
    "Слишком длинно: {length} символов, максимум {limit}.": "Too long: {length} characters, {limit} at most.",
    "Эта настройка общая для всех групп.": "This setting is shared by all groups.",
    "Настройки групп недоступны.": "Group settings are unavailable.",
    "Неизвестный вариант.": "Unknown option.",

    # ------------------------------------------------------------------ #
    # People: validation errors                                          #
    # ------------------------------------------------------------------ #
    "Не указаны алиасы.": "No aliases given.",
    "Слишком длинный алиас (больше {limit} символов): {alias}":
        "Alias too long (more than {limit} characters): {alias}",
    "Слишком много алиасов: максимум {limit} на пользователя.":
        "Too many aliases: {limit} per user at most.",
    "Пол: f, m или пусто.": "Gender: f, m or empty.",

    # ------------------------------------------------------------------ #
    # Mini App API errors                                                #
    # ------------------------------------------------------------------ #
    "Внутренняя ошибка, подробности в логах бота.": "Internal error, see the bot logs for details.",
    "Нужен JSON": "JSON is required",
    "Нужен JSON-объект": "A JSON object is required",
    "Неизвестная настройка": "Unknown setting",
    "Нет поля value": "The value field is missing",
    "Некорректный chat_id": "Invalid chat_id",
    "Эту настройку нельзя менять для группы": "This setting cannot be changed for a group",
    "Нужно подтверждение": "Confirmation is required",
    "Нужно число часов": "A number of hours is required",
    "Период: от 1 до {max} часов": "Period: from 1 to {max} hours",
    "Некорректный чат": "Invalid chat",
    "Некорректный id": "Invalid id",
    "Пользователь не найден: его нет среди сохранённых сообщений":
        "User not found: they are not among the saved messages",
    "Не указан алиас": "No alias given",

    # ------------------------------------------------------------------ #
    # Mini App frontend                                                  #
    # ------------------------------------------------------------------ #
    "Админка бота": "Bot admin",
    "Загрузка…": "Loading…",
    "Ошибка {status}": "Error {status}",
    "Группа снова использует глобальное значение": "The group uses the global value again",
    "Возвращено значение из .env": "The value from .env is back",
    "своё": "own",
    "изменено": "changed",
    "Новый ключ": "New key",
    "Своё значение": "Custom value",
    "Введи значение": "Enter a value",
    "↩️ Как в глобальных ({value})": "↩️ Same as global ({value})",
    "↩️ Сбросить к .env ({value})": "↩️ Reset to .env ({value})",
    "Сохранить персону группы": "Save the group persona",
    "Сохранить персону": "Save the persona",
    "Вернуть группе глобальную персону?": "Give the group the global persona back?",
    "Вернуть стандартную персону?": "Restore the default persona?",
    "Нет зарегистрированных групп.": "No registered groups.",
    "Выключенный бот не собирает сообщения и не отвечает в группе.":
        "A disabled bot neither collects messages nor answers in the group.",
    "Выйти из «{title}»? Бот напишет прощание и удалит сообщения группы из базы.":
        "Leave “{title}”? The bot will say goodbye and delete the group's messages from the database.",
    "{count} сообщ. · {chat_id}": "{count} msgs · {chat_id}",
    "Сбросить все настройки «{title}»? Группа снова будет работать по глобальным.":
        "Reset all settings of “{title}”? The group will use the global ones again.",
    "♻️ Сбросить все настройки группы": "♻️ Reset all group settings",
    "Своих значений: {count}.": "Own values: {count}.",
    "Своих значений пока нет.": "No own values yet.",
    "В базе пока нет сообщений.": "There are no messages in the database yet.",
    "📊 Запустить анализ": "📊 Run analysis",
    "Анализ запущен, результат придёт в чат с ботом": "Analysis started, the result will come to the chat with the bot",
    "Чат": "Chat",
    "Период": "Period",
    "{count} сообщ.": "{count} msgs",
    "@username, имя, алиас или id": "@username, name, alias or id",
    "И ещё {count} — уточни поиск.": "And {count} more — refine the search.",
    "Никого не нашлось.": "Nobody found.",
    "Открыть {ref}": "Open {ref}",
    "🏷️ Люди ({count})": "🏷️ People ({count})",
    "Алиасы помогают боту понять, о ком речь, пол — правильно склонять. "
    "Найди человека по имени, @username, алиасу или id и нажми на него.":
        "Aliases help the bot understand who is meant, gender helps it use the right grammatical forms. "
        "Find a person by name, @username, alias or id and tap them.",
    "Удалить": "Remove",
    "Удалён «{alias}»": "Removed “{alias}”",
    "Алиса, Элис, Лиса": "Alice, Ali, Lissy",
    "Добавить": "Add",
    "Введи алиасы через запятую": "Enter aliases separated by commas",
    "Удалить все алиасы {name}?": "Remove all aliases of {name}?",
    "Алиасы удалены": "Aliases removed",
    "последнее {date}": "last {date}",
    "Пол": "Gender",
    "Алиасы": "Aliases",
    "Имена и прозвища, которыми человека называют в чате. Нажми на алиас, чтобы удалить.":
        "Names and nicknames people use for this person in the chat. Tap an alias to remove it.",
    "📈 База": "📈 Database",
    "Сообщений": "Messages",
    "Самое старое": "Oldest",
    "Самое новое": "Newest",
    "Записей в кеше анализа": "Analysis cache entries",
    "По чатам": "By chat",
    "🧹 Очистить кеш стикеров и GIF": "🧹 Clear the sticker and GIF cache",
    "Кеш очищен, записей: {count}": "Cache cleared, entries: {count}",
    "Удалить все сохранённые сообщения и кеш анализа? "
    "Настройки, группы, алиасы и полы останутся. Действие необратимо.":
        "Delete all saved messages and the analysis cache? "
        "Settings, groups, aliases and genders stay. This cannot be undone.",
    "База очищена": "Database cleared",
    "🛠️ Обслуживание": "🛠️ Maintenance",
    "Кеш стикеров хранит описания стикеров и GIF, чтобы не распознавать их повторно.":
        "The sticker cache keeps descriptions of stickers and GIFs so they are not recognized again.",
    "Настройки": "Settings",
    "Управление": "Management",
    "своих: {count}": "own: {count}",
    "Сейчас: {value}": "Current: {value}",
    "Сохранить": "Save",
    "Вернуть": "Restore",
    "Бот активен в группе": "Bot active in the group",
    "Покинуть": "Leave",
    "Сбросить": "Reset",
    "Очистить": "Clear",
    "Открой админку из Telegram: кнопка «Mini App» в панели /admin.":
        "Open the admin app from Telegram: the “Mini App” button in the /admin panel.",
    "Эта панель доступна только администратору бота.": "This panel is only available to the bot admin.",
    "Открыть чат с ботом": "Open chat with the bot",
    # Notifications about the bot being added to / removed from a group
    "➕ {user} добавил(а) бота в группу «{title}» (ID: <code>{chat_id}</code>).":
        "➕ {user} added the bot to the group “{title}” (ID: <code>{chat_id}</code>).",
    "➖ {user} удалил(а) бота из группы «{title}» (ID: <code>{chat_id}</code>). "
    "Группа и её сообщения удалены из базы.":
        "➖ {user} removed the bot from the group “{title}” (ID: <code>{chat_id}</code>). "
        "The group and its messages were deleted from the database.",
    # Approval of groups added by someone else
    "🔐 Новые группы": "🔐 New groups",
    "Что делать, когда бота добавляет в группу не админ.":
        "What to do when someone other than the admin adds the bot to a group.",
    "Разрешение админа": "Admin approval",
    "Если бота добавил не админ, бот молчит и не собирает сообщения, пока админ "
    "не разрешит группу кнопкой в личке или не включит её в «Группах». "
    "Выключено — бот сразу работает, админу приходит уведомление.":
        "If someone other than the admin adds the bot, it stays silent and collects nothing until "
        "the admin allows the group with the button in the private chat or enables it in “Groups”. "
        "Off: the bot works at once and the admin gets a notification.",
    "🙋 {user} добавил(а) бота в группу «{title}» (ID: <code>{chat_id}</code>). "
    "Бот не работает в группе, пока вы не разрешите.":
        "🙋 {user} added the bot to the group “{title}” (ID: <code>{chat_id}</code>). "
        "The bot stays off in the group until you allow it.",
    "🚪 Выйти из группы": "🚪 Leave the group",
    "Бота уже нет в этой группе": "The bot is no longer in this group",
    "✅ Бот работает в группе": "✅ The bot works in the group",
    "🚪 Бот вышел из группы": "🚪 The bot left the group",
    "⏳ — ждёт вашего разрешения: бота добавил кто-то другой.":
        "⏳ — waits for your approval: someone else added the bot.",
    "⏳ ждёт вашего разрешения": "⏳ waits for your approval",
    "✅ Разрешить группу": "✅ Allow the group",
    "⏳ ждёт разрешения": "⏳ waits for approval",
    "Бота добавил не админ. Включите, чтобы разрешить группу, или покиньте её.":
        "Someone other than the admin added the bot. Turn it on to allow the group, or leave it.",
    # Threads: section, settings and commands
    "🧵 Треды": "🧵 Threads",
    "Диалоги с ботом в темах личного чата: доступ, история и лимиты.":
        "Dialogs with the bot in topics of the private chat: access, history and limits.",
    "Треды": "Threads",
    "Отвечать в темах личного чата. Выключено — бот молчит в темах у всех, кроме админа.":
        "Answer in topics of the private chat. Off: the bot is silent in topics for everyone except the admin.",
    "Доступ": "Access",
    "Кто кроме админа может общаться с ботом в тредах. "
    "По списку — только разрешённые в разделе «Пользователи тредов».":
        "Who besides the admin can talk to the bot in threads. "
        "Allowlist: only users allowed in “Thread users”.",
    "Только админ": "Admin only",
    "По списку": "Allowlist",
    "Все": "Everyone",
    "Запросы доступа": "Access requests",
    "Присылать админу запрос с кнопками, когда пишет пользователь не из списка.":
        "Send the admin a request with buttons when a user outside the list writes.",
    "История": "History",
    "Сколько последних сообщений темы отправлять модели. Больше — дороже каждый ответ.":
        "How many recent messages of the topic are sent to the model. More makes every answer pricier.",
    "Контекст цитаты": "Quote context",
    "Если собеседник отвечает на сообщение старше истории, добавить столько сообщений "
    "до и после него. 0 — только сама цитата.":
        "When the user replies to a message older than the history, add this many messages "
        "before and after it. 0 means only the quote itself.",
    "Названия тем": "Topic names",
    "После первого ответа переименовать тему по смыслу, если имя дал Telegram.":
        "After the first answer, give the topic a meaningful name if Telegram named it.",
    "История темы без новых сообщений удаляется через этот срок. Бот не узнаёт, "
    "что тему удалили в Telegram, поэтому её история живёт до этого срока.":
        "History of a topic without new messages is deleted after this period. The bot is not told "
        "when a topic is deleted in Telegram, so its history lives until then.",
    "дн.": "days",
    "Пауза между сообщениями одного пользователя. На админа не действует. 0 — без паузы.":
        "Pause between messages of one user. Does not apply to the admin. 0 means no pause.",
    "Запросов в сутки": "Requests per day",
    "Лимит ответов одному пользователю за сутки. На админа не действует. 0 — без лимита.":
        "Answers per user per day. Does not apply to the admin. 0 means no limit.",
    "Токенов в сутки": "Tokens per day",
    "Лимит токенов (запрос + ответ) одному пользователю за сутки. "
    "На админа не действует. 0 — без лимита.":
        "Tokens (request + answer) per user per day. Does not apply to the admin. 0 means no limit.",
    "Эта настройка не меняется в профиле тредов.": "This setting cannot be changed in the threads profile.",
    "Забыть историю темы": "Forget the topic history",
    "Удалить тему": "Delete the topic",
    # Threads: profile
    "Профиль тредов": "Threads profile",
    "<i>Профиль тредов</i>": "<i>Threads profile</i>",
    "⬅️ Профиль тредов": "⬅️ Threads profile",
    "⬅️ Треды": "⬅️ Threads",
    "🎛️ Профиль тредов": "🎛️ Threads profile",
    "🎛️ <b>Профиль тредов</b>": "🎛️ <b>Threads profile</b>",
    "<b>Своё в тредах</b>": "<b>Set for threads</b>",
    "✎ — своё значение тредов, остальное как в глобальных настройках":
        "✎ — set for threads, the rest follows the global settings",
    "↩️ Треды снова используют глобальное значение": "↩️ Threads use the global value again",
    "Треды снова используют глобальное значение": "Threads use the global value again",
    "↩️ Треды снова используют глобальную персону": "↩️ Threads use the global persona again",
    "своя для тредов": "custom for threads",
    "Вернуть тредам глобальную персону?": "Give threads the global persona back?",
    "Сохранить персону тредов": "Save threads persona",
    "♻️ <b>Сбросить профиль тредов?</b>\n\n"
    "Своих значений: {count}. Треды снова будут работать по глобальным настройкам.":
        "♻️ <b>Reset the threads profile?</b>\n\n"
        "Custom values: {count}. Threads will follow the global settings again.",
    "♻️ Сбросить профиль тредов": "♻️ Reset the threads profile",
    "Сбросить профиль тредов? Треды снова будут работать по глобальным настройкам.":
        "Reset the threads profile? Threads will follow the global settings again.",
    "Профиль тредов сброшен": "Threads profile reset",
    "Треды недоступны": "Threads are unavailable",
    # Threads: users
    "Тем: {threads} · пользователей: {users} · сообщений: {messages}\n"
    "Сегодня: запросов {requests}, токенов {tokens}\n"
    "Список: разрешено {allowed}, ждут {pending}, заблокировано {blocked}":
        "Topics: {threads} · users: {users} · messages: {messages}\n"
        "Today: {requests} requests, {tokens} tokens\n"
        "List: {allowed} allowed, {pending} waiting, {blocked} blocked",
    "👤 Пользователи тредов": "👤 Thread users",
    "Пока никто не писал боту.": "Nobody has written to the bot yet.",
    "Доступ разрешён": "Access allowed",
    "Пользователь заблокирован": "User blocked",
    "✅ разрешён": "✅ allowed",
    "⛔ заблокирован": "⛔ blocked",
    "⏳ ждёт решения": "⏳ waiting for a decision",
    "✅ Разрешить": "✅ Allow",
    "⛔ Заблокировать": "⛔ Block",
    "🗑️ Забыть треды": "🗑️ Forget threads",
    "🗑️ <b>Забыть треды {name}?</b>\n\n"
    "Бот удалит из базы историю всех тем пользователя ({count}). "
    "Сами темы в Telegram останутся, но бот начнёт их с чистого листа.":
        "🗑️ <b>Forget the threads of {name}?</b>\n\n"
        "The bot will delete the history of all the user's topics ({count}) from the database. "
        "The topics stay in Telegram, but the bot will start them from scratch.",
    "🗑️ Да, забыть": "🗑️ Yes, forget",
    "Забыто тем: {count}": "Topics forgotten: {count}",
    "Забыть": "Forget",
    "История тем удалена": "Topic history deleted",
    "Удалить из базы историю всех тем {name}? Сами темы в Telegram останутся.":
        "Delete the history of all topics of {name} from the database? The topics stay in Telegram.",
    "Сегодня": "Today",
    "Всего": "Total",
    "Запросов": "Requests",
    "Токенов": "Tokens",
    "Тем": "Topics",
    "Пользователей": "Users",
    "Число справа — тем у пользователя.": "The number on the right is the user's topics.",
    "Использование": "Usage",
    "Запросов сегодня": "Requests today",
    "Токенов сегодня": "Tokens today",
    "Неизвестный статус": "Unknown status",
    # Threads: access requests sent to the admin
    "🙋 <a href=\"tg://user?id={user_id}\">{name}</a> просит доступ к тредам.":
        "🙋 <a href=\"tg://user?id={user_id}\">{name}</a> asks for access to threads.",
    "✅ Доступ разрешён": "✅ Access allowed",
    "⛔ Пользователь заблокирован": "⛔ User blocked",
    # Broadcasts (panel, Mini App, report to the admin)
    '📢 Рассылка':
        '📢 Broadcast',
    'Рассылка не найдена.':
        'Broadcast not found.',
    'Неизвестные получатели.':
        'Unknown recipients.',
    'Рассылка недоступна':
        'Broadcasts are unavailable',
    'Напиши текст объявления.':
        'Write the text of the announcement.',
    'Слишком длинный текст: максимум {max} символов.':
        'The text is too long: {max} characters at most.',
    'Некому отправлять: список получателей пуст.':
        'Nobody to send to: the recipient list is empty.',
    'Предыдущая рассылка ещё отправляется, дождись её окончания.':
        'The previous broadcast is still being sent, wait until it ends.',
    'Рассылка ещё идёт, дождись её окончания.':
        'The broadcast is still running, wait until it ends.',
    'Удалять нечего: доставленных сообщений нет.':
        'Nothing to delete: no messages were delivered.',
    'выбранные пользователи':
        'selected users',
    '🗑️ удалена':
        '🗑️ deleted',
    '📢 <b>Рассылка</b>\n\nОбъявление уйдёт как есть: текст с форматированием, фото, видео, файл или альбом.\n\n«Все группы» — включённые группы, кроме ждущих разрешения. «Все пользователи» — все, кто писал боту в личку, кроме заблокированных и ждущих доступа к тредам и тех, кто заблокировал бота.\n\nКому отправить?':
        '📢 <b>Broadcast</b>\n\nThe announcement is sent as is: formatted text, photo, video, file or album.\n\n"All groups" are enabled groups except those waiting for approval. "All users" are everyone who wrote to the bot in private, except users blocked or waiting for access to threads and those who blocked the bot.\n\nWho should get it?',
    '✏️ <b>Пришли объявление</b>\nКому: {whom}\n\nОтправь сюда сообщение так, как его должны увидеть получатели: текст с форматированием, фото, видео, файл, голосовое или альбом. Бот скопирует его без пометки «переслано».':
        '✏️ <b>Send the announcement</b>\nTo: {whom}\n\nSend a message here exactly as recipients should see it: formatted text, photo, video, file, voice message or album. The bot copies it without the "forwarded" label.',
    '📢 <b>Проверь рассылку</b>\n\nСообщение: {message}\nКому: {whom}\nПолучателей: {count}\n<blockquote expandable>{names}</blockquote>\nЧтобы заменить объявление, просто пришли другое сообщение. Не удаляй его из чата, пока рассылка не закончится.':
        '📢 <b>Check the broadcast</b>\n\nMessage: {message}\nTo: {whom}\nRecipients: {count}\n<blockquote expandable>{names}</blockquote>\nTo replace the announcement, just send another message. Do not delete it from the chat until the broadcast is over.',
    'все группы':
        'all groups',
    'выбранные группы':
        'selected groups',
    'все пользователи':
        'all users',
    '⏳ отправляется':
        '⏳ sending',
    '✅ отправлена':
        '✅ sent',
    '⚠️ прервана':
        '⚠️ interrupted',
    '🧹 удаляется':
        '🧹 deleting',
    '☑️ <b>Выбери группы</b>\nНажми на группу, чтобы отметить её. ⛔ — бот выключен, ⏳ — ждёт разрешения.':
        '☑️ <b>Choose groups</b>\nTap a group to mark it. ⛔ — the bot is off, ⏳ — waiting for approval.',
    '☑️ <b>Выбери пользователей</b>\nНажми на человека, чтобы отметить его, или пришли часть имени, @username или id для поиска. 🚫 — заблокировал бота.':
        '☑️ <b>Choose users</b>\nTap a person to mark them, or send a part of the name, @username or id to search. 🚫 — blocked the bot.',
    'Отмечено: {count}':
        'Marked: {count}',
    '➡️ Далее ({count})':
        '➡️ Next ({count})',
    '📌 Закрепить в группах: {state}':
        '📌 Pin in groups: {state}',
    '🚀 Отправить ({count})':
        '🚀 Send ({count})',
    '📜 <b>История рассылок</b>\nПоследние {count}. Нажми, чтобы открыть.':
        '📜 <b>Broadcast history</b>\nThe last {count}. Tap one to open it.',
    '📜 <b>История рассылок</b>\n\nРассылок ещё не было.':
        '📜 <b>Broadcast history</b>\n\nNo broadcasts yet.',
    '📢 <b>Рассылка #{id}</b> · {when}':
        '📢 <b>Broadcast #{id}</b> · {when}',
    'Статус: {status}':
        'Status: {status}',
    'Кому: {whom}':
        'To: {whom}',
    'Сообщение: {message}':
        'Message: {message}',
    'Доставлено: {sent} из {total}':
        'Delivered: {sent} of {total}',
    'Ошибок: {failed} · недоступны: {blocked}':
        'Errors: {failed} · unreachable: {blocked}',
    '🗑️ <b>Удалить рассылку #{id} у всех?</b>\n\nБот удалит доставленные сообщения в группах и личках ({count}). Telegram позволяет это только в течение 48 часов после отправки.':
        '🗑️ <b>Delete broadcast #{id} for everyone?</b>\n\nThe bot will delete the delivered messages in groups and private chats ({count}). Telegram allows this only within 48 hours after sending.',
    '⏳ Сейчас идёт рассылка, новую можно начать после неё.':
        '⏳ A broadcast is running now, a new one can start after it.',
    '👥 Все группы ({count})':
        '👥 All groups ({count})',
    '☑️ Выбрать группы':
        '☑️ Choose groups',
    '👤 Все пользователи ({count})':
        '👤 All users ({count})',
    '☑️ Выбрать пользователей':
        '☑️ Choose users',
    'Список пуст.':
        'The list is empty.',
    'альбом, файлов: {count}':
        'album, files: {count}',
    'и ещё {count}':
        'and {count} more',
    'Рассылка запущена. Когда она закончится, сюда придёт отчёт.':
        'The broadcast has started. A report will come here when it is over.',
    'В очереди: {count}':
        'Queued: {count}',
    'Не отправлено (прервана): {count}':
        'Not sent (interrupted): {count}',
    'Закреплено: {count}':
        'Pinned: {count}',
    'Удалено: {count}':
        'Deleted: {count}',
    '<b>Проблемы</b> ({count})':
        '<b>Problems</b> ({count})',
    '<i>Telegram даёт удалить сообщения только в течение 48 часов после отправки.</i>':
        '<i>Telegram allows deleting messages only within 48 hours after sending.</i>',
    'Удаление запущено. Нажми «Обновить», чтобы увидеть результат.':
        'Deletion has started. Tap "Refresh" to see the result.',
    '📜 История':
        '📜 History',
    '⬅️ Рассылка':
        '⬅️ Broadcast',
    '🗑️ Удалить у всех':
        '🗑️ Delete for everyone',
    '⬅️ История':
        '⬅️ History',
    '🗑️ Да, удалить':
        '🗑️ Yes, delete',
    '❌ Не удалось начать рассылку, подробности в логах.':
        '❌ Could not start the broadcast, see the logs for details.',
    '✅ Отметить все':
        '✅ Mark all',
    '▫️ Снять все':
        '▫️ Unmark all',
    '📢 <b>Рассылка #{id} завершена</b>\nДоставлено: {sent} из {total}\nОшибок: {failed} · недоступны: {blocked}':
        '📢 <b>Broadcast #{id} is over</b>\nDelivered: {sent} of {total}\nErrors: {failed} · unreachable: {blocked}',
    'Подробности: /admin → 📢 Рассылка → История':
        'Details: /admin → 📢 Broadcast → History',
    'Все группы':
        'All groups',
    'Выбранные группы':
        'Selected groups',
    'Все пользователи':
        'All users',
    'Выбранные пользователи':
        'Selected users',
    '🚫 заблокировал бота':
        '🚫 blocked the bot',
    '⛔ заблокирован в тредах':
        '⛔ blocked in threads',
    '⏳ ждёт доступа к тредам':
        '⏳ waiting for access to threads',
    'писал {date}':
        'wrote {date}',
    'Текст объявления':
        'Announcement text',
    'Отправить ({count})':
        'Send ({count})',
    'Группы · отмечено {count}':
        'Groups · marked {count}',
    'Пользователи · отмечено {count}':
        'Users · marked {count}',
    'Имя, @username или id':
        'Name, @username or id',
    'Бот закрепит объявление без отдельного уведомления. Нужно право закреплять сообщения.':
        'The bot pins the announcement without a separate notification. It needs the right to pin messages.',
    '📌 Закрепить в группах':
        '📌 Pin in groups',
    'Отправить объявление: {whom}, получателей: {count}?':
        'Send the announcement: {whom}, recipients: {count}?',
    'Отправить':
        'Send',
    'Рассылка запущена, отчёт придёт в чат с ботом':
        'The broadcast has started, the report will come to the bot chat',
    'Объявление':
        'Announcement',
    'Из Mini App уходит только текст. Фото, видео, файлы и форматирование — через /admin → 📢 Рассылка в чате с ботом.':
        'The Mini App sends text only. Photos, videos, files and formatting go through /admin → 📢 Broadcast in the bot chat.',
    'Кому':
        'To',
    'Рассылок ещё не было.':
        'No broadcasts yet.',
    'Последние {count}.':
        'The last {count}.',
    'Статус':
        'Status',
    'Доставлено':
        'Delivered',
    '{sent} из {total}':
        '{sent} of {total}',
    'Ошибок':
        'Errors',
    'Недоступны':
        'Unreachable',
    'В очереди':
        'Queued',
    'Не отправлено':
        'Not sent',
    'Закреплено':
        'Pinned',
    'Удалено':
        'Deleted',
    'Удалить доставленные сообщения рассылки #{id} у всех ({count})? Telegram позволяет это только в течение 48 часов после отправки.':
        'Delete the delivered messages of broadcast #{id} for everyone ({count})? Telegram allows this only within 48 hours after sending.',
    'Удаление запущено':
        'Deletion has started',
    'Рассылка #{id}':
        'Broadcast #{id}',
    'Сообщение':
        'Message',
    'Итог':
        'Result',
    'Проблемы · {count}':
        'Problems · {count}',
    'Telegram даёт удалить сообщения только в течение 48 часов после отправки.':
        'Telegram allows deleting messages only within 48 hours after sending.',
    'Модель': 'Model',
    'Модель, которая пишет резюме. По умолчанию основная модель группы.': 'Model that writes the summary. By default the main model of the group.',
    'Модель, которая пишет резюме. По умолчанию та же, что отвечает в тредах.': 'Model that writes the summary. By default the one that answers in threads.',
    'Примерный объём резюме. Оно уходит модели с каждым ответом о чате, поэтому больше — дороже каждый такой ответ.': 'Approximate size of the summary. It is sent with every answer about the chat, so a bigger one makes each such answer more expensive.',
    'Примерный объём резюме. Оно уходит модели с каждым ответом, поэтому больше — дороже каждый ответ.': 'Approximate size of the summary. It is sent with every answer, so a bigger one makes each answer more expensive.',
    'Размер резюме': 'Summary size',
    'Рассуждения модели при сжатии. none — дешевле и быстрее. default — параметр не передаётся, none — без рассуждений. Набор уровней зависит от модели: если API вернёт ошибку, верни default.': 'Model reasoning while summarizing. none is cheaper and faster. default — the parameter is not sent, none — no reasoning. Available levels depend on the model: if the API returns an error, switch back to default.',
    'Резюме': 'Summary',
    'Резюме длинных диалогов в темах: старые сообщения сжимаются, модель получает резюме и последние сообщения.': 'Summaries of long dialogs in topics: old messages are compressed, the model gets the summary and the latest messages.',
    'Резюме ранней переписки группы: при ответах бот помнит больше, чем окно контекста.': 'Summary of the earlier group chat: when answering, the bot remembers more than the context window.',
    'Резюме чата': 'Chat summary',
    'Сжимать старые сообщения темы в резюме. Модель получает резюме и последние сообщения вместо длинной истории. Выключено — только последние сообщения («История» в разделе «Треды»).': 'Compress old messages of a topic into a summary. The model gets the summary and the latest messages instead of a long history. Off — only the latest messages ("History" in the "Threads" section).',
    'Сжимать, когда сверх «Истории» накопится столько сообщений. Между сжатиями начало запроса не меняется, и провайдер может брать его из кэша дешевле.': 'Compress when this many messages pile up above "History". Between compressions the start of the request stays the same, so the provider can serve it from its cache cheaper.',
    'Сколько сообщений одно обновление отправляет модели. Если накопилось больше (например, при первом включении), самые старые пропускаются.': 'How many messages one update sends to the model. If more piled up (e.g. when turned on for the first time), the oldest are skipped.',
    'Сколько старых сообщений одно сжатие отправляет модели. Если накопилось больше (резюме включили в длинной теме), самые старые пропускаются, их видно только через цитаты.': 'How many old messages one compression sends to the model. If more piled up (the summary was turned on in a long topic), the oldest are skipped and are seen only through quotes.',
    'Сообщений за раз': 'Messages per update',
    'Шаг обновления': 'Update step',
    'Шаг сжатия': 'Compression step',
    'как в тредах': 'as in threads',
    'как основная': 'as the main one',
    'ток.': 'tok.',
    '📚 Память чата': '📚 Chat memory',
    '🧾 Память тредов': '🧾 Thread memory',
    'Между обновлениями вопрос без цитаты видит от «Контекста» до «Контекст» + шаг последних сообщений. Когда после резюме их накопится «Контекст» + шаг, всё, кроме последних «Контекста», сжимается в резюме.': 'Between updates a question without a quote sees from "Context" to "Context" + step latest messages. When "Context" + step messages pile up after the summary, all but the last "Context" are folded into the summary.',
    'Обычное сжатие берёт около {batch} сообщений, запас нужен, когда их накопилось больше (первое включение, долгий перерыв). Меньше {minimum} — часть сообщений пропускается при каждом сжатии.': 'A usual compression takes about {batch} messages; the margin is needed when more piled up (first start, a long break). Below {minimum}, some messages are skipped on every compression.',
    'При «Истории» {history} модель видит резюме и от {history} до {window} последних сообщений, сжатие — примерно раз в {turns} отв. Разумно от {low} до {high}: больше — реже сжатия и дольше работает кэш, но длиннее каждый запрос. Самый большой запрос — резюме и {window} сообщений, он должен помещаться в контекст модели.': 'With "History" {history} the model sees the summary and from {history} to {window} latest messages, a compression happens about every {turns} answers. A sensible range is {low} to {high}: more means fewer compressions and a longer-lived cache, but every request is longer. The largest request is the summary plus {window} messages, it must fit into the model\'s context.',
    'При «Контексте» {context} вопрос без цитаты видит резюме и от {context} до {window} последних сообщений чата. Резюме обновляется при вопросе, если после него накопилось {window} сообщений. Разумно от {low} до {high}: больше — реже обновления, но длиннее каждый запрос.': 'With "Context" {context} a question without a quote sees the summary and from {context} to {window} latest chat messages. The summary is updated on a question once {window} messages piled up after it. A sensible range is {low} to {high}: more means fewer updates, but every request is longer.',
    'Сжимать раннюю переписку группы в резюме. Вопрос о чате получает резюме и все сообщения после него. Резюме обновляется только при вопросах о чате, на общие вопросы не тратится.': 'Compress the earlier group chat into a summary. A question about the chat gets the summary and all messages after it. The summary is updated only on questions about the chat, nothing is spent on general questions.',
    '⚠️ Сейчас значение меньше, сообщения теряются.': '⚠️ The current value is lower, messages are lost.',
    '⭐ Рекомендуется: <code>{value}</code>. {hint}': '⭐ Recommended: <code>{value}</code>. {hint}',
    '⭐ Рекомендуется: {value}. {hint}': '⭐ Recommended: {value}. {hint}',
    'авто': 'auto',
    'авто ({value})': 'auto ({value})',
    'В группах': 'In groups',
    'В личке': 'In private chats',
    'Дополнительные функции бота. Каждый плагин включается и настраивается отдельно.': 'Extra features of the bot. Each plugin is switched on and set up separately.',
    'Команда /wiki в группах. Для отдельной группы можно задать своё значение в её настройках.': 'The /wiki command in groups. A single group can have its own value in its settings.',
    'Команда /wiki в личном чате с ботом для всех пользователей. Язык статей каждый выбирает себе сам кнопкой «🌍 Язык» под статьёй.': 'The /wiki command in private chats with the bot, for all users. Everyone picks their own article language with the 🌍 language button under an article.',
    'Плагины': 'Plugins',
    'Случайная статья из Википедии': 'Random Wikipedia article',
    'Случайная статья из Википедии по команде /wiki.': 'A random Wikipedia article on the /wiki command.',
    'Язык в группах': 'Language in groups',
    'Язык статей в группах. Статью на другом языке участник получит командой /wiki с кодом языка, например /wiki en. В личке каждый выбирает язык сам.': 'Article language in groups. A member gets an article in another language with /wiki and a language code, e.g. /wiki en. In private chats everyone picks the language themselves.',
    '⬅️ Плагины': '⬅️ Plugins',
    '📖 Википедия': '📖 Wikipedia',
    '🧩 <b>Плагины</b>\n\nДополнительные функции бота. Каждый плагин включается и настраивается отдельно.': '🧩 <b>Plugins</b>\n\nExtra features of the bot. Each plugin is switched on and set up separately.',
    '🧩 Плагины': '🧩 Plugins',
    '«@бот /wiki» в чатах, где бота нет. Работает, только если включён Guest Mode. Язык — выбранный в личке кнопкой «🌍 Язык», или разовый: /wiki en. Статья приходит без кнопок.': '“@bot /wiki” in chats without the bot. Works only while Guest Mode is on. The language is the one picked in the private chat with the 🌍 language button, or a one-off: /wiki en. The article comes without buttons.',
    'В Guest Mode': 'In Guest Mode',
    'Антиспам в Guest Mode': 'Anti-spam in Guest Mode',
    'Антиспам в группах': 'Anti-spam in groups',
    'Антиспам в личке': 'Anti-spam in private chats',
    'Не чаще одной статьи за столько секунд на всю группу: и /wiki, и кнопка «Ещё». Действует на всех, включая админа. 0 — без паузы.': 'At most one article per this many seconds for the whole group: both /wiki and the “More” button. Applies to everyone, the admin included. 0 — no pause.',
    'Пауза между статьями для одного пользователя в Guest Mode. Заменяет общий антиспам Guest Mode: статьи не расходуют лимит вопросов к модели. На админа не действует. 0 — без паузы.': 'Pause between articles for one user in Guest Mode. Replaces the general Guest Mode anti-spam: articles do not use up the limit of questions to the model. Does not apply to the admin. 0 — no pause.',
    'Пауза между статьями для одного пользователя в личке. На админа не действует. 0 — без паузы.': 'Pause between articles for one user in private chats. Does not apply to the admin. 0 — no pause.',
    '<b>Статус</b>': '<b>Status</b>',
    'ID: <code>{user_id}</code>\nДоступ: {access}\nТем: {threads} · сообщений: {messages}\nСегодня: запросов {requests}, токенов {tokens}': 'ID: <code>{user_id}</code>\nAccess: {access}\nTopics: {threads} · messages: {messages}\nToday: requests {requests}, tokens {tokens}',
    'В этом фильтре никого нет.': 'Nobody in this filter.',
    'Все · {count}': 'All · {count}',
    'Все, кто писал боту в личку. Найди человека по имени, @username или id: по id можно открыть и того, кто ещё не писал.': 'Everyone who wrote to the bot in private. Find a person by name, @username or id: an id also opens someone who has not written yet.',
    'Запрос ждёт решения: «По умолчанию» отклонит его, пользователь сможет запросить снова.': 'The request is waiting for a decision: “Default” rejects it, the user can ask again.',
    'Некорректный параметр запроса': 'Invalid query parameter',
    'Показать ещё ({count})': 'Show more ({count})',
    'Пользователь не найден': 'User not found',
    'Последняя активность': 'Last activity',
    'Последняя активность: {date}': 'Last activity: {date}',
    'Режим «Все»: по умолчанию доступ есть у всех. «Разрешён» сохранит доступ, если переключить режим на «По списку».': 'Mode “Everyone”: by default everyone has access. “Allowed” keeps the access if the mode is switched to “By list”.',
    'Режим «По списку»: по умолчанию доступа нет, пользователь может его запросить.': 'Mode “By list”: no access by default, the user can request it.',
    'Режим «По списку»: по умолчанию доступа нет.': 'Mode “By list”: no access by default.',
    'Режим «Только админ»: доступ есть только у админа, статусы начнут действовать после смены режима.': 'Mode “Admin only”: only the admin has access, statuses take effect after the mode is changed.',
    'Статус сброшен: доступ как у всех по умолчанию': "Status reset: access as everyone's by default",
    '⚪ По умолчанию': '⚪ Default',
    '⛔ Заблокирован': '⛔ Blocked',
    '✅ Разрешён': '✅ Allowed',
    '✅ есть доступ (режим «Все»)': '✅ has access (mode “Everyone”)',
    '👤 <b>Пользователи тредов</b> ({count})\nДоступ: {mode}\n\nПришли имя или @username, чтобы найти человека, или id, чтобы открыть его карточку.\n✅ разрешён, ⏳ ждёт решения, ⛔ заблокирован, ⚪ по умолчанию. Число — тем у пользователя.': "👤 <b>Thread users</b> ({count})\nAccess: {mode}\n\nSend a name or @username to find a person, or an id to open their card.\n✅ allowed, ⏳ waiting for a decision, ⛔ blocked, ⚪ default. The number is the user's topics.",
    '🔎 Поиск «{query}»: найдено {count}': '🔎 Search “{query}”: found {count}',
    '🔕 треды выключены': '🔕 threads are off',
    '🚫 нет доступа': '🚫 no access',
    '🚫 нет доступа (режим «Только админ»)': '🚫 no access (mode “Admin only”)',
    'Профиль Guest Mode': 'Guest Mode profile',
    '<i>Профиль Guest Mode</i>': '<i>Guest Mode profile</i>',
    '⬅️ Профиль Guest Mode': '⬅️ Guest Mode profile',
    'Модели, подключение и параметры ответов в тредах. Что не задано здесь, берётся из глобальных настроек.': 'Models, connection and parameters of thread answers. Anything not set here comes from the global settings.',
    '♻️ <b>Сбросить профиль Guest Mode?</b>\n\nСвоих значений: {count}. Гостевые ответы снова будут работать по глобальным настройкам.': '♻️ <b>Reset the Guest Mode profile?</b>\n\nOwn values: {count}. Guest answers will use the global settings again.',
    '✎ — своё значение Guest Mode, остальное как в глобальных настройках': "✎ — Guest Mode's own value, the rest as in the global settings",
    'своя для Guest Mode': 'own for Guest Mode',
    '🎛️ <b>Профиль Guest Mode</b>': '🎛️ <b>Guest Mode profile</b>',
    '🎛️ Профиль Guest Mode': '🎛️ Guest Mode profile',
    '↩️ Guest Mode снова использует глобальное значение': '↩️ Guest Mode uses the global value again',
    '↩️ Guest Mode снова использует глобальную персону': '↩️ Guest Mode uses the global persona again',
    '<b>Своё в Guest Mode</b>': '<b>Own in Guest Mode</b>',
    'Эта настройка не меняется в профиле Guest Mode.': 'This setting cannot be changed in the Guest Mode profile.',
    'Guest Mode снова использует глобальное значение': 'Guest Mode uses the global value again',
    'Вернуть Guest Mode глобальную персону?': 'Give Guest Mode the global persona back?',
    'Сохранить персону Guest Mode': 'Save Guest Mode persona',
    '♻️ Сбросить профиль Guest Mode': '♻️ Reset Guest Mode profile',
    'Сбросить профиль Guest Mode? Гостевые ответы снова будут работать по глобальным настройкам.': 'Reset the Guest Mode profile? Guest answers will use the global settings again.',
    'Профиль Guest Mode сброшен': 'Guest Mode profile reset',
    'Модели, подключение и параметры гостевых ответов. Что не задано здесь, берётся из глобальных настроек.': 'Models, connection and parameters of guest answers. Anything not set here comes from the global settings.',
    '⏳ Пишу сообщение…': '⏳ Writing a message…',
    '💭 Написать сейчас': '💭 Write now',
    'Не удалось, подробности в логах.': 'Failed, see the logs for details.',
    'Инициатива недоступна': 'Initiative is not available',
    'Нужен диапазон часов, например 10-23 или 22-3.': 'Enter an hour range, for example 10-23 or 22-3.',
    'Неизвестный часовой пояс. Пример: Europe/Moscow.': 'Unknown time zone. Example: Europe/Moscow.',
    'ошибка, подробности в логах': 'error, see the logs for details',
    '🤐 Не отправлено: {reason}': '🤐 Not sent: {reason}',
    'отправлено': 'sent',
    'вне активных часов': 'outside the active hours',
    'суточный лимит исчерпан': 'daily limit reached',
    'бот недавно писал': 'the bot wrote recently',
    'мало новых сообщений': 'too few new messages',
    'в чате тихо': 'the chat is quiet',
    'нет сообщений в базе': 'no messages in the database',
    'модель решила промолчать': 'the model chose to stay silent',
    'модель не дала текста': 'the model returned no text',
    'модель написала текст вместо реакции': 'the model wrote a text instead of a reaction',
    'модель не выбрала реакцию': 'the model picked no reaction',
    'инициатива выключена': 'initiative is off',
    'попытка уже идёт': 'an attempt is already running',
    '💭 Инициатива: {state}, сегодня {today}': '💭 Initiative: {state}, today {today}',
    '✅ Сообщение отправлено в группу': '✅ Message sent to the group',
    'Сейчас идёт попытка': 'An attempt is running now',
    'Последняя: {time}, {reason}': 'Last: {time}, {reason}',
    '✅ Готово: debug-режим, сообщение пришло тебе в личку': '✅ Done: debug mode, the message was sent to your private chat',
    'Следующая попытка: {time}': 'Next attempt: {time}',
    '💭 Инициатива в «{title}» (debug: в группу не отправлено)': '💭 Initiative in “{title}” (debug: not sent to the group)',
    'Реплай на сообщение #{id}': 'Reply to message #{id}',
    '💭 Инициатива': '💭 Initiative',
    'Бот сам пишет в группу в случайное время: отвечает на чьё-то сообщение или вставляет реплику по теме.': "The bot writes to the group on its own at random times: replies to someone's message or adds a remark on the topic.",
    'Инициатива': 'Initiative',
    'Писать в группу без вызова, в случайное время. Включается глобально или в настройках отдельной группы. Бот видит чат через базу, поэтому нужен сбор сообщений.': 'Write to the group unprompted, at random times. Turn it on globally or in the settings of a single group. The bot sees the chat through the database, so message collection must be on.',
    'Режим': 'Mode',
    'Реплай — ответ на конкретное сообщение, сообщение — отдельная реплика по теме. Смешанный просит то одно, то другое по «Доле реплаев», но реплика, которая отвечает на одну фразу, всё равно уйдёт реплаем.': 'Reply — an answer to a specific message, message — a separate remark on the topic. Mixed asks for one or the other by the “Reply share”, but a remark that answers one phrase is still sent as a reply.',
    'Смешанный': 'Mixed',
    'Только реплаи': 'Replies only',
    'Только сообщения': 'Messages only',
    'Доля реплаев': 'Reply share',
    'Для смешанного режима: как часто бот отвечает на конкретное сообщение, а не пишет отдельное.': 'For the mixed mode: how often the bot replies to a specific message instead of writing a separate one.',
    'Интервал от': 'Interval from',
    'Следующая попытка — через случайное время между «Интервал от» и «Интервал до».': 'The next attempt comes after a random time between “Interval from” and “Interval to”.',
    'мин': 'min',
    'Интервал до': 'Interval to',
    'Верхняя граница случайной паузы между попытками.': 'Upper bound of the random pause between attempts.',
    'Активные часы': 'Active hours',
    'Когда бот может писать, по часовому поясу группы: 10-23 — с 10:00 до 23:00, 22-3 — через полночь, 0-24 — круглосуточно.': "When the bot may write, in the group's time zone: 10-23 — from 10:00 to 23:00, 22-3 — across midnight, 0-24 — around the clock.",
    'Часовой пояс': 'Time zone',
    'Для активных часов и суточного лимита. Название из базы IANA, например Europe/Moscow. Пусто — TIMEZONE бота.': "For the active hours and the daily limit. An IANA name, for example Europe/Moscow. Empty — the bot's TIMEZONE.",
    'как у бота': "as the bot's",
    'В сутки': 'Per day',
    'Не больше стольких сообщений за сутки. 0 — без лимита.': 'At most this many messages per day. 0 — no limit.',
    'Новых сообщений': 'New messages',
    'Сколько сообщений людей должно появиться после прошлого сообщения бота. 0 — не проверять.': "How many messages from people must appear after the bot's previous message. 0 — do not check.",
    'Активность': 'Activity',
    'Пауза после бота': 'Pause after the bot',
    'Пропустить попытку, если бот недавно писал сам или отвечал на вопрос. 0 — не проверять.': 'Skip the attempt if the bot recently wrote on its own or answered a question. 0 — do not check.',
    'Сколько последних сообщений чата видит модель.': 'How many recent chat messages the model sees.',
    'Добавлять резюме из «Памяти чата». Работает, когда память чата включена для группы.': 'Add the summary from “Chat memory”. Works when chat memory is on for the group.',
    'Персона': 'Persona',
    'Характер и стиль сообщений, которые бот пишет сам. Пусто — основная персона.': 'Character and style of the messages the bot writes on its own. Empty — the main persona.',
    'Модель для самостоятельных сообщений. По умолчанию основная модель группы.': "Model for the bot's own messages. By default the main model of the group.",
    'Лимит токенов ответа. По умолчанию как в «Ответах».': 'Token limit of the answer. By default as in “Answers”.',
    'как в ответах': 'as in answers',
    '0.3 — сдержанно, 0.8 — стандартно, 1.1 — смелее, от 1.4 — риск бреда. По умолчанию как в «Ответах».': '0.3 — restrained, 0.8 — standard, 1.1 — bolder, 1.4 and up — risk of nonsense. By default as in “Answers”.',
    'Можно промолчать': 'May stay silent',
    'Модель может решить, что сказать нечего, и бот промолчит. Так меньше неуместных сообщений.': 'The model may decide there is nothing to say, and the bot stays silent. This means fewer out-of-place messages.',
    'Порог оценки': 'Score threshold',
    'Модель оценивает свою реплику от 1 до 10: насколько смешно и к месту. Бот пишет, только если оценка не ниже порога. Выше порог — реже сообщения. Работает вместе с «Можно промолчать». 0 — не проверять.': 'The model scores its message from 1 to 10: how funny and to the point it is. The bot writes only if the score is not below the threshold. A higher threshold means fewer messages. Works together with “May stay silent”. 0 — do not check.',
    'оценка реплики ниже порога': 'the message scored below the threshold',
    '📜 <b>Последние инициативы</b> · все группы': '📜 <b>Latest initiatives</b> · all groups',
    '📜 <b>Инициативы «{title}»</b>': '📜 <b>Initiatives in “{title}”</b>',
    '📜 Последние инициативы': '📜 Latest initiatives',
    '📜 Инициативы': '📜 Initiatives',
    '(debug, в личку)': '(debug, to the private chat)',
    'вручную': 'manual',
    'Попыток пока не было. Здесь появятся сообщения бота и случаи, когда он решил промолчать.': "No attempts yet. The bot's messages and the times it chose to stay silent will appear here.",
    'реплай': 'reply',
    'сообщение': 'message',
    'Попытки, дошедшие до модели: отправленные сообщения и решения промолчать. Пропуски по расписанию и условиям сюда не попадают.': 'Attempts that reached the model: sent messages and decisions to stay silent. Attempts skipped by the schedule and the conditions are not listed.',
    '👁 Предпросмотр': '👁 Preview',
    'реакция': 'reaction',
    'тот же человек, что в прошлый раз': 'the same person as last time',
    'человек из «Не трогать»': 'a person from “Leave alone”',
    'без реакций и ответов': 'no reactions or replies',
    '👁 Предпросмотр, в группу ничего не отправлено': '👁 Preview, nothing was sent to the group',
    '✅ Реакция поставлена': '✅ Reaction set',
    'На сообщение {target}': 'To the message {target}',
    'Оценка: {score}/10 — {reason}': 'Score: {score}/10 — {reason}',
    '✅ Готово: debug-режим, реакция пришла тебе в личку': '✅ Done: debug mode, the reaction was sent to your private chat',
    'Ждёт оживления чата: {count} сообщ. за {minutes} мин': 'Waiting for the chat to liven up: {count} msg. in {minutes} min',
    'Бот написал бы реплаем': 'The bot would write a reply',
    'Бот написал бы отдельным сообщением': 'The bot would write a separate message',
    'Бот поставил бы реакцию {emoji}': 'The bot would react with {emoji}',
    'Бот промолчал бы: {reason}': 'The bot would stay silent: {reason}',
    'Причина: {reason}': 'Reason: {reason}',
    'Чат: {feedback}': 'Chat: {feedback}',
    'Пауза до {time}, потом ждёт оживления чата': 'Pause until {time}, then waits for the chat to liven up',
    'Реакция {emoji} на сообщение #{id}': 'Reaction {emoji} to message #{id}',
    '💭 Инициатива в «{title}» (debug: реакция не поставлена)': '💭 Initiative in “{title}” (debug: the reaction was not set)',
    'Когда писать': 'When to write',
    'По таймеру — в случайный момент между «Интервал от» и «Интервал до». По оживлению — интервал становится минимальной паузой, а после неё бот ждёт, пока чат оживится («Оживление: сообщений» за «Оживление: минут»).': 'By timer — at a random moment between “Interval from” and “Interval to”. When the chat livens up — the interval becomes the minimum pause, after which the bot waits until the chat livens up (“Liveliness: messages” within “Liveliness: minutes”).',
    'По таймеру': 'By timer',
    'По оживлению чата': 'When the chat livens up',
    'Оживление: сообщений': 'Liveliness: messages',
    'Для «По оживлению чата»: сколько сообщений людей должно появиться за «Оживление: минут».': 'For “When the chat livens up”: how many messages from people must appear within “Liveliness: minutes”.',
    'Оживление: минут': 'Liveliness: minutes',
    'Для «По оживлению чата»: за какое время считать сообщения.': 'For “When the chat livens up”: the time window to count messages in.',
    'Не трогать': 'Leave alone',
    'Кому бот сам не отвечает, не ставит реакции и кого не упоминает: @username или числовой id через запятую. На вопросы этим людям бот отвечает как обычно.': 'People the bot does not answer, react to or mention on its own: @username or numeric id, comma separated. The bot still answers their questions as usual.',
    'никого': 'nobody',
    '😶 Реакции: сегодня {today}/{limit}': '😶 Reactions: today {today}/{limit}',
    'следующая {time}': 'next {time}',
    'следующая ждёт сообщений в чате': 'next one waits for messages in the chat',
    'Реакций в сутки': 'Reactions per day',
    'Эмодзи-реакции на чужие фразы сверх сообщений, по своему расписанию: равномерно в активные часы, только когда в чате кто-то писал за последние 15 минут. Не тратят попытки сообщений, суточный лимит и «Паузу после бота», порог оценки к ним не применяется. 0 — без реакций.': "Emoji reactions to other people's messages on top of the messages, on their own schedule: spread evenly over the active hours, only when someone wrote in the last 15 minutes. They use neither message attempts, nor the daily limit, nor the “Pause after the bot”, and the score threshold does not apply. 0 — no reactions.",
    'оживление тишины': 'livening up the silence',
    'Писать по расписанию, только если кто-то писал за последние N минут. 0 — не проверять. Для тихого чата удобнее «Оживлять тишину».': 'Write on schedule only if someone wrote in the last N minutes. 0 — do not check. For a silent chat “Liven up the silence” fits better.',
    'Оживлять тишину': 'Liven up the silence',
    'Если люди молчат столько часов, бот один раз пишет сам, чтобы оживить чат: подхватывает последнюю тему. Следующий раз — только после новых сообщений людей. Работает в активные часы и в пределах суточного лимита, при любом «Когда писать». 0 — не оживлять.': 'If people have been silent for this many hours, the bot writes once to liven the chat up: it picks up the last topic. The next time only after new messages from people. Works in the active hours and within the daily limit, with any “When to write”. 0 — do not liven up.',
}
