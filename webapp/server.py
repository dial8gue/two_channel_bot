"""
aiohttp application of the admin Mini App.

Runs inside the bot process and shares its services. Every /api request must
carry Telegram initData in the header ``Authorization: tma <initData>``;
see webapp/auth.py. TLS is terminated by the reverse proxy (Caddy).

Texts follow the interface language (utils/i18n.py): the language is resolved
per request from the ``ui_language`` setting and the admin's Telegram
language; GET /api/i18n hands the translation table to the frontend.
"""
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, Optional

from aiohttp import web

from bot.analysis_sender import start_analysis_in_background
from bot.broadcast_sender import delete_broadcast, start_broadcast
from bot.group_actions import leave_group
from bot.initiative_text import (
    load_history, preview_lines, run_result_text, status_lines as initiative_status_lines,
)
from services.initiative_service import REACTED
from services.broadcast_service import AUDIENCES, MAX_TEXT_LENGTH, text_draft
from services.settings_service import (
    GUEST_SCOPE, SECTIONS, SETTINGS_BY_KEY, THREADS_SCOPE, scope_allows, scope_name,
    scope_sections, scope_specs, section_specs,
)
from bot.thread_users_text import access_label, default_hint
from services.thread_service import ALLOWED, BLOCKED, PENDING, STATUS_DEFAULT, USER_FILTERS
from utils.i18n import error_text, lang_for, messages, tr, ui_language_setting
from webapp.auth import AuthError, authenticate


logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
ANALYSIS_MAX_HOURS = 24

DEPS = web.AppKey("deps", dict)

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def _deps(request: web.Request) -> Dict[str, Any]:
    return request.app[DEPS]


def _error(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


def _lang(request: web.Request) -> str:
    return request.get("lang", "ru")


def _fail(request: web.Request, text: str, status: int = 400, **params: Any) -> web.Response:
    """Error response with a translated message."""
    return _error(tr(text, _lang(request), **params), status=status)


def _bad_request(request: web.Request, text: str) -> web.HTTPBadRequest:
    return web.HTTPBadRequest(
        text=json.dumps({"error": tr(text, _lang(request))}, ensure_ascii=False),
        content_type="application/json",
    )


async def _bot_username(deps: Dict[str, Any]) -> Optional[str]:
    """Username of the bot (aiogram caches get_me), None if unknown."""
    try:
        me = await deps["bot"].me()
    except Exception as e:
        logger.debug(f"Mini App: bot username unavailable: {e}")
        return None
    username = getattr(me, "username", None)
    return username if isinstance(username, str) and username else None


@web.middleware
async def auth_middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
    """Check initData for API calls; static files are public."""
    if not request.path.startswith("/api/"):
        return await handler(request)
    deps = _deps(request)
    header = request.headers.get("Authorization", "")
    init_data = header[4:] if header.startswith("tma ") else ""
    try:
        data = authenticate(init_data, deps["bot_token"], deps["config"].admin_id)
    except AuthError as e:
        logger.warning(f"Mini App auth failed: {e}", extra={"path": request.path})
        if e.status == 403:
            # Anyone can open the Mini App from the bot profile: explain instead of a raw error
            lang = lang_for(deps.get("settings_service"), e.user)
            body = {"error": tr("Эта панель доступна только администратору бота.", lang)}
            username = await _bot_username(deps)
            if username:
                # The stub offers a button that closes the app and opens the bot chat
                body["bot_username"] = username
                body["chat_button"] = tr("Открыть чат с ботом", lang)
            return web.json_response(body, status=403)
        return _error(str(e), status=e.status)
    request["user_id"] = data.user.id
    request["lang"] = lang_for(deps.get("settings_service"), data.user)
    try:
        response = await handler(request)
    except web.HTTPException:
        raise
    except Exception as e:
        logger.error(f"Mini App API error on {request.path}: {e}", exc_info=True)
        return _fail(request, "Внутренняя ошибка, подробности в логах бота.", status=500)
    response.headers["Cache-Control"] = "no-store"
    return response


@web.middleware
async def security_headers(request: web.Request, handler: Handler) -> web.StreamResponse:
    response = await handler(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


async def _json(request: web.Request) -> Dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        raise _bad_request(request, "Нужен JSON")
    if not isinstance(body, dict):
        raise _bad_request(request, "Нужен JSON-объект")
    return body


# ---------------------------------------------------------------------- #
# Handlers                                                               #
# ---------------------------------------------------------------------- #

async def index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


async def get_i18n(request: web.Request) -> web.Response:
    """Interface language and the translation table of the frontend."""
    lang = _lang(request)
    setting = ui_language_setting(_deps(request).get("settings_service"))
    return web.json_response({"lang": lang, "setting": setting, "messages": messages(lang)})


def _primary_key(section, specs) -> Optional[str]:
    """Setting shown in the section row: the declared one if listed, else the first."""
    keys = [spec.key for spec in specs]
    if section.primary in keys:
        return section.primary
    return keys[0] if keys else None


async def get_state(request: web.Request) -> web.Response:
    """Everything the settings screen needs in one request."""
    deps = _deps(request)
    settings = deps["settings_service"]
    lang = _lang(request)
    sections = [
        {
            "id": section.id,
            "title": tr(section.title, lang),
            "description": tr(section.description, lang),
            "primary": _primary_key(section, section_specs(section.id)),
            # Plugin sections are listed on the "Plugins" screen, not on the home screen
            "plugin": section.plugin,
            "settings": [settings.describe(spec.key, lang=lang) for spec in section_specs(section.id)],
        }
        for section in SECTIONS
    ]
    summary = {
        "model": settings.display("openai_model", lang=lang),
        "total_messages": await deps["admin_service"].count_messages(),
        "collection_enabled": settings.get("collection_enabled"),
        "vision_enabled": settings.get("vision_enabled"),
        "web_search_enabled": settings.get("web_search_enabled"),
        "guest_mode_enabled": settings.get("guest_mode_enabled"),
        "analysis_period_hours": deps["config"].analysis_period_hours,
    }
    return web.json_response({"summary": summary, "sections": sections})


async def set_setting(request: web.Request) -> web.Response:
    key = request.match_info["key"]
    if key not in SETTINGS_BY_KEY:
        return _fail(request, "Неизвестная настройка", status=404)
    body = await _json(request)
    if "value" not in body:
        return _fail(request, "Нет поля value")
    settings = _deps(request)["settings_service"]
    try:
        await settings.set(key, body["value"])
    except ValueError as e:
        return _error(error_text(e, _lang(request)))
    logger.info("Setting changed from Mini App", extra={"key": key, "admin_id": request["user_id"]})
    return web.json_response(settings.describe(key, lang=_lang(request)))


async def reset_setting(request: web.Request) -> web.Response:
    key = request.match_info["key"]
    if key not in SETTINGS_BY_KEY:
        return _fail(request, "Неизвестная настройка", status=404)
    settings = _deps(request)["settings_service"]
    await settings.reset(key)
    return web.json_response(settings.describe(key, lang=_lang(request)))


async def _group_or_error(request: web.Request):
    """(chat_id, group) of the URL, or (None, error response)."""
    try:
        chat_id = int(request.match_info["chat_id"])
    except ValueError:
        return None, _fail(request, "Некорректный chat_id")
    if chat_id == THREADS_SCOPE:
        # The threads profile shares the group settings API under chat id 0
        return chat_id, SimpleNamespace(title=tr("Профиль тредов", _lang(request)))
    if chat_id == GUEST_SCOPE:
        # The Guest Mode profile likewise, under chat id -1
        return chat_id, SimpleNamespace(title=tr("Профиль Guest Mode", _lang(request)))
    group = await _deps(request)["admin_service"].get_group(chat_id)
    if group is None:
        return None, _fail(request, "Группа не найдена", status=404)
    return chat_id, group


def _scope_allows(spec, chat_id: int) -> bool:
    return scope_allows(spec, chat_id)


def _group_settings_json(settings, chat_id: int, title: str, lang: str) -> Dict[str, Any]:
    return {
        "chat_id": chat_id,
        "title": title,
        "scope": scope_name(chat_id),
        "overridden": len(settings.overridden_keys(chat_id)),
        "sections": [
            {
                "id": section.id,
                "title": tr(section.title, lang),
                "description": tr(section.description, lang),
                "primary": _primary_key(section, scope_specs(chat_id, section.id)),
                "plugin": section.plugin,
                "settings": [
                    settings.describe(spec.key, chat_id, lang=lang)
                    for spec in scope_specs(chat_id, section.id)
                ],
            }
            for section in scope_sections(chat_id)
        ],
    }


async def get_group_settings(request: web.Request) -> web.Response:
    chat_id, group = await _group_or_error(request)
    if chat_id is None:
        return group
    settings = _deps(request)["settings_service"]
    return web.json_response(_group_settings_json(settings, chat_id, group.title, _lang(request)))


async def set_group_setting(request: web.Request) -> web.Response:
    chat_id, group = await _group_or_error(request)
    if chat_id is None:
        return group
    key = request.match_info["key"]
    spec = SETTINGS_BY_KEY.get(key)
    if spec is None or not _scope_allows(spec, chat_id):
        return _fail(request, "Эту настройку нельзя менять для группы", status=404)
    body = await _json(request)
    if "value" not in body:
        return _fail(request, "Нет поля value")
    settings = _deps(request)["settings_service"]
    try:
        await settings.set(key, body["value"], chat_id=chat_id)
    except ValueError as e:
        return _error(error_text(e, _lang(request)))
    logger.info(
        "Group setting changed from Mini App",
        extra={"chat_id": chat_id, "key": key, "admin_id": request["user_id"]},
    )
    return web.json_response(settings.describe(key, chat_id, lang=_lang(request)))


async def reset_group_setting(request: web.Request) -> web.Response:
    chat_id, group = await _group_or_error(request)
    if chat_id is None:
        return group
    key = request.match_info["key"]
    spec = SETTINGS_BY_KEY.get(key)
    if spec is None or not _scope_allows(spec, chat_id):
        return _fail(request, "Эту настройку нельзя менять для группы", status=404)
    settings = _deps(request)["settings_service"]
    await settings.reset(key, chat_id=chat_id)
    return web.json_response(settings.describe(key, chat_id, lang=_lang(request)))


async def reset_group_settings(request: web.Request) -> web.Response:
    chat_id, group = await _group_or_error(request)
    if chat_id is None:
        return group
    body = await _json(request)
    if body.get("confirm") is not True:
        return _fail(request, "Нужно подтверждение")
    settings = _deps(request)["settings_service"]
    await settings.reset_group(chat_id)
    logger.info(
        "Group settings reset from Mini App",
        extra={"chat_id": chat_id, "admin_id": request["user_id"]},
    )
    return web.json_response(_group_settings_json(settings, chat_id, group.title, _lang(request)))


async def _chat_counts(deps) -> Dict[int, int]:
    chats = await deps["message_service"].get_available_chats()
    return {chat["chat_id"]: chat["message_count"] for chat in chats}


async def get_groups(request: web.Request) -> web.Response:
    deps = _deps(request)
    counts = await _chat_counts(deps)
    groups = await deps["admin_service"].get_all_groups()
    settings = deps["settings_service"]
    pending = await deps["admin_service"].pending_group_ids()
    if not isinstance(pending, set):
        pending = set()
    return web.json_response([
        {
            "chat_id": group.chat_id,
            "title": group.title,
            "enabled": group.is_enabled,
            "pending": group.chat_id in pending,
            "messages": counts.get(group.chat_id, 0),
            "overridden": len(settings.overridden_keys(group.chat_id)),
        }
        for group in groups
    ])


async def toggle_group(request: web.Request) -> web.Response:
    deps = _deps(request)
    try:
        chat_id = int(request.match_info["chat_id"])
    except ValueError:
        return _fail(request, "Некорректный chat_id")
    admin_service = deps["admin_service"]
    if await admin_service.get_group(chat_id) is None:
        return _fail(request, "Группа не найдена", status=404)
    enabled = await admin_service.is_group_enabled(chat_id)
    await admin_service.toggle_group(chat_id, enabled=not enabled)
    return web.json_response({"chat_id": chat_id, "enabled": not enabled})


async def leave_group_handler(request: web.Request) -> web.Response:
    deps = _deps(request)
    try:
        chat_id = int(request.match_info["chat_id"])
    except ValueError:
        return _fail(request, "Некорректный chat_id")
    body = await _json(request)
    if body.get("confirm") is not True:
        return _fail(request, "Нужно подтверждение")
    if await deps["admin_service"].get_group(chat_id) is None:
        return _fail(request, "Группа не найдена", status=404)
    try:
        await leave_group(deps["bot"], deps["admin_service"], chat_id)
    except Exception as e:
        logger.error(f"Failed to leave group {chat_id}: {e}", exc_info=True)
        return _fail(request, "Не удалось покинуть группу", status=502)
    logger.info("Group left from Mini App", extra={"chat_id": chat_id, "admin_id": request["user_id"]})
    return web.json_response({"left": True})


async def _initiative_json(service, chat_id: int, lang: str) -> Dict[str, Any]:
    status = await service.status(chat_id)
    return {"enabled": status["enabled"], "lines": initiative_status_lines(status, lang)}


async def get_group_initiative(request: web.Request) -> web.Response:
    chat_id, group = await _group_or_error(request)
    if chat_id is None:
        return group
    service = _deps(request).get("initiative_service")
    if service is None:
        return _fail(request, "Инициатива недоступна", status=404)
    return web.json_response(await _initiative_json(service, chat_id, _lang(request)))


async def run_group_initiative(request: web.Request) -> web.Response:
    """"Write now": one attempt without the checks; waits for the model."""
    chat_id, group = await _group_or_error(request)
    if chat_id is None:
        return group
    deps = _deps(request)
    service = deps.get("initiative_service")
    if service is None:
        return _fail(request, "Инициатива недоступна", status=404)
    lang = _lang(request)
    body = await _json(request)
    preview = body.get("preview") is True
    try:
        result = await service.run(chat_id, force=not preview, preview=preview)
    except Exception as e:
        logger.error(f"Initiative run failed in {chat_id}: {e}", exc_info=True)
        return _fail(request, "Не удалось, подробности в логах.", status=502)
    logger.info(
        "Initiative started from Mini App",
        extra={"chat_id": chat_id, "result": result.code, "preview": preview,
               "admin_id": request["user_id"]},
    )
    data = await _initiative_json(service, chat_id, lang)
    if preview:
        data["preview"] = preview_lines(result, lang)
        return web.json_response(data)
    data.update({
        "sent": result.sent or result.code == REACTED,
        "message": run_result_text(
            result.code, bool(getattr(deps.get("config"), "debug_mode", False)), lang,
        ),
    })
    return web.json_response(data)


async def get_initiative_log(request: web.Request) -> web.Response:
    """Latest initiative attempts: ?chat_id= one group, without it all groups."""
    deps = _deps(request)
    service = deps.get("initiative_service")
    if service is None:
        return _fail(request, "Инициатива недоступна", status=404)
    raw = request.query.get("chat_id", "").strip()
    try:
        chat_id = int(raw) if raw else None
    except ValueError:
        return _fail(request, "Некорректный chat_id")
    items = await load_history(service, deps["admin_service"], chat_id, _lang(request), limit=30)
    return web.json_response({"chat_id": chat_id, "items": items})


async def clear_sticker_cache(request: web.Request) -> web.Response:
    from bot.routers.ask_router import clear_media_description_cache

    return web.json_response({"cleared": clear_media_description_cache()})


async def clear_database(request: web.Request) -> web.Response:
    body = await _json(request)
    if body.get("confirm") is not True:
        return _fail(request, "Нужно подтверждение")
    await _deps(request)["admin_service"].clear_database()
    logger.info("Database cleared from Mini App", extra={"admin_id": request["user_id"]})
    return web.json_response({"cleared": True})


async def run_analysis(request: web.Request) -> web.Response:
    deps = _deps(request)
    body = await _json(request)
    try:
        hours = int(body.get("hours"))
    except (TypeError, ValueError):
        return _fail(request, "Нужно число часов")
    if not 1 <= hours <= ANALYSIS_MAX_HOURS:
        return _fail(request, "Период: от 1 до {max} часов", max=ANALYSIS_MAX_HOURS)
    try:
        chat_id = int(body.get("chat"))
    except (TypeError, ValueError):
        return _fail(request, "Некорректный чат")
    admin_id = request["user_id"]
    start_analysis_in_background(
        bot=deps["bot"],
        target_chat_id=admin_id,
        analysis_service=deps["analysis_service"],
        config=deps["config"],
        hours=hours,
        chat_id_to_analyze=chat_id,
        admin_id=admin_id,
        bypass_cache=True,
    )
    return web.json_response({"started": True})


async def get_stats(request: web.Request) -> web.Response:
    deps = _deps(request)
    stats = await deps["admin_service"].get_stats()
    counts = await _chat_counts(deps)
    titles = {g.chat_id: g.title for g in await deps["admin_service"].get_all_groups()}
    stats["chats"] = [
        {"chat_id": chat_id, "title": titles.get(chat_id) or str(chat_id), "messages": count}
        for chat_id, count in counts.items()
    ]
    return web.json_response(stats)


def _person_json(person: Dict[str, Any]) -> Dict[str, Any]:
    last_seen = person.get("last_seen")
    return {
        "user_id": person["user_id"],
        "name": person["name"],
        "message_count": person["message_count"],
        "last_seen": last_seen.strftime("%d.%m.%Y") if last_seen else None,
        "aliases": person["aliases"],
        "gender": person["gender"],
    }


def _user_id(request: web.Request) -> int:
    try:
        return int(request.match_info["user_id"])
    except ValueError:
        raise _bad_request(request, "Некорректный id")


async def get_people(request: web.Request) -> web.Response:
    people = await _deps(request)["people_service"].directory()
    return web.json_response({"people": [_person_json(p) for p in people]})


async def resolve_person(request: web.Request) -> web.Response:
    """Find a person by @username or id typed in the search box."""
    people_service = _deps(request)["people_service"]
    user_id = await people_service.resolve(request.query.get("ref", ""))
    if user_id is None:
        return _fail(request, "Пользователь не найден: его нет среди сохранённых сообщений", status=404)
    return web.json_response(_person_json(await people_service.get(user_id)))


async def add_aliases(request: web.Request) -> web.Response:
    body = await _json(request)
    try:
        person = await _deps(request)["people_service"].add_aliases(_user_id(request), str(body.get("aliases") or ""))
    except ValueError as e:
        return _error(error_text(e, _lang(request)))
    return web.json_response(_person_json(person))


async def remove_alias(request: web.Request) -> web.Response:
    body = await _json(request)
    alias = str(body.get("alias") or "")
    if not alias:
        return _fail(request, "Не указан алиас")
    person = await _deps(request)["people_service"].remove_alias(_user_id(request), alias)
    return web.json_response(_person_json(person))


async def clear_aliases(request: web.Request) -> web.Response:
    person = await _deps(request)["people_service"].clear_aliases(_user_id(request))
    return web.json_response(_person_json(person))


async def set_gender(request: web.Request) -> web.Response:
    body = await _json(request)
    try:
        person = await _deps(request)["people_service"].set_gender(_user_id(request), body.get("gender"))
    except ValueError as e:
        return _error(error_text(e, _lang(request)))
    return web.json_response(_person_json(person))


def _thread_service(request: web.Request):
    service = _deps(request).get("thread_service")
    if service is None:
        raise web.HTTPNotFound(
            text=json.dumps({"error": tr("Треды недоступны", _lang(request))}, ensure_ascii=False),
            content_type="application/json",
        )
    return service


THREAD_USERS_PAGE = 50
THREAD_USERS_PAGE_MAX = 200


def _thread_user_json(request: web.Request, service, user: Dict) -> Dict:
    return {**user, "access_label": access_label(user, service.access_mode, _lang(request))}


async def _thread_card_json(request: web.Request, service, user_id: int) -> Dict:
    card = _thread_user_json(request, service, await service.user_card(user_id))
    card["default_hint"] = default_hint(service, _lang(request))
    return card


def _query_int(request: web.Request, name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(request.query.get(name, default))
    except ValueError:
        raise _bad_request(request, "Некорректный параметр запроса")
    return min(max(value, low), high)


async def get_threads(request: web.Request) -> web.Response:
    """
    Statistics of threads and one page of their users.

    Query: status (all | pending | allowed | blocked), q (name, @username or id),
    offset, limit (default 50, at most 200).
    """
    service = _thread_service(request)
    status = request.query.get("status", "all")
    if status not in USER_FILTERS:
        return _fail(request, "Неизвестный статус")
    offset = _query_int(request, "offset", 0, 0, 10 ** 9)
    limit = _query_int(request, "limit", THREAD_USERS_PAGE, 1, THREAD_USERS_PAGE_MAX)
    data = await service.list_users(status, request.query.get("q", ""))
    users = data["users"]
    page = users[offset:offset + limit]
    next_offset = offset + limit if offset + limit < len(users) else None
    return web.json_response({
        "stats": await service.stats(),
        "mode": service.access_mode,
        "counts": data["counts"],
        "total": len(users),
        "next_offset": next_offset,
        "users": [_thread_user_json(request, service, user) for user in page],
    })


async def get_thread_user(request: web.Request) -> web.Response:
    service = _thread_service(request)
    return web.json_response(await _thread_card_json(request, service, _user_id(request)))


async def resolve_thread_user(request: web.Request) -> web.Response:
    """Open a card by a typed id or @username (an id may be of a user who never wrote)."""
    service = _thread_service(request)
    user_id = await service.resolve_user(request.query.get("ref", ""))
    if user_id is None:
        return _fail(request, "Пользователь не найден", status=404)
    return web.json_response(await _thread_card_json(request, service, user_id))


async def set_thread_user_status(request: web.Request) -> web.Response:
    """Status choice: allowed, blocked or default (access follows the access mode)."""
    body = await _json(request)
    status = body.get("status")
    if status not in (ALLOWED, BLOCKED, STATUS_DEFAULT):
        return _fail(request, "Неизвестный статус")
    service = _thread_service(request)
    user_id = _user_id(request)
    previous = await service.get_user(user_id)
    await service.set_user_choice(user_id, status)
    if status == ALLOWED and previous is not None and previous.status == PENDING:
        from bot.routers.thread_router import notify_user_granted
        await notify_user_granted(_deps(request)["bot"], user_id)
    logger.info("Thread user status changed from Mini App",
                extra={"user_id": user_id, "status": status, "admin_id": request["user_id"]})
    return web.json_response(await _thread_card_json(request, service, user_id))


async def forget_thread_user(request: web.Request) -> web.Response:
    body = await _json(request)
    if body.get("confirm") is not True:
        return _fail(request, "Нужно подтверждение")
    service = _thread_service(request)
    user_id = _user_id(request)
    removed = await service.forget_user_threads(user_id)
    card = await _thread_card_json(request, service, user_id)
    card["removed"] = removed
    return web.json_response(card)


# ---------------------------------------------------------------------- #
# Broadcasts (text only: media are sent from the chat panel)             #
# ---------------------------------------------------------------------- #

def _broadcast_service(request: web.Request):
    service = _deps(request).get("broadcast_service")
    if service is None:
        raise web.HTTPNotFound(
            text=json.dumps({"error": tr("Рассылка недоступна", _lang(request))}, ensure_ascii=False),
            content_type="application/json",
        )
    return service


def _when(value) -> Optional[str]:
    return value.strftime("%d.%m.%Y %H:%M") if value else None


def _broadcast_json(item: Dict[str, Any]) -> Dict[str, Any]:
    data = dict(item)
    data["created_at"] = _when(item.get("created_at"))
    data["finished_at"] = _when(item.get("finished_at"))
    return data


async def get_broadcast_targets(request: web.Request) -> web.Response:
    service = _broadcast_service(request)
    users = [
        {**user, "last_seen": _when(user["last_seen"])}
        for user in await service.users()
    ]
    return web.json_response({
        "groups": await service.groups(),
        "users": users,
        "running": service.running,
        "max_length": MAX_TEXT_LENGTH,
    })


async def get_broadcasts(request: web.Request) -> web.Response:
    history = await _broadcast_service(request).history()
    return web.json_response({"items": [_broadcast_json(item) for item in history]})


def _broadcast_id(request: web.Request) -> int:
    try:
        return int(request.match_info["broadcast_id"])
    except ValueError:
        raise _bad_request(request, "Некорректный id")


async def _card_response(request: web.Request, service, broadcast_id: int) -> web.Response:
    card = await service.card(broadcast_id)
    if card is None:
        return _fail(request, "Рассылка не найдена.", status=404)
    return web.json_response(_broadcast_json(card))


async def get_broadcast(request: web.Request) -> web.Response:
    return await _card_response(request, _broadcast_service(request), _broadcast_id(request))


async def create_broadcast(request: web.Request) -> web.Response:
    """Start a text broadcast: {audience, ids, text, pin, confirm: true}."""
    deps = _deps(request)
    service = _broadcast_service(request)
    body = await _json(request)
    if body.get("confirm") is not True:
        return _fail(request, "Нужно подтверждение")
    audience = body.get("audience")
    if audience not in AUDIENCES:
        return _fail(request, "Неизвестные получатели.")
    raw_ids = body.get("ids") or []
    if not isinstance(raw_ids, list):
        return _fail(request, "Некорректный id")
    try:
        ids = [int(value) for value in raw_ids]
    except (TypeError, ValueError):
        return _fail(request, "Некорректный id")
    text = body.get("text")
    try:
        draft = text_draft(text if isinstance(text, str) else "")
        broadcast_id = await start_broadcast(
            deps["bot"], service, audience, ids, draft, body.get("pin") is True,
            admin_id=deps["config"].admin_id, lang=_lang(request),
        )
    except ValueError as e:
        return _error(error_text(e, _lang(request)))
    logger.info("Broadcast started from Mini App",
                extra={"broadcast_id": broadcast_id, "audience": audience, "admin_id": request["user_id"]})
    return await _card_response(request, service, broadcast_id)


async def delete_broadcast_handler(request: web.Request) -> web.Response:
    service = _broadcast_service(request)
    body = await _json(request)
    if body.get("confirm") is not True:
        return _fail(request, "Нужно подтверждение")
    broadcast_id = _broadcast_id(request)
    try:
        await delete_broadcast(_deps(request)["bot"], service, broadcast_id)
    except ValueError as e:
        return _error(error_text(e, _lang(request)))
    logger.info("Broadcast deletion started from Mini App",
                extra={"broadcast_id": broadcast_id, "admin_id": request["user_id"]})
    return await _card_response(request, service, broadcast_id)


# ---------------------------------------------------------------------- #
# Application                                                            #
# ---------------------------------------------------------------------- #

def create_webapp(deps: Dict[str, Any]) -> web.Application:
    """
    Build the aiohttp application.

    Args:
        deps: bot, bot_token, config and the services used by the handlers
            (settings_service, admin_service, message_service, analysis_service,
            people_service).
    """
    app = web.Application(middlewares=[security_headers, auth_middleware], client_max_size=64 * 1024)
    app[DEPS] = deps
    app.router.add_get("/", index)
    app.router.add_static("/static/", STATIC_DIR)
    app.router.add_get("/api/i18n", get_i18n)
    app.router.add_get("/api/state", get_state)
    app.router.add_post("/api/settings/{key}", set_setting)
    app.router.add_post("/api/settings/{key}/reset", reset_setting)
    app.router.add_get("/api/groups", get_groups)
    app.router.add_post("/api/groups/{chat_id}/toggle", toggle_group)
    app.router.add_post("/api/groups/{chat_id}/leave", leave_group_handler)
    app.router.add_get("/api/groups/{chat_id}/initiative", get_group_initiative)
    app.router.add_post("/api/groups/{chat_id}/initiative", run_group_initiative)
    app.router.add_get("/api/initiative/log", get_initiative_log)
    app.router.add_get("/api/groups/{chat_id}/settings", get_group_settings)
    app.router.add_post("/api/groups/{chat_id}/settings_reset", reset_group_settings)
    app.router.add_post("/api/groups/{chat_id}/settings/{key}", set_group_setting)
    app.router.add_post("/api/groups/{chat_id}/settings/{key}/reset", reset_group_setting)
    app.router.add_post("/api/maintenance/clear_sticker_cache", clear_sticker_cache)
    app.router.add_post("/api/maintenance/clear_db", clear_database)
    app.router.add_post("/api/analyze", run_analysis)
    app.router.add_get("/api/stats", get_stats)
    app.router.add_get("/api/people", get_people)
    app.router.add_get("/api/people/resolve", resolve_person)
    app.router.add_post("/api/people/{user_id}/aliases", add_aliases)
    app.router.add_post("/api/people/{user_id}/aliases/remove", remove_alias)
    app.router.add_post("/api/people/{user_id}/aliases/clear", clear_aliases)
    app.router.add_post("/api/people/{user_id}/gender", set_gender)
    app.router.add_get("/api/threads", get_threads)
    app.router.add_get("/api/threads/resolve", resolve_thread_user)
    app.router.add_get("/api/threads/users/{user_id}", get_thread_user)
    app.router.add_post("/api/threads/users/{user_id}/status", set_thread_user_status)
    app.router.add_post("/api/threads/users/{user_id}/forget", forget_thread_user)
    app.router.add_get("/api/broadcasts/targets", get_broadcast_targets)
    app.router.add_get("/api/broadcasts", get_broadcasts)
    app.router.add_post("/api/broadcasts", create_broadcast)
    app.router.add_get("/api/broadcasts/{broadcast_id}", get_broadcast)
    app.router.add_post("/api/broadcasts/{broadcast_id}/delete", delete_broadcast_handler)
    return app


async def start_webapp(deps: Dict[str, Any], host: str, port: int) -> web.AppRunner:
    """Start the server in the current event loop; call runner.cleanup() on shutdown."""
    runner = web.AppRunner(create_webapp(deps), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host=host, port=port).start()
    logger.info(f"Mini App server listening on {host}:{port}")
    return runner
