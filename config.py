import os
from dataclasses import dataclass, field

from dotenv import load_dotenv
from sqlalchemy.engine import make_url

from utils.validators import JSON_PATH, USERNAME, channel_id, host


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name, str(default)).strip().lower()
    if value not in {"true", "false", "yes", "no", "1", "0", "on", "off"}:
        raise ValueError(f"{name} must be true or false.")
    return value in {"true", "yes", "1", "on"}


def database_url(raw: str) -> str:
    for prefix in ("postgres://", "postgresql://"):
        if raw.startswith(prefix):
            raw = raw.replace(prefix, "postgresql+asyncpg://", 1)
    if raw.startswith("sqlite://"):
        raw = raw.replace("sqlite://", "sqlite+aiosqlite://", 1)
    if make_url(raw).drivername not in {"postgresql+asyncpg", "sqlite+aiosqlite"}:
        raise ValueError(
            "DATABASE_URL must use PostgreSQL/asyncpg or SQLite/aiosqlite."
        )
    return raw


@dataclass(frozen=True)
class Config:
    token: str = field(repr=False)
    admin_ids: frozenset[int]
    database: str = field(repr=False)
    tmdb_key: str = field(repr=False)
    source: int | None = None
    auto_post: bool = True
    workers: int = 2
    store_mode: str = "internal"
    store_username: str = ""
    store_api: str = field(default="", repr=False)
    store_key: str = field(default="", repr=False)
    store_path: str = "url"
    store_direct_path: str = "direct_url"
    store_payload: str = "{message_id}"
    shortener_enabled: bool = False
    shortener_api: str = field(default="", repr=False)
    shortener_site: str = ""
    shortener_key: str = field(default="", repr=False)
    shortener_hosts: frozenset[str] = frozenset()
    shortener_sites: frozenset[str] = frozenset()
    direct_hosts: frozenset[str] = frozenset()
    redis_url: str = field(default="", repr=False)

    @classmethod
    def load(cls):
        load_dotenv()
        token = os.getenv("BOT_TOKEN", "").strip()
        tmdb_key = os.getenv("TMDB_API_KEY", "").strip()
        admins = frozenset(
            int(value)
            for value in os.getenv("ADMIN_IDS", "").split(",")
            if value.strip()
        )
        if not token or not tmdb_key or not admins or min(admins) <= 0:
            raise ValueError(
                "Set BOT_TOKEN, TMDB_API_KEY and at least one positive ADMIN_IDS value."
            )
        mode = os.getenv("FILE_STORE_MODE", "internal").strip().lower()
        username = os.getenv("FILE_STORE_BOT_USERNAME", "").strip().lstrip("@")
        store_api = os.getenv("FILE_STORE_API_URL", "").strip()
        store_key = os.getenv("FILE_STORE_API_KEY", "").strip()
        if mode not in {"internal", "api", "deep_link"}:
            raise ValueError("FILE_STORE_MODE must be internal, api or deep_link.")
        if mode != "internal" and not USERNAME.fullmatch(username):
            raise ValueError("Set a valid FILE_STORE_BOT_USERNAME.")
        if mode == "api":
            host(store_api)
            if not store_key:
                raise ValueError(
                    "Set FILE_STORE_API_KEY for the registration endpoint."
                )
        short_api = os.getenv("SHORTENER_API_URL", "").strip()
        short_site = os.getenv("SHORTENER_WEBSITE_URL", "").strip()
        for url in (short_api, short_site):
            if url:
                host(url)
        enabled = env_bool("SHORTENER_ENABLED")
        if enabled and not (short_api and short_site):
            raise ValueError(
                "Set SHORTENER_API_URL and SHORTENER_WEBSITE_URL before enabling shortening."
            )
        api_hosts = {
            name.strip().lower()
            for name in os.getenv("SHORTENER_ALLOWED_API_HOSTS", "").split(",")
            if name.strip()
        }
        if short_api:
            api_hosts.add(host(short_api))
        website_hosts = {
            name.strip().lower()
            for name in os.getenv("SHORTENER_ALLOWED_WEBSITE_HOSTS", "").split(",")
            if name.strip()
        }
        if short_site:
            website_hosts.add(host(short_site))
        store_path = os.getenv("FILE_STORE_RESPONSE_PATH", "url")
        direct_path = os.getenv("FILE_STORE_DIRECT_RESPONSE_PATH", "direct_url")
        if not all(JSON_PATH.fullmatch(path) for path in (store_path, direct_path)):
            raise ValueError("Use dot-separated JSON paths for File Store API fields.")
        source = os.getenv("SOURCE_CHANNEL_ID", "").strip()
        workers = int(os.getenv("WORKER_COUNT", "2"))
        if not 1 <= workers <= 20:
            raise ValueError("WORKER_COUNT must be between 1 and 20.")
        return cls(
            token=token,
            admin_ids=admins,
            tmdb_key=tmdb_key,
            database=database_url(
                os.getenv("DATABASE_URL", "").strip() or "sqlite+aiosqlite:///arya.db"
            ),
            source=channel_id(source) if source else None,
            auto_post=env_bool("AUTO_POST", True),
            workers=workers,
            store_mode=mode,
            store_username=username,
            store_api=store_api,
            store_key=store_key,
            store_path=store_path,
            store_direct_path=direct_path,
            store_payload=os.getenv("FILE_STORE_START_TEMPLATE", "{message_id}"),
            shortener_enabled=enabled,
            shortener_api=short_api,
            shortener_site=short_site,
            shortener_key=os.getenv("SHORTENER_API_KEY", ""),
            shortener_hosts=frozenset(api_hosts),
            shortener_sites=frozenset(website_hosts),
            direct_hosts=frozenset(
                name.strip().lower()
                for name in os.getenv("FILE_STORE_DIRECT_HOSTS", "").split(",")
                if name.strip()
            ),
            redis_url=os.getenv("REDIS_URL", ""),
        )
