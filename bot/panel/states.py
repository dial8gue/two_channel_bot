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
    people_input = State()
    stats = State()
    clear_db = State()


# Windows that wait for a text message from the admin
INPUT_STATES = frozenset({Panel.input.state, Panel.people_input.state})
