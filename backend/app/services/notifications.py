"""Push notification dispatchers (Phase 5, AD-6/AD-7).

The domain layer only knows the ``NotificationDispatcher`` protocol. This module
provides:

* ``FcmNotificationDispatcher`` — resolves room recipients and sends a data-only
  multicast through Firebase Cloud Messaging;
* ``CompositeNotificationDispatcher`` — logging plus FCM;
* ``build_dispatcher`` — config-driven selection that never requires credentials
  in local development or tests.

``firebase-admin`` is synchronous, so the transport call is always offloaded with
``asyncio.to_thread``. Delivery failures are logged and swallowed because the
alert row is already committed.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.domain.alerts import (
    AlertNotification,
    LoggingNotificationDispatcher,
    NotificationDispatcher,
)
from app.realtime.connection_manager import ConnectionManager
from app.repositories.device_token import DeviceTokenRecipient, DeviceTokenRepository

logger = logging.getLogger(__name__)

_INVALID_TOKEN_CODES = {"UNREGISTERED", "INVALID_ARGUMENT"}


@dataclass(frozen=True, slots=True)
class FcmSendResult:
    """Provider result for one token."""

    token: str
    success: bool
    error_code: str | None = None


class FcmTransport(Protocol):
    """Synchronous transport seam (stubbed in tests, no network)."""

    def send_multicast(
        self, tokens: Sequence[str], data: dict[str, str]
    ) -> list[FcmSendResult]: ...


def _normalize_error_code(value: Any) -> str | None:
    """Normalise firebase-admin exception codes to ``UNREGISTERED`` style."""
    if value is None:
        return None
    text = str(value).upper()
    for code in _INVALID_TOKEN_CODES:
        if text == code or text.endswith(f".{code}") or text.endswith(code):
            return code
    return text


class FirebaseMulticastTransport:
    """Thin synchronous adapter around ``firebase_admin.messaging``."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._app: Any = None

    def _ensure_app(self) -> Any:
        # Imported lazily so FCM-disabled deployments never pay the import cost.
        import firebase_admin  # type: ignore[import-untyped]
        from firebase_admin import credentials

        if self._app is not None:
            return self._app

        if self._settings.fcm_service_account_json is not None:
            info = json.loads(self._settings.fcm_service_account_json.get_secret_value())
            credential = credentials.Certificate(info)
        elif self._settings.fcm_credentials_path is not None:
            credential = credentials.Certificate(self._settings.fcm_credentials_path)
        else:
            raise RuntimeError("FCM credentials are not configured")

        options = (
            {"projectId": self._settings.fcm_project_id} if self._settings.fcm_project_id else None
        )
        self._app = firebase_admin.initialize_app(credential, options)
        return self._app

    def send_multicast(self, tokens: Sequence[str], data: dict[str, str]) -> list[FcmSendResult]:
        from firebase_admin import messaging

        message = messaging.MulticastMessage(data=data, tokens=list(tokens))
        response = messaging.send_each_for_multicast(message, app=self._ensure_app())

        results: list[FcmSendResult] = []
        for token, send_response in zip(tokens, response.responses, strict=False):
            if send_response.success:
                results.append(FcmSendResult(token=token, success=True))
                continue
            results.append(
                FcmSendResult(
                    token=token,
                    success=False,
                    error_code=_normalize_error_code(
                        getattr(send_response.exception, "code", None)
                    ),
                )
            )
        return results


class FcmNotificationDispatcher:
    """Resolve recipients, offload the FCM call, and prune invalid tokens."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        transport: FcmTransport | None = None,
        connection_manager: ConnectionManager | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._transport = transport or FirebaseMulticastTransport(settings)
        self._connections = connection_manager or ConnectionManager()

    async def dispatch(self, notification: AlertNotification) -> None:
        """Send one data-only push per recipient device (AD-6).

        Never raises: the alert is already persisted and a push failure must not
        break the originating location request.
        """
        try:
            recipients = await self._resolve_recipients(notification)
            if not recipients:
                return

            data = {
                "room_id": str(notification.room_id),
                "alert_id": str(notification.alert_id),
                "alert_type": notification.type,
                "member_ids": json.dumps([str(member_id) for member_id in notification.member_ids]),
            }
            results = await asyncio.to_thread(
                self._transport.send_multicast,
                [recipient.token for recipient in recipients],
                data,
            )

            invalid_tokens = [
                result.token
                for result in results
                if not result.success and result.error_code in _INVALID_TOKEN_CODES
            ]
            if invalid_tokens:
                await self._delete_tokens(invalid_tokens)

            for result in results:
                if not result.success:
                    logger.warning(
                        "FCM send failed alert=%s token=%s code=%s",
                        notification.alert_id,
                        _mask_token(result.token),
                        result.error_code,
                    )
        except Exception:
            logger.exception(
                "FCM dispatch failed room=%s alert=%s",
                notification.room_id,
                notification.alert_id,
            )

    async def _resolve_recipients(
        self, notification: AlertNotification
    ) -> list[DeviceTokenRecipient]:
        """Room members with a token, minus triggerer and connected members."""
        excluded: set[UUID] = set(self._connections.get_room_member_ids(notification.room_id))
        excluded.add(notification.triggering_member_id)
        async with self._session_factory() as session:
            return await DeviceTokenRepository(session).list_recipients(
                notification.room_id,
                exclude_member_ids=list(excluded),
            )

    async def _delete_tokens(self, tokens: Sequence[str]) -> None:
        async with self._session_factory() as session:
            await DeviceTokenRepository(session).delete_by_tokens(tokens)
            await session.commit()


class CompositeNotificationDispatcher:
    """Fan one notification out to several dispatchers, isolating failures."""

    def __init__(self, dispatchers: Sequence[NotificationDispatcher]) -> None:
        self._dispatchers = list(dispatchers)

    async def dispatch(self, notification: AlertNotification) -> None:
        for dispatcher in self._dispatchers:
            try:
                await dispatcher.dispatch(notification)
            except Exception:
                logger.exception(
                    "notification dispatcher failed room=%s alert=%s",
                    notification.room_id,
                    notification.alert_id,
                )


def build_dispatcher(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    connection_manager: ConnectionManager | None = None,
) -> NotificationDispatcher:
    """Select logging-only or logging+FCM based on config (AD-7)."""
    logging_dispatcher = LoggingNotificationDispatcher()
    if not settings.fcm_enabled:
        return logging_dispatcher

    if not settings.fcm_credentials_configured:
        logger.warning("FCM_ENABLED is true but no credentials are configured; using logs only")
        return logging_dispatcher

    logger.info("FCM push dispatcher enabled")
    return CompositeNotificationDispatcher(
        [
            logging_dispatcher,
            FcmNotificationDispatcher(
                session_factory,
                settings,
                connection_manager=connection_manager,
            ),
        ]
    )


def _mask_token(token: str) -> str:
    """Keep logs useful without exposing a full device token."""
    if len(token) <= 8:
        return "***"
    return f"{token[:4]}...{token[-4:]}"
