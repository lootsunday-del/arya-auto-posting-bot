import asyncio
import json
import logging
import re
import unicodedata
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher

import httpx
from redis.exceptions import RedisError

from services.filename_parser import ParsedName

LOG = logging.getLogger(__name__)
API = "https://api.themoviedb.org/3"
IMAGE_CDN = "https://image.tmdb.org/t/p"


class TMDBError(Exception):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class Candidate:
    kind: str
    tmdb_id: int
    title: str
    year: int | None
    score: float


@dataclass(frozen=True)
class Metadata:
    kind: str
    tmdb_id: int
    title: str
    year: int | None
    original_language: str
    countries: list[str]
    genres: list[str]
    overview: str
    imdb_id: str | None
    backdrop_path: str | None
    poster_path: str | None

    def model_values(self):
        values = asdict(self)
        del values["kind"]
        return values


def normalized(title: str) -> str:
    title = unicodedata.normalize("NFKC", title.casefold())
    return "".join(
        char
        for char in title
        if char.isalnum() or unicodedata.category(char).startswith("M")
    )


def date_year(value: str | None) -> int | None:
    return int(value[:4]) if value and re.match(r"^\d{4}-", value) else None


def rank_matches(parsed: ParsedName, rows: list[tuple[str, dict]]) -> list[Candidate]:
    query = normalized(parsed.title)
    if not query:
        return []
    candidates = {}
    for kind, item in rows:
        title = item.get("name") if kind == "tv" else item.get("title")
        original = (
            item.get("original_name") if kind == "tv" else item.get("original_title")
        )
        if not title or not isinstance(item.get("id"), int) or item["id"] <= 0:
            continue
        year = date_year(
            item.get("first_air_date") if kind == "tv" else item.get("release_date")
        )
        score = max(
            SequenceMatcher(None, query, normalized(value), autojunk=False).ratio()
            for value in (title, original)
            if value
        )
        if parsed.year and year != parsed.year:
            score *= 0.80 if not year or abs(year - parsed.year) == 1 else 0.60
        candidate = Candidate(kind, item["id"], title, year, round(score, 3))
        candidates[kind, item["id"]] = candidate
    return sorted(candidates.values(), key=lambda candidate: -candidate.score)[:8]


def confident(parsed: ParsedName, candidates: list[Candidate]) -> bool:
    if not candidates or len(normalized(parsed.title)) < 2 or parsed.multi_episode:
        return False
    best = candidates[0]
    threshold = 0.96 if parsed.year else 1.0
    return best.score >= threshold and (
        len(candidates) == 1 or best.score - candidates[1].score >= 0.08
    )


def image_url(path: str | None, size: str) -> str | None:
    if path and re.fullmatch(
        r"/[A-Za-z0-9_.-]+\.(?:jpg|jpeg|png|webp)", path, re.IGNORECASE
    ):
        return f"{IMAGE_CDN}/{size}{path}"
    return None


class TMDB:
    def __init__(self, client: httpx.AsyncClient, key: str, cache=None):
        self.client = client
        self.key = key
        self.cache = cache

    async def _get(self, path: str, **params) -> dict:
        cache_key = f"arya:tmdb:v1:{path}:{json.dumps(params, sort_keys=True)}"
        if self.cache is not None:
            try:
                cached = await self.cache.get(cache_key)
                if cached:
                    return json.loads(cached)
            except (RedisError, ValueError):
                LOG.warning("TMDB cache read failed")
        headers = {}
        if re.fullmatch(r"[a-fA-F0-9]{32}", self.key):
            params["api_key"] = self.key
        else:
            headers["Authorization"] = f"Bearer {self.key}"
        try:
            response = await self.client.get(
                f"{API}{path}", params=params, headers=headers
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise TypeError("Expected object.")
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            raise TMDBError(
                f"TMDB returned HTTP {status}.", status in {408, 429} or status >= 500
            ) from None
        except (httpx.RequestError, TypeError, ValueError):
            raise TMDBError(
                "TMDB could not be reached or returned invalid JSON."
            ) from None
        if self.cache is not None:
            try:
                await self.cache.set(cache_key, json.dumps(payload), ex=3600)
            except RedisError:
                LOG.warning("TMDB cache write failed")
        return payload

    async def search(self, parsed: ParsedName) -> list[Candidate]:
        kinds = (
            ("tv",)
            if parsed.season is not None or parsed.episode is not None
            else ("movie", "tv")
        )
        responses = await asyncio.gather(
            *(
                self._get(f"/search/{kind}", query=parsed.title, include_adult="false")
                for kind in kinds
            )
        )
        return rank_matches(
            parsed,
            [
                (kind, item)
                for kind, response in zip(kinds, responses)
                for item in response.get("results", [])
            ],
        )

    async def details(self, kind: str, tmdb_id: int) -> Metadata:
        data = await self._get(f"/{kind}/{tmdb_id}", append_to_response="external_ids")
        is_tv = kind == "tv"
        countries = data.get("origin_country") or [
            item["iso_3166_1"] for item in data.get("production_countries", [])
        ]
        return Metadata(
            kind,
            tmdb_id,
            data.get("name" if is_tv else "title") or "Untitled",
            date_year(data.get("first_air_date" if is_tv else "release_date")),
            data.get("original_language") or "",
            countries,
            [genre["name"] for genre in data.get("genres", [])],
            data.get("overview") or "",
            data.get("imdb_id") or (data.get("external_ids") or {}).get("imdb_id"),
            data.get("backdrop_path"),
            data.get("poster_path"),
        )
