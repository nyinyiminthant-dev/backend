import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from openai import APIError, AsyncOpenAI
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.prompts import SYSTEM_PROMPT
from app.agents.tools.execution import ToolExecutionManager
from app.agents.tools.registry import ToolRegistry
from app.core.config import Settings
from app.models.entities import Conversation, Message
from app.services.conversations import ConversationService

logger = logging.getLogger(__name__)


class AIConfigurationError(Exception):
    pass


@dataclass(frozen=True)
class AgentEvent:
    type: Literal["message.delta", "tool.status", "confirmation.required"]
    content: str | None = None
    tool_name: str | None = None
    status: str | None = None
    confirmation_id: str | None = None
    action: str | None = None
    summary: str | None = None
    expires_at: str | None = None


class Agent:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._registry = ToolRegistry()
        self._tool_executor = ToolExecutionManager(settings, self._registry)

    async def stream_reply(
        self,
        session: AsyncSession,
        user_id: UUID,
        conversation: Conversation,
        history: list[Message],
    ) -> AsyncIterator[AgentEvent]:
        if self._settings.ai_provider == "openai":
            api_key = self._settings.openai_api_key
            model_name = self._settings.openai_model
            setting_name = "NEXUS_OPENAI_API_KEY"
            base_url = None
        elif self._settings.ai_provider == "gemini":
            api_key = self._settings.gemini_api_key
            model_name = self._settings.gemini_model
            setting_name = "NEXUS_GEMINI_API_KEY"
            base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
        else:
            api_key = self._settings.groq_api_key
            model_name = self._settings.groq_model
            setting_name = "NEXUS_GROQ_API_KEY"
            base_url = "https://api.groq.com/openai/v1"

        if api_key is None or not api_key.get_secret_value().strip():
            raise AIConfigurationError(f"{setting_name} is not configured")

        messages: list[dict[str, object]] = [
            {"role": "system", "content": SYSTEM_PROMPT}
        ]
        messages.extend(
            {"role": message.role, "content": message.content}
            for message in history
            if message.role in {"user", "assistant"}
        )
        tool_schemas = [
            definition.openai_schema() for definition in self._registry.definitions
        ]
        conversation_service = ConversationService(session, self._settings)
        tool_call_count = 0
        final_text = ""
        client_options: dict[str, object] = {
            "api_key": api_key.get_secret_value(),
            "timeout": 45.0,
            "max_retries": 1,
        }
        if base_url is not None:
            client_options["base_url"] = base_url
        client = AsyncOpenAI(**client_options)
        try:
            for tool_round in range(self._settings.agent_max_tool_rounds + 1):
                tool_calls: dict[int, dict[str, str]] = {}
                response_parts: list[str] = []
                request: dict[str, object] = {
                    "model": model_name,
                    "messages": messages,
                    "stream": True,
                }
                if tool_round < self._settings.agent_max_tool_rounds:
                    request["tools"] = tool_schemas
                    request["tool_choice"] = "auto"

                stream = await client.chat.completions.create(**request)
                async for chunk in stream:
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta
                    if delta.content:
                        response_parts.append(delta.content)
                    for tool_call in delta.tool_calls or []:
                        call = tool_calls.setdefault(
                            tool_call.index,
                            {"id": "", "name": "", "arguments": ""},
                        )
                        if tool_call.id:
                            call["id"] = tool_call.id
                        if tool_call.function and tool_call.function.name:
                            call["name"] += tool_call.function.name
                        if tool_call.function and tool_call.function.arguments:
                            call["arguments"] += tool_call.function.arguments

                if not tool_calls:
                    final_text = "".join(response_parts)
                    for part in response_parts:
                        yield AgentEvent(type="message.delta", content=part)
                    break
                if tool_round >= self._settings.agent_max_tool_rounds:
                    final_text = "I could not finish this request within the allowed tool steps."
                    yield AgentEvent(type="message.delta", content=final_text)
                    break

                messages.append(
                    {
                        "role": "assistant",
                        "content": "".join(response_parts) or None,
                        "tool_calls": [
                            {
                                "id": call["id"],
                                "type": "function",
                                "function": {
                                    "name": call["name"],
                                    "arguments": call["arguments"],
                                },
                            }
                            for _, call in sorted(tool_calls.items())
                        ],
                    }
                )
                for _, call in sorted(tool_calls.items()):
                    tool_call_count += 1
                    tool_name = call["name"]
                    tool_call_id = call["id"]
                    yield AgentEvent(
                        type="tool.status",
                        tool_name=tool_name or "unknown tool",
                        status="running",
                    )
                    if tool_call_count > self._settings.agent_max_tool_calls:
                        result: dict[str, object] = {
                            "ok": False,
                            "error": "The tool-call limit for this turn was reached.",
                        }
                    elif not tool_call_id or not tool_name:
                        result = {
                            "ok": False,
                            "error": "The model returned an incomplete tool call.",
                        }
                    else:
                        result = await self._tool_executor.execute(
                            name=tool_name,
                            arguments_json=call["arguments"],
                            user_id=user_id,
                            conversation_id=conversation.id,
                            session=session,
                        )
                    status = "completed" if result.get("ok") else "failed"
                    yield AgentEvent(
                        type="tool.status",
                        tool_name=tool_name or "unknown tool",
                        status=status,
                    )
                    confirmation = result.get("result")
                    if (
                        result.get("ok") is True
                        and isinstance(confirmation, dict)
                        and confirmation.get("confirmation_required") is True
                    ):
                        confirmation_id = confirmation.get("confirmation_id")
                        action = confirmation.get("action")
                        summary = confirmation.get("summary")
                        expires_at = confirmation.get("expires_at")
                        if (
                            isinstance(confirmation_id, str)
                            and isinstance(action, str)
                            and isinstance(summary, str)
                            and isinstance(expires_at, str)
                        ):
                            yield AgentEvent(
                                type="confirmation.required",
                                confirmation_id=confirmation_id,
                                action=action,
                                summary=summary,
                                expires_at=expires_at,
                            )
                    if tool_name and tool_call_id:
                        await conversation_service.save_tool_message(
                            conversation,
                            tool_name,
                            tool_call_id,
                            result,
                        )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call_id,
                            "content": json.dumps(result, ensure_ascii=False),
                        }
                    )
        except APIError:
            logger.exception(
                "AI provider request failed",
                extra={
                    "conversation_id": str(conversation.id),
                    "user_id": str(user_id),
                    "provider": self._settings.ai_provider,
                },
            )
            raise
        finally:
            await client.close()

        if final_text:
            await conversation_service.save_assistant_message(
                conversation,
                final_text,
            )
