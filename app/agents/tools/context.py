from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class ToolContext:
    user_id: UUID
    conversation_id: UUID
    session: AsyncSession
    default_weather_location: str
    default_timezone: str
