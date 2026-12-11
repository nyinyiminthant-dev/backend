from collections.abc import AsyncIterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agents.agent import AIConfigurationError, Agent
from app.agents.tools.execution import ToolExecutionManager
from app.agents.tools.registry import ToolRegistry
from app.core.config import Settings
from app.models.base import Base
from app.models.entities import ActionConfirmation, Conversation, Message, Task, User


class _FakeStream:
    def __init__(self, chunks: list[SimpleNamespace] | None = None) -> None:
        self._chunks = chunks or [
            SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        delta=SimpleNamespace(content=part, tool_calls=[])
                    )
                ]
            )
            for part in ["Hello", " there."]
        ]

    def __aiter__(self) -> AsyncIterator[SimpleNamespace]:
        async def generate() -> AsyncIterator[SimpleNamespace]:
            for chunk in self._chunks:
                yield chunk

        return generate()


class _FakeClient:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create_completion)
        )
        self.closed = False
        self.create_calls: list[dict[str, object]] = []

    async def _create_completion(self, **kwargs: object) -> _FakeStream:
        self.create_calls.append(kwargs)
        return _FakeStream()

    async def close(self) -> None:
        self.closed = True


class _FakeToolFlowClient:
    def __init__(self) -> None:
        tool_call = SimpleNamespace(
            index=0,
            id="call_create_task",
            function=SimpleNamespace(
                name="create_task",
                arguments='{"title":"Prepare interview","priority":"high"}',
            ),
        )
        self._responses = [
            [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(content=None, tool_calls=[tool_call])
                        )
                    ]
                )
            ],
            [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(content="Task created.", tool_calls=[])
                        )
                    ]
                )
            ],
        ]
        self.calls = 0
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create_completion)
        )

    async def _create_completion(self, **_: object) -> _FakeStream:
        response = self._responses[self.calls]
        self.calls += 1
        return _FakeStream(response)

    async def close(self) -> None:
        return None


class _FakeDeleteFlowClient:
    def __init__(self, task_id: str) -> None:
        tool_call = SimpleNamespace(
            index=0,
            id="call_delete_task",
            function=SimpleNamespace(
                name="delete_task",
                arguments=f'{{"task_id":"{task_id}"}}',
            ),
        )
        self._responses = [
            [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(content=None, tool_calls=[tool_call])
                        )
                    ]
                )
            ],
            [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(
                                content="I am waiting for your approval.",
                                tool_calls=[],
                            )
                        )
                    ]
                )
            ],
        ]
        self.calls = 0
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create_completion)
        )

    async def _create_completion(self, **_: object) -> _FakeStream:
        response = self._responses[self.calls]
        self.calls += 1
        return _FakeStream(response)

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_agent_streams_and_persists_assistant_response(monkeypatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    fake_client = _FakeClient()
    monkeypatch.setattr("app.agents.agent.AsyncOpenAI", lambda **_: fake_client)
    settings = Settings(openai_api_key=SecretStr("test-api-key"))

    async with session_factory() as session:
        user = User(
            username="agent",
            username_normalized="agent",
            password_hash="not-used",
        )
        session.add(user)
        await session.flush()
        conversation = Conversation(user_id=user.id, title="Test conversation")
        session.add(conversation)
        await session.flush()
        session.add(Message(conversation_id=conversation.id, role="user", content="Hello"))
        await session.commit()

        parts = [
            part
            async for part in Agent(settings).stream_reply(
                session,
                user.id,
                conversation,
                [Message(role="user", content="Hello")],
            )
        ]
        result = await session.execute(
            select(Message).where(
                Message.conversation_id == conversation.id,
                Message.role == "assistant",
            )
        )
        assistant_content = result.scalar_one().content

    assert [part.content for part in parts] == ["Hello", " there."]
    assert assistant_content == "Hello there."
    assert fake_client.closed
    await engine.dispose()


@pytest.mark.asyncio
async def test_agent_requires_openai_key() -> None:
    agent = Agent(Settings(openai_api_key=None))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        with pytest.raises(AIConfigurationError):
            async for _ in agent.stream_reply(
                session,
                uuid4(),
                Conversation(user_id=uuid4(), title="test"),
                [],
            ):
                pass

    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "key_field", "model_field", "model_name", "base_url"),
    [
        (
            "gemini",
            "gemini_api_key",
            "gemini_model",
            "gemini-test-model",
            "https://generativelanguage.googleapis.com/v1beta/openai/",
        ),
        (
            "groq",
            "groq_api_key",
            "groq_model",
            "llama-test-model",
            "https://api.groq.com/openai/v1",
        ),
    ],
)
async def test_agent_uses_openai_compatible_provider_endpoint(
    monkeypatch,
    provider: str,
    key_field: str,
    model_field: str,
    model_name: str,
    base_url: str,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    fake_client = _FakeClient()
    client_options: list[dict[str, object]] = []

    def create_client(**kwargs: object) -> _FakeClient:
        client_options.append(kwargs)
        return fake_client

    monkeypatch.setattr("app.agents.agent.AsyncOpenAI", create_client)
    settings = Settings(
        ai_provider=provider,
        **{
            key_field: SecretStr("test-provider-key"),
            model_field: model_name,
        },
    )

    async with session_factory() as session:
        user = User(
            username="gemini-agent",
            username_normalized="gemini-agent",
            password_hash="not-used",
        )
        session.add(user)
        await session.flush()
        conversation = Conversation(user_id=user.id, title="Gemini test")
        session.add(conversation)
        await session.flush()
        history = [Message(role="user", content="Hello")]
        events = [
            event
            async for event in Agent(settings).stream_reply(
                session,
                user.id,
                conversation,
                history,
            )
        ]

    assert [event.content for event in events] == ["Hello", " there."]
    assert client_options[0]["api_key"] == "test-provider-key"
    assert client_options[0]["base_url"] == base_url
    assert fake_client.create_calls[0]["model"] == model_name
    assert fake_client.closed
    await engine.dispose()


@pytest.mark.asyncio
async def test_agent_executes_validated_task_tool_then_streams_final_reply(
    monkeypatch,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    fake_client = _FakeToolFlowClient()
    monkeypatch.setattr("app.agents.agent.AsyncOpenAI", lambda **_: fake_client)
    settings = Settings(openai_api_key=SecretStr("test-api-key"))

    async with session_factory() as session:
        user = User(
            username="tool-agent",
            username_normalized="tool-agent",
            password_hash="not-used",
        )
        session.add(user)
        await session.flush()
        conversation = Conversation(user_id=user.id, title="Task request")
        session.add(conversation)
        await session.flush()
        user_message = Message(
            conversation_id=conversation.id,
            role="user",
            content="Create an interview task",
        )
        session.add(user_message)
        await session.commit()

        events = [
            event
            async for event in Agent(settings).stream_reply(
                session,
                user.id,
                conversation,
                [user_message],
            )
        ]
        tasks = await session.execute(
            select(Message).where(
                Message.conversation_id == conversation.id,
                Message.role == "assistant",
            )
        )
        assistant_messages = tasks.scalars().all()
        tool_messages = await session.execute(
            select(Message).where(
                Message.conversation_id == conversation.id,
                Message.role == "tool",
            )
        )

    assert [event.type for event in events] == [
        "tool.status",
        "tool.status",
        "message.delta",
    ]
    assert assistant_messages[-1].content == "Task created."
    assert len(tool_messages.scalars().all()) == 1
    assert fake_client.calls == 2
    await engine.dispose()


@pytest.mark.asyncio
async def test_agent_requests_confirmation_before_destructive_tool(
    monkeypatch,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        user = User(
            username="delete-agent",
            username_normalized="delete-agent",
            password_hash="not-used",
        )
        session.add(user)
        await session.flush()
        conversation = Conversation(user_id=user.id, title="Delete request")
        task = Task(user_id=user.id, title="Old project")
        session.add_all([conversation, task])
        await session.flush()
        user_message = Message(
            conversation_id=conversation.id,
            role="user",
            content="Delete the old project task",
        )
        session.add(user_message)
        await session.commit()

        fake_client = _FakeDeleteFlowClient(str(task.id))
        monkeypatch.setattr("app.agents.agent.AsyncOpenAI", lambda **_: fake_client)
        events = [
            event
            async for event in Agent(
                Settings(openai_api_key=SecretStr("test-api-key"))
            ).stream_reply(
                session,
                user.id,
                conversation,
                [user_message],
            )
        ]
        remaining_task = await session.get(Task, task.id)
        confirmation = await session.scalar(
            select(ActionConfirmation).where(
                ActionConfirmation.conversation_id == conversation.id
            )
        )

    confirmation_event = next(
        event for event in events if event.type == "confirmation.required"
    )
    assert confirmation_event.summary == 'Delete task "Old project"?'
    assert confirmation_event.expires_at is not None
    assert remaining_task is not None
    assert confirmation is not None
    assert confirmation.status == "pending"
    assert fake_client.calls == 2
    await engine.dispose()


@pytest.mark.asyncio
async def test_task_tools_validate_arguments_and_enforce_user_ownership() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    manager = ToolExecutionManager(Settings(), ToolRegistry())

    async with session_factory() as session:
        owner = User(
            username="task-owner",
            username_normalized="task-owner",
            password_hash="not-used",
        )
        other_user = User(
            username="task-other",
            username_normalized="task-other",
            password_hash="not-used",
        )
        session.add_all([owner, other_user])
        await session.flush()
        conversation = Conversation(user_id=owner.id, title="Task tools")
        session.add(conversation)
        await session.flush()

        created = await manager.execute(
            name="create_task",
            arguments_json='{"title":"Review proposal","priority":"high"}',
            user_id=owner.id,
            conversation_id=conversation.id,
            session=session,
        )
        assert created["ok"] is True
        task_id = created["result"]["task"]["id"]

        updated = await manager.execute(
            name="update_task",
            arguments_json=f'{{"task_id":"{task_id}","priority":"urgent"}}',
            user_id=owner.id,
            conversation_id=conversation.id,
            session=session,
        )
        assert updated["ok"] is True
        assert updated["result"]["task"]["title"] == "Review proposal"
        assert updated["result"]["task"]["priority"] == "urgent"

        owner_tasks = await manager.execute(
            name="get_tasks",
            arguments_json="{}",
            user_id=owner.id,
            conversation_id=conversation.id,
            session=session,
        )
        other_tasks = await manager.execute(
            name="get_tasks",
            arguments_json="{}",
            user_id=other_user.id,
            conversation_id=conversation.id,
            session=session,
        )
        invalid = await manager.execute(
            name="create_task",
            arguments_json='{"title":" "}',
            user_id=owner.id,
            conversation_id=conversation.id,
            session=session,
        )

    assert owner_tasks["result"]["count"] == 1
    assert other_tasks["result"]["count"] == 0
    assert invalid["ok"] is False
    await engine.dispose()

