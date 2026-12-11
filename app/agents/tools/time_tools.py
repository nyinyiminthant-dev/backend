from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator

from app.agents.tools.context import ToolContext
from app.agents.tools.task_tools import ToolInput
from app.services.clock import get_current_time


class GetCurrentTimeInput(ToolInput):
    timezone: str | None = Field(
        default=None,
        max_length=64,
        description="IANA timezone name, for example Asia/Yangon or Europe/London.",
    )

    @field_validator("timezone")
    @classmethod
    def timezone_must_be_valid(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Timezone cannot be blank")
        try:
            ZoneInfo(normalized)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Use a valid IANA timezone name") from exc
        return normalized


async def get_current_time_handler(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, str]:
    request = GetCurrentTimeInput.model_validate(arguments)
    timezone_name = request.timezone or context.default_timezone
    return get_current_time(timezone_name)
