from types import SimpleNamespace

from utils.user_display import get_user_display_name


def test_username_gets_at_prefix():
    user = SimpleNamespace(username="john", first_name="John")
    assert get_user_display_name(user) == "@john"


def test_first_name_without_at_when_no_username():
    user = SimpleNamespace(username=None, first_name="Иван Петров")
    assert get_user_display_name(user) == "Иван Петров"


def test_default_when_nothing_available():
    user = SimpleNamespace(username=None, first_name=None)
    assert get_user_display_name(user) == "Unknown"
    assert get_user_display_name(user, default="") == ""
    assert get_user_display_name(None) == "Unknown"
