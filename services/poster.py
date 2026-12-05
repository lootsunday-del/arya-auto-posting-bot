from aiogram.exceptions import TelegramBadRequest

from services.post_template import build_buttons, render
from services.tmdb_service import image_url

IMAGE_REJECTIONS = (
    "failed to get http url content",
    "wrong file identifier/http url specified",
    "wrong type of the web page content",
    "image_process_failed",
    "photo_invalid_dimensions",
    "webpage_curl_failed",
    "webpage_media_empty",
    "file is too big",
)


class Poster:
    def __init__(self, bot):
        self.bot = bot

    async def publish(
        self, chat_id, file, metadata, category, template, link, download
    ):
        buttons = build_buttons(template, link.original, download, link.direct)
        images = []
        if metadata and template["images"] != "off":
            if template["images"] == "auto":
                images.append(image_url(metadata.backdrop_path, "w1280"))
            images.append(image_url(metadata.poster_path, "w780"))
        for image in filter(None, images):
            try:
                return await self.bot.send_photo(
                    chat_id,
                    image,
                    caption=render(template, file, metadata, category, 1024),
                    reply_markup=buttons,
                )
            except TelegramBadRequest as error:
                if not any(
                    reason in error.message.lower() for reason in IMAGE_REJECTIONS
                ):
                    raise
        return await self.bot.send_message(
            chat_id,
            render(template, file, metadata, category, 4096),
            reply_markup=buttons,
            disable_web_page_preview=True,
        )


async def deliver_file(bot, chat_id, file):
    method = getattr(bot, f"send_{file.telegram_type}")
    return await method(chat_id, file.file_id)
