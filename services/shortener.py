import hashlib
import json
from urllib.parse import urljoin

import httpx

from utils.validators import HEADER, JSON_PATH, host, https_url, json_value

DEFAULTS = {
    "enabled": False,
    "api": "",
    "website": "",
    "method": "POST",
    "encoding": "json",
    "url_field": "url",
    "response_path": "short_url",
    "key_header": "Authorization",
}
BLOCKED_HEADERS = {
    "host",
    "cookie",
    "content-length",
    "content-type",
    "transfer-encoding",
    "connection",
    "x-forwarded-for",
    "x-forwarded-host",
    "proxy-authorization",
}
REDIRECT = {301, 302, 303, 307, 308}


def validate(
    settings: dict, allowed_api_hosts: frozenset[str], allowed_websites: frozenset[str]
) -> dict:
    if (
        not isinstance(settings, dict)
        or set(settings) != set(DEFAULTS)
        or type(settings["enabled"]) is not bool
    ):
        raise ValueError(
            "Shortener settings must include the documented fields and a boolean enabled value."
        )
    if not all(
        isinstance(value, str) for key, value in settings.items() if key != "enabled"
    ):
        raise ValueError("Shortener fields other than enabled must be text.")
    if settings["api"] and host(settings["api"]) not in allowed_api_hosts:
        raise ValueError("Allow the API hostname in SHORTENER_ALLOWED_API_HOSTS first.")
    if settings["website"] and host(settings["website"]) not in allowed_websites:
        raise ValueError(
            "Allow the redirect hostname in SHORTENER_ALLOWED_WEBSITE_HOSTS first."
        )
    if settings["enabled"] and not (settings["api"] and settings["website"]):
        raise ValueError("Configure the website and API URL first.")
    if settings["method"] not in {"POST", "GET"} or settings["encoding"] not in {
        "json",
        "form",
    }:
        raise ValueError("Use POST or GET and json or form encoding.")
    if not HEADER.fullmatch(settings["url_field"]) or not JSON_PATH.fullmatch(
        settings["response_path"]
    ):
        raise ValueError("Set a valid URL field and dot-separated response path.")
    if (
        not HEADER.fullmatch(settings["key_header"])
        or settings["key_header"].lower() in BLOCKED_HEADERS
    ):
        raise ValueError("Set a valid header for the API key.")
    return settings


def profile(settings: dict) -> str:
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


class ShortenerError(Exception):
    pass


class Shortener:
    def __init__(
        self,
        client: httpx.AsyncClient,
        key: str,
        allowed_api_hosts: frozenset[str],
        allowed_websites: frozenset[str],
    ):
        self.client = client
        self.key = key
        self.allowed_api_hosts = allowed_api_hosts
        self.allowed_websites = allowed_websites

    async def create(self, original: str, settings: dict) -> str:
        try:
            validate(settings, self.allowed_api_hosts, self.allowed_websites)
            headers = {}
            if self.key:
                name = settings["key_header"]
                headers[name] = (
                    f"Bearer {self.key}"
                    if name.lower() == "authorization"
                    else self.key
                )
            field = {settings["url_field"]: original}
            parameter = (
                "params"
                if settings["method"] == "GET"
                else "json"
                if settings["encoding"] == "json"
                else "data"
            )
            response = await self.client.request(
                settings["method"],
                settings["api"],
                headers=headers,
                **{parameter: field},
            )
            response.raise_for_status()
            short = json_value(response.json(), settings["response_path"])
            website_host = host(settings["website"])
            if host(short) != website_host:
                raise ValueError("Unexpected short-link host.")
            await self.verify_redirect(short, original, website_host)
            return short
        except httpx.HTTPStatusError as error:
            raise ShortenerError(
                f"Shortener returned HTTP {error.response.status_code}."
            ) from None
        except (httpx.RequestError, KeyError, TypeError, IndexError, ValueError):
            raise ShortenerError(
                "Shortener request, response or redirect validation failed."
            ) from None

    async def verify_redirect(self, short: str, original: str, website_host: str):
        current = short
        for _ in range(4):
            async with self.client.stream(
                "GET", current, follow_redirects=False
            ) as response:
                location = response.headers.get("location")
                if response.status_code not in REDIRECT or not location:
                    raise ValueError("Short URL did not redirect.")
                target = https_url(urljoin(current, location))
            if target == original:
                return
            if host(target) != website_host:
                break
            current = target
        raise ValueError("Short URL redirects to a different destination.")
