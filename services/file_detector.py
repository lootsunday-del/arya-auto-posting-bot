from aiogram.types import Message

from services.filename_parser import file_extension
from utils.validators import clip

MIME_EXTENSIONS = {
    "video/mp4": "mp4",
    "video/x-matroska": "mkv",
    "video/webm": "webm",
    "video/x-msvideo": "avi",
    "video/quicktime": "mov",
    "application/pdf": "pdf",
    "application/zip": "zip",
    "audio/mpeg": "mp3",
}


def extract_file(message: Message) -> dict | None:
    for kind in ("document", "video", "audio", "animation", "voice", "video_note"):
        media = getattr(message, kind)
        if media is not None:
            break
    else:
        return None
    name = getattr(media, "file_name", None) or ""
    mime = getattr(media, "mime_type", None)
    hint = (message.caption or "").strip().splitlines()[:1]
    return {
        "unique_id": media.file_unique_id,
        "file_id": media.file_id,
        "file_name": clip(name, 500),
        "display_hint": clip(hint[0], 300) if hint else "",
        "file_size": media.file_size,
        "mime_type": mime,
        "file_format": file_extension(name) or MIME_EXTENSIONS.get(mime),
        "telegram_type": kind,
        "source_chat_id": message.chat.id,
        "source_message_id": message.message_id,
    }
