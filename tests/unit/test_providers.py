"""Tests for OpenRouter providers routing (provider.order / provider.only)."""
import pytest

from config.settings import Config
from openai_client.client import OpenAIClient


@pytest.mark.unit
@pytest.mark.parametrize("raw,expected", [
    (None, []),
    ("", []),
    ("default", []),
    ("deepinfra", ["deepinfra"]),
    ("deepinfra, together ,deepinfra", ["deepinfra", "together"]),
    ("a b,c", ["a", "b", "c"]),
])
def test_parse_providers(raw, expected):
    assert Config.parse_providers(raw) == expected


@pytest.mark.unit
def test_providers_go_to_order_and_only():
    client = OpenAIClient(api_key="k", providers=["deepinfra", "together"])
    kwargs = client._extra_body_kwargs("low")
    assert kwargs["extra_body"]["provider"] == {
        "order": ["deepinfra", "together"],
        "only": ["deepinfra", "together"],
    }
    assert kwargs["extra_body"]["reasoning"] == {"effort": "low"}


@pytest.mark.unit
def test_no_providers_keeps_request_unchanged():
    client = OpenAIClient(api_key="k")
    assert client._extra_body_kwargs(None) == {}
    client.set_providers(["x"])
    assert client.get_providers() == ["x"]
    client.set_providers([])
    assert client._extra_body_kwargs(None) == {}
