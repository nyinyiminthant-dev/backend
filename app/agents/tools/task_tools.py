from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agents.tools.context import ToolContext
from app.models.entities import Task
from app.schemas.tasks import TaskCreate, TaskUpdate
from app.services.confirmations import ConfirmationService
from app.services.tasks import TaskService


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateTaskInput(ToolInput):
    title: str = Field(min_length=1, max_length=300)
    description: str | None = None
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    category: str | None = Field(default=None, max_length=100)
    due_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Task title cannot be blank")
        return normalized

    @field_validator("due_at")
    @classmethod
    def due_date_must_include_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("Provide the task due date with a timezone offset")
        return value


class UpdateTaskInput(ToolInput):
    task_id: UUID
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = None
    status: Literal["pending", "in_progress", "completed", "cancelled"] | None = None
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    category: str | None = Field(default=None, max_length=100)
    due_at: datetime | None = None


class CompleteTaskInput(ToolInput):
    task_id: UUID


class DeleteTaskInput(ToolInput):
    task_id: UUID


class GetTasksInput(ToolInput):
    status: Literal["pending", "in_progress", "completed", "cancelled"] | None = None
    limit: int = Field(default=20, ge=1, le=50)


def task_to_dict(task: Task) -> dict[str, object]:
    return {
        "id": str(task.id),
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "priority": task.priority,
        "category": task.category,
        "due_at": task.due_at.isoformat() if task.due_at else None,
    }


async def create_task_handler(
    context: ToolContext, arguments: dict[str, object]
) -> dict[str, object]:
    data = TaskCreate.model_validate(arguments)
    task = await TaskService(context.session).create(context.user_id, data)
    return {"task": task_to_dict(task)}


async def update_task_handler(
    context: ToolContext, arguments: dict[str, object]
) -> dict[str, object]:
    update_input = UpdateTaskInput.model_validate(arguments)
    data = update_input.model_dump(exclude={"task_id"}, exclude_unset=True)
    task = await TaskService(context.session).update(
        context.user_id,
        update_input.task_id,
        TaskUpdate.model_validate(data),
    )
    return {"task": task_to_dict(task)}


async def complete_task_handler(
    context: ToolContext, arguments: dict[str, object]
) -> dict[str, object]:
    data = CompleteTaskInput.model_validate(arguments)
    task = await TaskService(context.session).complete(context.user_id, data.task_id)
    return {"task": task_to_dict(task)}


async def delete_task_handler(
    context: ToolContext, arguments: dict[str, object]
) -> dict[str, object]:
    data = DeleteTaskInput.model_validate(arguments)
    confirmation = await ConfirmationService(context.session).request_task_deletion(
        context.user_id,
        context.conversation_id,
        data.task_id,
    )
    return {
        "confirmation_required": True,
        "confirmation_id": str(confirmation.id),
        "action": confirmation.tool_name,
        "summary": confirmation.summary,
        "expires_at": confirmation.expires_at.isoformat(),
    }


async def get_tasks_handler(
    context: ToolContext, arguments: dict[str, object]
) -> dict[str, object]:
    data = GetTasksInput.model_validate(arguments)
    tasks = await TaskService(context.session).list(
        context.user_id,
        status_filter=data.status,
        limit=data.limit,
    )
    return {"tasks": [task_to_dict(task) for task in tasks], "count": len(tasks)}
