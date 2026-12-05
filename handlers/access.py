from aiogram.filters import Filter


class Authorized(Filter):
    async def __call__(self, event, config) -> bool:
        if not event.from_user or event.from_user.id not in config.admin_ids:
            return False
        message = getattr(event, "message", None)
        chat = getattr(message or event, "chat", None)
        return bool(chat and chat.type == "private")
