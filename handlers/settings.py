import json

from aiogram import Router
from aiogram.filters import Command, CommandObject

from database.models import BotSetting, PostingTemplate, ShortenerSetting
from handlers.access import Authorized
from services.post_template import default_template, validate_template
from services.shortener import DEFAULTS, validate

router = Router(name="settings")
router.message.filter(Authorized())


@router.message(Command("automatic"))
async def automatic(message, command: CommandObject, repo):
    if command.args not in {"on", "off"}:
        raise ValueError("Use /automatic on or /automatic off.")
    await repo.change(BotSetting, auto_post=command.args == "on")
    await message.answer(f"Automatic posting is {command.args}.")


@router.message(Command("settemplate"))
async def settemplate(message, command: CommandObject, repo):
    if not command.args:
        raise ValueError(
            "Use /settemplate followed by template JSON, or /settemplate reset."
        )
    data = default_template() if command.args == "reset" else json.loads(command.args)
    await repo.change(PostingTemplate, data=validate_template(data))
    await message.answer("Posting template saved.")


@router.message(Command("caption"))
async def caption(message, command: CommandObject, repo):
    if not command.args:
        raise ValueError(
            "Use /caption followed by the caption text, with line breaks if needed."
        )
    current = (await repo.get_setting(PostingTemplate)).data
    await repo.change(
        PostingTemplate, data=validate_template(current | {"caption": command.args})
    )
    await message.answer("Caption saved.")


@router.message(Command("images"))
async def images(message, command: CommandObject, repo):
    current = (await repo.get_setting(PostingTemplate)).data
    await repo.change(
        PostingTemplate, data=validate_template(current | {"images": command.args})
    )
    await message.answer(f"Images set to {command.args}.")


@router.message(Command("setshortener"))
async def setshortener(message, command: CommandObject, repo, config):
    args = command.args or ""
    current = (await repo.get_setting(ShortenerSetting)).data
    if args in {"on", "off"}:
        changes = {"enabled": args == "on"}
    elif args:
        changes = json.loads(args)
        if not isinstance(changes, dict) or not changes.keys() <= DEFAULTS.keys():
            raise ValueError(
                "Use the fields listed in /shortener. Set the secret API key in the environment."
            )
    else:
        raise ValueError(
            "Use /setshortener on, /setshortener off, or pass a JSON settings object."
        )
    await repo.change(
        ShortenerSetting,
        data=validate(
            current | changes, config.shortener_hosts, config.shortener_sites
        ),
    )
    await message.answer("Shortener settings saved.")
