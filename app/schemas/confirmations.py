from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class PendingConfirmationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    tool_name: str
    summary: str
    expires_at: datetime


class ConfirmationResolveRequest(BaseModel):
    approved: bool


class ConfirmationResolutionResponse(BaseModel):
    confirmation_id: UUID
    conversation_id: UUID
    status: Literal["approved", "rejected", "expired", "failed"]
    message: str
