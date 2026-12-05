import json
from pathlib import Path
from string import Formatter

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from services.category_router import CATEGORIES, LANGUAGES
from utils.validators import clip, telegram_length

DEFAULT_FILE = Path(__file__).resolve().parent.parent / "templates" / "default.json"
FIELDS = {
    "title",
    "year",
    "language",
    "genre",
    "category",
    "season",
    "episode",
    "overview",
    "tmdb_id",
    "imdb_id",
    "file_name",
    "file_size",
    "file_format",
}
BUTTON_KINDS = {"download", "direct", "original"}


def default_template() -> dict:
    return json.loads(DEFAULT_FILE.read_text(encoding="utf-8"))


def validate_template(data: dict) -> dict:
    if not isinstance(data, dict) or set(data) != {"caption", "images", "buttons"}:
        raise ValueError("Include caption, images and buttons.")
    caption = data["caption"]
    if (
        not isinstance(caption, str)
        or not 1 <= telegram_length(caption) <= 3500
        or not caption.strip()
    ):
        raise ValueError("Caption must contain between 1 and 3500 characters.")
    for _, field, spec, conversion in Formatter().parse(caption):
        if field is not None and (field not in FIELDS or spec or conversion):
            raise ValueError("Use plain placeholders from /template, such as {title}.")
    if data["images"] not in ("auto", "poster", "off"):
        raise ValueError("Images must be auto, poster or off.")
    buttons = data["buttons"]
    if not isinstance(buttons, list) or not 1 <= len(buttons) <= 3:
        raise ValueError("Configure one to three buttons.")
    seen = set()
    for button in buttons:
        if not isinstance(button, dict) or set(button) != {"kind", "text"}:
            raise ValueError("Each button needs kind and text.")
        kind, label = button["kind"], button["text"]
        if not isinstance(kind, str) or kind not in BUTTON_KINDS or kind in seen:
            raise ValueError("Use each supported button kind at most once.")
        if (
            not isinstance(label, str)
            or not label.strip()
            or telegram_length(label) > 64
        ):
            raise ValueError("Button text must be between 1 and 64 characters.")
        seen.add(kind)
    if "download" not in seen:
        raise ValueError("Include a download button.")
    return data


def render(data: dict, file, metadata, category: str, limit: int) -> str:
    language = metadata.original_language if metadata else ""
    values = {
        "title": clip(
            metadata.title
            if metadata
            else file.parsed_title or file.file_name or "File",
            250,
        ),
        "year": (metadata.year if metadata else file.parsed_year),
        "language": LANGUAGES.get(language, language),
        "genre": ", ".join(metadata.genres) if metadata else "",
        "category": CATEGORIES[category],
        "season": file.season,
        "episode": file.episode,
        "overview": clip(metadata.overview, 2500) if metadata else "",
        "tmdb_id": metadata.tmdb_id if metadata else None,
        "imdb_id": metadata.imdb_id if metadata else None,
        "file_name": clip(file.file_name, 250),
        "file_size": f"{file.file_size / 1048576:.2f} MiB"
        if file.file_size is not None
        else "",
        "file_format": (file.file_format or "").upper(),
    }
    values = {
        key: "—" if value in (None, "") else value for key, value in values.items()
    }
    return clip(data["caption"].format_map(values).strip(), limit)


def build_buttons(
    data: dict, original: str, download: str, direct: str | None
) -> InlineKeyboardMarkup:
    urls = {"original": original, "download": download, "direct": direct}
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=button["text"], url=urls[button["kind"]])]
            for button in data["buttons"]
            if urls[button["kind"]]
        ]
    )
