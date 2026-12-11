from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import Task


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_owned(self, task_id: UUID, user_id: UUID) -> Task | None:
        result = await self._session.execute(
            select(Task).where(Task.id == task_id, Task.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def list_owned(
        self, user_id: UUID, status_filter: str | None, limit: int
    ) -> list[Task]:
        statement = select(Task).where(Task.user_id == user_id)
        if status_filter is not None:
            statement = statement.where(Task.status == status_filter)
        result = await self._session.execute(
            statement.order_by(Task.due_at.asc().nulls_last(), Task.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())
