from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: Literal["user", "assistant", "tool", "system"]
    content: str
    created_at: datetime


class SocketAuth(BaseModel):
    type: Literal["auth"]
    access_token: str = Field(min_length=1, max_length=4096)


class ChatMessageEvent(BaseModel):
    type: Literal["message.send"]
    conversation_id: UUID | None = None
    content: str = Field(min_length=1, max_length=12000)
