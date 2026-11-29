"""Organizer authentication and guest room join."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, status

from app.api.v1.endpoints.responses import CONFLICT, NOT_FOUND, VALIDATION_ERROR
from app.core.deps import DbSessionDep, SettingsDep
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from app.schemas.errors import ErrorResponse
from app.schemas.room import JoinRequest, JoinRoomResponse
from app.services.auth import AuthService
from app.services.room import RoomService

router = APIRouter(prefix="/auth", tags=["auth"])

# Mounted without the /auth prefix: joining is a room action, not an account action.
join_router = APIRouter(tags=["rooms"])


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        **VALIDATION_ERROR,
        **CONFLICT,
    },
    summary="Register an organizer",
)
async def register(
    payload: RegisterRequest,
    db: DbSessionDep,
    settings: SettingsDep,
) -> TokenResponse:
    """Create an organizer account and return a user JWT."""
    return await AuthService(db, settings).register(payload)


@router.post(
    "/login",
    response_model=TokenResponse,
    responses={
        **VALIDATION_ERROR,
        401: {"model": ErrorResponse, "description": "Invalid credentials"},
    },
    summary="Log in an organizer",
)
async def login(
    payload: LoginRequest,
    db: DbSessionDep,
    settings: SettingsDep,
) -> TokenResponse:
    """Exchange email and password for a user JWT."""
    return await AuthService(db, settings).login(payload)


@join_router.post(
    "/rooms/{code}/join",
    response_model=JoinRoomResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        **VALIDATION_ERROR,
        **NOT_FOUND,
        **CONFLICT,
    },
    summary="Join a room as a guest",
)
async def join_room(
    code: Annotated[str, Path(min_length=1, max_length=16, description="Invite code")],
    payload: JoinRequest,
    db: DbSessionDep,
    settings: SettingsDep,
) -> JoinRoomResponse:
    """Join by invite link without an account; returns a room-scoped guest JWT."""
    return await RoomService(db, settings).join_room(code, payload)
