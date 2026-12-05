import hashlib
import secrets
from dataclasses import dataclass
from string import Formatter
from typing import Protocol

import httpx

from config import Config
from utils.validators import START_TOKEN, host, json_value, telegram_deep_link


class StoreError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class StoreLink:
    original: str
    direct: str | None = None
    token: str | None = None


class FileStore(Protocol):
    provider: str

    async def register(self, file) -> StoreLink: ...


class InternalStore:
    def __init__(self, username: str):
        self.username = username
        self.provider = (
            f"internal:{hashlib.sha256(username.lower().encode()).hexdigest()[:20]}"
        )

    async def register(self, file) -> StoreLink:
        token = "f_" + secrets.token_urlsafe(24)
        return StoreLink(f"https://t.me/{self.username}?start={token}", token=token)


class DeepLinkStore:
    def __init__(self, config: Config):
        self.username = config.store_username
        self.template = config.store_payload
        signature = f"{self.username.lower()}:{self.template}"
        self.provider = f"deep:{hashlib.sha256(signature.encode()).hexdigest()[:20]}"
        values = {"chat_id": -10012345, "message_id": 1}
        for _, field, spec, conversion in Formatter().parse(self.template):
            if field is not None and (field not in values or spec or conversion):
                raise ValueError(
                    "File Store start template supports {chat_id} and {message_id}."
                )
        if not START_TOKEN.fullmatch(self.template.format_map(values)):
            raise ValueError(
                "File Store start template must generate a valid Telegram payload."
            )
        if "{message_id}" not in self.template:
            raise ValueError("Include {message_id} in the File Store start template.")

    async def register(self, file) -> StoreLink:
        token = self.template.format(
            chat_id=file.source_chat_id, message_id=file.source_message_id
        )
        url = f"https://t.me/{self.username}?start={token}"
        return StoreLink(telegram_deep_link(url, self.username))


class ApiStore:
    def __init__(self, config: Config, client: httpx.AsyncClient):
        self.config = config
        self.client = client
        signature = f"{config.store_username.lower()}:{config.store_api}"
        self.provider = f"api:{hashlib.sha256(signature.encode()).hexdigest()[:20]}"

    async def register(self, file) -> StoreLink:
        idempotency_key = hashlib.sha256(
            f"{self.config.store_username.lower()}:{file.unique_id}".encode()
        ).hexdigest()
        try:
            response = await self.client.post(
                self.config.store_api,
                headers={
                    "Authorization": f"Bearer {self.config.store_key}",
                    "Idempotency-Key": idempotency_key,
                },
                json={
                    "source_chat_id": file.source_chat_id,
                    "source_message_id": file.source_message_id,
                    "file_unique_id": file.unique_id,
                    "file_name": file.file_name,
                    "file_size": file.file_size,
                    "mime_type": file.mime_type,
                    "media_type": file.telegram_type,
                },
            )
            response.raise_for_status()
            payload = response.json()
            original = telegram_deep_link(
                json_value(payload, self.config.store_path), self.config.store_username
            )
            try:
                direct = json_value(payload, self.config.store_direct_path)
                direct_host = host(direct) if direct else None
                direct = (
                    direct
                    if direct_host != "api.telegram.org"
                    and direct_host in self.config.direct_hosts
                    else None
                )
            except (KeyError, IndexError, TypeError, ValueError):
                direct = None
            return StoreLink(original, direct)
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            raise StoreError(
                f"File Store API returned HTTP {status}.",
                status in {408, 429} or status >= 500,
            ) from None
        except httpx.RequestError:
            raise StoreError(
                "File Store registration request timed out or failed.", True
            ) from None
        except (ValueError, TypeError, KeyError, IndexError):
            raise StoreError(
                "File Store response did not contain a valid deep link."
            ) from None


def build_store(config: Config, username: str, client: httpx.AsyncClient) -> FileStore:
    if config.store_mode == "api":
        return ApiStore(config, client)
    if config.store_mode == "deep_link":
        return DeepLinkStore(config)
    return InternalStore(username)
