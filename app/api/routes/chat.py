import asyncio
import logging
from uuid import UUID

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, status
from openai import APIError
from pydantic import ValidationError

from app.agents.agent import AIConfigurationError, Agent
from app.core.config import get_settings
from app.core.database import SessionFactory
from app.services.auth import AuthService
from app.schemas.conversations import ChatMessageEvent, SocketAuth
from app.services.conversations import ConversationService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws/chat")
async def chat_socket(websocket: WebSocket) -> None:
    settings = get_settings()
    origin = websocket.headers.get("origin")
    if origin not in settings.cors_origins:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    try:
        auth_data = await asyncio.wait_for(websocket.receive_json(), timeout=10)
        auth_event = SocketAuth.model_validate(auth_data)
        async with SessionFactory() as session:
            user = await AuthService(session, settings).authenticate_access_token(
                auth_event.access_token
            )
            user_id = user.id
        await websocket.send_json({"type": "auth.ready"})
    except (TimeoutError, ValidationError, WebSocketDisconnect):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    except HTTPException:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    while True:
        try:
            event = ChatMessageEvent.model_validate(await websocket.receive_json())
        except WebSocketDisconnect:
            return
        except ValidationError as exc:
            await websocket.send_json(
                {
                    "type": "error",
                    "code": "invalid_message",
                    "message": "The chat message is invalid.",
                }
            )
            continue

        try:
            await _process_message(websocket, user_id, event)
        except WebSocketDisconnect:
            return
        except AIConfigurationError:
            await websocket.send_json(
                {
                    "type": "error",
                    "code": "ai_not_configured",
                    "message": "AI responses are unavailable until the selected provider API key is configured.",
                }
            )
        except APIError:
            await websocket.send_json(
                {
                    "type": "error",
                    "code": "provider_error",
                    "message": "The AI provider could not complete this response. Please try again.",
                }
            )


async def _process_message(
    websocket: WebSocket,
    user_id: UUID,
    event: ChatMessageEvent,
) -> None:
    settings = get_settings()
    async with SessionFactory() as session:
        service = ConversationService(session, settings)
        conversation, history = await service.start_turn(
            user_id,
            event.conversation_id,
            event.content,
        )
        await websocket.send_json(
            {
                "type": "message.started",
                "conversation_id": str(conversation.id),
            }
        )

        parts: list[str] = []
        async for event in Agent(settings).stream_reply(
            session,
            user_id,
            conversation,
            history,
        ):
            if event.type == "message.delta" and event.content is not None:
                parts.append(event.content)
                await websocket.send_json(
                    {
                        "type": event.type,
                        "conversation_id": str(conversation.id),
                        "content": event.content,
                    }
                )
            elif event.type == "tool.status":
                await websocket.send_json(
                    {
                        "type": event.type,
                        "conversation_id": str(conversation.id),
                        "tool_name": event.tool_name,
                        "status": event.status,
                    }
                )
            elif event.type == "confirmation.required":
                await websocket.send_json(
                    {
                        "type": event.type,
                        "conversation_id": str(conversation.id),
                        "confirmation_id": event.confirmation_id,
                        "action": event.action,
                        "summary": event.summary,
                        "expires_at": event.expires_at,
                    }
                )

        await websocket.send_json(
            {
                "type": "message.completed",
                "conversation_id": str(conversation.id),
                "content": "".join(parts),
            }
        )
