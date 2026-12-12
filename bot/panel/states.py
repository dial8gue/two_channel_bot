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


# Windows that wait for a text message from the admin
# (the people list takes text as a search query, the thread users list an id)
INPUT_STATES = frozenset({
    Panel.input.state, Panel.people.state, Panel.person_alias_input.state,
    Panel.thread_users.state,
})
