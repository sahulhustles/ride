"""Aggregates the v1 endpoint routers."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    devices,
    health,
    locations,
    rooms,
    routes,
    statuses,
    ws,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(auth.join_router)
api_router.include_router(rooms.router)
api_router.include_router(statuses.router)
api_router.include_router(locations.router)
api_router.include_router(devices.router)
api_router.include_router(routes.router)
api_router.include_router(ws.ws_router)
