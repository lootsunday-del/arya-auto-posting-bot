import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendDocument, SendMessage, SendPhoto
from aiogram.types import Update
from conftest import ADMIN, DESTINATION, SOURCE, media
from test_services import make_metadata

from database.models import BotSetting, ShortenerSetting
from handlers import admin, channels, files, settings
from services.file_store import InternalStore
from services.pipeline import Pipeline
from services.poster import Poster
from services.shortener import DEFAULTS, ShortenerError
from services.tmdb_service import Candidate


def dependencies(repo, store=None, shortener=None, poster=None, candidates=None):
    tmdb = SimpleNamespace(
        search=AsyncMock(
            return_value=(
                [Candidate("movie", 42, "Example Film", 2024, 1)]
                if candidates is None
                else candidates
            )
        ),
        details=AsyncMock(return_value=make_metadata()),
    )
    store = store or InternalStore("AryaBot")
    shortener = shortener or SimpleNamespace(create=AsyncMock())
    poster = poster or SimpleNamespace(
        publish=AsyncMock(return_value=SimpleNamespace(message_id=555))
    )
    return Pipeline(repo, tmdb, store, shortener, poster)


async def test_posting_and_duplicate_concurrency(repo):
    await repo.set_destination("hollywood", DESTINATION)
    ingested = await asyncio.gather(*(repo.ingest(media()) for _ in range(5)))
    assert len([item for item in ingested if item is not None]) == 1
    results = await asyncio.gather(repo.claim(), repo.claim(), repo.claim())
    claims = [item for item in results if item is not None]
    assert len(claims) == 1

    pipe = dependencies(repo)
    await pipe.process(claims[0])
    file = await repo.get_file(claims[0].id)
    assert (
        file.state,
        file.movie_id,
        file.destination_chat_id,
        file.destination_message_id,
    ) == (
        "posted",
        42,
        DESTINATION,
        555,
    )
    link = await repo.link(file.id)
    assert (await repo.delivery(link.token)).file_id == "reusable-file-id"
    assert await repo.ingest(media() | {"file_id": "replacement-id"}) is None
    assert (await repo.delivery(link.token)).file_id == "replacement-id"
    assert await repo.claim() is None
    pipe.poster.publish.assert_awaited_once()


async def test_pause_confidence_and_manual_fallback(repo):
    await repo.set_destination("other", DESTINATION)
    await repo.change(BotSetting, auto_post=False)
    row = await repo.ingest(media(name="Mystery.pdf"))
    pipe = dependencies(repo, candidates=[])
    await pipe.process(await repo.claim())
    assert (await repo.get_file(row)).state == "review"
    await repo.transition(
        row,
        "review",
        "queued",
        "Approved",
        use_filename=True,
        category_override="other",
    )
    await pipe.process(await repo.claim())
    assert (await repo.get_file(row)).state == "waiting"
    assert await repo.link(row) is None
    await repo.change(BotSetting, auto_post=True)
    await pipe.process(await repo.claim())
    assert (await repo.get_file(row)).state == "posted"


async def test_shortener_failure_uses_original_and_is_logged(repo):
    await repo.set_destination("hollywood", DESTINATION)
    await repo.change(ShortenerSetting, data=DEFAULTS | {"enabled": True})
    row = await repo.ingest(media())
    shortener = SimpleNamespace(
        create=AsyncMock(side_effect=ShortenerError("No redirect"))
    )
    pipe = dependencies(repo, shortener=shortener)
    await pipe.process(await repo.claim())
    assert pipe.poster.publish.await_args.args[-1] == (await repo.link(row)).original
    assert (await repo.errors())[0].stage == "shortener"


async def test_uncertain_send_survives_restart_and_is_never_automatically_retried(repo):
    await repo.set_destination("hollywood", DESTINATION)
    row = await repo.ingest(media())
    pipe = dependencies(repo)
    pipe.poster.publish.side_effect = TelegramNetworkError(
        SendMessage(chat_id=DESTINATION, text="test"), "timeout"
    )
    await pipe.process(await repo.claim())
    assert (await repo.get_file(row)).state == "uncertain"
    assert await repo.claim() is None
    await repo.transition(
        row, "uncertain", "sending", "Simulate a crash during sending."
    )
    await repo.recover()
    assert (await repo.get_file(row)).state == "uncertain"
    assert await repo.claim() is None
    pipe.poster.publish.assert_awaited_once()


async def test_postgres_advisory_lock(database):
    if not database.postgres:
        return
    async with database.runtime_lock():
        with pytest.raises(RuntimeError, match="Another Arya instance"):
            async with database.runtime_lock():
                pytest.fail("A second poller obtained the lock")
    async with database.runtime_lock() as connection:
        assert connection is not None


class RecordingSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        return SimpleNamespace(message_id=77)

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        for chunk in ():
            yield chunk


def private_update(user, text, update_id=1):
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": update_id,
                "chat": {"id": user, "type": "private"},
                "from": {"id": user, "is_bot": False, "first_name": "User"},
                "date": 1760000000,
                "text": text,
            },
        }
    )


async def test_dispatch_posts_and_serves_same_telegram_file(config):
    # aiogram router instances belong to a single dispatcher.
    from database.database import Database
    from database.repository import Repository

    db = Database(config.database)
    await db.initialize()
    repo = Repository(db)
    await repo.seed(config)
    await repo.set_destination("hollywood", DESTINATION)
    recorder = RecordingSession()
    dp = Dispatcher()
    dp.include_routers(files.router, channels.router, settings.router, admin.router)
    try:
        async with Bot(config.token, recorder) as bot:
            pipe = dependencies(repo, poster=Poster(bot))
            kwargs = {"repo": repo, "config": config, "tmdb": pipe.tmdb}
            post = Update.model_validate(
                {
                    "update_id": 33,
                    "channel_post": {
                        "message_id": 33,
                        "chat": {"id": SOURCE, "type": "channel"},
                        "date": 1760000000,
                        "document": {
                            "file_id": "tg-file-id",
                            "file_unique_id": "content-id",
                            "file_name": "Example.Film.2024.mkv",
                            "file_size": 2147483650,
                        },
                    },
                }
            )
            await dp.feed_update(bot, post, **kwargs)
            await dp.feed_update(bot, post, **kwargs)
            queued = await repo.claim()
            assert queued.file_format == "mkv" and queued.file_size > 2**31
            await pipe.process(queued)
            assert isinstance(recorder.calls[0], SendPhoto)
            assert recorder.calls[0].chat_id == DESTINATION
            assert (await repo.get_file(queued.id)).state == "posted"
            link = await repo.link(queued.id)
            await dp.feed_update(bot, private_update(99, "/settings"), **kwargs)
            assert len(recorder.calls) == 1
            await dp.feed_update(
                bot, private_update(99, f"/start {link.token}"), **kwargs
            )
            assert isinstance(recorder.calls[1], SendDocument)
            assert (recorder.calls[1].chat_id, recorder.calls[1].document) == (
                99,
                "tg-file-id",
            )
            await dp.feed_update(bot, private_update(ADMIN, "/automatic off"), **kwargs)
            assert (await repo.get_setting(BotSetting)).auto_post is False
    finally:
        await db.engine.dispose()


async def test_external_registration_and_redirect_are_reused_after_definite_rejection(
    repo, config
):
    from dataclasses import replace

    import httpx
    from aiogram.exceptions import TelegramForbiddenError

    from services.file_store import ApiStore
    from services.shortener import Shortener

    await repo.set_destination("hollywood", DESTINATION)
    await repo.change(
        ShortenerSetting,
        data=DEFAULTS
        | {
            "enabled": True,
            "api": "https://short-api.example/create",
            "website": "https://go.example",
        },
    )
    row = await repo.ingest(media())
    calls = []
    original = "https://t.me/ExternalStoreBot?start=abc"
    direct = "https://cdn.example/download/abc"
    short_url = "https://go.example/abc"

    def request(req):
        calls.append(req.url.host)
        if req.url.host == "store.example":
            return httpx.Response(200, json={"url": original, "direct_url": direct})
        if req.url.host == "short-api.example":
            return httpx.Response(200, json={"short_url": short_url})
        return httpx.Response(302, headers={"Location": original})

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        store = ApiStore(
            replace(
                config,
                store_username="ExternalStoreBot",
                store_api="https://store.example/new",
                direct_hosts=frozenset({"cdn.example"}),
            ),
            client,
        )
        shortener = Shortener(
            client, "", frozenset({"short-api.example"}), frozenset({"go.example"})
        )
        pipe = dependencies(repo, store=store, shortener=shortener)
        pipe.poster.publish.side_effect = TelegramForbiddenError(
            SendMessage(chat_id=DESTINATION, text="t"), "Forbidden"
        )
        await pipe.process(await repo.claim())
        assert (await repo.get_file(row)).state == "failed"
        await repo.transition(row, "failed", "queued", "Try once more.", attempts=0)
        pipe.poster.publish.side_effect = None
        await pipe.process(await repo.claim())
        assert (await repo.get_file(row)).state == "posted"
        assert pipe.poster.publish.await_args.args[-1] == short_url
        assert (await repo.link(row)).direct == direct
        assert calls == ["store.example", "short-api.example", "go.example"]


async def test_rate_limit_requeues_without_marking_uncertain(repo):
    from time import time

    from aiogram.exceptions import TelegramRetryAfter

    await repo.set_destination("hollywood", DESTINATION)
    row = await repo.ingest(media())
    pipe = dependencies(repo)
    pipe.poster.publish.side_effect = TelegramRetryAfter(
        SendMessage(chat_id=DESTINATION, text="test"),
        "rate limited",
        retry_after=30,
    )
    await pipe.process(await repo.claim())
    file = await repo.get_file(row)
    assert file.state == "queued" and file.next_run > time() + 25
    assert await repo.claim() is None
