from typing import Any

from pydantic import Field, field_validator

from app.agents.tools.context import ToolContext
from app.agents.tools.task_tools import ToolInput
from app.services.weather import WeatherService


class GetWeatherInput(ToolInput):
    location: str | None = Field(default=None, max_length=150)

    @field_validator("location")
    @classmethod
    def location_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Weather location cannot be blank")
        return normalized


async def get_weather_handler(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    request = GetWeatherInput.model_validate(arguments)
    location = request.location or context.default_weather_location
    return await WeatherService().get_today(location)
