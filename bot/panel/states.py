"""States of the admin panel dialog."""
from aiogram.fsm.state import State, StatesGroup


class Panel(StatesGroup):
    main = State()
    section = State()
    setting = State()
    input = State()
    persona = State()
    analyze_chat = State()
    analyze_period = State()
    groups = State()
    group = State()
    group_leave = State()
    people = State()
    person = State()
    person_alias_input = State()
    stats = State()
    clear_db = State()
    group_settings = State()
    group_settings_reset = State()
    thread_users = State()
    thread_user = State()
    thread_user_clear = State()
    broadcast = State()
    broadcast_pick = State()
    broadcast_compose = State()
    broadcast_confirm = State()
    broadcast_history = State()
    broadcast_card = State()
    broadcast_delete = State()
    plugins = State()
    initiative_log = State()


# Windows that wait for a message from the admin
# (the people list takes text as a search query, the thread users list an id,
# the broadcast picker a search query, the broadcast compose/confirm windows
# take the announcement itself, including media and album parts)
INPUT_STATES = frozenset({
    Panel.input.state, Panel.people.state, Panel.person_alias_input.state,
    Panel.thread_users.state, Panel.broadcast_pick.state,
    Panel.broadcast_compose.state, Panel.broadcast_confirm.state,
})
