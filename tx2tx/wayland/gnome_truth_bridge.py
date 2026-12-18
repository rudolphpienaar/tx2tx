"""GNOME truth-bridge pointer provider.

This provider reads compositor-authoritative pointer telemetry from a local
Unix stream socket produced by a GNOME Shell extension bridge. The bridge emits
JSON lines with at least `x` and `y` fields.
"""

from __future__ import annotations

import json
import logging
import os
import select
import socket
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _PointerSample:
    """Immutable pointer sample emitted by GNOME truth bridge."""

    x: int
    y: int
    timestampSeconds: float


class GnomeTruthBridgePointerProvider:
    """Read pointer coordinates from GNOME truth-bridge Unix socket.

    The provider keeps one open connection, consumes all currently-available
    frames, and returns the newest fresh sample. Frames older than the staleness
    threshold are treated as invalid.
    """

    def __init__(
        self,
        socketPath: str,
        staleAfterSeconds: float = 0.25,
        connectTimeoutSeconds: float = 0.1,
    ) -> None:
        """Initialize bridge provider.

        Args:
            socketPath:
                Unix socket path published by GNOME extension bridge.
            staleAfterSeconds:
                Maximum accepted sample age.
            connectTimeoutSeconds:
                Socket connect timeout.
        """
        self._socketPath: str = socketPath
        self._staleAfterSeconds: float = staleAfterSeconds
        self._connectTimeoutSeconds: float = connectTimeoutSeconds
        self._socket: socket.socket | None = None
        self._buffer: str = ""
        self._latestSample: _PointerSample | None = None
        self._warned: bool = False

    def pointerPosition_get(self) -> tuple[int, int]:
        """Return current pointer coordinates from bridge stream.

        Returns:
            `(x, y)` pointer coordinates.

        Raises:
            RuntimeError:
                When bridge connection or sample freshness requirements fail.
        """
        xValue, yValue, _ = self.pointerPositionWithAge_get()
        return xValue, yValue

    def pointerPositionWithAge_get(self) -> tuple[int, int, float]:
        """Return current pointer coordinates and sample age from bridge stream.

        Returns:
            `(x, y, sampleAgeSeconds)`.

        Raises:
            RuntimeError:
                When bridge connection or sample freshness requirements fail.
        """
        self._connectionEnsure_establish()
        self._framesAvailable_consume()
        if self._latestSample is None:
            raise RuntimeError("GNOME truth bridge has no pointer sample yet")
        sampleAge: float = time.time() - self._latestSample.timestampSeconds
        if sampleAge > self._staleAfterSeconds:
            raise RuntimeError(
                "GNOME truth bridge sample stale: "
                f"age={sampleAge:.3f}s threshold={self._staleAfterSeconds:.3f}s"
            )
        return self._latestSample.x, self._latestSample.y, sampleAge

    def fallback_log(self, error: Exception) -> None:
        """Emit one-time warning when backend must fall back to helper telemetry.

        Args:
            error:
                Bridge read failure.
        """
        if not self._warned:
            logger.warning("GNOME truth bridge unavailable, falling back to helper: %s", error)
            self._warned = True

    def connection_close(self) -> None:
        """Close bridge socket and reset parser state."""
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
        self._socket = None
        self._buffer = ""

    def _connectionEnsure_establish(self) -> None:
        """Ensure socket connection is established.

        Raises:
            RuntimeError:
                When socket path is invalid or connection fails.
        """
        if self._socket is not None:
            return
        if not self._socketPath:
            raise RuntimeError("GNOME truth bridge socket path is empty")
        if not os.path.exists(self._socketPath):
            raise RuntimeError(f"GNOME truth bridge socket not found: {self._socketPath}")
        bridgeSocket: socket.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            bridgeSocket.settimeout(self._connectTimeoutSeconds)
            bridgeSocket.connect(self._socketPath)
            bridgeSocket.settimeout(None)
            bridgeSocket.setblocking(False)
        except OSError as exc:
            bridgeSocket.close()
            raise RuntimeError(
                f"failed to connect GNOME truth bridge socket '{self._socketPath}': {exc}"
            ) from exc
        self._socket = bridgeSocket
        self._warned = False

    def _framesAvailable_consume(self) -> None:
        """Consume all currently available bridge frames without blocking.

        Raises:
            RuntimeError:
                When stream closes or frame parse fails.
        """
        assert self._socket is not None
        while True:
            readable, _, _ = select.select([self._socket], [], [], 0.0)
            if not readable:
                return
            try:
                chunk: bytes = self._socket.recv(8192)
            except BlockingIOError:
                return
            except OSError as exc:
                self.connection_close()
                raise RuntimeError(f"GNOME truth bridge recv failed: {exc}") from exc
            if not chunk:
                self.connection_close()
                raise RuntimeError("GNOME truth bridge disconnected")
            self._buffer += chunk.decode("utf-8")
            self._bufferLines_parse()

    def _bufferLines_parse(self) -> None:
        """Parse complete newline-delimited JSON frames in internal buffer.

        Raises:
            RuntimeError:
                When a complete frame is malformed.
        """
        while "\n" in self._buffer:
            frameRaw, self._buffer = self._buffer.split("\n", 1)
            frameTrimmed: str = frameRaw.strip()
            if not frameTrimmed:
                continue
            self._latestSample = self._frameSample_parse(frameTrimmed)

    @staticmethod
    def _frameSample_parse(frameJson: str) -> _PointerSample:
        """Parse one JSON frame into immutable pointer sample.

        Args:
            frameJson:
                One JSON frame from bridge stream.

        Returns:
            Parsed pointer sample.

        Raises:
            RuntimeError:
                When required fields are missing or invalid.
        """
        try:
            payload = json.loads(frameJson)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"invalid GNOME truth bridge JSON frame: {frameJson}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError(f"GNOME truth bridge frame is not object: {frameJson}")
        if "x" not in payload or "y" not in payload:
            raise RuntimeError(f"GNOME truth bridge frame missing coordinates: {frameJson}")
        xValue: int = int(payload["x"])
        yValue: int = int(payload["y"])
        timestampValue: float = float(payload.get("ts", time.time()))
        return _PointerSample(x=xValue, y=yValue, timestampSeconds=timestampValue)
