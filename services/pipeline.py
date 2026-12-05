import asyncio
import logging
from dataclasses import asdict
from time import time

from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNotFound,
    TelegramRetryAfter,
)
from sqlalchemy.exc import SQLAlchemyError

from database.models import BotSetting, PostingTemplate, ShortenerSetting
from services.category_router import classify, destination
from services.file_store import StoreError
from services.filename_parser import KNOWN_EXTENSIONS, parse_filename
from services.shortener import ShortenerError, profile
from services.tmdb_service import TMDBError, confident

LOG = logging.getLogger(__name__)
MAX_FAILURES = 5


class Pipeline:
    def __init__(self, repo, tmdb, store, shortener, poster):
        self.repo = repo
        self.tmdb = tmdb
        self.store = store
        self.shortener = shortener
        self.poster = poster

    async def worker(self):
        while True:
            file = await self.repo.claim()
            if file is None:
                await asyncio.sleep(1)
            else:
                await self.process(file)

    async def identify(self, file):
        metadata = await self.repo.get_metadata(file)
        if metadata or file.use_filename:
            return file, metadata
        raw = file.file_name or file.display_hint
        if file.file_format and file.file_format not in KNOWN_EXTENSIONS:
            stem, separator, suffix = raw.rpartition(".")
            if separator and suffix.casefold() == file.file_format:
                raw = stem
        parsed = parse_filename(raw)
        values = {
            "parsed_title": parsed.title,
            "parsed_year": parsed.year,
            "season": parsed.season,
            "episode": parsed.episode,
        }
        candidates = await self.tmdb.search(parsed) if parsed.title else []
        if not confident(parsed, candidates):
            reason = (
                "Multiple episodes in filename."
                if parsed.multi_episode
                else (
                    "TMDB match needs review."
                    if candidates
                    else "No usable filename or matching TMDB result."
                )
            )
            await self.repo.transition(
                file.id,
                "working",
                "review",
                reason,
                candidates=[asdict(item) for item in candidates],
                **values,
            )
            return None, None
        match = candidates[0]
        metadata = await self.tmdb.details(match.kind, match.tmdb_id)
        await self.repo.store_metadata(file.id, metadata, **values)
        return await self.repo.get_file(file.id), metadata

    async def process(self, file):
        stage = "tmdb"
        try:
            file, metadata = await self.identify(file)
            if file is None:
                return
            stage = "routing"
            if file.category_override:
                category = file.category_override
            elif metadata:
                category = classify(
                    "tv" if file.series_id else "movie",
                    metadata.original_language,
                    metadata.countries,
                    metadata.genres,
                )
            else:
                category = "other"
            if not await self.repo.transition(
                file.id, "working", "working", "Metadata ready.", category=category
            ):
                return
            chat_id, reason = destination(category, await self.repo.routes())
            if not (await self.repo.get_setting(BotSetting)).auto_post:
                reason = "Automatic posting is paused."
            if reason:
                await self.repo.transition(
                    file.id, "working", "waiting", reason, delay=120
                )
                return

            stage = "file_store"
            link = await self.repo.link(file.id)
            if not link or link.provider != self.store.provider:
                link = await self.repo.add_link(
                    file.id, self.store.provider, await self.store.register(file)
                )
            stage = "shortener"
            download = await self.download_url(file.id, link)
            stage = "template"
            template = (await self.repo.get_setting(PostingTemplate)).data
            # Reload switches before crossing the Telegram delivery boundary.
            new_chat, reason = destination(category, await self.repo.routes())
            if (
                new_chat != chat_id
                or reason
                or not (await self.repo.get_setting(BotSetting)).auto_post
            ):
                await self.repo.transition(
                    file.id,
                    "working",
                    "waiting",
                    reason or "Posting settings changed. Will recheck the destination.",
                    delay=15,
                )
                return
        except (TMDBError, StoreError) as error:
            await self.failure(file, "working", stage, str(error), error.retryable)
            return
        except SQLAlchemyError:
            raise
        # Keep unexpected per-file data errors from blocking the rest of the queue.
        except Exception as error:  # noqa: BLE001
            LOG.error(
                "File %s failed during %s (%s)", file.id, stage, type(error).__name__
            )
            await self.failure(
                file,
                "working",
                stage,
                f"Unexpected {type(error).__name__} in {stage}.",
                False,
            )
            return

        reserved = await self.repo.transition(
            file.id,
            "working",
            "sending",
            "Sending destination post.",
            destination_chat_id=chat_id,
        )
        if not reserved:
            return
        try:
            message = await self.poster.publish(
                chat_id, file, metadata, category, template, link, download
            )
            message_id = message.message_id
        except TelegramRetryAfter as error:
            await self.failure(
                file,
                "sending",
                "telegram",
                "Telegram rate limit reached.",
                True,
                error.retry_after,
            )
        except (TelegramBadRequest, TelegramForbiddenError, TelegramNotFound) as error:
            detail = (
                "Check destination channel and the bot’s Post Messages permission."
                if isinstance(error, (TelegramForbiddenError, TelegramNotFound))
                else "Telegram rejected the post. Verify the channel, template and button URLs."
            )
            await self.failure(file, "sending", "telegram", detail, False)
        # Any unexpected failure after calling Telegram may have created a post.
        except Exception as error:  # noqa: BLE001
            reason = (
                "Telegram request outcome is unknown."
                if isinstance(error, TelegramAPIError)
                else (f"Delivery outcome is unknown ({type(error).__name__}).")
            )
            await self.repo.transition(
                file.id,
                "sending",
                "uncertain",
                reason + " Check the destination.",
                error_stage="telegram",
            )
        else:
            await self.repo.transition(
                file.id,
                "sending",
                "posted",
                "Telegram accepted the post.",
                posted_at=time(),
                destination_message_id=message_id,
            )

    async def download_url(self, file_id, link):
        settings = (await self.repo.get_setting(ShortenerSetting)).data
        if not settings["enabled"]:
            return link.original
        fingerprint = profile(settings)
        if link.short_url and link.shortener_profile == fingerprint:
            return link.short_url
        try:
            short = await self.shortener.create(link.original, settings)
        except ShortenerError as error:
            await self.repo.log_error(
                file_id, "shortener", f"{error} Used original link."
            )
            return link.original
        await self.repo.cache_short(file_id, link.original, short, fingerprint)
        return short

    async def failure(self, file, expected, stage, detail, retryable, retry_after=0):
        attempts = file.attempts + 1
        should_retry = retryable and attempts < MAX_FAILURES
        await self.repo.transition(
            file.id,
            expected,
            "queued" if should_retry else "failed",
            detail,
            attempts=attempts,
            error_stage=stage,
            delay=max(5 * 2 ** (attempts - 1), retry_after) if should_retry else 0,
        )
