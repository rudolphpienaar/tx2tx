"""Typed runtime models for server/client orchestration."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ServerBackendOptions:
    """Resolved backend options for server runtime bootstrap."""

    backendName: str
    overlayEnabled: bool
    x11native: bool
    waylandHelper: str | None
    waylandScreenWidth: int | None
    waylandScreenHeight: int | None
    waylandCalibrate: bool
    waylandPointerProvider: str
    waylandGnomeBridgeSocket: str | None


@dataclass(frozen=True)
class ClientBackendOptions:
    """Resolved backend options for client runtime bootstrap."""

    backendName: str
    waylandHelper: str | None
