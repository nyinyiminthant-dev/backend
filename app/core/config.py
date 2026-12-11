from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: str = Field(default="development", min_length=1)
    database_url: str = Field(
        default="postgresql+asyncpg://nexus:nexus@localhost:5432/nexus",
        min_length=1,
    )
    log_level: str = Field(default="INFO", min_length=1)
    api_prefix: str = Field(default="/api/v1", pattern=r"^/.*$")
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    jwt_secret_key: str = Field(
        default="development-only-secret-key-not-for-production-change-this"
    )
    access_token_minutes: int = Field(default=15, gt=0, le=60)
    refresh_token_days: int = Field(default=30, gt=0, le=365)
    ai_provider: Literal["openai", "gemini", "groq"] = "openai"
    openai_api_key: SecretStr | None = None
    openai_model: str = Field(default="gpt-4o-mini", min_length=1)
    gemini_api_key: SecretStr | None = None
    gemini_model: str = Field(default="gemini-3.5-flash-lite", min_length=1)
    groq_api_key: SecretStr | None = None
    groq_model: str = Field(default="openai/gpt-oss-120b", min_length=1)
    default_weather_location: str = Field(default="Yangon", min_length=1, max_length=150)
    default_timezone: str = Field(default="Asia/Yangon", min_length=1, max_length=64)
    chat_history_limit: int = Field(default=20, ge=1, le=100)
    agent_max_tool_calls: int = Field(default=5, ge=1, le=10)
    agent_max_tool_rounds: int = Field(default=3, ge=1, le=5)
    agent_tool_timeout_seconds: float = Field(default=8.0, gt=0, le=30)

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if self.environment.lower() == "production" and (
            self.jwt_secret_key.startswith("development-only-")
            or len(self.jwt_secret_key) < 32
        ):
            raise ValueError("A strong NEXUS_JWT_SECRET_KEY is required in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

