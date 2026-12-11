import asyncio
import json
import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.tools.context import ToolContext
from app.agents.tools.registry import ToolRegistry
from app.core.config import Settings

logger = logging.getLogger(__name__)


class ToolExecutionManager:
    def __init__(self, settings: Settings, registry: ToolRegistry) -> None:
        self._settings = settings
        self._registry = registry

    async def execute(
        self,
        *,
        name: str,
        arguments_json: str,
        user_id: UUID,
        conversation_id: UUID,
        session: AsyncSession,
    ) -> dict[str, Any]:
        definition = self._registry.get(name)
        if definition is None:
            return {"ok": False, "error": "This tool is not available."}
        if len(arguments_json) > 8192:
            return {"ok": False, "error": "Tool arguments exceeded the size limit."}
        try:
            arguments = definition.input_model.model_validate_json(arguments_json)
            result = await asyncio.wait_for(
                definition.handler(
                    ToolContext(
                        user_id,
                        conversation_id,
                        session,
                        self._settings.default_weather_location,
                        self._settings.default_timezone,
                    ),
                    arguments.model_dump(exclude_unset=True),
                ),
                timeout=self._settings.agent_tool_timeout_seconds,
            )
            logger.info(
                "Agent tool completed",
                extra={"tool_name": name, "user_id": str(user_id)},
            )
            return {"ok": True, "result": result}
        except ValidationError:
            return {"ok": False, "error": "Tool arguments failed validation."}
        except json.JSONDecodeError:
            return {"ok": False, "error": "Tool arguments must be valid JSON."}
        except asyncio.TimeoutError:
            logger.warning(
                "Agent tool timed out",
                extra={"tool_name": name, "user_id": str(user_id)},
            )
            return {
                "ok": False,
                "error": "The operation timed out; verify the task state before retrying.",
            }
        except HTTPException as exc:
            return {"ok": False, "error": str(exc.detail)}
        except SQLAlchemyError:
            logger.exception(
                "Agent tool database operation failed",
                extra={"tool_name": name, "user_id": str(user_id)},
            )
            await session.rollback()
            return {"ok": False, "error": "The requested operation could not be saved."}
