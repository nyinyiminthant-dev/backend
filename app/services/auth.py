import hashlib
import secrets
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import jwt
from fastapi import HTTPException, status
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.base import utc_now
from app.models.entities import AuthSession, User, UserPreferences
from app.repositories.users import UserRepository

password_hasher = PasswordHash.recommended()
_dummy_password_hash = password_hasher.hash("not-a-real-user-password")


class AuthService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._users = UserRepository(session)

    async def register(self, username: str, password: str) -> tuple[User, str, str]:
        clean_username = username.strip()
        normalized_username = clean_username.casefold()
        if await self._users.get_by_normalized_username(normalized_username):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this username already exists",
            )

        user = User(
            username=clean_username,
            username_normalized=normalized_username,
            password_hash=password_hasher.hash(password),
        )
        self._session.add(user)
        try:
            await self._session.flush()
            self._session.add(UserPreferences(user_id=user.id))
            session_id, refresh_token = await self._create_refresh_session(user.id)
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this username already exists",
            ) from exc

        await self._session.refresh(user)
        access_token = self._create_access_token(user.id, session_id)
        return user, access_token, refresh_token

    async def login(self, username: str, password: str) -> tuple[User, str, str]:
        normalized_username = username.strip().casefold()
        user = await self._users.get_by_normalized_username(normalized_username)
        password_hash = user.password_hash if user else _dummy_password_hash
        password_matches = password_hasher.verify(password, password_hash)
        if user is None or not password_matches:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid username or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

        session_id, refresh_token = await self._create_refresh_session(user.id)
        await self._session.commit()
        access_token = self._create_access_token(user.id, session_id)
        return user, access_token, refresh_token

    async def refresh(self, token: str) -> tuple[str, str]:
        claims = self._decode_token(token, expected_type="refresh")
        session_id = self._session_id_from_claims(claims)
        user_id = self._user_id_from_claims(claims)

        result = await self._session.execute(
            select(AuthSession)
            .where(AuthSession.id == session_id, AuthSession.user_id == user_id)
            .with_for_update()
        )
        auth_session = result.scalar_one_or_none()
        if (
            auth_session is None
            or auth_session.revoked_at is not None
            or self._is_expired(auth_session.expires_at)
        ):
            raise self._unauthorized()
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise self._unauthorized()
        if not secrets.compare_digest(
            auth_session.refresh_token_hash, self._hash_token(token)
        ):
            auth_session.revoked_at = utc_now()
            await self._session.commit()
            raise self._unauthorized()

        new_token = self._encode_token(
            user_id=user_id,
            session_id=session_id,
            token_type="refresh",
            expires_at=utc_now() + timedelta(days=self._settings.refresh_token_days),
        )
        auth_session.refresh_token_hash = self._hash_token(new_token)
        auth_session.expires_at = utc_now() + timedelta(
            days=self._settings.refresh_token_days
        )
        await self._session.commit()
        return self._create_access_token(user_id, session_id), new_token

    async def revoke_refresh_token(self, token: str, user_id: UUID) -> None:
        try:
            claims = self._decode_token(token, expected_type="refresh")
        except HTTPException:
            return

        if self._user_id_from_claims(claims) != user_id:
            return
        session_id = self._session_id_from_claims(claims)
        result = await self._session.execute(
            select(AuthSession).where(
                AuthSession.id == session_id,
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
            )
        )
        auth_session = result.scalar_one_or_none()
        if auth_session is not None:
            auth_session.revoked_at = utc_now()
            await self._session.commit()

    async def authenticate_access_token(self, token: str) -> User:
        claims = self._decode_token(token, expected_type="access")
        user_id = self._user_id_from_claims(claims)
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise self._unauthorized()
        return user

    async def _create_refresh_session(self, user_id: UUID) -> tuple[UUID, str]:
        session_id = uuid4()
        expires_at = utc_now() + timedelta(days=self._settings.refresh_token_days)
        token = self._encode_token(
            user_id=user_id,
            session_id=session_id,
            token_type="refresh",
            expires_at=expires_at,
        )
        self._session.add(
            AuthSession(
                id=session_id,
                user_id=user_id,
                refresh_token_hash=self._hash_token(token),
                expires_at=expires_at,
            )
        )
        return session_id, token

    def _create_access_token(self, user_id: UUID, session_id: UUID) -> str:
        return self._encode_token(
            user_id=user_id,
            session_id=session_id,
            token_type="access",
            expires_at=utc_now() + timedelta(minutes=self._settings.access_token_minutes),
        )

    def _encode_token(
        self,
        *,
        user_id: UUID,
        session_id: UUID,
        token_type: str,
        expires_at: datetime,
    ) -> str:
        now = utc_now()
        return jwt.encode(
            {
                "sub": str(user_id),
                "sid": str(session_id),
                "jti": secrets.token_urlsafe(16),
                "type": token_type,
                "iat": now,
                "exp": expires_at,
            },
            self._settings.jwt_secret_key,
            algorithm="HS256",
        )

    def _decode_token(self, token: str, *, expected_type: str) -> dict[str, object]:
        try:
            claims = jwt.decode(
                token,
                self._settings.jwt_secret_key,
                algorithms=["HS256"],
                options={"require": ["exp", "sub", "sid", "jti", "type"]},
            )
        except jwt.InvalidTokenError as exc:
            raise self._unauthorized() from exc

        if claims.get("type") != expected_type:
            raise self._unauthorized()
        return claims

    @staticmethod
    def _session_id_from_claims(claims: dict[str, object]) -> UUID:
        try:
            return UUID(str(claims["sid"]))
        except (KeyError, ValueError) as exc:
            raise AuthService._unauthorized() from exc

    @staticmethod
    def _user_id_from_claims(claims: dict[str, object]) -> UUID:
        try:
            return UUID(str(claims["sub"]))
        except (KeyError, ValueError) as exc:
            raise AuthService._unauthorized() from exc

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _is_expired(expires_at: datetime) -> bool:
        return AuthService._normalize_datetime(expires_at) <= utc_now()

    @staticmethod
    def _normalize_datetime(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=utc_now().tzinfo)
        return value

    @staticmethod
    def _unauthorized() -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
