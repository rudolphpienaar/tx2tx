"""Read the pointer position streamed by the tx2tx GNOME Shell extension.

The Wayland helper only estimates where the pointer is. The tx2tx
"truth bridge" GNOME Shell extension knows the compositor's real position and
streams it over a local Unix socket, one JSON object per line. This provider
keeps one connection to that socket open and returns the newest sample, as
long as it is fresh.

Key components:
    - GnomeTruthBridgePointerProvider: connects to the bridge socket and
      returns the newest fresh pointer sample.

Typical usage:
    provider = GnomeTruthBridgePointerProvider(socketPath="/run/user/1000/tx2tx.sock")
    try:
        x, y, ageSeconds = provider.pointerPositionWithAge_get()
    except RuntimeError as error:
        provider.fallback_log(error)

Dependencies:
    Standard library only. Each frame is a JSON object with ``x`` and ``y``
    (pixels) and, optionally, ``ts``: seconds on the system's monotonic clock,
    which is what GLib's ``get_monotonic_time`` in the extension and
    ``time.monotonic()`` here both read. The bridge is a Unix socket, so both
    ends share that clock. A frame without ``ts`` is stamped with its arrival
    time.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import select
import socket
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)

STALE_AFTER_SECONDS: float = 0.25
CONNECT_TIMEOUT_SECONDS: float = 0.1
_RECEIVE_CHUNK_BYTES: int = 8192
# A zero timeout makes select() a poll, so draining the socket never blocks.
_POLL_TIMEOUT_SECONDS: float = 0.0
_FRAME_SEPARATOR: str = "\n"


@dataclass(frozen=True)
class _PointerSample:
    """One pointer position reported by the bridge.

    Attributes:
        x: Pointer x in compositor pixels.
        y: Pointer y in compositor pixels.
        timestampSeconds: When the bridge took the sample, in seconds on the
            monotonic clock; the arrival time if the frame carried none.
    """

    x: int
    y: int
    timestampSeconds: float


class GnomeTruthBridgePointerProvider:
    """Pointer position source backed by the GNOME truth-bridge socket.

    The provider keeps one open connection, consumes every frame currently
    available without blocking, and returns the newest sample. A sample older
    than the staleness threshold is refused, so a stalled bridge is noticed
    instead of freezing the pointer.

    Example:
        >>> provider = GnomeTruthBridgePointerProvider("/run/user/1000/tx2tx.sock")
        >>> provider.pointerPosition_get()  # doctest: +SKIP
        (960, 540)
    """

    def __init__(
        self,
        socketPath: str,
        staleAfterSeconds: float = STALE_AFTER_SECONDS,
        connectTimeoutSeconds: float = CONNECT_TIMEOUT_SECONDS,
    ) -> None:
        """Remember the socket; the connection is made on first use.

        Args:
            socketPath: Path of the Unix socket the extension listens on.
            staleAfterSeconds: Oldest sample, in seconds, that is still
                returned.
            connectTimeoutSeconds: Longest the connect may take, in seconds.
        """
        self._socketPath: str = socketPath
        self._staleAfterSeconds: float = staleAfterSeconds
        self._connectTimeoutSeconds: float = connectTimeoutSeconds
        self._socket: socket.socket | None = None
        self._buffer: str = ""
        self._latestSample: _PointerSample | None = None
        self._warned: bool = False

    def pointerPosition_get(self) -> tuple[int, int]:
        """Return the newest fresh pointer position from the bridge.

        Returns:
            ``(x, y)`` in compositor pixels.

        Raises:
            RuntimeError: If the bridge cannot be reached, has sent nothing
                yet, sent a malformed frame, or its newest sample is stale.

        Example:
            >>> provider = GnomeTruthBridgePointerProvider("/run/user/1000/tx2tx.sock")
            >>> provider.pointerPosition_get()  # doctest: +SKIP
            (960, 540)
        """
        xValue, yValue, _ = self.pointerPositionWithAge_get()
        return xValue, yValue

    def pointerPositionWithAge_get(self) -> tuple[int, int, float]:
        """Return the newest fresh pointer position and how old it is.

        Connects if necessary, then reads everything the bridge has sent
        since the last call.

        Returns:
            ``(x, y, sampleAgeSeconds)``: the position in compositor pixels
            and the time since the bridge took the sample.

        Raises:
            RuntimeError: If the bridge cannot be reached, has sent nothing
                yet, sent a malformed frame, or its newest sample is older
                than the staleness threshold.

        Example:
            >>> provider = GnomeTruthBridgePointerProvider("/run/user/1000/tx2tx.sock")
            >>> provider.pointerPositionWithAge_get()  # doctest: +SKIP
            (960, 540, 0.004)
        """
        self._connectionEnsure_establish()
        self._framesAvailable_consume()
        if self._latestSample is None:
            raise RuntimeError("GNOME truth bridge has no pointer sample yet")
        sampleAge: float = time.monotonic() - self._latestSample.timestampSeconds
        if sampleAge > self._staleAfterSeconds:
            raise RuntimeError(
                "GNOME truth bridge sample stale: "
                f"age={sampleAge:.3f}s threshold={self._staleAfterSeconds:.3f}s"
            )
        return self._latestSample.x, self._latestSample.y, sampleAge

    def fallback_log(self, error: Exception) -> None:
        """Warn, once per connection, that the helper's estimate is used instead.

        The warning is re-armed each time the bridge reconnects.

        Args:
            error: The failure that caused the fallback.

        Example:
            >>> provider = GnomeTruthBridgePointerProvider("/run/user/1000/tx2tx.sock")
            >>> provider.fallback_log(RuntimeError("socket not found"))
        """
        if not self._warned:
            logger.warning("GNOME truth bridge unavailable, falling back to helper: %s", error)
            self._warned = True

    def connection_close(self) -> None:
        """Close the bridge socket and drop any partly received frame.

        The newest sample is kept; the next read reconnects.

        Example:
            >>> provider = GnomeTruthBridgePointerProvider("/run/user/1000/tx2tx.sock")
            >>> provider.connection_close()
        """
        if self._socket is not None:
            with contextlib.suppress(OSError):
                self._socket.close()
        self._socket = None
        self._buffer = ""

    def _connectionEnsure_establish(self) -> None:
        """Connect to the bridge socket unless already connected.

        The connected socket is left non-blocking.

        Raises:
            RuntimeError: If the socket path is empty, does not exist, or the
                connection fails or times out.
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
        """Read every frame the bridge has sent so far, without blocking.

        Raises:
            RuntimeError: If the bridge closed the stream or a read failed,
                in which case the socket is closed too, or if a complete
                frame is malformed.
        """
        assert self._socket is not None
        while True:
            readable, _, _ = select.select([self._socket], [], [], _POLL_TIMEOUT_SECONDS)
            if not readable:
                return
            try:
                chunk: bytes = self._socket.recv(_RECEIVE_CHUNK_BYTES)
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
        """Turn the complete lines in the buffer into the newest sample.

        A trailing partial line stays in the buffer; blank lines are skipped.

        Raises:
            RuntimeError: If a complete frame is malformed.
        """
        while _FRAME_SEPARATOR in self._buffer:
            frameRaw, self._buffer = self._buffer.split(_FRAME_SEPARATOR, 1)
            frameTrimmed: str = frameRaw.strip()
            if not frameTrimmed:
                continue
            self._latestSample = self._frameSample_parse(frameTrimmed)

    @staticmethod
    def _frameSample_parse(frameJson: str) -> _PointerSample:
        """Parse one line from the bridge into a pointer sample.

        Args:
            frameJson: One line of the stream, without its newline.

        Returns:
            The sample. A frame without ``ts`` is stamped with the current
            time.

        Raises:
            RuntimeError: If the line is not valid JSON, is not an object, or
                lacks ``x`` or ``y``.
            ValueError: If ``x``, ``y`` or ``ts`` is not a number.

        Example:
            >>> GnomeTruthBridgePointerProvider._frameSample_parse('{"x": 3, "y": 4, "ts": 12.5}')
            _PointerSample(x=3, y=4, timestampSeconds=12.5)
            >>> GnomeTruthBridgePointerProvider._frameSample_parse('{"x": 3}')
            Traceback (most recent call last):
                ...
            RuntimeError: GNOME truth bridge frame missing coordinates: {"x": 3}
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
        timestampValue: float = float(payload.get("ts", time.monotonic()))
        return _PointerSample(x=xValue, y=yValue, timestampSeconds=timestampValue)
