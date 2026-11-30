"""WebSocket connection manager (Phase 3).

Tracks active WebSocket connections per room and per member. A room maps to a
dictionary of member_id -> WebSocket, enabling per-member messaging and
efficient room-wide broadcasts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

if TYPE_CHECKING:
    from fastapi import WebSocket


class ConnectionManager:
    """Manages WebSocket connections for realtime communication."""

    def __init__(self) -> None:
        # room_id -> {member_id -> WebSocket}
        self._rooms: dict[UUID, dict[UUID, WebSocket]] = {}

    def connect(self, room_id: UUID, member_id: UUID, websocket: WebSocket) -> None:
        """Register a new connection for a member in a room."""
        if room_id not in self._rooms:
            self._rooms[room_id] = {}
        self._rooms[room_id][member_id] = websocket

    def disconnect(self, room_id: UUID, member_id: UUID) -> None:
        """Remove a connection. Cleans up empty room entries."""
        room = self._rooms.get(room_id)
        if room is not None:
            room.pop(member_id, None)
            if not room:
                self._rooms.pop(room_id, None)

    def get_connection(self, room_id: UUID, member_id: UUID) -> WebSocket | None:
        """Get a specific member's WebSocket if connected."""
        return self._rooms.get(room_id, {}).get(member_id)

    def get_room_connections(self, room_id: UUID) -> dict[UUID, WebSocket]:
        """Get all connections in a room (member_id -> WebSocket)."""
        return self._rooms.get(room_id, {}).copy()

    def get_room_member_ids(self, room_id: UUID) -> list[UUID]:
        """Get list of connected member IDs in a room."""
        return list(self._rooms.get(room_id, {}).keys())

    async def send_to_member(self, room_id: UUID, member_id: UUID, message: dict[str, Any]) -> bool:
        """Send a JSON message to a specific member. Returns True if delivered."""
        ws = self.get_connection(room_id, member_id)
        if ws is not None:
            try:
                await ws.send_json(message)
                return True
            except Exception:
                # Connection likely closed; disconnect will be handled by the WS endpoint
                return False
        return False

    async def broadcast(
        self, room_id: UUID, message: dict[str, Any], exclude: UUID | None = None
    ) -> int:
        """Broadcast a JSON message to all members in a room except `exclude`.

        Returns the number of successful deliveries.
        """
        room = self._rooms.get(room_id)
        if not room:
            return 0

        count = 0
        for member_id, ws in room.items():
            if member_id == exclude:
                continue
            try:
                await ws.send_json(message)
                count += 1
            except Exception:
                # Individual connection failure shouldn't stop others
                pass
        return count

    async def broadcast_to_others(
        self, room_id: UUID, sender_id: UUID | None, message: dict[str, Any]
    ) -> int:
        """Convenience: broadcast to everyone except the sender (or everyone if sender is None)."""
        return await self.broadcast(room_id, message, exclude=sender_id)


# Global instance (one per worker process; cross-worker fan-out via Redis pub/sub)
connection_manager = ConnectionManager()
