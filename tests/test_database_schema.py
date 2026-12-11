import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.database_url import normalize_database_url
from app.models.base import Base
from app.models import entities as _entities  # noqa: F401


@pytest.mark.asyncio
async def test_all_initial_tables_create_on_async_sqlite() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        assert {
            "users",
            "auth_sessions",
            "action_confirmations",
            "user_preferences",
            "conversations",
            "messages",
            "user_memories",
            "tasks",
            "habits",
            "habit_logs",
            "reminders",
            "notes",
            "daily_schedules",
            "daily_schedule_items",
            "attachments",
        } == set(Base.metadata.tables)
    finally:
        await engine.dispose()


def test_user_normalized_identifiers_have_unique_database_indexes() -> None:
    indexes = Base.metadata.tables["users"].indexes

    assert any(
        index.name == "ix_users_username_normalized" and index.unique
        for index in indexes
    )


def test_neon_postgres_url_uses_asyncpg_and_translates_ssl_options() -> None:
    url = normalize_database_url(
        "postgresql://nexus:secret%21@db.example/neondb"
        "?sslmode=require&channel_binding=require"
    )

    assert url.drivername == "postgresql+asyncpg"
    assert url.password == "secret!"
    assert url.query == {"ssl": "require"}


def test_explicit_asyncpg_url_removes_unsupported_channel_binding_parameter() -> None:
    url = normalize_database_url(
        "postgresql+asyncpg://nexus:secret@db.example/neondb"
        "?ssl=require&channel_binding=require"
    )

    assert url.drivername == "postgresql+asyncpg"
    assert url.query == {"ssl": "require"}


def test_sqlite_url_is_not_changed() -> None:
    url = normalize_database_url("sqlite+aiosqlite:///:memory:")

    assert url.drivername == "sqlite+aiosqlite"

