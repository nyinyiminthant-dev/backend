from datetime import UTC
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.base import utc_now
from app.models.entities import Task
from app.repositories.tasks import TaskRepository
from app.schemas.tasks import TaskCreate, TaskUpdate


class TaskService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._tasks = TaskRepository(session)

    async def create(self, user_id: UUID, data: TaskCreate) -> Task:
        values = data.model_dump()
        if values["due_at"] is not None:
            values["due_at"] = values["due_at"].astimezone(UTC)
        task = Task(user_id=user_id, **values)
        self._session.add(task)
        await self._session.commit()
        await self._session.refresh(task)
        return task

    async def update(
        self, user_id: UUID, task_id: UUID, data: TaskUpdate
    ) -> Task:
        task = await self._get_owned_or_404(user_id, task_id)
        changes = data.model_dump(exclude_unset=True)
        if changes.get("due_at") is not None:
            changes["due_at"] = changes["due_at"].astimezone(UTC)
        for field, value in changes.items():
            setattr(task, field, value)
        task.updated_at = utc_now()
        await self._session.commit()
        await self._session.refresh(task)
        return task

    async def complete(self, user_id: UUID, task_id: UUID) -> Task:
        task = await self._get_owned_or_404(user_id, task_id)
        task.status = "completed"
        task.updated_at = utc_now()
        await self._session.commit()
        await self._session.refresh(task)
        return task

    async def delete(
        self, user_id: UUID, task_id: UUID, *, commit: bool = True
    ) -> Task:
        task = await self._get_owned_or_404(user_id, task_id)
        await self._session.delete(task)
        if commit:
            await self._session.commit()
        return task

    async def list(
        self, user_id: UUID, status_filter: str | None = None, limit: int = 20
    ) -> list[Task]:
        return await self._tasks.list_owned(user_id, status_filter, limit)

    async def _get_owned_or_404(self, user_id: UUID, task_id: UUID) -> Task:
        task = await self._tasks.get_owned(task_id, user_id)
        if task is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )
        return task
