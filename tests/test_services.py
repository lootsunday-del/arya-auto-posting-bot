from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import SendPhoto
from conftest import media

from services.category_router import classify, destination
from services.file_store import ApiStore, DeepLinkStore, InternalStore, StoreError
from services.filename_parser import ParsedName, parse_filename
from services.post_template import default_template, render, validate_template
from services.poster import Poster
from services.shortener import DEFAULTS, Shortener, ShortenerError
from services.tmdb_service import TMDB, Metadata, TMDBError, confident
from utils.validators import telegram_length


@pytest.mark.parametrize(
    ("name", "parsed"),
    [
        ("RRR.2022.1080p.WEB-DL.mkv", ParsedName("RRR", 2022)),
        ("Show.S02E09.720p.mp4", ParsedName("Show", season=2, episode=9)),
        (
            "Show.S02E09E10.mkv",
            ParsedName("Show", season=2, episode=9, multi_episode=True),
        ),
        (
            "Show.S00E01-03.mp4",
            ParsedName("Show", season=0, episode=1, multi_episode=True),
        ),
        ("Some_Show_2x15_1080p.avi", ParsedName("Some Show", season=2, episode=15)),
        (
            "[Fansubs] Anime Title - 03v2 [1080p].mkv",
            ParsedName("Anime Title", episode=3),
        ),
        (
            "2001.A.Space.Odyssey.1968.BluRay.mp4",
            ParsedName("2001 A Space Odyssey", 1968),
        ),
        ("గేమ్ చేంజర్ (2025).zip", ParsedName("గేమ్ చేంజర్", 2025)),
        ("[site] 1080p.mkv", ParsedName("")),
        ("1.2.3.pdf", ParsedName("1 2 3")),
    ],
)
def test_filename_parser(name, parsed):
    assert parse_filename(name) == parsed


async def test_tmdb_ranking_and_details():
    def request(req):
        assert req.headers["authorization"] == "Bearer read-token"
        path = req.url.path
        if path.endswith("/search/movie"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"id": 3, "title": "Dune", "release_date": "1984-12-14"},
                        {"id": 4, "title": "Dune", "release_date": "2021-10-22"},
                    ]
                },
            )
        if path.endswith("/search/tv"):
            return httpx.Response(200, json={"results": []})
        assert req.url.params["append_to_response"] == "external_ids"
        return httpx.Response(
            200,
            json={
                "id": 4,
                "title": "Dune",
                "release_date": "2021-10-22",
                "original_language": "en",
                "external_ids": {"imdb_id": "tt123"},
                "genres": [{"name": "Science Fiction"}],
                "production_countries": [{"iso_3166_1": "US"}],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        tmdb = TMDB(client, "read-token")
        current = ParsedName("Dune", 2021)
        matches = await tmdb.search(current)
        assert confident(current, matches) and matches[0].tmdb_id == 4
        no_year = ParsedName("Dune")
        assert not confident(no_year, await tmdb.search(no_year))
        entry = await tmdb.details("movie", 4)
        assert (entry.year, entry.imdb_id, entry.countries, entry.genres) == (
            2021,
            "tt123",
            ["US"],
            ["Science Fiction"],
        )


async def test_tmdb_retryable_failure():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(429))
    ) as client:
        with pytest.raises(TMDBError, match="429") as raised:
            await TMDB(client, "key").details("tv", 3)
    assert raised.value.retryable


@pytest.mark.parametrize(
    ("kind", "language", "countries", "genres", "category"),
    [
        ("movie", "te", ["IN"], ["Drama"], "telugu"),
        ("movie", "ta", ["IN"], ["Drama"], "tamil"),
        ("movie", "hi", ["IN"], [], "hindi"),
        ("movie", "ml", ["IN"], [], "indian"),
        ("movie", "en", ["US"], [], "hollywood"),
        ("movie", "ko", ["KR"], [], "other"),
        ("tv", "te", ["IN"], [], "series"),
        ("tv", "ja", ["JP"], ["Animation"], "anime"),
        ("movie", "en", ["US"], ["Animation"], "cartoons"),
    ],
)
def test_classification(kind, language, countries, genres, category):
    assert classify(kind, language, countries, genres) == category


def test_routing_fallback_respects_category_switch():
    routes = {
        "telugu": SimpleNamespace(chat_id=None, enabled=True),
        "indian": SimpleNamespace(chat_id=-1009876, enabled=True),
    }
    assert destination("telugu", routes) == (-1009876, "")
    routes["telugu"].enabled = False
    assert destination("telugu", routes)[0] is None


async def test_api_store_registers_source_reference_and_validates_download(config):
    params = replace(
        config,
        store_username="AryaStoreBot",
        store_api="https://store.example/register",
        store_key="secret",
        store_path="result.link",
        store_direct_path="result.direct",
        direct_hosts=frozenset({"cdn.example"}),
    )
    file = SimpleNamespace(**media())
    keys = []
    calls = 0

    def request(req):
        nonlocal calls
        import json

        calls += 1
        keys.append(req.headers["Idempotency-Key"])
        data = json.loads(req.content)
        assert data["source_message_id"] == 10
        assert data["source_chat_id"] == file.source_chat_id
        assert "file_id" not in data
        assert req.headers["Authorization"] == "Bearer secret"
        url = (
            "https://t.me/AryaStoreBot?start=registry_key"
            if calls <= 2
            else "https://t.me/AnotherBot?start=x"
        )
        return httpx.Response(
            200, json={"result": {"link": url, "direct": "https://cdn.example/file"}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        adapter = ApiStore(params, client)
        assert (await adapter.register(file)).direct == "https://cdn.example/file"
        assert (await adapter.register(file)).original.endswith("start=registry_key")
        with pytest.raises(StoreError, match="valid deep link"):
            await adapter.register(file)
    assert len(set(keys)) == 1


async def test_deep_link_and_internal_store(config):
    adapter = DeepLinkStore(
        replace(
            config,
            store_username="AryaStoreBot",
            store_payload="file_{chat_id}_{message_id}",
        )
    )
    reference = SimpleNamespace(**media())
    assert (await adapter.register(reference)).original.endswith(
        f"start=file_{reference.source_chat_id}_10"
    )
    original = await InternalStore("AryaBot").register(reference)
    assert original.original.endswith(original.token) and original.token.startswith(
        "f_"
    )
    with pytest.raises(ValueError):
        DeepLinkStore(replace(config, store_payload="constant"))


@pytest.mark.parametrize(
    "destination_url", ["https://t.me/AryaBot?start=f_test", "https://other.example/a"]
)
async def test_shortener_checks_redirect_and_keeps_key_at_api(destination_url):
    original = "https://t.me/AryaBot?start=f_test"

    def respond(req):
        assert req.url.host != "t.me"
        if req.url.host == "api.example":
            assert req.headers["X-API-Key"] == "key"
            return httpx.Response(
                200, json={"data": {"short": "https://go.example/aa"}}
            )
        assert "X-API-Key" not in req.headers
        return httpx.Response(302, headers={"Location": destination_url})

    data = DEFAULTS | {
        "enabled": True,
        "api": "https://api.example/short",
        "website": "https://go.example/",
        "response_path": "data.short",
        "key_header": "X-API-Key",
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        shortener = Shortener(
            client, "key", frozenset({"api.example"}), frozenset({"go.example"})
        )
        if original == destination_url:
            assert await shortener.create(original, data) == "https://go.example/aa"
        else:
            with pytest.raises(ShortenerError):
                await shortener.create(original, data)
        with pytest.raises(ShortenerError):
            await shortener.create(
                original, data | {"website": "https://unapproved.example"}
            )


def make_metadata(backdrop="/landscape.jpg", poster="/portrait.jpg"):
    return Metadata(
        "movie",
        42,
        "Example Film",
        2024,
        "en",
        ["US"],
        ["Drama"],
        "Overview",
        "tt42",
        backdrop,
        poster,
    )


def temp_file():
    return SimpleNamespace(
        **media(),
        parsed_title="Example Film",
        parsed_year=2024,
        season=None,
        episode=None,
    )


def test_template_rejects_attribute_access_and_applies_utf16_limit():
    data = default_template()
    with pytest.raises(ValueError):
        validate_template(data | {"caption": "{title.__class__}"})
    with pytest.raises(ValueError):
        validate_template(data | {"caption": "{overview:999999999}"})
    output = render(
        validate_template(data | {"caption": "🍿" * 600 + " {title}"}),
        temp_file(),
        make_metadata(),
        "hollywood",
        1024,
    )
    assert telegram_length(output) <= 1024 and output.endswith("…")


async def test_poster_uses_poster_fallback_and_order():
    text = default_template()
    text["buttons"].reverse()
    file, metadata = temp_file(), make_metadata()
    link = SimpleNamespace(
        original="https://t.me/AryaStoreBot?start=x", direct="https://cdn.example/file"
    )
    bot = SimpleNamespace(
        send_photo=AsyncMock(
            side_effect=[
                TelegramBadRequest(
                    SendPhoto(chat_id=-1001234, photo="bad"),
                    "failed to get HTTP URL content",
                ),
                SimpleNamespace(message_id=90),
            ]
        ),
        send_message=AsyncMock(),
    )
    message = await Poster(bot).publish(
        -1001234, file, metadata, "hollywood", text, link, link.original
    )
    calls = bot.send_photo.await_args_list
    assert message.message_id == 90 and calls[0].args[1].endswith("landscape.jpg")
    assert calls[1].args[1].endswith("portrait.jpg")
    assert calls[1].kwargs["reply_markup"].inline_keyboard[0][0].url == link.direct
    bot.send_message.assert_not_awaited()


async def test_poster_only_falls_back_after_definitive_image_rejection():
    file, metadata = temp_file(), make_metadata()
    link = SimpleNamespace(original="https://t.me/AryaStoreBot?start=x", direct=None)
    photo = SendPhoto(chat_id=-1001234, photo="bad")
    bot = SimpleNamespace(
        send_photo=AsyncMock(side_effect=TelegramNetworkError(photo, "timeout")),
        send_message=AsyncMock(),
    )
    with pytest.raises(TelegramNetworkError):
        await Poster(bot).publish(
            -1001234,
            file,
            metadata,
            "hollywood",
            default_template(),
            link,
            link.original,
        )
    bot.send_photo.assert_awaited_once()
    bot.send_message.assert_not_awaited()
    result = await Poster(bot).publish(
        -1001234,
        file,
        make_metadata(None, None),
        "hollywood",
        default_template(),
        link,
        link.original,
    )
    assert result is bot.send_message.return_value
    assert len(bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard) == 1
