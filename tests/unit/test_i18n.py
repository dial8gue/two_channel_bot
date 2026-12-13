"""
Tests of the interface language (utils/i18n.py) and completeness of the
English translation table (utils/i18n_en.py).

Source strings are collected from the code: calls of tr / Tr / _t / _fail /
_bad_request / LocalizedError in Python, t / N_ calls in the Mini App
script, data-i18n attributes in index.html, and the settings registry.
"""
import ast
import re
import string
from pathlib import Path
from types import SimpleNamespace

import pytest

from utils.i18n import (
    LANG_EN, LANG_RU, LocalizedError, error_text, lang_for, messages, resolve_lang, tr,
)
from utils.i18n_en import EN


ROOT = Path(__file__).resolve().parents[2]
CYRILLIC = re.compile("[а-яА-ЯёЁ]")

PY_FILES = [
    "bot/panel/windows.py",
    "bot/panel/router.py",
    "bot/panel/widgets.py",
    "bot/routers/group_panel_router.py",
    "bot/routers/admin_router.py",
    "bot/routers/message_router.py",
    "bot/routers/thread_router.py",
    "bot/commands.py",
    "bot/main.py",
    "webapp/server.py",
    "services/settings_service.py",
    "services/people_service.py",
    "services/broadcast_service.py",
    "bot/panel/broadcast_windows.py",
    "bot/broadcast_sender.py",
    "bot/thread_users_text.py",
    "bot/initiative_text.py",
    "bot/initiative_sender.py",
]
# Files where every Russian literal must go through translation
STRICT_PY_FILES = [
    "bot/panel/windows.py",
    "bot/thread_users_text.py",
    "bot/initiative_text.py",
    "bot/initiative_sender.py",
    "bot/panel/broadcast_windows.py",
    "bot/broadcast_sender.py",
    "bot/panel/router.py",
    "bot/routers/group_panel_router.py",
    "webapp/server.py",
]
# Translation call -> index of the argument with the source string
TR_CALLS = {"tr": 0, "Tr": 0, "LocalizedError": 0, "_t": 1, "_fail": 1, "_bad_request": 1}
JS_FILE = "webapp/static/app.js"
HTML_FILE = "webapp/static/index.html"
JS_STRING = r'"(?:[^"\\]|\\.)*"'
JS_CALL = re.compile(r"\b(?:t|N_)\(\s*(" + JS_STRING + r"(?:\s*\+\s*" + JS_STRING + r")*)")


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _cyrillic_constants(node: ast.AST):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and CYRILLIC.search(sub.value):
            yield sub


def _docstring_nodes(tree: ast.AST) -> set:
    nodes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                nodes.add(id(body[0].value))
    return nodes


def python_sources(rel_path: str):
    """(source strings in translation calls, ids of their AST nodes, tree)."""
    tree = ast.parse((ROOT / rel_path).read_text(encoding="utf-8"))
    found, ids = [], set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        index = TR_CALLS.get(_call_name(node))
        if index is None or len(node.args) <= index:
            continue
        for const in _cyrillic_constants(node.args[index]):
            found.append(const.value)
            ids.add(id(const))
    return found, ids, tree


def js_sources():
    text = (ROOT / JS_FILE).read_text(encoding="utf-8")
    result = []
    for match in JS_CALL.finditer(text):
        parts = re.findall(JS_STRING, match.group(1))
        value = "".join(ast.literal_eval(part) for part in parts)
        if CYRILLIC.search(value):
            result.append(value)
    return result


def html_sources():
    text = (ROOT / HTML_FILE).read_text(encoding="utf-8")
    return re.findall(r'data-i18n="([^"]+)"', text)


def registry_sources():
    from bot.commands import GROUP_COMMANDS
    from bot.panel.windows import GENDER_OPTIONS
    from plugins import PLUGINS
    from services.settings_service import SECTIONS, SETTINGS

    result = []
    for section in SECTIONS:
        result += [section.title, section.description]
    for spec in SETTINGS:
        result += [spec.label, spec.help, spec.unit, spec.empty_label]
        result += [
            label for value, label in spec.choices
            # Language names in the picker stay native
            if not (spec.key == "ui_language" and value in ("ru", "en")) and not spec.native_choices
        ]
    result += [label for _, label in GENDER_OPTIONS]
    result += [cmd.description for cmd in GROUP_COMMANDS]
    # Plugin commands appear in the admin's menus, translated
    result += [cmd.description for plugin in PLUGINS for cmd in plugin.commands]
    return [s for s in result if s and CYRILLIC.search(s)]


def all_sources():
    result = []
    for rel_path in PY_FILES:
        result += python_sources(rel_path)[0]
    return result + js_sources() + html_sources() + registry_sources()


def _placeholders(text: str) -> set:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


@pytest.mark.unit
class TestResolve:
    def test_explicit_setting_wins(self):
        assert resolve_lang("en", "ru") == LANG_EN
        assert resolve_lang("ru", "en") == LANG_RU

    def test_auto_follows_telegram(self):
        assert resolve_lang("auto", "ru") == LANG_RU
        assert resolve_lang("auto", "ru-RU") == LANG_RU
        assert resolve_lang("auto", "en") == LANG_EN
        assert resolve_lang("auto", "de") == LANG_EN

    def test_unknown_language_is_russian(self):
        assert resolve_lang("auto", None) == LANG_RU
        assert resolve_lang(None, "") == LANG_RU

    def test_lang_for_uses_setting_and_user(self):
        settings = SimpleNamespace(get=lambda key: "auto")
        user = SimpleNamespace(language_code="en")
        assert lang_for(settings, user) == LANG_EN
        assert lang_for(SimpleNamespace(get=lambda key: "ru"), user) == LANG_RU
        # No settings service or a mock value: auto
        assert lang_for(None, user) == LANG_EN
        assert lang_for(SimpleNamespace(get=lambda key: object()), user) == LANG_EN


@pytest.mark.unit
class TestTranslate:
    def test_tr(self):
        assert tr("Сохранено", LANG_RU) == "Сохранено"
        assert tr("Сохранено", LANG_EN) == EN["Сохранено"]
        assert tr("Сброшено настроек: {count}", LANG_EN, count=3) == "Settings reset: 3"
        # Unknown strings fall back to the source
        assert tr("нет такой строки", LANG_EN) == "нет такой строки"

    def test_localized_error(self):
        error = LocalizedError("Минимум: {value}.", value="1")
        assert isinstance(error, ValueError)
        assert str(error) == "Минимум: 1."
        assert error_text(error, LANG_EN) == "Minimum: 1."
        assert error_text(ValueError("plain"), LANG_EN) == "plain"

    def test_messages_for_frontend(self):
        assert messages(LANG_RU) == {}
        assert messages(LANG_EN)["Сохранено"] == EN["Сохранено"]


@pytest.mark.unit
class TestCompleteness:
    def test_sources_found(self):
        # Guards the collectors themselves: an empty list would pass everything
        assert len(python_sources("bot/panel/windows.py")[0]) > 50
        assert len(js_sources()) > 50
        assert len(html_sources()) >= 2
        assert len(registry_sources()) > 30

    def test_every_source_string_is_translated(self):
        missing = sorted({s for s in all_sources() if s not in EN})
        assert not missing, "Missing English translations:\n" + "\n".join(map(repr, missing))

    def test_no_duplicate_keys(self):
        tree = ast.parse((ROOT / "utils/i18n_en.py").read_text(encoding="utf-8"))
        table = next(node.value for node in ast.walk(tree)
                     if isinstance(node, ast.Assign) and node.targets[0].id == "EN")
        keys = [key.value for key in table.keys]
        assert len(keys) == len(set(keys)), [k for k in keys if keys.count(k) > 1]

    def test_translations_are_english(self):
        cyrillic = [key for key, value in EN.items() if CYRILLIC.search(value)]
        assert not cyrillic

    def test_placeholders_match(self):
        broken = [key for key, value in EN.items() if _placeholders(key) != _placeholders(value)]
        assert not broken

    def test_no_unused_translations(self):
        unused = sorted(set(EN) - set(all_sources()))
        assert not unused, "Unused translations:\n" + "\n".join(map(repr, unused))

    @pytest.mark.parametrize("rel_path", STRICT_PY_FILES)
    def test_no_untranslated_literals_in_python(self, rel_path):
        _, translated, tree = python_sources(rel_path)
        docstrings = _docstring_nodes(tree)
        leftovers = [
            f"line {const.lineno}: {const.value!r}"
            for const in _cyrillic_constants(tree)
            if id(const) not in translated and id(const) not in docstrings
        ]
        # GENDER_OPTIONS labels are translated where they are drawn
        from bot.panel.windows import GENDER_OPTIONS
        labels = {label for _, label in GENDER_OPTIONS}
        leftovers = [item for item in leftovers if not any(repr(l) in item for l in labels)]
        assert not leftovers, "\n".join(leftovers)

    def test_no_untranslated_literals_in_js(self):
        text = (ROOT / JS_FILE).read_text(encoding="utf-8")
        text = JS_CALL.sub("t(", text)
        text = re.sub(r"//[^\n]*", "", text)
        leftovers = [line.strip() for line in text.splitlines() if CYRILLIC.search(line)]
        assert not leftovers, "\n".join(leftovers)
