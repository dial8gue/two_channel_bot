"""Tests for sticker/GIF/photo description in ask_router."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.routers import ask_router
from bot.routers.ask_router import _extract_image_description, _media_description_cache


def _media(uid="u1", **kw):
    return SimpleNamespace(file_id="f_" + uid, file_unique_id=uid, file_size=1, width=1, height=1, **kw)


def _message(photo=None, sticker=None, animation=None, reply=None):
    msg = MagicMock()
    msg.photo = photo
    msg.sticker = sticker
    msg.animation = animation
    msg.reply_to_message = reply
    msg.bot.download = AsyncMock(side_effect=lambda f, destination: destination.write(b"RIFFxxxxWEBPdata"))
    return msg


def _client(text="Кот грустит"):
    client = MagicMock()
    client.vision_model = "m1"
    client.describe_image = AsyncMock(return_value=text)
    return client


@pytest.fixture(autouse=True)
def clear_cache():
    _media_description_cache.clear()
    yield
    _media_description_cache.clear()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_static_sticker_described_with_emoji_and_cached():
    sticker = _media("s1", is_animated=False, is_video=False, thumbnail=None, emoji="😂")
    client = _client()

    first = await _extract_image_description(_message(sticker=sticker), client)
    second = await _extract_image_description(_message(sticker=sticker), client)

    assert "😂" not in first and "Предположительное описание" in first and "Кот грустит" in first
    assert second == first
    assert client.describe_image.await_count == 1
    assert client.describe_image.await_args.kwargs["mime_type"] == "image/webp"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_animated_sticker_uses_thumbnail():
    thumb = _media("t1")
    sticker = _media("s2", is_animated=True, is_video=False, thumbnail=thumb, emoji=None)
    msg = _message(sticker=sticker)

    result = await _extract_image_description(msg, _client())

    assert result is not None
    assert msg.bot.download.await_args.args[0] is thumb


@pytest.mark.unit
@pytest.mark.asyncio
async def test_animated_sticker_without_thumbnail_returns_none():
    sticker = _media("s3", is_animated=True, is_video=False, thumbnail=None, emoji="x")
    client = _client()

    assert await _extract_image_description(_message(sticker=sticker), client) is None
    client.describe_image.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_gif_and_reply_to_sticker():
    gif = SimpleNamespace(thumbnail=_media("g1"))
    assert "GIF" in await _extract_image_description(_message(animation=gif), _client())

    sticker = _media("s4", is_animated=False, is_video=False, thumbnail=None, emoji=None)
    reply = _message(sticker=sticker)
    assert await _extract_image_description(_message(reply=reply), _client()) is not None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_uncertain_and_failed_descriptions_not_cached():
    sticker = _media("s5", is_animated=False, is_video=False, thumbnail=None, emoji=None)
    client = _client("Не уверен, что это")

    assert await _extract_image_description(_message(sticker=sticker), client) is not None
    assert not ask_router._media_description_cache

    client = _client("Не удалось описать изображение.")
    assert await _extract_image_description(_message(sticker=sticker), client) is None
    assert not ask_router._media_description_cache


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cache_key_includes_model():
    sticker = _media("s6", is_animated=False, is_video=False, thumbnail=None, emoji=None)
    client = _client()
    await _extract_image_description(_message(sticker=sticker), client)
    client.vision_model = "m2"
    await _extract_image_description(_message(sticker=sticker), client)

    assert client.describe_image.await_count == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_photo_not_cached_and_uses_default_prompt():
    client = _client("Фото")
    msg = _message(photo=[_media("p0"), _media("p1")])

    assert await _extract_image_description(msg, client) == "Фото"
    client.describe_image.assert_awaited_once_with(b"RIFFxxxxWEBPdata")
    assert not ask_router._media_description_cache
