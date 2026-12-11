from datetime import datetime
import re
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class UsernamePasswordRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: SecretStr = Field(min_length=12, max_length=128)

    @field_validator("username")
    @classmethod
    def username_must_be_valid(cls, value: str) -> str:
        normalized = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,30}[A-Za-z0-9]", normalized):
            raise ValueError(
                "Username must be 3-32 characters and use letters, numbers, dots, "
                "underscores, or hyphens; it must start and end with a letter or number."
            )
        return normalized


class RegisterRequest(UsernamePasswordRequest):
    pass


class LoginRequest(UsernamePasswordRequest):
    pass


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    created_at: datetime


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int

