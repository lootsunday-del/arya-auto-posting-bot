from time import time

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from database.models import (
    Admin,
    BotSetting,
    DestinationChannel,
    ErrorLog,
    GeneratedLink,
    MediaFile,
    Movie,
    PostingTemplate,
    ProcessingHistory,
    ShortenerSetting,
    SourceChannel,
    TVSeries,
)
from services.category_router import CATEGORIES
from services.post_template import default_template, validate_template
from services.shortener import DEFAULTS


class Repository:
    def __init__(self, db):
        self.sessions = db.sessions
        self.postgres = db.postgres
        self.insert = pg_insert if db.postgres else sqlite_insert

    async def seed(self, config):
        async with self.sessions.begin() as session:
            await session.execute(
                delete(Admin).where(Admin.telegram_id.not_in(config.admin_ids))
            )
            await session.execute(
                self.insert(Admin)
                .values([{"telegram_id": n} for n in config.admin_ids])
                .on_conflict_do_nothing()
            )
            for model, values in (
                (SourceChannel, {"id": 1, "chat_id": config.source}),
                (BotSetting, {"id": 1, "auto_post": config.auto_post}),
                (
                    PostingTemplate,
                    {"id": 1, "data": validate_template(default_template())},
                ),
                (
                    ShortenerSetting,
                    {
                        "id": 1,
                        "data": DEFAULTS
                        | {
                            "enabled": config.shortener_enabled,
                            "api": config.shortener_api,
                            "website": config.shortener_site,
                        },
                    },
                ),
            ):
                await session.execute(
                    self.insert(model).values(**values).on_conflict_do_nothing()
                )
            await session.execute(
                self.insert(DestinationChannel)
                .values([{"category": key, "enabled": True} for key in CATEGORIES])
                .on_conflict_do_nothing()
            )

    async def recover(self):
        async with self.sessions.begin() as session:
            for before, after, detail in (
                ("working", "queued", "Resumed after interruption."),
                (
                    "sending",
                    "uncertain",
                    "Interrupted after preparing to send. Check the destination before retrying.",
                ),
            ):
                ids = (
                    await session.scalars(
                        update(MediaFile)
                        .where(MediaFile.state == before)
                        .values(state=after, next_run=time(), detail=detail)
                        .returning(MediaFile.id)
                    )
                ).all()
                for file_id in ids:
                    self._log(
                        session,
                        file_id,
                        after,
                        detail,
                        "telegram" if after == "uncertain" else None,
                    )

    @staticmethod
    def _log(session, file_id, state, detail, error_stage=None):
        session.add(ProcessingHistory(file_id=file_id, state=state, detail=detail))
        if error_stage:
            session.add(ErrorLog(file_id=file_id, stage=error_stage, detail=detail))

    async def ingest(self, values: dict) -> int | None:
        async with self.sessions.begin() as session:
            source = await session.get(SourceChannel, 1)
            if source.chat_id != values["source_chat_id"]:
                return None
            file_id = await session.scalar(
                self.insert(MediaFile)
                .values(**values)
                .on_conflict_do_nothing(index_elements=["unique_id"])
                .returning(MediaFile.id)
            )
            if file_id is not None:
                self._log(session, file_id, "queued", "Source file received.")
            else:
                await session.execute(
                    update(MediaFile)
                    .where(MediaFile.unique_id == values["unique_id"])
                    .values(file_id=values["file_id"])
                )
            return file_id

    async def claim(self):
        async with self.sessions.begin() as session:
            ready = (
                select(MediaFile.id)
                .where(
                    MediaFile.state.in_(("queued", "waiting")),
                    MediaFile.next_run <= time(),
                )
                .order_by(MediaFile.next_run, MediaFile.id)
                .limit(1)
            )
            if self.postgres:
                ready = ready.with_for_update(skip_locked=True)
            statement = (
                update(MediaFile)
                .where(
                    MediaFile.id == ready.scalar_subquery(),
                    MediaFile.state.in_(("queued", "waiting")),
                )
                .values(state="working")
                .returning(MediaFile)
            )
            file = (await session.scalars(statement)).first()
            if file:
                self._log(session, file.id, "working", "Worker claimed file.")
            return file

    async def transition(
        self,
        file_id: int,
        expected,
        state: str,
        detail: str,
        *,
        delay: float = 0,
        error_stage: str | None = None,
        **values,
    ) -> bool:
        if isinstance(expected, str):
            expected = (expected,)
        async with self.sessions.begin() as session:
            updated = await session.scalar(
                update(MediaFile)
                .where(MediaFile.id == file_id, MediaFile.state.in_(expected))
                .values(state=state, detail=detail, next_run=time() + delay, **values)
                .returning(MediaFile.id)
            )
            if updated is not None:
                self._log(session, file_id, state, detail, error_stage)
            return updated is not None

    async def store_metadata(
        self, file_id: int, metadata, *, manual: bool = False, **values
    ) -> bool:
        table = Movie if metadata.kind == "movie" else TVSeries
        entry = metadata.model_values()
        statement = self.insert(table).values(**entry)
        async with self.sessions.begin() as session:
            allowed = (
                {"review", "failed", "waiting", "queued"} if manual else {"working"}
            )
            locked = update(MediaFile).where(
                MediaFile.id == file_id, MediaFile.state.in_(allowed)
            )
            file = (
                await session.scalars(
                    locked.values(detail=MediaFile.detail).returning(MediaFile)
                )
            ).first()
            if file is None:
                return False
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["tmdb_id"],
                    set_={
                        key: statement.excluded[key]
                        for key in entry
                        if key != "tmdb_id"
                    },
                )
            )
            file.movie_id = metadata.tmdb_id if metadata.kind == "movie" else None
            file.series_id = metadata.tmdb_id if metadata.kind == "tv" else None
            for name, value in values.items():
                setattr(file, name, value)
            if manual:
                file.state, file.next_run, file.attempts = "queued", time(), 0
                file.detail = "Admin saved a TMDB match."
                file.use_filename = False
                self._log(session, file.id, file.state, file.detail)
            return True

    async def get_file(self, file_id):
        async with self.sessions() as session:
            return await session.get(MediaFile, file_id)

    async def get_metadata(self, file):
        async with self.sessions() as session:
            if file.movie_id is not None:
                return await session.get(Movie, file.movie_id)
            if file.series_id is not None:
                return await session.get(TVSeries, file.series_id)
            return None

    async def delivery(self, token):
        async with self.sessions() as session:
            return (
                await session.scalars(
                    select(MediaFile)
                    .join(GeneratedLink)
                    .where(
                        GeneratedLink.token == token,
                        MediaFile.state == "posted",
                    )
                )
            ).first()

    async def link(self, file_id):
        async with self.sessions() as session:
            return await session.get(GeneratedLink, file_id)

    async def add_link(self, file_id, provider, link):
        values = {
            "provider": provider,
            "token": link.token,
            "original": link.original,
            "direct": link.direct,
            "short_url": None,
            "shortener_profile": None,
        }
        async with self.sessions.begin() as session:
            statement = self.insert(GeneratedLink).values(file_id=file_id, **values)
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["file_id"],
                    set_=values,
                    where=GeneratedLink.provider != provider,
                )
            )
        return await self.link(file_id)

    async def cache_short(self, file_id, original, short_url, profile):
        async with self.sessions.begin() as session:
            await session.execute(
                update(GeneratedLink)
                .where(
                    GeneratedLink.file_id == file_id, GeneratedLink.original == original
                )
                .values(short_url=short_url, shortener_profile=profile)
            )

    async def log_error(self, file_id, stage, detail):
        async with self.sessions.begin() as session:
            session.add(ErrorLog(file_id=file_id, stage=stage, detail=detail))

    async def get_setting(self, model, key=1):
        async with self.sessions() as session:
            return await session.get(model, key)

    async def routes(self):
        async with self.sessions() as session:
            return {
                route.category: route
                for route in (await session.scalars(select(DestinationChannel))).all()
            }

    async def change(self, model, key=1, **values):
        async with self.sessions.begin() as session:
            row = await session.get(model, key, with_for_update=self.postgres)
            for name, value in values.items():
                setattr(row, name, value)
            if model in (BotSetting, DestinationChannel):
                await session.execute(
                    update(MediaFile)
                    .where(MediaFile.state == "waiting")
                    .values(next_run=time())
                )

    async def set_source(self, chat_id: int):
        async with self.sessions.begin() as session:
            row = await session.get(SourceChannel, 1, with_for_update=self.postgres)
            if await session.scalar(
                select(DestinationChannel.category)
                .where(DestinationChannel.chat_id == chat_id)
                .limit(1)
            ):
                raise ValueError(
                    "Remove this channel from destination routes before using it as the source."
                )
            row.chat_id = chat_id

    async def set_destination(self, category: str, chat_id: int | None):
        async with self.sessions.begin() as session:
            source = await session.get(SourceChannel, 1, with_for_update=self.postgres)
            if chat_id is not None and source.chat_id == chat_id:
                raise ValueError(
                    "Choose a destination different from the source channel."
                )
            route = await session.get(
                DestinationChannel, category, with_for_update=self.postgres
            )
            route.chat_id = chat_id
            await session.execute(
                update(MediaFile)
                .where(MediaFile.state == "waiting")
                .values(next_run=time())
            )

    async def recent(self, states=(), limit=10):
        async with self.sessions() as session:
            query = select(MediaFile).order_by(MediaFile.id.desc()).limit(limit)
            if states:
                query = query.where(MediaFile.state.in_(states))
            return list((await session.scalars(query)).all())

    async def stats(self):
        async with self.sessions() as session:
            return dict(
                (
                    await session.execute(
                        select(MediaFile.state, func.count()).group_by(MediaFile.state)
                    )
                ).all()
            )

    async def errors(self, limit=10):
        async with self.sessions() as session:
            return list(
                (
                    await session.scalars(
                        select(ErrorLog).order_by(ErrorLog.id.desc()).limit(limit)
                    )
                ).all()
            )
