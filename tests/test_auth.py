from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models import entities as _entities  # noqa: F401


@pytest.fixture
async def auth_client() -> AsyncIterator[AsyncClient]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


async def _register(
    client: AsyncClient, username: str, password: str
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password},
    )
    assert response.status_code == 201
    return response.json()


@pytest.mark.asyncio
async def test_register_login_refresh_and_logout(auth_client: AsyncClient) -> None:
    registration = await auth_client.post(
        "/api/v1/auth/register",
        json={"username": "Person_01", "password": "a-strong-password"},
    )
    assert registration.status_code == 201
    registered = registration.json()
    assert registered["user"]["username"] == "Person_01"
    assert registered["access_token"]
    assert "nexus_refresh=" in registration.headers["set-cookie"]
    original_refresh = auth_client.cookies.get("nexus_refresh")

    profile = await auth_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {registered['access_token']}"},
    )
    assert profile.status_code == 200
    assert profile.json()["id"] == registered["user"]["id"]
    assert profile.json()["username"] == "Person_01"

    refreshed = await auth_client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json()["access_token"] != registered["access_token"]
    rotated_refresh = auth_client.cookies.get("nexus_refresh")
    assert rotated_refresh != original_refresh

    replay = await auth_client.post(
        "/api/v1/auth/refresh",
        headers={"Cookie": f"nexus_refresh={original_refresh}"},
    )
    assert replay.status_code == 401

    logout = await auth_client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {refreshed.json()['access_token']}"},
    )
    assert logout.status_code == 204
    assert auth_client.cookies.get("nexus_refresh") is None

    revoked_refresh = await auth_client.post(
        "/api/v1/auth/refresh",
        headers={"Cookie": f"nexus_refresh={rotated_refresh}"},
    )
    assert revoked_refresh.status_code == 401

    login = await auth_client.post(
        "/api/v1/auth/login",
        json={"username": "PERSON_01", "password": "a-strong-password"},
    )
    assert login.status_code == 200


@pytest.mark.asyncio
async def test_register_rejects_duplicate_username_and_weak_password(
    auth_client: AsyncClient,
) -> None:
    payload = {"username": "nexus_user", "password": "a-strong-password"}
    assert (
        await auth_client.post("/api/v1/auth/register", json=payload)
    ).status_code == 201
    assert (
        await auth_client.post(
            "/api/v1/auth/register",
            json={"username": "NEXUS_USER", "password": "a-strong-password"},
        )
    ).status_code == 409
    assert (
        await auth_client.post(
            "/api/v1/auth/register",
            json={"username": "ab", "password": "a-strong-password"},
        )
    ).status_code == 422
    assert (
        await auth_client.post(
            "/api/v1/auth/register",
            json={"username": "another_user", "password": "short"},
        )
    ).status_code == 422


@pytest.mark.asyncio
async def test_login_does_not_disclose_unknown_username(auth_client: AsyncClient) -> None:
    response = await auth_client.post(
        "/api/v1/auth/login",
        json={"username": "missing_user", "password": "a-strong-password"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password"


@pytest.mark.asyncio
async def test_conversations_are_scoped_to_the_authenticated_user(
    auth_client: AsyncClient,
) -> None:
    owner = await _register(auth_client, "owner_user", "owner-password-2026")
    other_user = await _register(auth_client, "other_user", "other-password-2026")
    owner_headers = {"Authorization": f"Bearer {owner['access_token']}"}
    other_headers = {"Authorization": f"Bearer {other_user['access_token']}"}

    conversation = await auth_client.post(
        "/api/v1/conversations",
        json={"title": "Private conversation"},
        headers=owner_headers,
    )
    assert conversation.status_code == 201

    other_conversations = await auth_client.get(
        "/api/v1/conversations",
        headers=other_headers,
    )
    assert other_conversations.json() == []

    messages = await auth_client.get(
        f"/api/v1/conversations/{conversation.json()['id']}/messages",
        headers=other_headers,
    )
    assert messages.status_code == 404
