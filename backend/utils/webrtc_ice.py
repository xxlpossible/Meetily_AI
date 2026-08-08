"""Build browser-safe WebRTC ICE server configuration.

Coturn's REST API authentication uses an expiring username and an HMAC-SHA1
credential.  Keeping this logic on the backend prevents the shared secret from
ever being sent to a browser.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any


class IceServerConfigurationError(ValueError):
    """Raised when the STUN/TURN environment is incomplete or unsafe."""


def _normalise_urls(
    value: str | Sequence[str] | None,
    *,
    label: str,
    allowed_schemes: tuple[str, ...],
) -> list[str]:
    if value is None:
        return []

    raw_values = [value] if isinstance(value, str) else list(value)
    urls: list[str] = []
    for raw_value in raw_values:
        if not isinstance(raw_value, str):
            raise IceServerConfigurationError(f"{label} entries must be strings")
        urls.extend(part.strip() for part in raw_value.split(",") if part.strip())

    # Preserve declaration order while avoiding duplicate ICE probes.
    urls = list(dict.fromkeys(urls))
    for url in urls:
        if not url.lower().startswith(allowed_schemes):
            schemes = " or ".join(allowed_schemes)
            raise IceServerConfigurationError(
                f"{label} must use the {schemes} scheme: {url!r}"
            )
    return urls


def _normalise_subject(subject: str | int) -> str:
    value = str(subject).strip()
    if not value:
        raise IceServerConfigurationError("TURN credential subject cannot be empty")
    if len(value) > 256 or any(ord(character) < 32 for character in value):
        raise IceServerConfigurationError("TURN credential subject is invalid")
    return value


def build_ice_servers(
    *,
    subject: str | int,
    stun_urls: str | Sequence[str],
    turn_urls: str | Sequence[str] | None = None,
    shared_secret: str | None = None,
    require_turn: bool = False,
    ttl_seconds: int = 3600,
    now: int | float | None = None,
) -> list[dict[str, Any]]:
    """Return ``RTCPeerConnection`` compatible ``iceServers`` entries.

    TURN is optional, but its public URLs and shared secret must always be
    configured together.  This fail-closed behaviour makes a half-configured
    deployment visible instead of silently shipping unusable TURN candidates.
    """

    stun = _normalise_urls(
        stun_urls,
        label="STUN URL",
        allowed_schemes=("stun:", "stuns:"),
    )
    if not stun:
        raise IceServerConfigurationError("at least one STUN URL is required")

    turn = _normalise_urls(
        turn_urls,
        label="TURN URL",
        allowed_schemes=("turn:", "turns:"),
    )
    secret = shared_secret.strip() if shared_secret else ""
    if bool(turn) != bool(secret):
        raise IceServerConfigurationError(
            "WEBRTC_TURN_URLS and COTURN_SHARED_SECRET must be configured together"
        )
    if require_turn and not turn:
        raise IceServerConfigurationError(
            "TURN is required but WEBRTC_TURN_URLS is not configured"
        )

    ice_servers: list[dict[str, Any]] = [{"urls": stun}]
    if not turn:
        return ice_servers

    if not 60 <= ttl_seconds <= 86_400:
        raise IceServerConfigurationError(
            "COTURN_CREDENTIAL_TTL_SECONDS must be between 60 and 86400"
        )

    identity = _normalise_subject(subject)
    issued_at = int(time.time() if now is None else now)
    temporary_username = f"{issued_at + ttl_seconds}:{identity}"
    digest = hmac.new(
        secret.encode("utf-8"),
        temporary_username.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    credential = base64.b64encode(digest).decode("ascii")

    ice_servers.append(
        {
            "urls": turn,
            "username": temporary_username,
            "credential": credential,
        }
    )
    return ice_servers


def get_ice_servers(subject: str | int) -> list[dict[str, Any]]:
    """Build ICE servers from the process-wide application settings."""

    # Import lazily so the pure builder remains usable in isolated unit tests.
    from settings import settings

    configured_secret = settings.coturn_shared_secret
    shared_secret = configured_secret.get_secret_value() if configured_secret else None
    if settings.coturn_shared_secret_file:
        try:
            shared_secret = Path(settings.coturn_shared_secret_file).read_text(
                encoding="utf-8"
            ).strip()
        except OSError as exc:
            raise IceServerConfigurationError(
                "COTURN shared-secret file cannot be read"
            ) from exc
    return build_ice_servers(
        subject=subject,
        stun_urls=settings.webrtc_stun_urls,
        turn_urls=settings.webrtc_turn_urls,
        shared_secret=shared_secret,
        require_turn=settings.webrtc_require_turn,
        ttl_seconds=settings.coturn_credential_ttl_seconds,
    )
