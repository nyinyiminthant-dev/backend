from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.agents.tools.context import ToolContext
from app.agents.tools.task_tools import (
    CompleteTaskInput,
    CreateTaskInput,
    DeleteTaskInput,
    GetTasksInput,
    UpdateTaskInput,
    complete_task_handler,
    create_task_handler,
    delete_task_handler,
    get_tasks_handler,
    update_task_handler,
)
from app.agents.tools.time_tools import (
    GetCurrentTimeInput,
    get_current_time_handler,
)
from app.agents.tools.weather_tools import (
    GetWeatherInput,
    get_weather_handler,
)

ToolHandler = Callable[
    [ToolContext, dict[str, Any]], Awaitable[dict[str, Any]]
]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_model: type[BaseModel]
    handler: ToolHandler

    def openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_model.model_json_schema(),
            },
        }


class ToolRegistry:
    def __init__(self) -> None:
        definitions = (
            ToolDefinition(
                name="create_task",
                description="Create a task for the authenticated user.",
                input_model=CreateTaskInput,
                handler=create_task_handler,
            ),
            ToolDefinition(
                name="update_task",
                description="Update one of the authenticated user's tasks.",
                input_model=UpdateTaskInput,
                handler=update_task_handler,
            ),
            ToolDefinition(
                name="complete_task",
                description="Mark one of the authenticated user's tasks completed.",
                input_model=CompleteTaskInput,
                handler=complete_task_handler,
            ),
            ToolDefinition(
                name="delete_task",
                description=(
                    "Request deletion of one of the authenticated user's tasks. "
                    "This creates a pending confirmation; it never deletes the task directly."
                ),
                input_model=DeleteTaskInput,
                handler=delete_task_handler,
            ),
            ToolDefinition(
                name="get_tasks",
                description="List the authenticated user's tasks, optionally filtered by status.",
                input_model=GetTasksInput,
                handler=get_tasks_handler,
            ),
            ToolDefinition(
                name="get_weather",
                description=(
                    "Fetch current conditions and today's forecast from Open-Meteo. "
                    "If location is omitted, use the configured default weather location."
                ),
                input_model=GetWeatherInput,
                handler=get_weather_handler,
            ),
            ToolDefinition(
                name="get_current_time",
                description=(
                    "Get the current date and time from the server clock. "
                    "If timezone is omitted, use the configured default timezone. "
                    "Accepts an IANA timezone such as Asia/Yangon or Europe/London."
                ),
                input_model=GetCurrentTimeInput,
                handler=get_current_time_handler,
            ),
        )
        self._definitions = {definition.name: definition for definition in definitions}

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(self._definitions.values())

    def get(self, name: str) -> ToolDefinition | None:
        return self._definitions.get(name)

