from aiogram import Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject

from handlers.access import Authorized
from services.category_router import CATEGORIES
from utils.validators import channel_id

router = Router(name="channels")
router.message.filter(Authorized())


async def validate_channel(bot, value, can_post=False) -> int:
    ident = channel_id(value)
    try:
        chat = await bot.get_chat(ident)
        member = await bot.get_chat_member(ident, bot.id)
    except (TelegramBadRequest, TelegramForbiddenError):
        raise ValueError(
            "Could not access the channel. Check its ID and add the bot as an administrator."
        ) from None
    if chat.type != "channel" or member.status not in {"administrator", "creator"}:
        raise ValueError("Add the bot as an administrator of a Telegram channel.")
    if can_post and member.status != "creator" and not member.can_post_messages:
        raise ValueError(
            "Grant the bot Post Messages permission in that destination channel."
        )
    return ident


@router.message(Command("source"))
async def source(message, command: CommandObject, repo, bot):
    ident = await validate_channel(bot, command.args or "")
    await repo.set_source(ident)
    await message.answer(f"Source channel set to {ident}.")


@router.message(Command("route"))
async def route(message, command: CommandObject, repo, bot):
    args = (command.args or "").split()
    if len(args) != 2 or args[0] not in CATEGORIES:
        raise ValueError(
            "Use /route CATEGORY -100… or /route CATEGORY remove. See /channels for category names."
        )
    category, value = args
    ident = (
        None if value == "remove" else await validate_channel(bot, value, can_post=True)
    )
    await repo.set_destination(category, ident)
    await message.answer(
        f"{CATEGORIES[category]} destination {'removed' if ident is None else f'set to {ident}'}."
    )


@router.message(Command("category"))
async def category_toggle(message, command: CommandObject, repo):
    from database.models import DestinationChannel

    args = (command.args or "").split()
    if len(args) != 2 or args[0] not in CATEGORIES or args[1] not in {"on", "off"}:
        raise ValueError("Use /category CATEGORY on or /category CATEGORY off.")
    await repo.change(DestinationChannel, args[0], enabled=args[1] == "on")
    await message.answer(f"{CATEGORIES[args[0]]} is {args[1]}.")
