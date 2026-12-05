import asyncio
import logging
import signal

import httpx
from aiogram import Bot, Dispatcher
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramConflictError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from config import Config
from database.database import Database
from database.repository import Repository
from handlers import admin, channels, files, settings
from services.file_store import build_store
from services.pipeline import Pipeline
from services.poster import Poster
from services.shortener import Shortener
from services.tmdb_service import TMDB
from utils.logger import configure_logging

LOG = logging.getLogger("arya")
UPDATES = ["message", "channel_post", "callback_query"]


async def poll(bot, dispatcher, dependencies):
    offset = None
    while True:
        try:
            updates = await bot.get_updates(
                offset=offset, timeout=25, allowed_updates=UPDATES
            )
        except TelegramRetryAfter as error:
            await asyncio.sleep(error.retry_after)
            continue
        except (TelegramNetworkError, TelegramServerError) as error:
            LOG.warning("Telegram polling failed (%s). Retrying.", type(error).__name__)
            await asyncio.sleep(3)
            continue
        except TelegramConflictError:
            raise RuntimeError(
                "Telegram polling conflict. Stop other pollers and clear any webhook."
            ) from None
        for update in updates:
            while True:
                try:
                    await dispatcher.feed_update(bot, update, **dependencies)
                except SQLAlchemyError as error:
                    if update.channel_post is None:
                        LOG.warning(
                            "Could not complete admin or download update (%s).",
                            type(error).__name__,
                        )
                        break
                    # Acknowledge a source post only after the queue transaction has committed.
                    LOG.warning(
                        "Source queue write failed (%s). Retrying without acknowledging update.",
                        type(error).__name__,
                    )
                    await asyncio.sleep(3)
                    continue
                except ValueError as error:
                    if update.channel_post is not None:
                        raise
                    message = update.message or (
                        update.callback_query.message if update.callback_query else None
                    )
                    if message and hasattr(message, "answer"):
                        try:
                            await message.answer(str(error)[:400] or "Invalid input.")
                        except TelegramAPIError:
                            LOG.warning("Could not return admin input error.")
                except TelegramAPIError as error:
                    if update.channel_post is not None:
                        raise
                    LOG.warning(
                        "Could not reply to Telegram user (%s).", type(error).__name__
                    )
                break
            offset = update.update_id + 1


async def lock_watch(connection):
    while True:
        await asyncio.sleep(10)
        if connection.invalidated:
            raise RuntimeError("Lost PostgreSQL polling lock.")
        await connection.execute(text("SELECT 1"))
        await connection.commit()


async def run(config):
    db = Database(config.database)
    repo = Repository(db)
    cache = (
        Redis.from_url(config.redis_url, socket_timeout=2, socket_connect_timeout=2)
        if config.redis_url
        else None
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    try:
        async with (
            db.runtime_lock() as connection,
            Bot(config.token) as bot,
            httpx.AsyncClient(
                timeout=httpx.Timeout(8, connect=4),
                follow_redirects=False,
                trust_env=False,
            ) as client,
        ):
            me = await bot.get_me()
            if (await bot.get_webhook_info()).url:
                raise RuntimeError(
                    "Clear the bot's existing webhook before starting polling."
                )
            await db.initialize()
            await repo.seed(config)
            await repo.recover()
            await bot.set_my_commands(
                [
                    BotCommand(command="start", description="Open Arya"),
                    BotCommand(
                        command="about", description="Project and metadata credits"
                    ),
                ],
                scope=BotCommandScopeAllPrivateChats(),
            )
            dp = Dispatcher()
            dp.include_routers(
                files.router, channels.router, settings.router, admin.router
            )
            tmdb = TMDB(client, config.tmdb_key, cache)
            pipeline = Pipeline(
                repo,
                tmdb,
                build_store(config, me.username, client),
                Shortener(
                    client,
                    config.shortener_key,
                    config.shortener_hosts,
                    config.shortener_sites,
                ),
                Poster(bot),
            )
            tasks = [
                asyncio.create_task(
                    poll(bot, dp, {"repo": repo, "config": config, "tmdb": tmdb})
                )
            ]
            tasks.extend(
                asyncio.create_task(pipeline.worker()) for _ in range(config.workers)
            )
            if connection is not None:
                tasks.append(asyncio.create_task(lock_watch(connection)))
            tasks.append(asyncio.create_task(stop.wait()))
            LOG.info("Arya started with %s workers", config.workers)
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        if cache is not None:
            await cache.aclose()
        await db.engine.dispose()


def main():
    configure_logging()
    try:
        config = Config.load()
    except (ValueError, SQLAlchemyError):
        LOG.error(
            "Invalid configuration. Check .env against .env.example and the README."
        )
        return 1
    try:
        asyncio.run(run(config))
    except RuntimeError as error:
        LOG.error("%s", error)
        return 1
    except (SQLAlchemyError, OSError, TelegramAPIError, ValueError) as error:
        LOG.error(
            "Arya stopped (%s). Check database connectivity, credentials and Telegram access.",
            type(error).__name__,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
