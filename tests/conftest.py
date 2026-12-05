import os
from uuid import uuid4

import pytest
from sqlalchemy.schema import CreateSchema, DropSchema

from config import Config
from database.database import Database
from database.repository import Repository

SOURCE = -1001234567890
DESTINATION = -1009876543210
ADMIN = 10042
PG = os.getenv("ARYA_TEST_POSTGRES_URL")


@pytest.fixture
def config(tmp_path):
    return Config(
        "123456:test-token",
        frozenset({ADMIN}),
        f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        "tmdb",
        SOURCE,
    )


@pytest.fixture(params=["sqlite", "postgres"])
async def database(request, config):
    if request.param == "postgres" and not PG:
        pytest.skip("Set ARYA_TEST_POSTGRES_URL for PostgreSQL integration coverage.")
    db = Database(PG if request.param == "postgres" else config.database)
    schema = f"test_{uuid4().hex}"
    if db.postgres:
        async with db.engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
        db.engine = db.engine.execution_options(schema_translate_map={None: schema})
        db.sessions.configure(bind=db.engine)
    try:
        await db.initialize()
        yield db
    finally:
        if db.postgres:
            async with db.engine.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
        await db.engine.dispose()


@pytest.fixture
async def repo(database, config):
    repository = Repository(database)
    await repository.seed(config)
    return repository


def media(unique_id="file-unique", name="Example Film (2024).mkv"):
    return {
        "unique_id": unique_id,
        "file_id": "reusable-file-id",
        "file_name": name,
        "display_hint": "",
        "file_size": 2147483650,
        "mime_type": "video/x-matroska",
        "file_format": "mkv",
        "telegram_type": "document",
        "source_chat_id": SOURCE,
        "source_message_id": 10,
    }
