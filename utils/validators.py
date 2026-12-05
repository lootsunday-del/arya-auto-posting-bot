import re
from urllib.parse import parse_qs, urlsplit

CHANNEL_ID = re.compile(r"-100[0-9]{4,13}")
USERNAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{4,31}")
START_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,64}")
JSON_PATH = re.compile(r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*")
HEADER = re.compile(r"[A-Za-z0-9-]{1,64}")


def channel_id(value: str) -> int:
    if not CHANNEL_ID.fullmatch(value):
        raise ValueError("Use a numeric Telegram channel ID beginning with -100.")
    return int(value)


def https_url(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ValueError("Expected an HTTPS URL.")
    if any(char.isspace() or ord(char) < 32 or char == "\\" for char in value):
        raise ValueError("Invalid characters in URL.")
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.fragment
        or url.port not in (None, 443)
    ):
        raise ValueError(
            "Use an HTTPS URL without credentials, a fragment or a custom port."
        )
    return value


def host(value: str) -> str:
    return urlsplit(https_url(value)).hostname.lower()


def telegram_deep_link(value: str, username: str) -> str:
    url = urlsplit(https_url(value))
    params = parse_qs(url.query, keep_blank_values=True)
    if (
        url.netloc.lower() != "t.me"
        or url.path.lower() != f"/{username.lower()}"
        or set(params) != {"start"}
        or len(params["start"]) != 1
        or not START_TOKEN.fullmatch(params["start"][0])
    ):
        raise ValueError(
            "Expected a valid start link for the configured File Store Bot."
        )
    return value


def json_value(data: object, path: str) -> object:
    for part in path.split("."):
        if isinstance(data, list):
            data = data[int(part)]
        else:
            data = data[part]
    return data


def telegram_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def clip(value: str, limit: int) -> str:
    if telegram_length(value) <= limit:
        return value
    return (
        value.encode("utf-16-le")[: (limit - 1) * 2]
        .decode("utf-16-le", errors="ignore")
        .rstrip()
        + "…"
    )
