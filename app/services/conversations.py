import json
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.base import utc_now
from app.models.entities import Conversation, Message


class ConversationService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def list_for_user(self, user_id: UUID) -> list[Conversation]:
        result = await self._session.execute(
            select(Conversation)
            .where(Conversation.user_id == user_id, Conversation.archived_at.is_(None))
            .order_by(Conversation.updated_at.desc())
        )
        return list(result.scalars().all())

    async def create(self, user_id: UUID, title: str | None = None) -> Conversation:
        conversation = Conversation(
            user_id=user_id,
            title=title or "New conversation",
        )
        self._session.add(conversation)
        await self._session.commit()
        await self._session.refresh(conversation)
        return conversation

    async def get_owned(
        self, user_id: UUID, conversation_id: UUID
    ) -> Conversation:
        result = await self._session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
                Conversation.archived_at.is_(None),
            )
        )
        conversation = result.scalar_one_or_none()
        if conversation is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        return conversation

    async def get_messages(
        self, user_id: UUID, conversation_id: UUID
    ) -> list[Message]:
        await self.get_owned(user_id, conversation_id)
        result = await self._session.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc())
        )
        return list(result.scalars().all())

    async def start_turn(
        self,
        user_id: UUID,
        conversation_id: UUID | None,
        content: str,
    ) -> tuple[Conversation, list[Message]]:
        if conversation_id is None:
            conversation = Conversation(
                user_id=user_id,
                title=self._conversation_title(content),
            )
            self._session.add(conversation)
            await self._session.flush()
        else:
            conversation = await self.get_owned(user_id, conversation_id)
            if conversation.title == "New conversation":
                conversation.title = self._conversation_title(content)

        conversation.updated_at = utc_now()
        self._session.add(Message(conversation_id=conversation.id, role="user", content=content))
        await self._session.commit()

        result = await self._session.execute(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.desc())
            .limit(self._settings.chat_history_limit)
        )
        history = list(reversed(result.scalars().all()))
        return conversation, history

    async def save_assistant_message(
        self, conversation: Conversation, content: str
    ) -> Message:
        conversation.updated_at = utc_now()
        message = Message(
            conversation_id=conversation.id,
            role="assistant",
            content=content,
        )
        conversation.updated_at = utc_now()
        self._session.add(message)
        await self._session.commit()
        await self._session.refresh(message)
        return message

    async def save_tool_message(
        self,
        conversation: Conversation,
        tool_name: str,
        tool_call_id: str,
        result: dict[str, object],
    ) -> Message:
        message = Message(
            conversation_id=conversation.id,
            role="tool",
            content=json.dumps(result, ensure_ascii=False),
            message_metadata={"tool_name": tool_name, "tool_call_id": tool_call_id},
        )
        self._session.add(message)
        await self._session.commit()
        return message

    @staticmethod
    def _conversation_title(content: str) -> str:
        normalized = " ".join(content.split())
        return normalized[:77] + "..." if len(normalized) > 80 else normalized
