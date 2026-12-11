from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import get_current_user
from app.core.database import get_session
from app.models.entities import User
from app.schemas.confirmations import (
    ConfirmationResolutionResponse,
    ConfirmationResolveRequest,
    PendingConfirmationResponse,
)
from app.services.confirmations import ConfirmationService

router = APIRouter(prefix="/confirmations", tags=["confirmations"])


@router.get("/pending", response_model=list[PendingConfirmationResponse])
async def list_pending_confirmations(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[PendingConfirmationResponse]:
    confirmations = await ConfirmationService(session).list_pending(current_user.id)
    return [
        PendingConfirmationResponse.model_validate(confirmation)
        for confirmation in confirmations
    ]


@router.post(
    "/{confirmation_id}/resolve",
    response_model=ConfirmationResolutionResponse,
)
async def resolve_confirmation(
    confirmation_id: UUID,
    body: ConfirmationResolveRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ConfirmationResolutionResponse:
    return await ConfirmationService(session).resolve(
        current_user.id,
        confirmation_id,
        body.approved,
    )
