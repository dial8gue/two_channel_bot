"""
aiohttp application of the admin Mini App.

Runs inside the bot process and shares its services. Every /api request must
carry Telegram initData in the header ``Authorization: tma <initData>``;
see webapp/auth.py. TLS is terminated by the reverse proxy (Caddy).
"""
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict

from aiohttp import web

from bot.analysis_sender import start_analysis_in_background
from bot.group_actions import leave_group
from services.alias_service import ACTION_ADD, ACTION_CLEAR, ACTION_REMOVE
from services.settings_service import SECTIONS, SETTINGS_BY_KEY, section_specs
from webapp.auth import AuthError, authenticate


logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
ANALYSIS_MAX_HOURS = 24
PEOPLE_ALIAS_ACTIONS = {"add": ACTION_ADD, "remove": ACTION_REMOVE, "clear": ACTION_CLEAR}

DEPS = web.AppKey("deps", dict)

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def _deps(request: web.Request) -> Dict[str, Any]:
    return request.app[DEPS]


def _error(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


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
        return _error(str(e), status=e.status)
    request["user_id"] = data.user.id
    try:
        response = await handler(request)
    except web.HTTPException:
        raise
    except Exception as e:
        logger.error(f"Mini App API error on {request.path}: {e}", exc_info=True)
        return _error("Внутренняя ошибка, подробности в логах бота.", status=500)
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
        raise web.HTTPBadRequest(text='{"error": "Нужен JSON"}', content_type="application/json")
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text='{"error": "Нужен JSON-объект"}', content_type="application/json")
    return body


# ---------------------------------------------------------------------- #
# Handlers                                                               #
# ---------------------------------------------------------------------- #

async def index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


async def get_state(request: web.Request) -> web.Response:
    """Everything the settings screen needs in one request."""
    deps = _deps(request)
    settings = deps["settings_service"]
    sections = [
        {
            "id": section.id,
            "title": section.title,
            "description": section.description,
            "settings": [settings.describe(spec.key) for spec in section_specs(section.id)],
        }
        for section in SECTIONS
    ]
    summary = {
        "model": settings.display("openai_model"),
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
        return _error("Неизвестная настройка", status=404)
    body = await _json(request)
    if "value" not in body:
        return _error("Нет поля value")
    settings = _deps(request)["settings_service"]
    try:
        await settings.set(key, body["value"])
    except ValueError as e:
        return _error(str(e))
    logger.info("Setting changed from Mini App", extra={"key": key, "admin_id": request["user_id"]})
    return web.json_response(settings.describe(key))


async def reset_setting(request: web.Request) -> web.Response:
    key = request.match_info["key"]
    if key not in SETTINGS_BY_KEY:
        return _error("Неизвестная настройка", status=404)
    settings = _deps(request)["settings_service"]
    await settings.reset(key)
    return web.json_response(settings.describe(key))


async def _chat_counts(deps) -> Dict[int, int]:
    chats = await deps["message_service"].get_available_chats()
    return {chat["chat_id"]: chat["message_count"] for chat in chats}


async def get_groups(request: web.Request) -> web.Response:
    deps = _deps(request)
    counts = await _chat_counts(deps)
    groups = await deps["admin_service"].get_all_groups()
    return web.json_response([
        {
            "chat_id": group.chat_id,
            "title": group.title,
            "enabled": group.is_enabled,
            "messages": counts.get(group.chat_id, 0),
        }
        for group in groups
    ])


async def toggle_group(request: web.Request) -> web.Response:
    deps = _deps(request)
    try:
        chat_id = int(request.match_info["chat_id"])
    except ValueError:
        return _error("Некорректный chat_id")
    admin_service = deps["admin_service"]
    if await admin_service.get_group(chat_id) is None:
        return _error("Группа не найдена", status=404)
    enabled = await admin_service.is_group_enabled(chat_id)
    await admin_service.toggle_group(chat_id, enabled=not enabled)
    return web.json_response({"chat_id": chat_id, "enabled": not enabled})


async def leave_group_handler(request: web.Request) -> web.Response:
    deps = _deps(request)
    try:
        chat_id = int(request.match_info["chat_id"])
    except ValueError:
        return _error("Некорректный chat_id")
    body = await _json(request)
    if body.get("confirm") is not True:
        return _error("Нужно подтверждение")
    if await deps["admin_service"].get_group(chat_id) is None:
        return _error("Группа не найдена", status=404)
    try:
        await leave_group(deps["bot"], deps["admin_service"], chat_id)
    except Exception as e:
        logger.error(f"Failed to leave group {chat_id}: {e}", exc_info=True)
        return _error("Не удалось покинуть группу", status=502)
    logger.info("Group left from Mini App", extra={"chat_id": chat_id, "admin_id": request["user_id"]})
    return web.json_response({"left": True})


async def clear_sticker_cache(request: web.Request) -> web.Response:
    from bot.routers.ask_router import clear_media_description_cache

    return web.json_response({"cleared": clear_media_description_cache()})


async def clear_database(request: web.Request) -> web.Response:
    body = await _json(request)
    if body.get("confirm") is not True:
        return _error("Нужно подтверждение")
    await _deps(request)["admin_service"].clear_database()
    logger.info("Database cleared from Mini App", extra={"admin_id": request["user_id"]})
    return web.json_response({"cleared": True})


async def run_analysis(request: web.Request) -> web.Response:
    deps = _deps(request)
    body = await _json(request)
    try:
        hours = int(body.get("hours"))
    except (TypeError, ValueError):
        return _error("Нужно число часов")
    if not 1 <= hours <= ANALYSIS_MAX_HOURS:
        return _error(f"Период: от 1 до {ANALYSIS_MAX_HOURS} часов")
    chat = body.get("chat", "all")
    if chat == "all":
        chat_id = None
    else:
        try:
            chat_id = int(chat)
        except (TypeError, ValueError):
            return _error("Некорректный чат")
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


async def get_people(request: web.Request) -> web.Response:
    deps = _deps(request)
    return web.json_response({
        "aliases": await deps["alias_service"].format_list(),
        "genders": await deps["gender_service"].format_list(),
    })


async def people_action(request: web.Request) -> web.Response:
    deps = _deps(request)
    body = await _json(request)
    action = body.get("action")
    args = str(body.get("args") or "").strip()
    if not args:
        return _error("Укажи пользователя")
    if action == "gender":
        result = await deps["gender_service"].handle_command(
            actor_id=request["user_id"], actor_name="admin", is_admin=True, args=args,
        )
    elif action in PEOPLE_ALIAS_ACTIONS:
        result = await deps["alias_service"].handle_command(
            action=PEOPLE_ALIAS_ACTIONS[action], args=args,
        )
    else:
        return _error("Неизвестное действие")
    return web.json_response({"result": result})


# ---------------------------------------------------------------------- #
# Application                                                            #
# ---------------------------------------------------------------------- #

def create_webapp(deps: Dict[str, Any]) -> web.Application:
    """
    Build the aiohttp application.

    Args:
        deps: bot, bot_token, config and the services used by the handlers
            (settings_service, admin_service, message_service, analysis_service,
            alias_service, gender_service).
    """
    app = web.Application(middlewares=[security_headers, auth_middleware], client_max_size=64 * 1024)
    app[DEPS] = deps
    app.router.add_get("/", index)
    app.router.add_static("/static/", STATIC_DIR)
    app.router.add_get("/api/state", get_state)
    app.router.add_post("/api/settings/{key}", set_setting)
    app.router.add_post("/api/settings/{key}/reset", reset_setting)
    app.router.add_get("/api/groups", get_groups)
    app.router.add_post("/api/groups/{chat_id}/toggle", toggle_group)
    app.router.add_post("/api/groups/{chat_id}/leave", leave_group_handler)
    app.router.add_post("/api/maintenance/clear_sticker_cache", clear_sticker_cache)
    app.router.add_post("/api/maintenance/clear_db", clear_database)
    app.router.add_post("/api/analyze", run_analysis)
    app.router.add_get("/api/stats", get_stats)
    app.router.add_get("/api/people", get_people)
    app.router.add_post("/api/people", people_action)
    return app


async def start_webapp(deps: Dict[str, Any], host: str, port: int) -> web.AppRunner:
    """Start the server in the current event loop; call runner.cleanup() on shutdown."""
    runner = web.AppRunner(create_webapp(deps), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host=host, port=port).start()
    logger.info(f"Mini App server listening on {host}:{port}")
    return runner
