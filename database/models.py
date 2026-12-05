from time import time

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Admin(Base):
    __tablename__ = "admins"
    telegram_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )


class SourceChannel(Base):
    __tablename__ = "source_channels"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)


class DestinationChannel(Base):
    __tablename__ = "destination_channels"
    category: Mapped[str] = mapped_column(String(32), primary_key=True)
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class BotSetting(Base):
    __tablename__ = "bot_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    auto_post: Mapped[bool] = mapped_column(Boolean)


class PostingTemplate(Base):
    __tablename__ = "posting_templates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[dict] = mapped_column(JSON)


class ShortenerSetting(Base):
    __tablename__ = "shortener_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[dict] = mapped_column(JSON)


class CatalogEntry:
    tmdb_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    title: Mapped[str] = mapped_column(Text)
    year: Mapped[int | None] = mapped_column(Integer)
    original_language: Mapped[str] = mapped_column(String(16))
    countries: Mapped[list] = mapped_column(JSON)
    genres: Mapped[list] = mapped_column(JSON)
    overview: Mapped[str] = mapped_column(Text)
    imdb_id: Mapped[str | None] = mapped_column(String(32))
    backdrop_path: Mapped[str | None] = mapped_column(Text)
    poster_path: Mapped[str | None] = mapped_column(Text)


class Movie(CatalogEntry, Base):
    __tablename__ = "movies"


class TVSeries(CatalogEntry, Base):
    __tablename__ = "tv_series"


class MediaFile(Base):
    __tablename__ = "files"
    __table_args__ = (Index("ix_files_queue", "state", "next_run", "id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    unique_id: Mapped[str] = mapped_column(String(255), unique=True)
    file_id: Mapped[str] = mapped_column(Text)
    file_name: Mapped[str] = mapped_column(Text)
    display_hint: Mapped[str] = mapped_column(Text)
    file_size: Mapped[int | None] = mapped_column(BigInteger)
    mime_type: Mapped[str | None] = mapped_column(String(255))
    file_format: Mapped[str | None] = mapped_column(String(32))
    telegram_type: Mapped[str] = mapped_column(String(16))
    source_chat_id: Mapped[int] = mapped_column(BigInteger)
    source_message_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[float] = mapped_column(Float, default=time)
    state: Mapped[str] = mapped_column(String(18), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_run: Mapped[float] = mapped_column(Float, default=time)
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.tmdb_id"))
    series_id: Mapped[int | None] = mapped_column(ForeignKey("tv_series.tmdb_id"))
    season: Mapped[int | None] = mapped_column(Integer)
    episode: Mapped[int | None] = mapped_column(Integer)
    parsed_title: Mapped[str | None] = mapped_column(Text)
    parsed_year: Mapped[int | None] = mapped_column(Integer)
    category: Mapped[str | None] = mapped_column(String(32))
    category_override: Mapped[str | None] = mapped_column(String(32))
    use_filename: Mapped[bool] = mapped_column(Boolean, default=False)
    candidates: Mapped[list] = mapped_column(JSON, default=list)
    detail: Mapped[str] = mapped_column(Text, default="")
    destination_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    destination_message_id: Mapped[int | None] = mapped_column(BigInteger)
    posted_at: Mapped[float | None] = mapped_column(Float)


class GeneratedLink(Base):
    __tablename__ = "generated_links"
    file_id: Mapped[int] = mapped_column(ForeignKey("files.id"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    token: Mapped[str | None] = mapped_column(String(64), unique=True)
    original: Mapped[str] = mapped_column(Text)
    direct: Mapped[str | None] = mapped_column(Text)
    short_url: Mapped[str | None] = mapped_column(Text)
    shortener_profile: Mapped[str | None] = mapped_column(String(64))


class ProcessingHistory(Base):
    __tablename__ = "processing_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("files.id"), index=True)
    state: Mapped[str] = mapped_column(String(18))
    detail: Mapped[str] = mapped_column(Text)
    created_at: Mapped[float] = mapped_column(Float, default=time)


class ErrorLog(Base):
    __tablename__ = "error_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("files.id"), index=True)
    stage: Mapped[str] = mapped_column(String(32))
    detail: Mapped[str] = mapped_column(Text)
    created_at: Mapped[float] = mapped_column(Float, default=time)
