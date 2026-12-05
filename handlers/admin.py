import json
from time import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from database.models import BotSetting, PostingTemplate, ShortenerSetting, SourceChannel
from handlers.access import Authorized
from keyboards.admin_keyboard import menu
from services.category_router import CATEGORIES
from services.post_template import FIELDS
from services.poster import deliver_file
from services.shortener import validate
from services.tmdb_service import TMDBError
from utils.validators import START_TOKEN, clip, host

router = Router(name="admin")
REVIEWABLE = ("review", "failed", "waiting", "queued")
HELP = """Arya Auto Posting Bot

/settings • Posting controls
/channels • Source and destination channels
/template • Caption, images and buttons
/shortener • Optional download URL shortening
/status • Current configuration and queues
/stats • File and post counts
/recent • Latest files
/review • Uncertain matches and destinations
/errors • Recent errors
/file ID • File details and TMDB candidates
/match ID movie|tv TMDB_ID [SEASON [EPISODE]] • Correct a match
/classify ID CATEGORY [filename] • Override the route or publish without TMDB
/retry ID • Retry a failed or waiting item
/resolve ID posted MESSAGE_ID • Record a post found in the destination
/resolve ID resend • Requeue an uncertain post after confirming it is absent"""

ACTIONS = {
    "help",
    "settings",
    "channels",
    "template",
    "shortener",
    "status",
    "stats",
    "recent",
    "review",
    "errors",
}


def positive_id(value: str) -> int:
    if (
        not value.isascii()
        or not value.isdecimal()
        or not 1 <= int(value) <= 2147483647
    ):
        raise ValueError("Use a positive integer ID.")
    return int(value)


def file_line(file) -> str:
    name = file.file_name or file.display_hint or "(unnamed)"
    return f"#{file.id} [{file.state}] {clip(name, 100)}" + (
        f" — {clip(file.detail, 120)}" if file.detail else ""
    )


async def show(action, message, repo, config):
    markup = None
    if action == "help":
        output = HELP
    elif action in {"settings", "status"}:
        source = (await repo.get_setting(SourceChannel)).chat_id
        active = (await repo.get_setting(BotSetting)).auto_post
        counts = await repo.stats()
        output = (
            f"Arya Auto Posting Bot\nSource {source or 'unset'}\nAutomatic posting {'on' if active else 'off'}"
            f"\nFile Store {config.store_mode}\nWorkers {config.workers}"
            f"\nQueued {counts.get('queued', 0)} · Waiting {counts.get('waiting', 0)}"
            "\n\n/source -100…\n/automatic on|off"
        )
        if action == "settings":
            target = "off" if active else "on"
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=f"Turn automatic posting {target}",
                            callback_data=f"admin:auto_{target}",
                        ),
                    ]
                ]
            )
    elif action == "channels":
        rows = await repo.routes()
        output = "\n".join(
            f"{key} · {CATEGORIES[key]} · {route.chat_id or 'unset'} · "
            f"{'on' if route.enabled else 'off'}"
            for key, route in rows.items()
        )
        output += "\n\n/route CATEGORY -100…\n/route CATEGORY remove\n/category CATEGORY on|off\n/source -100…"
    elif action == "template":
        data = (await repo.get_setting(PostingTemplate)).data
        serialized = json.dumps(data, ensure_ascii=False, indent=2)
        output = (
            "/caption followed by new text\n/images auto|poster|off\n/settemplate JSON or /settemplate reset"
            "\n\nButton kinds: download, direct, original. JSON array defines the order."
            "\n\nFields: " + ", ".join(sorted(FIELDS))
        )
        await message.answer_document(
            BufferedInputFile(serialized.encode(), filename="posting-template.json")
        )
    elif action == "shortener":
        data = (await repo.get_setting(ShortenerSetting)).data
        fields = data | {
            "api": host(data["api"]) if data["api"] else "",
            "website": host(data["website"]) if data["website"] else "",
        }
        output = (
            "Shortener configuration (URLs displayed by hostname)\n"
            f"{json.dumps(fields, indent=2)}\n\n/setshortener on|off"
            '\n/setshortener {"api":"https://api.example.com/shorten","website":"https://example.com",'
            '"response_path":"data.short_url"}\nConfigure the API key with SHORTENER_API_KEY.'
        )
        target = "off" if data["enabled"] else "on"
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=f"Turn shortener {target}",
                        callback_data=f"admin:short_{target}",
                    ),
                ]
            ]
        )
    elif action == "stats":
        data = await repo.stats()
        output = f"Total unique files received {sum(data.values())}\n"
        output += "\n".join(
            f"{state.title()} {data.get(state, 0)}"
            for state in (
                "posted",
                "failed",
                "review",
                "uncertain",
                "queued",
                "waiting",
                "working",
                "sending",
            )
        )
    elif action == "errors":
        output = (
            "\n".join(
                f"#{row.file_id} {row.stage}: {clip(row.detail, 200)}"
                for row in await repo.errors()
            )
            or "No processing errors."
        )
    else:
        states = ("review", "uncertain") if action == "review" else ()
        items = await repo.recent(states)
        output = "\n".join(file_line(item) for item in items) or "No matching files."
        output += "\n\nUse /file ID for details."
    await message.answer(
        clip(output, 4096), reply_markup=markup, disable_web_page_preview=True
    )


@router.message(Command("start"), Authorized())
async def admin_start(message, command: CommandObject, repo, bot):
    if command.args and START_TOKEN.fullmatch(command.args):
        await serve_download(message, command.args, repo, bot)
    else:
        await message.answer("Arya Auto Posting Bot", reply_markup=menu())


@router.message(Command(*sorted(ACTIONS)), Authorized())
async def admin_action(message, command: CommandObject, repo, config):
    await show(command.command, message, repo, config)


@router.callback_query(F.data.startswith("admin:"), Authorized())
async def admin_callback(callback, repo, config):
    action = callback.data.partition(":")[2]
    await callback.answer()
    if action in {"auto_on", "auto_off"}:
        await repo.change(BotSetting, auto_post=action == "auto_on")
        action = "settings"
    if action in {"short_on", "short_off"}:
        current = (await repo.get_setting(ShortenerSetting)).data
        await repo.change(
            ShortenerSetting,
            data=validate(
                current | {"enabled": action == "short_on"},
                config.shortener_hosts,
                config.shortener_sites,
            ),
        )
        action = "shortener"
    if action in ACTIONS:
        await show(action, callback.message, repo, config)


@router.message(Command("file"), Authorized())
async def inspect_file(message, command: CommandObject, repo):
    file = await repo.get_file(positive_id(command.args or ""))
    if file is None:
        raise ValueError("File ID not found.")
    matched = (
        f"movie {file.movie_id}"
        if file.movie_id
        else f"tv {file.series_id}"
        if file.series_id
        else "none"
    )
    target = f"{file.destination_chat_id or 'unset'} / {file.destination_message_id or 'unknown'}"
    output = (
        f"{file_line(file)}\nTMDB match {matched}\nSeason {file.season} · Episode {file.episode}"
        f"\nCategory {file.category_override or file.category or 'unassigned'}\nDestination {target}"
        f"\nSource {file.source_chat_id} / {file.source_message_id}\nFailures {file.attempts}"
    )
    for candidate in file.candidates:
        output += (
            f"\n{candidate['kind']} {candidate['tmdb_id']} · {clip(candidate['title'], 150)} "
            f"({candidate['year'] or 'year unknown'}) · score {candidate['score']}"
        )
    await message.answer(clip(output, 4096))


@router.message(Command("match"), Authorized())
async def correct(message, command: CommandObject, repo, tmdb):
    args = (command.args or "").split()
    if (
        not 3 <= len(args) <= 5
        or args[1] not in {"movie", "tv"}
        or (args[1] == "movie" and len(args) != 3)
    ):
        raise ValueError("Use /match ID movie|tv TMDB_ID [SEASON [EPISODE]].")
    file_id, kind, tmdb_id = positive_id(args[0]), args[1], positive_id(args[2])
    file = await repo.get_file(file_id)
    if not file or file.state not in REVIEWABLE:
        raise ValueError("Choose a file still queued, waiting, failed or in review.")
    season, episode = None, None
    if kind == "tv":
        season, episode = file.season, file.episode
        if len(args) >= 4:
            if (
                not args[3].isascii()
                or not args[3].isdecimal()
                or not 0 <= int(args[3]) <= 999
            ):
                raise ValueError("Season must be a number from 0 to 999.")
            season = int(args[3])
        if len(args) == 5:
            episode = positive_id(args[4])
            if episode > 9999:
                raise ValueError("Episode must be between 1 and 9999.")
    try:
        metadata = await tmdb.details(kind, tmdb_id)
    except TMDBError as error:
        raise ValueError(str(error)) from None
    saved = await repo.store_metadata(
        file_id, metadata, manual=True, season=season, episode=episode, candidates=[]
    )
    if not saved:
        raise ValueError(
            "The file changed state while the match was being fetched. Check /file before retrying."
        )
    await message.answer(
        f"Saved {clip(metadata.title, 200)} for #{file_id}. Queued for processing."
    )


@router.message(Command("classify"), Authorized())
async def manual_category(message, command: CommandObject, repo):
    args = (command.args or "").split()
    if (
        not 2 <= len(args) <= 3
        or args[1] not in CATEGORIES
        or (len(args) == 3 and args[2] != "filename")
    ):
        raise ValueError(
            "Use /classify ID CATEGORY [filename]. Include filename to approve posting without TMDB."
        )
    file_id = positive_id(args[0])
    file = await repo.get_file(file_id)
    if file is None:
        raise ValueError("File ID not found.")
    values = {"category_override": args[1], "attempts": 0}
    if len(args) == 3:
        values |= {
            "use_filename": True,
            "movie_id": None,
            "series_id": None,
            "parsed_title": file.parsed_title or file.file_name or file.display_hint,
            "candidates": [],
        }
    if not await repo.transition(
        file_id, REVIEWABLE, "queued", "Admin set the category.", **values
    ):
        raise ValueError(
            "This file is busy or has crossed the posting boundary. Check /file."
        )
    await message.answer(f"Queued #{file_id} for {CATEGORIES[args[1]]}.")


@router.message(Command("retry"), Authorized())
async def retry(message, command: CommandObject, repo):
    file_id = positive_id(command.args or "")
    if not await repo.transition(
        file_id, ("failed", "waiting"), "queued", "Admin requested retry.", attempts=0
    ):
        raise ValueError(
            "Use /retry for a failed or waiting file. Use /match for review or /resolve for uncertain delivery."
        )
    await message.answer(f"Queued #{file_id}.")


@router.message(Command("resolve"), Authorized())
async def resolve(message, command: CommandObject, repo):
    args = (command.args or "").split()
    if len(args) == 3 and args[1] == "posted":
        state, values = (
            "posted",
            {"destination_message_id": positive_id(args[2]), "posted_at": time()},
        )
    elif len(args) == 2 and args[1] == "resend":
        state, values = "queued", {"attempts": 0, "destination_message_id": None}
    else:
        raise ValueError(
            "Check the destination first. Use /resolve ID posted MESSAGE_ID or /resolve ID resend."
        )
    if not await repo.transition(
        positive_id(args[0]), "uncertain", state, "Admin reconciled delivery.", **values
    ):
        raise ValueError("This file is no longer in uncertain state.")
    await message.answer(f"File marked {state}.")


async def serve_download(message, token, repo, bot):
    file = (
        await repo.delivery(token)
        if START_TOKEN.fullmatch(token) and token.startswith("f_")
        else None
    )
    if file is None:
        await message.answer("This file link is unavailable.")
        return
    try:
        await deliver_file(bot, message.chat.id, file)
    except TelegramAPIError:
        await message.answer("Telegram couldn’t send this file. Try again later.")


@router.message(Command("about"), F.chat.type == "private")
async def about(message):
    await message.answer(
        "Arya Auto Posting Bot\n\n"
        "This product uses the TMDB API but is not endorsed or certified by TMDB.\n"
        "https://www.themoviedb.org/",
        disable_web_page_preview=True,
    )


@router.message(Command("start"), F.chat.type == "private")
async def public_start(message, command: CommandObject, repo, bot):
    if command.args:
        await serve_download(message, command.args, repo, bot)
    else:
        await message.answer(
            "Open a file link from an Arya channel to receive that file."
        )
