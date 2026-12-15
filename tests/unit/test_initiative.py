"""Tests of the initiative: the bot's own messages in groups."""
import copy
import random
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.initiative_text import preview_lines, run_result_text, status_lines
from database.connection import DatabaseConnection
from database.initiative_repository import InitiativeRepository
from database.models import InitiativeStateModel, MessageModel
from openai_client.client import OpenAIClient
from services import initiative_service as ini
from services.initiative_service import InitiativeService
from services.settings_service import SETTINGS_BY_KEY, coerce, display_value, from_db, to_db
from tests.unit.test_empty_answer_retry import _response
from utils.active_hours import in_active_hours, normalize_active_hours, parse_active_hours
from utils.i18n import LocalizedError

GROUP = -100555
BOT_ID = 999
# 12:00 UTC: inside the default active hours 10-23 with the UTC time zone
NOON = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------- #
# Active hours and settings                                              #
# ---------------------------------------------------------------------- #

@pytest.mark.unit
class TestActiveHours:
    @pytest.mark.parametrize("text, expected", [
        ("10-23", (10, 23)), ("10:00-23:00", (10, 23)), (" 9 - 22 ", (9, 22)),
        ("22-3", (22, 3)), ("0-24", (0, 24)), ("20-0", (20, 24)), ("10–23", (10, 23)),
    ])
    def test_parse(self, text, expected):
        assert parse_active_hours(text) == expected

    @pytest.mark.parametrize("text", ["", "10", "10-10", "25-3", "a-b", "10-25"])
    def test_invalid(self, text):
        assert parse_active_hours(text) is None

    def test_window(self):
        assert in_active_hours(10, 10, 23) and in_active_hours(22, 10, 23)
        assert not in_active_hours(23, 10, 23) and not in_active_hours(9, 10, 23)
        # Across midnight
        assert in_active_hours(23, 22, 3) and in_active_hours(2, 22, 3)
        assert not in_active_hours(3, 22, 3) and not in_active_hours(12, 22, 3)
        assert all(in_active_hours(h, 0, 24) for h in range(24))


@pytest.mark.unit
class TestInitiativeSettings:
    def test_active_hours_are_validated_and_normalized(self):
        spec = SETTINGS_BY_KEY["initiative_active_hours"]
        assert coerce(spec, "10:00 - 23:00") == "10-23"
        with pytest.raises(LocalizedError):
            coerce(spec, "весь день")

    def test_timezone(self):
        spec = SETTINGS_BY_KEY["initiative_timezone"]
        assert coerce(spec, "Europe/Moscow") == "Europe/Moscow"
        assert coerce(spec, "-") == ""
        assert display_value(spec, "") == "как у бота"
        with pytest.raises(LocalizedError):
            coerce(spec, "Mars/Olympus")

    @pytest.mark.parametrize("key", ["initiative_max_tokens", "initiative_temperature"])
    def test_as_in_answers_is_none(self, key):
        spec = SETTINGS_BY_KEY[key]
        for empty in (None, "", "-", "default"):
            assert coerce(spec, empty) is None
        assert display_value(spec, None) == "как в ответах"
        assert to_db(spec, None) == ""
        assert from_db(spec, "") is None

    def test_zero_temperature_is_a_number(self):
        spec = SETTINGS_BY_KEY["initiative_temperature"]
        assert coerce(spec, "0") == 0.0
        assert display_value(spec, 0.0) == "0"
        assert from_db(spec, to_db(spec, 1.2)) == 1.2

    def test_all_initiative_settings_are_per_group(self):
        specs = [spec for spec in SETTINGS_BY_KEY.values() if spec.section == "initiative"]
        assert {spec.key for spec in specs} == set(ini.INITIATIVE_KEYS) | {
            "initiative_persona", "initiative_rules"}
        assert all(spec.per_group and not spec.per_thread and not spec.per_guest for spec in specs)


# ---------------------------------------------------------------------- #
# Client: prompt and answer parsing                                      #
# ---------------------------------------------------------------------- #

def _message(message_id, user_id=10, text="текст", minutes=0, username="@alice", reply_to=None):
    return MessageModel(
        id=message_id, message_id=message_id, chat_id=GROUP, user_id=user_id, username=username,
        text=text, timestamp=datetime(2026, 1, 10, 11, 0) + timedelta(minutes=minutes),
        reactions={}, reply_to_message_id=reply_to,
    )


@pytest.mark.unit
class TestParseAnswer:
    parse = staticmethod(OpenAIClient.parse_initiative_answer)

    def test_json_reply(self):
        assert self.parse('{"action": "reply", "reply_to": "#42", "text": " привет "}') == {
            "action": "reply", "reply_to": 42, "text": "привет", "score": None, "reason": "",
            "emoji": ""}

    def test_reaction(self):
        decision = self.parse('{"score": 7, "action": "react", "reply_to": 5, "emoji": "❤️", '
                              '"text": "лишнее"}')
        assert decision["action"] == "react" and decision["emoji"] == "❤"
        assert decision["reply_to"] == 5 and decision["text"] == ""
        # Not a Telegram reaction, or no target: unusable
        assert self.parse('{"action": "react", "reply_to": 5, "emoji": "🦖"}') is None
        assert self.parse('{"action": "react", "emoji": "🔥"}') is None

    def test_score_and_reason(self):
        decision = self.parse('{"score": "7/10", "reason": " смешно ", "action": "post", '
                              '"reply_to": null, "text": "a"}')
        assert decision["score"] == 7.0 and decision["reason"] == "смешно"
        assert decision["reply_to"] is None
        assert self.parse('{"score": 15, "action": "post", "text": "a"}')["score"] == 10.0
        assert self.parse('{"score": "6,5", "action": "skip"}')["score"] == 6.5

    def test_fenced_json_and_skip(self):
        assert self.parse('```json\n{"action": "skip"}\n```')["action"] == "skip"
        assert self.parse("skip")["action"] == "skip"

    def test_plain_text_is_a_post(self):
        decision = self.parse("просто реплика")
        assert decision["action"] == "post" and decision["text"] == "просто реплика"
        assert decision["score"] is None

    def test_unusable(self):
        assert self.parse("") is None
        assert self.parse('{"action": "post", "text": ""}') is None
        assert self.parse('{"action": "post", "text": "a"') is not None  # no closing brace: text
        assert self.parse('{broken json}') is None

    def test_unknown_action_follows_reply_to(self):
        assert self.parse('{"action": "x", "reply_to": 5, "text": "a"}')["action"] == "reply"
        assert self.parse('{"action": "x", "text": "a"}')["action"] == "post"


def _client(answer, **kwargs):
    client = OpenAIClient(api_key="k", model="main", inline_max_tokens=700,
                          inline_temperature=0.9, providers=["prov"], **kwargs)
    client.bot_user_id = BOT_ID
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(return_value=_response(answer))
    return client


def _request(client):
    return client.client.chat.completions.create.await_args.kwargs


@pytest.mark.unit
class TestWriteInitiative:
    async def test_defaults_follow_answers(self):
        client = _client('{"action": "reply", "reply_to": 2, "text": "ага, @some_user"}')
        messages = [_message(1, text="первое"), _message(2, user_id=BOT_ID, username="@bot",
                                                         text="моё", minutes=1, reply_to=1)]
        decision = await client.write_initiative(messages, action="reply")
        assert decision["action"] == "reply" and decision["reply_to"] == 2
        # Usernames are escaped for Markdown like in answers
        assert decision["text"] == "ага, @some\\_user"
        request = _request(client)
        assert request["model"] == "main"
        assert request["max_tokens"] == 700 and request["temperature"] == 0.9
        assert request["extra_body"]["provider"] == {"only": ["prov"]}
        system, user = request["messages"][0]["content"], request["messages"][1]["content"]
        assert '"skip"' in system and '"score"' in system
        for reason in ("шутку на эту тему уже кто-то сделал", "ты писал недавно",
                       "тема исчерпана"):
            assert reason in system
        assert "#1 [" in user and "@alice: первое" in user
        assert "#2 [" in user and "ТЫ (бот) (в ответ на @alice): моё" in user
        assert 'action "reply"' in user and 'промолчать (action "skip")' in user

    async def test_own_model_limits_and_persona(self):
        client = _client('{"action": "post", "text": "ок"}')
        client.set_initiative_persona("Ты зануда.")
        await client.write_initiative([_message(1)], action="post", allow_skip=False,
                                      model="cheap", max_tokens=100, temperature=0.0)
        request = _request(client)
        assert request["model"] == "cheap"
        assert request["max_tokens"] == 100 and request["temperature"] == 0.0
        # Provider routing belongs to the main model only
        assert "extra_body" not in request
        system = request["messages"][0]["content"]
        assert system.startswith("Ты зануда.")
        assert '"skip"' not in system and '"score"' not in system
        user = request["messages"][1]["content"]
        assert "промолчать" not in user and 'понятную без реплая' in user
        assert "понятно само по себе" in system
        assert 'выбери "reply"' in user and 'выбирай "reply"' in system

    async def test_posts_only_prompt(self):
        client = _client('{"action": "post", "text": "ок"}')
        await client.write_initiative([_message(1)], action="post", allow_reply=False)
        system, user = (m["content"] for m in _request(client)["messages"])
        assert '- "reply"' not in system and "понятно само по себе" in system
        assert "Ответ на одну фразу не подходит" in user

    async def test_persona_falls_back_to_the_main_one(self):
        client = _client('{"action": "post", "text": "ок"}', persona="Ты пират.")
        await client.write_initiative([_message(1)], action="post")
        assert _request(client)["messages"][0]["content"].startswith("Ты пират.")
        # A group's own main persona wins over a global initiative persona
        client.set_initiative_persona("Глобальная инициатива.")
        await client.write_initiative([_message(1)], action="post",
                                      overrides={"persona": "Групповая."})
        assert _request(client)["messages"][0]["content"].startswith("Групповая.")
        await client.write_initiative([_message(1)], action="post",
                                      overrides={"initiative_persona": "Своя."})
        assert _request(client)["messages"][0]["content"].startswith("Своя.")


# ---------------------------------------------------------------------- #
# Service                                                                #
# ---------------------------------------------------------------------- #

class FakeRepo:
    def __init__(self):
        self.rows = {}
        self.bot_last = None
        self.other_last = NOON - timedelta(minutes=5)
        self.others_count = 100
        self.count_after = []
        self.log = []
        self.info = {}

    async def get_all(self):
        return [copy.copy(row) for row in self.rows.values()]

    async def save(self, state):
        self.rows[state.chat_id] = copy.copy(state)

    async def last_message_at(self, chat_id, user_id):
        return self.bot_last

    async def last_other_message_at(self, chat_id, user_id):
        return self.other_last

    async def count_others_after(self, chat_id, user_id, after):
        self.count_after.append(after)
        return self.others_count

    async def add_log(self, entry):
        self.log.append(entry)

    async def messages_info(self, chat_id, ids):
        return {i: self.info[i] for i in ids if i in self.info}

    async def recent_log(self, chat_id=None, limit=10):
        rows = [e for e in reversed(self.log) if chat_id is None or e.chat_id == chat_id]
        return rows[:limit]


def _service(overrides=None, decision=None, chats=(GROUP,), **config):
    values = dict(timezone=None, collection_enabled=True, debug_mode=False,
                  initiative_enabled=True)
    values.update(config)
    repo = FakeRepo()
    messages = AsyncMock()
    messages.get_context_messages = AsyncMock(return_value=[
        _message(1), _message(2, user_id=20, username="@bob", minutes=1),
        _message(3, user_id=BOT_ID, username="@bot", minutes=2),
    ])
    client = MagicMock()
    client.bot_user_id = BOT_ID
    client.get_inline_context_messages.return_value = 10
    client.write_initiative = AsyncMock(return_value=decision or {
        "action": "reply", "reply_to": 2, "text": "реплика", "tokens": 50})
    analysis = MagicMock()
    analysis.prompt_people = AsyncMock(return_value={"genders": {"@alice": "f"}})
    analysis.save_bot_answer = AsyncMock()
    analysis.chat_summary_service = None
    sender = AsyncMock(return_value={
        "message_id": 77, "timestamp": datetime(2026, 1, 10, 12, 0), "reply_to_message_id": 2,
        "bot_username": "test_bot", "plain_text": "реплика",
    })

    async def active():
        return list(chats)

    reactor = AsyncMock(return_value=True)
    service = InitiativeService(
        repo, messages, client, analysis, SimpleNamespace(**values),
        overrides_provider=lambda chat_id: dict(overrides or {}),
        active_chats=active, sender=sender, rng=random.Random(1), reactor=reactor,
    )
    return SimpleNamespace(service=service, repo=repo, client=client, analysis=analysis,
                           sender=sender, messages=messages, reactor=reactor)


@pytest.mark.unit
class TestSchedule:
    def test_next_time_inside_interval(self):
        env = _service(initiative_interval_min=30, initiative_interval_max=90)
        s = env.service.settings(GROUP)
        for _ in range(50):
            moment = env.service.next_time(NOON, s)
            assert NOON + timedelta(minutes=30) <= moment <= NOON + timedelta(minutes=90)

    def test_next_time_moves_to_the_active_hours(self):
        env = _service(initiative_interval_min=60, initiative_interval_max=60,
                       initiative_active_hours="10-23", initiative_timezone="Europe/Moscow")
        s = env.service.settings(GROUP)
        # 20:30 UTC = 23:30 in Moscow: next attempt from 10:00 Moscow (07:00 UTC) the next day
        moment = env.service.next_time(datetime(2026, 1, 10, 20, 30, tzinfo=timezone.utc), s)
        opening = datetime(2026, 1, 11, 7, 0, tzinfo=timezone.utc)
        assert opening <= moment <= opening + timedelta(minutes=60)

    async def test_tick_schedules_and_runs_when_due(self):
        env = _service()
        await env.service.tick(now=NOON)
        state = env.repo.rows[GROUP]
        assert state.since == NOON and state.next_at > NOON
        env.sender.assert_not_awaited()
        env.repo.other_last = state.next_at - timedelta(minutes=1)
        await env.service.tick(now=state.next_at + timedelta(seconds=1))
        await env.service._tasks[GROUP]
        env.sender.assert_awaited_once()
        assert env.repo.rows[GROUP].day_count == 1
        assert env.repo.rows[GROUP].last_result == ini.SENT

    async def test_disabled_or_inactive_group_is_unscheduled(self):
        env = _service()
        await env.service.tick(now=NOON)
        assert env.repo.rows[GROUP].next_at is not None
        env.service.config.initiative_enabled = False
        await env.service.tick(now=NOON)
        assert env.repo.rows[GROUP].next_at is None
        env.service.config.initiative_enabled = True
        env.service.active_chats = AsyncMock(return_value=[])
        await env.service.tick(now=NOON)
        assert env.repo.rows[GROUP].next_at is None

    async def test_shorter_intervals_reschedule(self):
        env = _service(initiative_interval_min=600, initiative_interval_max=600)
        await env.service.tick(now=NOON)
        assert env.repo.rows[GROUP].next_at == NOON + timedelta(minutes=600)
        env.service.config.initiative_interval_min = 5
        env.service.config.initiative_interval_max = 10
        await env.service.tick(now=NOON)
        assert env.repo.rows[GROUP].next_at <= NOON + timedelta(minutes=10)

    async def test_schedule_survives_restart(self):
        env = _service()
        await env.service.tick(now=NOON)
        saved = env.repo.rows[GROUP].next_at
        again = InitiativeService(env.repo, env.messages, env.client, env.analysis,
                                  env.service.config, lambda chat_id: {},
                                  env.service.active_chats, env.sender)
        await again.tick(now=NOON + timedelta(minutes=1))
        assert env.repo.rows[GROUP].next_at == saved


@pytest.mark.unit
class TestAttempt:
    async def test_sends_reply_and_saves_it(self):
        env = _service()
        result = await env.service.run(GROUP, now=NOON)
        assert result.code == ini.SENT and result.reply_to == 2
        env.sender.assert_awaited_once_with(GROUP, "реплика", 2)
        kwargs = env.client.write_initiative.await_args.kwargs
        assert kwargs["allow_skip"] is True and kwargs["genders"] == {"@alice": "f"}
        assert kwargs["max_tokens"] is None and kwargs["temperature"] is None
        assert kwargs["timezone"] == "UTC"
        saved = env.analysis.save_bot_answer.await_args.kwargs
        assert saved["message_id"] == 77 and saved["reply_to_message_id"] == 2
        state = env.repo.rows[GROUP]
        assert state.last_post_at == NOON and state.next_at > NOON

    @pytest.mark.parametrize("reply_to", [3, 555, None])
    async def test_reply_only_to_a_seen_message_of_a_person(self, reply_to):
        # 3 is the bot's own message, 555 is not in the log
        env = _service(decision={"action": "reply", "reply_to": reply_to, "text": "т"})
        await env.service.run(GROUP, now=NOON)
        env.sender.assert_awaited_once_with(GROUP, "т", None)

    async def test_post_mode_never_replies(self):
        env = _service(initiative_mode="post")
        await env.service.run(GROUP, now=NOON)
        assert env.client.write_initiative.await_args.kwargs["action"] == "post"
        env.sender.assert_awaited_once_with(GROUP, "реплика", None)

    async def test_mix_keeps_the_reply_the_model_chose(self):
        env = _service(initiative_mode="mix", initiative_reply_share=0)
        await env.service.run(GROUP, now=NOON)
        kwargs = env.client.write_initiative.await_args.kwargs
        assert kwargs["action"] == "post" and kwargs["allow_reply"] is True
        # A post was asked for, but the text answers #2: it stays a reply
        env.sender.assert_awaited_once_with(GROUP, "реплика", 2)

    async def test_posts_only_keeps_a_reply_to_a_stale_phrase(self):
        env = _service(initiative_mode="post", decision={
            "action": "reply", "reply_to": 1, "text": "т"})
        env.messages.get_context_messages.return_value = [
            _message(i, user_id=10 + i % 2, minutes=i) for i in range(1, 7)]
        await env.service.run(GROUP, now=NOON)
        assert env.client.write_initiative.await_args.kwargs["allow_reply"] is False
        # 5 messages came after #1: without the reply nobody would understand it
        env.sender.assert_awaited_once_with(GROUP, "т", 1)
        env = _service(initiative_mode="post", decision={
            "action": "reply", "reply_to": 3, "text": "т"})
        env.messages.get_context_messages.return_value = [
            _message(i, user_id=10 + i % 2, minutes=i) for i in range(1, 7)]
        await env.service.run(GROUP, now=NOON)
        # 3 messages after #3 is still fresh: a separate message
        env.sender.assert_awaited_once_with(GROUP, "т", None)

    async def test_mix_uses_the_reply_share(self):
        env = _service(initiative_mode="mix", initiative_reply_share=0)
        assert env.service._action(env.service.settings(GROUP)) == "post"
        env = _service(initiative_mode="mix", initiative_reply_share=100)
        assert env.service._action(env.service.settings(GROUP)) == "reply"

    async def test_model_skip(self):
        env = _service(decision={"action": "skip", "reply_to": None, "text": ""})
        result = await env.service.run(GROUP, now=NOON)
        assert result.code == ini.SKIP_MODEL
        env.sender.assert_not_awaited()

    @pytest.mark.parametrize("score, threshold, code", [
        (5, 6, ini.SKIP_LOW_SCORE), (6, 6, ini.SENT), (2, 0, ini.SENT), (None, 6, ini.SENT),
    ])
    async def test_score_threshold(self, score, threshold, code):
        env = _service(initiative_min_score=threshold, decision={
            "action": "post", "reply_to": None, "text": "т", "score": score, "reason": "r"})
        assert (await env.service.run(GROUP, now=NOON)).code == code

    async def test_force_ignores_the_threshold(self):
        env = _service(initiative_min_score=9, decision={
            "action": "post", "reply_to": None, "text": "т", "score": 3, "reason": "r"})
        assert (await env.service.run(GROUP, force=True, now=NOON)).code == ini.SENT

    async def test_outside_active_hours(self):
        env = _service(initiative_active_hours="13-20")
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SKIP_HOURS
        env.client.write_initiative.assert_not_awaited()

    async def test_daily_limit(self):
        env = _service(initiative_daily_limit=1)
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SENT
        later = NOON + timedelta(hours=1)
        assert (await env.service.run(GROUP, now=later)).code == ini.SKIP_LIMIT
        # A new day in the group's time zone resets the counter
        env.repo.other_last = NOON + timedelta(days=1)
        assert (await env.service.run(GROUP, now=NOON + timedelta(days=1))).code == ini.SENT

    async def test_cooldown_counts_answers_saved_in_the_log(self):
        env = _service(initiative_cooldown_after_bot=15)
        env.repo.bot_last = NOON - timedelta(minutes=10)
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SKIP_COOLDOWN
        env.repo.bot_last = NOON - timedelta(minutes=20)
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SENT

    async def test_new_messages_are_counted_after_the_bot(self):
        env = _service(initiative_min_new_messages=10, initiative_cooldown_after_bot=0)
        env.repo.bot_last = NOON - timedelta(hours=2)
        env.repo.others_count = 9
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SKIP_FEW_MESSAGES
        assert env.repo.count_after[-1] == NOON - timedelta(hours=2)
        env.repo.others_count = 10
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SENT

    async def test_quiet_chat(self):
        env = _service(initiative_recent_window=30)
        env.repo.other_last = NOON - timedelta(minutes=31)
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SKIP_QUIET
        env = _service(initiative_recent_window=0)
        env.repo.other_last = NOON - timedelta(days=3)
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SENT

    async def test_force_skips_checks_and_silence(self):
        env = _service(initiative_enabled=False, initiative_active_hours="13-20",
                       initiative_allow_skip=True)
        result = await env.service.run(GROUP, force=True, now=NOON)
        assert result.code == ini.SENT
        assert env.client.write_initiative.await_args.kwargs["allow_skip"] is False
        # A manual attempt keeps the schedule
        assert env.repo.rows[GROUP].next_at is None

    async def test_no_messages_from_people(self):
        env = _service()
        env.messages.get_context_messages.return_value = [_message(3, user_id=BOT_ID)]
        assert (await env.service.run(GROUP, force=True, now=NOON)).code == ini.SKIP_NO_MESSAGES

    async def test_debug_send_is_not_saved(self):
        env = _service()
        env.sender.return_value = None
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SENT
        env.analysis.save_bot_answer.assert_not_awaited()

    async def test_group_overrides_and_chat_summary(self):
        env = _service(overrides={"initiative_model": "cheap", "initiative_max_tokens": 300,
                                  "chat_summary_enabled": True})
        summaries = MagicMock()
        summaries.enabled.return_value = True
        summaries.get_summary = AsyncMock(return_value=SimpleNamespace(summary="резюме", until_id=1))
        env.analysis.chat_summary_service = summaries
        await env.service.run(GROUP, now=NOON)
        kwargs = env.client.write_initiative.await_args.kwargs
        assert kwargs["model"] == "cheap" and kwargs["max_tokens"] == 300
        assert kwargs["chat_summary"] == "резюме"
        assert kwargs["overrides"]["initiative_model"] == "cheap"

    async def test_model_errors_are_recorded(self):
        env = _service()
        env.client.write_initiative.side_effect = RuntimeError("boom")
        assert (await env.service.run(GROUP, now=NOON)).code == ini.FAILED_ERROR
        assert env.repo.rows[GROUP].last_result == ini.FAILED_ERROR


def _sent_log(reply_to=None, text="старая шутка", result=ini.SENT, minutes=0):
    from database.models import InitiativeLogModel
    return InitiativeLogModel(chat_id=GROUP, created_at=NOON - timedelta(hours=1, minutes=minutes),
                              result=result, requested="reply", text=text, reply_to=reply_to)


@pytest.mark.unit
class TestReschedule:
    async def test_schedule_settings_plan_the_next_attempt_anew(self):
        env = _service(initiative_interval_min=600, initiative_interval_max=600,
                       initiative_active_hours="0-24")
        await env.service.tick(now=NOON)
        env.service.config.initiative_interval_min = 5
        env.service.config.initiative_interval_max = 10
        # Not a schedule setting: nothing changes
        await env.service.on_setting_changed("initiative_min_score", None)
        assert env.repo.rows[GROUP].next_at == NOON + timedelta(minutes=600)
        # Another group's setting: this one stays
        await env.service.on_setting_changed("initiative_interval_max", -1)
        assert env.repo.rows[GROUP].next_at == NOON + timedelta(minutes=600)
        await env.service.on_setting_changed("initiative_interval_max", GROUP)
        real_now = datetime.now(timezone.utc)
        assert env.repo.rows[GROUP].next_at <= real_now + timedelta(minutes=11)

    async def test_global_change_and_reset_of_all_overrides(self):
        env = _service()
        await env.service.tick(now=NOON)
        env.service.config.initiative_enabled = False
        await env.service.on_setting_changed(None, None)
        assert env.repo.rows[GROUP].next_at is None

    async def test_settings_service_notifies_about_group_changes(self):
        from tests.unit.test_group_settings import _service as settings_env

        service, _, _ = settings_env()
        calls = []

        async def listener(key, chat_id):
            calls.append((key, chat_id))
        service.add_scope_listener(listener)
        await service.set("initiative_interval_min", 30, chat_id=GROUP)
        await service.reset("initiative_interval_min", chat_id=GROUP)
        await service.set("initiative_interval_min", 40)
        await service.reset_group(GROUP)
        assert calls == [("initiative_interval_min", GROUP), ("initiative_interval_min", GROUP),
                         ("initiative_interval_min", None), (None, GROUP)]


@pytest.mark.unit
class TestActivityTrigger:
    async def test_waits_for_a_lively_chat_after_the_pause(self):
        env = _service(initiative_trigger="activity", initiative_burst_messages=8,
                       initiative_burst_minutes=10, initiative_min_new_messages=0)
        await env.service.tick(now=NOON)
        due = env.repo.rows[GROUP].next_at + timedelta(seconds=1)
        env.repo.others_count = 7
        await env.service.tick(now=due)
        assert GROUP not in env.service._tasks
        assert env.repo.count_after[-1] == due - timedelta(minutes=10)
        status = await env.service.status(GROUP, now=due)
        assert status["waiting"] is True
        assert "Ждёт оживления чата: 8 сообщ. за 10 мин" in status_lines(status)
        env.repo.others_count = 8
        env.repo.other_last = due
        await env.service.tick(now=due)
        await env.service._tasks[GROUP]
        env.sender.assert_awaited_once()

    async def test_status_during_the_pause(self):
        env = _service(initiative_trigger="activity")
        await env.service.tick(now=NOON)
        lines = status_lines(await env.service.status(GROUP, now=NOON))
        assert any(line.startswith("Пауза до ") for line in lines)


@pytest.mark.unit
class TestRevive:
    def _env(self, **config):
        # Long intervals: the regular schedule does not interfere
        values = dict(initiative_revive_hours=3, initiative_trigger="activity",
                      initiative_active_hours="0-24", initiative_interval_min=1000,
                      initiative_interval_max=1000)
        values.update(config)
        env = _service(**values)
        env.repo.other_last = NOON - timedelta(hours=4)
        return env

    async def _tick(self, env, now=NOON):
        await env.service.tick(now=now)
        task = env.service._tasks.get(("revive", GROUP))
        if task:
            await task

    async def test_writes_once_into_a_long_silence(self):
        env = self._env()
        await self._tick(env)
        env.sender.assert_awaited_once()
        kwargs = env.client.write_initiative.await_args.kwargs
        assert kwargs["action"] == "post" and round(kwargs["silence_hours"]) == 4
        [entry] = env.repo.log
        assert entry.requested == ini.REVIVE and entry.result == ini.SENT
        # The regular schedule is kept; the message counts to the daily limit
        state = env.repo.rows[GROUP]
        assert state.day_count == 1 and state.next_at is not None
        # Still silent: no second attempt
        await self._tick(env, NOON + timedelta(hours=5))
        env.sender.assert_awaited_once()
        # People wrote and fell silent again: one more (to another person than last time)
        env.repo.other_last = NOON + timedelta(hours=1)
        env.client.write_initiative.return_value = {"action": "reply", "reply_to": 1, "text": "т"}
        await self._tick(env, NOON + timedelta(hours=5))
        assert env.sender.await_count == 2

    async def test_model_silence_also_counts_as_a_try(self):
        env = self._env(decision={"action": "skip", "reply_to": None, "text": ""})
        await self._tick(env)
        await self._tick(env, NOON + timedelta(minutes=1))
        assert env.client.write_initiative.await_count == 1

    @pytest.mark.parametrize("config", [
        {"initiative_revive_hours": 0},
        {"initiative_revive_hours": 5},
        {"initiative_active_hours": "13-20"},
        {"initiative_enabled": False},
    ])
    async def test_conditions(self, config):
        env = self._env(**config)
        await self._tick(env)
        env.client.write_initiative.assert_not_awaited()

    async def test_daily_limit(self):
        env = self._env(initiative_daily_limit=1)
        env.repo.rows[GROUP] = InitiativeStateModel(chat_id=GROUP, day="2026-01-10", day_count=1)
        await self._tick(env)
        env.client.write_initiative.assert_not_awaited()

    async def test_prompt(self):
        client = _client('{"action": "post", "text": "ок"}')
        await client.write_initiative([_message(1)], action="post", silence_hours=5.2)
        user = _request(client)["messages"][1]["content"]
        assert "оживить чат: участники молчат уже около 5 ч" in user
        assert 'выбери "reply"' not in user

    def test_history_mark(self):
        from bot.initiative_text import history_item
        from database.models import InitiativeLogModel
        entry = InitiativeLogModel(chat_id=GROUP, created_at=NOON, result=ini.SENT,
                                   requested=ini.REVIVE, text="т", message_id=5)
        assert "оживление тишины" in history_item(entry, "", "UTC")["head"]


@pytest.mark.unit
class TestPreview:
    async def test_preview_sends_and_saves_nothing(self):
        env = _service(decision={"action": "reply", "reply_to": 2, "text": "реплика",
                                 "score": 8, "reason": "смешно"})
        result = await env.service.run(GROUP, preview=True, now=NOON)
        assert result.preview and result.code == ini.SENT and result.reply_to == 2
        assert result.target == "@bob: текст" and result.score == 8
        assert env.client.write_initiative.await_args.kwargs["allow_skip"] is True
        env.sender.assert_not_awaited()
        assert env.repo.log == [] and GROUP not in env.repo.rows
        lines = preview_lines(result)
        assert lines[:2] == ["👁 Предпросмотр, в группу ничего не отправлено",
                             "Бот написал бы реплаем"]
        assert "На сообщение @bob: текст" in lines and "«реплика»" in lines
        assert "Оценка: 8/10 — смешно" in lines

    async def test_preview_shows_a_low_score(self):
        env = _service(decision={"action": "post", "reply_to": None, "text": "слабо",
                                 "score": 4, "reason": "банально"})
        result = await env.service.run(GROUP, preview=True, now=NOON)
        assert result.code == ini.SKIP_LOW_SCORE
        lines = preview_lines(result)
        assert lines[1] == "Бот промолчал бы: оценка реплики ниже порога" and "«слабо»" in lines


@pytest.mark.unit
class TestReactions:
    REACT = {"action": "react", "reply_to": 2, "emoji": "🔥", "text": "", "score": 7, "reason": "r"}

    async def test_reaction_on_top_of_the_messages(self):
        env = _service(initiative_reactions_per_day=5, decision=dict(self.REACT))
        result = await env.service.run_reaction(GROUP, now=NOON)
        assert env.client.write_initiative.await_args.kwargs["action"] == "react"
        assert result.code == ini.REACTED
        env.reactor.assert_awaited_once_with(GROUP, 2, "🔥")
        env.sender.assert_not_awaited()
        state = env.repo.rows[GROUP]
        # Its own count and schedule; the messages' limit, pause and schedule stay
        assert state.reaction_count == 1 and state.next_reaction_at > NOON
        assert state.day_count == 0 and state.last_post_at is None and state.next_at is None
        assert state.last_result == ""
        [entry] = env.repo.log
        assert entry.result == ini.REACTED and entry.text == "🔥" and entry.reply_to == 2

    async def test_messages_never_ask_for_reactions(self):
        env = _service(initiative_reactions_per_day=100)
        for _ in range(5):
            await env.service.run(GROUP, force=True, now=NOON)
            assert env.client.write_initiative.await_args.kwargs["action"] in ("reply", "post")

    async def test_reaction_checks(self):
        env = _service(initiative_reactions_per_day=0, decision=dict(self.REACT))
        assert (await env.service.run_reaction(GROUP, now=NOON)).code == ini.SKIP_DISABLED
        env = _service(initiative_reactions_per_day=1, decision=dict(self.REACT))
        assert (await env.service.run_reaction(GROUP, now=NOON)).code == ini.REACTED
        later = NOON + timedelta(hours=1)
        env.repo.other_last = later
        assert (await env.service.run_reaction(GROUP, now=later)).code == ini.SKIP_LIMIT
        env = _service(initiative_reactions_per_day=5, decision=dict(self.REACT))
        env.repo.other_last = NOON - timedelta(minutes=16)
        assert (await env.service.run_reaction(GROUP, now=NOON)).code == ini.SKIP_QUIET
        env = _service(initiative_reactions_per_day=5, initiative_active_hours="13-20",
                       decision=dict(self.REACT))
        assert (await env.service.run_reaction(GROUP, now=NOON)).code == ini.SKIP_HOURS
        env.client.write_initiative.assert_not_awaited()

    async def test_reaction_slot_never_sends_a_message(self):
        env = _service(initiative_reactions_per_day=5, decision={
            "action": "reply", "reply_to": 2, "text": "текст"})
        assert (await env.service.run_reaction(GROUP, now=NOON)).code == ini.FAILED_TEXT_NOT_REACTION
        env.sender.assert_not_awaited()
        [entry] = env.repo.log
        assert entry.result == ini.FAILED_TEXT_NOT_REACTION
        env = _service(initiative_reactions_per_day=5)
        env.client.write_initiative.return_value = None
        assert (await env.service.run_reaction(GROUP, now=NOON)).code == ini.FAILED_NO_REACTION

    def test_reaction_prompt_asks_only_for_a_reaction(self):
        from openai_client.prompts import (build_initiative_system_prompt,
                                           build_initiative_user_prompt)
        system = build_initiative_system_prompt(allow_skip=True, allow_react=True)
        assert '"action": "react"' in system and '"emoji"' in system
        assert "придумай реплику" not in system and "запрещены" in system
        assert '"reply" —' not in system and '"post" —' not in system
        user = build_initiative_user_prompt("#1 [x] a: b", "react", "now", allow_skip=True)
        assert "не отправится" in user
        # Messages keep the old format
        message = build_initiative_system_prompt(allow_skip=True)
        assert "придумай реплику" in message and '"emoji"' not in message

    async def test_threshold_does_not_apply_to_reactions(self):
        env = _service(initiative_reactions_per_day=5, initiative_min_score=7,
                       decision={**self.REACT, "emoji": "🤡", "score": 5})
        assert (await env.service.run_reaction(GROUP, now=NOON)).code == ini.REACTED
        env.reactor.assert_awaited_once_with(GROUP, 2, "🤡")

    async def test_reaction_to_an_unknown_message_fails(self):
        env = _service(initiative_reactions_per_day=5, decision={**self.REACT, "reply_to": 3})
        assert (await env.service.run_reaction(GROUP, now=NOON)).code == ini.FAILED_NO_REACTION
        env.reactor.assert_not_awaited()

    async def test_tick_schedules_reactions_separately(self):
        env = _service(initiative_reactions_per_day=13, initiative_active_hours="10-23",
                       decision=dict(self.REACT))
        await env.service.tick(now=NOON)
        state = env.repo.rows[GROUP]
        # 13 hours / 13 per day = 60 min on average, 30 to 90
        assert NOON + timedelta(minutes=30) <= state.next_reaction_at <= NOON + timedelta(minutes=90)
        assert state.next_at is not None
        due = state.next_reaction_at + timedelta(seconds=1)
        env.repo.other_last = due - timedelta(minutes=1)
        await env.service.tick(now=due)
        await env.service._tasks[("reaction", GROUP)]
        env.reactor.assert_awaited_once()
        # Off: the reaction schedule is cleared
        env.service.config.initiative_reactions_per_day = 0
        await env.service.tick(now=due)
        assert env.repo.rows[GROUP].next_reaction_at is None

    async def test_due_reaction_waits_for_a_fresh_message(self):
        env = _service(initiative_reactions_per_day=13, initiative_active_hours="10-23",
                       decision=dict(self.REACT))
        await env.service.tick(now=NOON)
        state = env.repo.rows[GROUP]
        planned = state.next_reaction_at
        due = planned + timedelta(minutes=40)
        # Quiet chat: no attempt, the slot is kept (not moved forward)
        env.repo.other_last = due - timedelta(minutes=30)
        await env.service.tick(now=due)
        assert ("reaction", GROUP) not in env.service._tasks
        assert env.repo.rows[GROUP].next_reaction_at == planned
        status = await env.service.status(GROUP, now=due)
        assert status["reaction_waiting"] is True
        assert any("следующая ждёт сообщений в чате" in line for line in status_lines(status))
        # Someone writes: the waiting reaction goes
        later = due + timedelta(minutes=5)
        env.repo.other_last = later - timedelta(minutes=1)
        await env.service.tick(now=later)
        await env.service._tasks[("reaction", GROUP)]
        env.reactor.assert_awaited_once()
        assert env.repo.rows[GROUP].next_reaction_at > later

    async def test_status_line(self):
        env = _service(initiative_reactions_per_day=5, decision=dict(self.REACT))
        await env.service.run_reaction(GROUP, now=NOON)
        lines = status_lines(await env.service.status(GROUP, now=NOON))
        assert any(line.startswith("😶 Реакции: сегодня 1/5, следующая ") for line in lines)

    async def test_reaction_prompt(self):
        client = _client('{"action": "react", "reply_to": 1, "emoji": "🤣"}')
        decision = await client.write_initiative([_message(1)], action="react")
        assert decision["emoji"] == "🤣"
        system, user = (m["content"] for m in _request(client)["messages"])
        assert '- "react"' in system and "🗿" in system and '- "post"' not in system
        assert 'action "react"' in user


@pytest.mark.unit
class TestPeopleRules:
    async def test_not_the_same_person_twice_in_a_row(self):
        env = _service(decision={"action": "reply", "reply_to": 2, "text": "т"})
        env.repo.log.append(_sent_log(reply_to=40))
        env.repo.info = {40: {"user_id": 20, "username": "@bob", "text": "x",
                              "reactions": {}, "replies": 0}}
        result = await env.service.run(GROUP, now=NOON)
        assert result.code == ini.SKIP_SAME_PERSON
        blocked = env.client.write_initiative.await_args.kwargs["blocked"]
        assert blocked == ["@bob (ты отвечал ему в прошлый раз)"]
        env.client.write_initiative.return_value = {"action": "reply", "reply_to": 1, "text": "т"}
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SENT

    async def test_excluded_people(self):
        env = _service(initiative_excluded=["@Alice"],
                       decision={"action": "reply", "reply_to": 1, "text": "т"})
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SKIP_EXCLUDED
        assert env.client.write_initiative.await_args.kwargs["blocked"] == ["@alice"]
        env.client.write_initiative.return_value = {
            "action": "post", "reply_to": None, "text": "а вот @ALICE опять"}
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SKIP_EXCLUDED
        env.client.write_initiative.return_value = {
            "action": "reply", "reply_to": 2, "text": "т"}
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SENT
        env.sender.assert_awaited_once()

    async def test_excluded_by_id(self):
        env = _service(initiative_excluded=["20"],
                       decision={"action": "reply", "reply_to": 2, "text": "т"})
        assert (await env.service.run(GROUP, now=NOON)).code == ini.SKIP_EXCLUDED

    async def test_recent_own_messages_against_repeats(self):
        env = _service()
        for i in range(7):
            env.repo.log.append(_sent_log(text=f"шутка {i}", minutes=10 - i))
        env.repo.log.append(_sent_log(text="молчание", result=ini.SKIP_MODEL))
        await env.service.run(GROUP, now=NOON)
        recent = env.client.write_initiative.await_args.kwargs["recent_own"]
        assert recent == ["шутка 6", "шутка 5", "шутка 4", "шутка 3", "шутка 2"]

    async def test_prompt_blocks(self):
        client = _client('{"action": "post", "text": "ок"}')
        await client.write_initiative([_message(1)], action="post", recent_own=["было раз"],
                                      blocked=["@alice"])
        user = _request(client)["messages"][1]["content"]
        assert "ТВОИ ПРОШЛЫЕ САМОСТОЯТЕЛЬНЫЕ РЕПЛИКИ" in user and "- было раз" in user
        assert "НЕ ОТВЕЧАЙ ЭТИМ УЧАСТНИКАМ" in user and "- @alice" in user


@pytest.mark.unit
class TestHistory:
    async def test_sent_attempt_is_logged(self):
        env = _service(decision={"action": "reply", "reply_to": 2, "text": "реплика",
                                 "score": 8, "reason": "смешно"})
        await env.service.run(GROUP, now=NOON)
        [entry] = env.repo.log
        assert entry.result == ini.SENT and entry.requested in ("reply", "post")
        assert entry.score == 8 and entry.reason == "смешно" and entry.text == "реплика"
        assert entry.message_id == 77 and entry.created_at == NOON and not entry.forced

    async def test_silence_and_low_score_are_logged(self):
        env = _service(decision={"action": "skip", "reply_to": None, "text": "",
                                 "score": 3, "reason": "тема исчерпана"})
        await env.service.run(GROUP, now=NOON)
        env.client.write_initiative.return_value = {
            "action": "post", "reply_to": None, "text": "так себе", "score": 5, "reason": "слабо"}
        env.repo.other_last = NOON + timedelta(minutes=55)
        await env.service.run(GROUP, now=NOON + timedelta(hours=1))
        assert [e.result for e in env.repo.log] == [ini.SKIP_MODEL, ini.SKIP_LOW_SCORE]
        assert env.repo.log[1].text == "так себе" and env.repo.log[1].message_id is None

    async def test_history_shows_the_target_and_how_the_chat_met_it(self):
        from bot.initiative_text import history_html, load_history

        env = _service(decision={"action": "reply", "reply_to": 2, "text": "реплика"})
        await env.service.run(GROUP, now=NOON)
        env.repo.info = {
            2: {"user_id": 20, "username": "@bob", "text": "исходная фраза", "reactions": {},
                "replies": 0},
            77: {"user_id": BOT_ID, "username": "@bot", "text": "реплика",
                 "reactions": {"🤣": 1, "👍": 3}, "replies": 2},
        }
        [item] = await load_history(env.service, AsyncMock(), GROUP)
        assert item["target"] == "@bob: исходная фраза"
        assert item["feedback"] == "👍 3 · 🤣 1 · 💬 2"
        text = history_html([item])
        assert "↩️ @bob: исходная фраза" in text and "Чат: 👍 3 · 🤣 1 · 💬 2" in text
        env.repo.info[77].update(reactions={}, replies=0)
        [item] = await load_history(env.service, AsyncMock(), GROUP)
        assert item["feedback"] == "без реакций и ответов"

    async def test_check_skips_are_not_logged(self):
        env = _service(initiative_active_hours="13-20")
        await env.service.run(GROUP, now=NOON)
        assert env.repo.log == []

    async def test_errors_after_the_model_are_logged(self):
        env = _service()
        env.sender.side_effect = RuntimeError("telegram")
        await env.service.run(GROUP, force=True, now=NOON)
        [entry] = env.repo.log
        assert entry.result == ini.FAILED_ERROR and entry.text == "реплика" and entry.forced

    def test_history_item(self):
        from bot.initiative_text import history_html, history_item
        from database.models import InitiativeLogModel

        sent = InitiativeLogModel(chat_id=GROUP, created_at=NOON, result=ini.SENT,
                                  requested="reply", score=7.0, reason="к месту",
                                  text="длинно " * 100, reply_to=5, message_id=None, forced=True)
        item = history_item(sent, "Группа", "UTC")
        assert item["head"].endswith(
            "Группа · ✅ отправлено (debug, в личку) · 7/10 · реплай · вручную")
        assert len(item["text"]) == 200 and item["text"].endswith("…")
        silent = InitiativeLogModel(chat_id=GROUP, created_at=NOON, result=ini.SKIP_MODEL,
                                    reason="<тема> исчерпана")
        html_text = history_html([history_item(silent, "", "UTC")])
        assert "🤐 модель решила промолчать" in html_text
        assert "<i>&lt;тема&gt; исчерпана</i>" in html_text
        assert "Попыток пока не было" in history_html([])


@pytest.mark.unit
class TestTexts:
    async def test_status_lines(self):
        env = _service(initiative_daily_limit=5)
        await env.service.run(GROUP, now=NOON)
        status = await env.service.status(GROUP, now=NOON)
        lines = status_lines(status)
        assert lines[0] == "💭 Инициатива: вкл, сегодня 1/5"
        assert any(line.startswith("Следующая попытка: ") for line in lines)
        assert any(line.endswith(", отправлено") for line in lines)
        en = status_lines(status, "en")
        assert en[0] == "💭 Initiative: on, today 1/5"

    def test_run_result(self):
        assert run_result_text(ini.SENT, False) == "✅ Сообщение отправлено в группу"
        assert "debug" in run_result_text(ini.SENT, True)
        assert run_result_text(ini.SKIP_MODEL, False) == "🤐 Не отправлено: модель решила промолчать"


# ---------------------------------------------------------------------- #
# Admin UI: Mini App API and the group panel                             #
# ---------------------------------------------------------------------- #

@pytest.fixture
async def webapp_env():
    from aiohttp.test_utils import TestClient, TestServer

    from database.models import GroupModel
    from services.settings_service import SettingsService
    from tests.unit.test_settings_service import FakeConfigRepo, _targets
    from tests.unit.test_webapp import ADMIN_ID
    from webapp import server

    targets = _targets()
    targets.config.admin_id = ADMIN_ID
    targets.config.debug_mode = False
    group = GroupModel(chat_id=GROUP, title="Группа", is_enabled=True,
                       added_at=datetime(2024, 1, 1))
    admin_service = AsyncMock()
    admin_service.get_group.return_value = group
    admin_service.get_all_groups.return_value = [group]
    env = _service()
    app = server.create_webapp({
        "bot": MagicMock(me=AsyncMock(return_value=SimpleNamespace(username="test_bot"))),
        "bot_token": "123456:TEST-TOKEN", "config": targets.config,
        "settings_service": SettingsService(FakeConfigRepo(), targets),
        "admin_service": admin_service, "message_service": AsyncMock(),
        "analysis_service": AsyncMock(), "people_service": MagicMock(),
        "initiative_service": env.service,
    })
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        yield SimpleNamespace(client=client, env=env)
    finally:
        await client.close()


@pytest.mark.unit
class TestAdminUi:
    async def test_webapp_status_and_write_now(self, webapp_env):
        from tests.unit.test_webapp import auth

        client = webapp_env.client
        response = await client.get(f"/api/groups/{GROUP}/initiative", headers=auth())
        assert response.status == 200
        data = await response.json()
        assert data["enabled"] is True
        assert data["lines"][0].startswith("💭 Инициатива: вкл")

        response = await client.post(f"/api/groups/{GROUP}/initiative", json={}, headers=auth())
        assert response.status == 200
        data = await response.json()
        assert data["sent"] is True
        assert data["message"] == "✅ Сообщение отправлено в группу"
        assert any("отправлено" in line for line in data["lines"])
        webapp_env.env.sender.assert_awaited_once()

        # History: of the group (no group name) and of all groups
        response = await client.get(f"/api/initiative/log?chat_id={GROUP}", headers=auth())
        [item] = (await response.json())["items"]
        assert item["text"] == "реплика" and "Группа" not in item["head"]
        response = await client.get("/api/initiative/log", headers=auth())
        [item] = (await response.json())["items"]
        assert " · Группа · ✅ отправлено" in item["head"]
        bad = await client.get("/api/initiative/log?chat_id=x", headers=auth())
        assert bad.status == 400

    async def test_group_panel_home(self):
        from bot.routers.group_panel_router import build_home

        env = _service()
        bot = MagicMock(me=AsyncMock(return_value=SimpleNamespace(username="b",
                                                                  has_main_web_app=False)))
        admin_service = AsyncMock()
        admin_service.is_group_enabled.return_value = True
        message_service = AsyncMock()
        message_service.get_available_chats.return_value = []
        text, markup = await build_home(
            bot, GROUP, "Группа", admin_service, message_service,
            SimpleNamespace(collection_enabled=True), initiative_service=env.service,
        )
        assert "💭 Инициатива: вкл" in text
        buttons = [b for row in markup.inline_keyboard for b in row]
        assert any(b.text == "💭 Написать сейчас" and b.callback_data == f"gp:{GROUP}:iw"
                   for b in buttons)
        assert any(b.callback_data == f"gp:{GROUP}:il" for b in buttons)

    async def test_private_panel_log_getter(self):
        from bot.panel.states import Panel
        from bot.panel.windows import initiative_log_getter

        env = _service()
        await env.service.run(GROUP, now=NOON)
        admin_service = AsyncMock()
        admin_service.get_all_groups.return_value = [SimpleNamespace(chat_id=GROUP, title="Чат")]
        admin_service.get_group.return_value = SimpleNamespace(chat_id=GROUP, title="Чат")
        manager = SimpleNamespace(dialog_data={"log_chat": None},
                                  middleware_data={"initiative_service": env.service})
        data = await initiative_log_getter(manager, admin_service)
        assert "все группы" in data["text"] and " · Чат · ✅ отправлено" in data["text"]
        manager.dialog_data = {"log_chat": GROUP, "log_back": Panel.group.state}
        data = await initiative_log_getter(manager, admin_service)
        assert "Инициативы «Чат»" in data["text"] and "· Чат ·" not in data["text"]
        assert data["back_text"] == "⬅️ К группе"

    async def test_group_panel_log(self):
        from bot.routers.group_panel_router import build_initiative_log

        env = _service()
        await env.service.run(GROUP, now=NOON)
        text, markup = await build_initiative_log(GROUP, "<Группа>", env.service, AsyncMock())
        assert text.startswith("📜 <b>Инициативы «&lt;Группа&gt;»</b>")
        assert "«реплика»" in text and "✅ отправлено" in text
        assert markup.inline_keyboard[-1][0].callback_data == f"gp:{GROUP}:h"


# ---------------------------------------------------------------------- #
# Repository on a real database                                          #
# ---------------------------------------------------------------------- #

@pytest.fixture
async def db(tmp_path):
    connection = DatabaseConnection(str(tmp_path / "bot.db"))
    await connection.init_db()
    try:
        yield connection
    finally:
        await connection.close()


@pytest.mark.unit
class TestRepository:
    async def test_state_roundtrip(self, db):
        repo = InitiativeRepository(db)
        state = InitiativeStateModel(chat_id=GROUP, next_at=NOON, since=NOON - timedelta(hours=1),
                                     day="2026-01-10", day_count=2, last_result="sent",
                                     last_run_at=NOON)
        await repo.save(state)
        state.day_count = 3
        await repo.save(state)
        [loaded] = await repo.get_all()
        assert loaded == state

    async def test_log_roundtrip_filter_and_trim(self, db, monkeypatch):
        from database.models import InitiativeLogModel

        repo = InitiativeRepository(db)
        monkeypatch.setattr(InitiativeRepository, "LOG_LIMIT", 3)
        for i in range(5):
            await repo.add_log(InitiativeLogModel(
                chat_id=GROUP if i % 2 else -1, created_at=NOON + timedelta(minutes=i),
                result="sent", requested="reply", score=7.5, reason="r", text=f"t{i}",
                reply_to=i, message_id=100 + i, forced=bool(i % 2),
            ))
        everything = await repo.recent_log(limit=10)
        assert [e.text for e in everything] == ["t4", "t3", "t2"]
        newest = everything[0]
        assert newest.created_at == NOON + timedelta(minutes=4) and newest.score == 7.5
        assert newest.message_id == 104 and newest.forced is False
        assert [e.text for e in await repo.recent_log(GROUP)] == ["t3"]

    async def test_activity(self, db):
        from database.repository import MessageRepository
        messages = MessageRepository(db)
        now = datetime.now(timezone.utc).replace(microsecond=0)
        local = now.astimezone().replace(tzinfo=None)
        for message_id, user_id, minutes in ((1, 10, 30), (2, BOT_ID, 20), (3, 20, 10), (4, 10, 5)):
            await messages.create(MessageModel(
                message_id=message_id, chat_id=GROUP, user_id=user_id, username="u", text="t",
                timestamp=local - timedelta(minutes=minutes), reactions={},
            ))
        repo = InitiativeRepository(db)
        assert await repo.last_message_at(GROUP, BOT_ID) == now - timedelta(minutes=20)
        assert await repo.last_other_message_at(GROUP, BOT_ID) == now - timedelta(minutes=5)
        assert await repo.count_others_after(GROUP, BOT_ID, None) == 3
        assert await repo.count_others_after(GROUP, BOT_ID, now - timedelta(minutes=20)) == 2
        assert await repo.last_message_at(-1, BOT_ID) is None
