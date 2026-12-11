from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.base import utc_now
from app.models.entities import ActionConfirmation, Conversation, Message
from app.repositories.tasks import TaskRepository
from app.schemas.confirmations import ConfirmationResolutionResponse
from app.services.tasks import TaskService

CONFIRMATION_TTL = timedelta(minutes=10)


class ConfirmationService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def request_task_deletion(
        self, user_id: UUID, conversation_id: UUID, task_id: UUID
    ) -> ActionConfirmation:
        conversation_result = await self._session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )
        if conversation_result.scalar_one_or_none() is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )

        task = await TaskRepository(self._session).get_owned(task_id, user_id)
        if task is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        confirmation = ActionConfirmation(
            user_id=user_id,
            conversation_id=conversation_id,
            tool_name="delete_task",
            payload={"task_id": str(task.id)},
            summary=f'Delete task "{task.title}"?',
            expires_at=utc_now() + CONFIRMATION_TTL,
        )
        self._session.add(confirmation)
        await self._session.commit()
        await self._session.refresh(confirmation)
        return confirmation

    async def list_pending(self, user_id: UUID) -> list[ActionConfirmation]:
        now = utc_now()
        await self._session.execute(
            update(ActionConfirmation)
            .where(
                ActionConfirmation.user_id == user_id,
                ActionConfirmation.status == "pending",
                ActionConfirmation.expires_at <= now,
            )
            .values(status="expired", resolved_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        await self._session.commit()
        result = await self._session.execute(
            select(ActionConfirmation)
            .where(
                ActionConfirmation.user_id == user_id,
                ActionConfirmation.status == "pending",
            )
            .order_by(ActionConfirmation.created_at.asc())
        )
        return list(result.scalars().all())

    async def resolve(
        self, user_id: UUID, confirmation_id: UUID, approved: bool
    ) -> ConfirmationResolutionResponse:
        result = await self._session.execute(
            select(ActionConfirmation)
            .where(
                ActionConfirmation.id == confirmation_id,
                ActionConfirmation.user_id == user_id,
            )
            .with_for_update()
        )
        confirmation = result.scalar_one_or_none()
        if confirmation is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Confirmation not found",
            )

        if confirmation.status != "pending":
            return self._resolution_for_existing(confirmation)

        now = utc_now()
        expires_at = confirmation.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= now:
            confirmation.status = "expired"
            message = "The deletion request expired. Nothing was deleted."
            await self._save_result_message(confirmation, message, now)
            await self._session.commit()
            return self._response(confirmation, "expired", message)

        if not approved:
            confirmation.status = "rejected"
            message = "The task deletion was canceled."
            await self._save_result_message(confirmation, message, now)
            await self._session.commit()
            return self._response(confirmation, "rejected", message)

        if confirmation.tool_name != "delete_task":
            confirmation.status = "failed"
            message = "This action is not supported. Nothing was changed."
            await self._save_result_message(confirmation, message, now)
            await self._session.commit()
            return self._response(confirmation, "failed", message)

        try:
            task_id = UUID(str(confirmation.payload["task_id"]))
        except (KeyError, TypeError, ValueError):
            confirmation.status = "failed"
            message = "The deletion request is invalid. Nothing was changed."
            await self._save_result_message(confirmation, message, now)
            await self._session.commit()
            return self._response(confirmation, "failed", message)

        try:
            task = await TaskService(self._session).delete(
                user_id, task_id, commit=False
            )
        except HTTPException as exc:
            if exc.status_code != status.HTTP_404_NOT_FOUND:
                raise
            confirmation.status = "failed"
            message = "The task no longer exists. Nothing was deleted."
            await self._save_result_message(confirmation, message, now)
            await self._session.commit()
            return self._response(confirmation, "failed", message)

        confirmation.status = "approved"
        message = f'Deleted task: "{task.title}".'
        await self._save_result_message(confirmation, message, now)
        await self._session.commit()
        return self._response(confirmation, "approved", message)

    async def _save_result_message(
        self, confirmation: ActionConfirmation, content: str, now: datetime
    ) -> None:
        confirmation.resolved_at = now
        confirmation.updated_at = now
        await self._session.execute(
            update(Conversation)
            .where(
                Conversation.id == confirmation.conversation_id,
                Conversation.user_id == confirmation.user_id,
            )
            .values(updated_at=now)
        )
        self._session.add(
            Message(
                conversation_id=confirmation.conversation_id,
                role="assistant",
                content=content,
            )
        )

    @staticmethod
    def _response(
        confirmation: ActionConfirmation,
        result_status: str,
        message: str,
    ) -> ConfirmationResolutionResponse:
        return ConfirmationResolutionResponse(
            confirmation_id=confirmation.id,
            conversation_id=confirmation.conversation_id,
            status=result_status,
            message=message,
        )

    @classmethod
    def _resolution_for_existing(
        cls, confirmation: ActionConfirmation
    ) -> ConfirmationResolutionResponse:
        messages = {
            "approved": "This task deletion was already completed.",
            "rejected": "This task deletion was already canceled.",
            "expired": "This deletion request has expired. Nothing was deleted.",
            "failed": "This deletion request could not be completed.",
        }
        return cls._response(
            confirmation,
            confirmation.status,
            messages[confirmation.status],
        )
