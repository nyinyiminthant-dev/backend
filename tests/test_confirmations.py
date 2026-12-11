from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.base import Base, utc_now
from app.models.entities import ActionConfirmation, Conversation, Message, Task, User
from app.repositories.tasks import TaskRepository
from app.services.confirmations import ConfirmationService


async def _create_state(session_factory):
    async with session_factory() as session:
        username = uuid4().hex
        user = User(
            username=username,
            username_normalized=username,
            password_hash="not-used",
        )
        session.add(user)
        await session.flush()
        conversation = Conversation(user_id=user.id, title="Task request")
        task = Task(user_id=user.id, title="Old project")
        session.add_all([conversation, task])
        await session.commit()
        return user.id, conversation.id, task.id


@pytest.mark.asyncio
async def test_task_deletion_requires_confirmation_and_can_be_rejected() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    user_id, conversation_id, task_id = await _create_state(session_factory)

    async with session_factory() as session:
        service = ConfirmationService(session)
        confirmation = await service.request_task_deletion(
            user_id, conversation_id, task_id
        )
        task = await TaskRepository(session).get_owned(task_id, user_id)
        pending = await service.list_pending(user_id)

        assert task is not None
        assert [item.id for item in pending] == [confirmation.id]

        result = await service.resolve(user_id, confirmation.id, approved=False)
        task_after_rejection = await TaskRepository(session).get_owned(task_id, user_id)

    assert result.status == "rejected"
    assert task_after_rejection is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_approved_task_deletion_is_atomic_and_idempotent() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    user_id, conversation_id, task_id = await _create_state(session_factory)

    async with session_factory() as session:
        confirmation = await ConfirmationService(session).request_task_deletion(
            user_id, conversation_id, task_id
        )
        service = ConfirmationService(session)
        result = await service.resolve(user_id, confirmation.id, approved=True)
        repeated_result = await service.resolve(
            user_id, confirmation.id, approved=True
        )
        task = await TaskRepository(session).get_owned(task_id, user_id)
        messages = await session.execute(
            select(Message).where(
                Message.conversation_id == conversation_id,
                Message.role == "assistant",
            )
        )

    assert result.status == "approved"
    assert repeated_result.status == "approved"
    assert task is None
    assert len(messages.scalars().all()) == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_expired_confirmation_and_other_user_cannot_delete_task() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    user_id, conversation_id, task_id = await _create_state(session_factory)
    other_user_id = uuid4()

    async with session_factory() as session:
        confirmation = await ConfirmationService(session).request_task_deletion(
            user_id, conversation_id, task_id
        )
        confirmation.expires_at = utc_now() - timedelta(minutes=1)
        await session.commit()

        with pytest.raises(HTTPException) as exception:
            await ConfirmationService(session).resolve(
                other_user_id, confirmation.id, approved=True
            )
        assert exception.value.status_code == 404

        result = await ConfirmationService(session).resolve(
            user_id, confirmation.id, approved=True
        )
        task = await TaskRepository(session).get_owned(task_id, user_id)
        status_value = await session.scalar(
            select(ActionConfirmation.status).where(
                ActionConfirmation.id == confirmation.id
            )
        )

    assert result.status == "expired"
    assert status_value == "expired"
    assert task is not None
    await engine.dispose()
