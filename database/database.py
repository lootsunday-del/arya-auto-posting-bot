from contextlib import asynccontextmanager

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from database.models import Base

LOCK_ID = 71918408377315106


class Database:
    def __init__(self, url: str):
        self.engine = create_async_engine(url, pool_pre_ping=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.postgres = self.engine.dialect.name == "postgresql"
        if not self.postgres:
            event.listen(self.engine.sync_engine, "connect", self.configure_sqlite)

    @staticmethod
    def configure_sqlite(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.close()

    @asynccontextmanager
    async def runtime_lock(self):
        if not self.postgres:
            yield None
            return
        async with self.engine.connect() as conn:
            locked = await conn.scalar(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_ID}
            )
            if not locked:
                raise RuntimeError("Another Arya instance is active on this database.")
            await conn.commit()
            try:
                yield conn
            finally:
                if not conn.invalidated:
                    await conn.execute(
                        text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_ID}
                    )

    async def initialize(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
