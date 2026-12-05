import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

import bot as runtime


async def test_poll_advances_offset_only_after_durable_ingestion(monkeypatch):
    first = SimpleNamespace(update_id=11, channel_post=True)
    second = SimpleNamespace(update_id=12, channel_post=True)
    bot = SimpleNamespace(
        get_updates=AsyncMock(side_effect=[[first, second], asyncio.CancelledError])
    )
    dispatcher = SimpleNamespace(
        feed_update=AsyncMock(
            side_effect=[OperationalError("insert", {}, Exception()), None, None]
        )
    )
    monkeypatch.setattr(runtime.asyncio, "sleep", AsyncMock())
    with pytest.raises(asyncio.CancelledError):
        await runtime.poll(bot, dispatcher, {})
    assert [call.kwargs["offset"] for call in bot.get_updates.await_args_list] == [
        None,
        13,
    ]
    assert [call.args[1] for call in dispatcher.feed_update.await_args_list] == [
        first,
        first,
        second,
    ]
