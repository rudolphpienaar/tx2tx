"""Client for the privileged Wayland helper process.

A Wayland compositor does not let an ordinary client read or inject global
input, so tx2tx delegates that to a separate helper that runs with access to
``/dev/input`` and ``/dev/uinput``. This module starts that helper as a child
process and talks to it over its stdin and stdout, one JSON object per line,
one response per request.

Key components:
    - WaylandHelperClient: starts the helper and issues its commands.

Typical usage:
    helper = WaylandHelperClient("sudo tx2tx-wayland-helper --screen-width 1920")
    helper.connection_establish()
    summary = helper.keyboard_grab()
    batch = helper.inputEvents_read()
    helper.connection_close()

Dependencies:
    Standard library, ``tx2tx.common.types`` and ``tx2tx.wayland.protocol``,
    which defines the JSON exchanged. The helper command is split with
    ``shlex`` and run without a shell.
"""

from __future__ import annotations

import contextlib
import json
import logging
import shlex
import subprocess
import threading
from collections import deque
from collections.abc import Mapping
from typing import IO, cast

from tx2tx.common.types import KeyEvent, MouseEvent, PointerDelta
from tx2tx.wayland.protocol import (
    COMMAND_CURSOR_HIDE,
    COMMAND_CURSOR_POSITION_SET,
    COMMAND_CURSOR_SHOW,
    COMMAND_HELLO,
    COMMAND_INJECT_KEY,
    COMMAND_INJECT_MOUSE,
    COMMAND_INPUT_EVENTS_READ,
    COMMAND_KEYBOARD_GRAB,
    COMMAND_KEYBOARD_UNGRAB,
    COMMAND_POINTER_DELTA_READ,
    COMMAND_POINTER_GRAB,
    COMMAND_POINTER_POSITION_GET,
    COMMAND_POINTER_UNGRAB,
    COMMAND_SCREEN_GEOMETRY_GET,
    COMMAND_SESSION_IS_NATIVE,
    COMMAND_SHUTDOWN,
    COMMAND_SYNC,
    CursorSupportWire,
    DeltaWire,
    GeometryWire,
    GrabSummary,
    GrabWire,
    InputEventBatch,
    InputEventsWire,
    KeyboardGrabSummary,
    KeyboardGrabWire,
    PositionWire,
    ResponseWire,
    SessionWire,
    UngrabSummary,
    UngrabWire,
    grabSummary_parse,
    inputEventBatch_parse,
    keyboardGrabSummary_parse,
    keyEvent_serialize,
    mouseEvent_serialize,
    ungrabSummary_parse,
)

_PROCESS_EXIT_TIMEOUT_SECONDS: float = 1.0
# Lines of the helper's stderr kept for the message when it dies.
_STDERR_TAIL_LINES: int = 20
# How long to wait for the last of stderr once the helper has gone, in seconds.
_STDERR_DRAIN_TIMEOUT_SECONDS: float = 1.0

logger: logging.Logger = logging.getLogger(__name__)
_HELPER_ERROR_DEFAULT: str = "Helper error"


class WaylandHelperClient:
    """JSON-lines client for the privileged Wayland helper.

    The helper is started by ``connection_establish`` and owned by this
    object. Every command blocks until the helper answers with one line.

    Example:
        >>> helper = WaylandHelperClient("tx2tx-wayland-helper")
        >>> helper.connection_establish()  # doctest: +SKIP
        >>> helper.screenGeometry_get()  # doctest: +SKIP
        (1920, 1080)
        >>> helper.connection_close()
    """

    def __init__(self, command: str) -> None:
        """Remember the helper command; nothing is started yet.

        Args:
            command: Command line that starts the helper, split with shell
                quoting rules, such as ``"sudo tx2tx-wayland-helper"``.
        """
        self._command: str = command
        self._process: subprocess.Popen[str] | None = None
        self._stdin: IO[str] | None = None
        self._stdout: IO[str] | None = None
        self._stderrTail: deque[str] = deque(maxlen=_STDERR_TAIL_LINES)
        self._stderrThread: threading.Thread | None = None

    def connection_establish(self) -> None:
        """Start the helper process and exchange the ``hello`` handshake.

        Does nothing if the helper is already running.

        Raises:
            RuntimeError: If the helper's pipes cannot be opened, if it exits
                before answering, or if it answers the handshake with an
                error.
            OSError: If the helper command cannot be executed.

        Example:
            >>> helper = WaylandHelperClient("tx2tx-wayland-helper")
            >>> helper.connection_establish()  # doctest: +SKIP
        """
        if self._process is not None:
            return

        self._process = subprocess.Popen(
            shlex.split(self._command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self._stdin = self._process.stdin
        self._stdout = self._process.stdout

        if self._stdin is None or self._stdout is None:
            raise RuntimeError("Failed to open helper stdin/stdout")
        self._stderrTail.clear()
        if self._process.stderr is not None:
            self._stderrThread = threading.Thread(
                target=self._stderr_drain, args=(self._process.stderr,), daemon=True
            )
            self._stderrThread.start()

        self._command_request(COMMAND_HELLO, {})

    def connection_close(self) -> None:
        """Ask the helper to shut down, then terminate it.

        Sends ``shutdown`` without waiting for an answer, terminates the
        process, and kills it if it has not exited within a second. Every
        failure along the way is ignored, so this is safe to call during
        cleanup and when the helper has already died.

        Example:
            >>> helper = WaylandHelperClient("tx2tx-wayland-helper")
            >>> helper.connection_close()
        """
        if self._stdin:
            with contextlib.suppress(Exception):
                self._stdin.write(json.dumps({"cmd": COMMAND_SHUTDOWN}) + "\n")
                self._stdin.flush()

        if self._process:
            with contextlib.suppress(Exception):
                self._process.terminate()
            try:
                self._process.wait(timeout=_PROCESS_EXIT_TIMEOUT_SECONDS)
            except Exception:
                with contextlib.suppress(Exception):
                    self._process.kill()
                    self._process.wait(timeout=_PROCESS_EXIT_TIMEOUT_SECONDS)
            if self._stderrThread is not None:
                self._stderrThread.join(_STDERR_DRAIN_TIMEOUT_SECONDS)
            for stream in (self._process.stdin, self._process.stdout, self._process.stderr):
                if stream is not None:
                    with contextlib.suppress(Exception):
                        stream.close()
            self._process = None
            self._stdin = None
            self._stdout = None
            self._stderrThread = None

    def connection_restart(self) -> None:
        """Stop the helper and start a fresh one.

        A new helper process starts with no devices grabbed and its pointer
        estimate reset.

        Raises:
            RuntimeError: If the new helper fails its handshake.

        Example:
            >>> helper = WaylandHelperClient("tx2tx-wayland-helper")
            >>> helper.connection_restart()  # doctest: +SKIP
        """
        self.connection_close()
        self.connection_establish()

    def _stderr_drain(self, stream: IO[str]) -> None:
        """Read the helper's stderr until it closes; body of the drain thread.

        The helper blocks once its stderr pipe is full, so the pipe is read
        for as long as the helper lives. Each line goes to the debug log and
        the last few are kept for the message raised if the helper dies.

        Args:
            stream: The helper's stderr.
        """
        with contextlib.suppress(OSError, ValueError):
            for line in stream:
                text: str = line.rstrip()
                self._stderrTail.append(text)
                logger.debug("[helper] %s", text)

    def _command_request(self, cmd: str, payload: Mapping[str, object]) -> object:
        """Send one command and wait for the helper's answer.

        Args:
            cmd: Command name, one of the protocol's ``COMMAND_*`` constants.
            payload: Command arguments, encoded as the request's ``payload``.

        Returns:
            The decoded ``result`` of the response, or None if the response
            has none.

        Raises:
            RuntimeError: If the connection is not established; if the helper
                closed its stdout, with whatever it wrote to stderr appended
                to the message; or if the helper answered with an error, with
                the helper's error text as the message.
        """
        if self._stdin is None or self._stdout is None:
            raise RuntimeError("Helper connection not established")

        request: dict[str, object] = {"cmd": cmd, "payload": payload}
        self._stdin.write(json.dumps(request) + "\n")
        self._stdin.flush()

        responseLine: str = self._stdout.readline()
        if not responseLine:
            if self._stderrThread is not None:
                self._stderrThread.join(_STDERR_DRAIN_TIMEOUT_SECONDS)
            stderrOutput: str = "\n".join(self._stderrTail)
            msg: str = "Helper terminated unexpectedly"
            if stderrOutput:
                msg += f": {stderrOutput}"
            raise RuntimeError(msg)

        response: ResponseWire = json.loads(responseLine)
        if not response.get("ok", False):
            raise RuntimeError(response.get("error", _HELPER_ERROR_DEFAULT))
        return response.get("result")

    def screenGeometry_get(self) -> tuple[int, int]:
        """Ask the helper for the screen size.

        Returns:
            ``(width, height)`` in pixels.

        Raises:
            RuntimeError: If the helper does not know the screen size, or the
                connection fails.

        Example:
            >>> helper.screenGeometry_get()  # doctest: +SKIP
            (1920, 1080)
        """
        result: GeometryWire = cast(
            GeometryWire, self._command_request(COMMAND_SCREEN_GEOMETRY_GET, {})
        )
        return int(result["width"]), int(result["height"])

    def pointerPosition_get(self) -> tuple[int, int]:
        """Ask the helper for its estimate of the pointer position.

        The helper integrates relative motion itself, so this is an estimate,
        not the compositor's cursor position.

        Returns:
            ``(x, y)`` in pixels.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.pointerPosition_get()  # doctest: +SKIP
            (960, 540)
        """
        result: PositionWire = cast(
            PositionWire, self._command_request(COMMAND_POINTER_POSITION_GET, {})
        )
        return int(result["x"]), int(result["y"])

    def pointerDelta_read(self) -> PointerDelta:
        """Take the device motion the helper has accumulated since last asked.

        Returns:
            Raw pointer-device motion, in device counts, which the server
            treats as pixels. The helper's accumulator is reset to zero.

        Raises:
            RuntimeError: If the connection fails, or the helper predates
                this command.

        Example:
            >>> helper.pointerDelta_read()  # doctest: +SKIP
            PointerDelta(dx=4, dy=-2)
        """
        result: DeltaWire = cast(DeltaWire, self._command_request(COMMAND_POINTER_DELTA_READ, {}))
        return PointerDelta(dx=int(result["dx"]), dy=int(result["dy"]))

    def cursorPosition_set(self, x: int, y: int) -> None:
        """Move the cursor and reset the helper's pointer estimate.

        Args:
            x: Target x in pixels.
            y: Target y in pixels.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.cursorPosition_set(960, 540)  # doctest: +SKIP
        """
        self._command_request(COMMAND_CURSOR_POSITION_SET, {"x": x, "y": y})

    def pointer_grab(self) -> GrabSummary:
        """Grab every pointer device exclusively.

        Returns:
            How many devices were grabbed, were already held, or failed, with
            their paths.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.pointer_grab().grabbed  # doctest: +SKIP
            1
        """
        result: GrabWire = cast(GrabWire, self._command_request(COMMAND_POINTER_GRAB, {}))
        return grabSummary_parse(result)

    def pointer_ungrab(self) -> UngrabSummary:
        """Release one grab reference on every pointer device.

        Returns:
            How many devices were released, are still held by another
            reference, or failed, with their paths.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.pointer_ungrab().released  # doctest: +SKIP
            1
        """
        result: UngrabWire = cast(UngrabWire, self._command_request(COMMAND_POINTER_UNGRAB, {}))
        return ungrabSummary_parse(result)

    def keyboard_grab(self) -> KeyboardGrabSummary:
        """Grab every keyboard device exclusively.

        Returns:
            How many devices were grabbed, were already held, or failed, with
            their paths, and the same for the typing keyboards among them.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.keyboard_grab().typingGrabbed  # doctest: +SKIP
            1
        """
        result: KeyboardGrabWire = cast(
            KeyboardGrabWire, self._command_request(COMMAND_KEYBOARD_GRAB, {})
        )
        return keyboardGrabSummary_parse(result)

    def keyboard_ungrab(self) -> UngrabSummary:
        """Release one grab reference on every keyboard device.

        Returns:
            How many devices were released, are still held by another
            reference, or failed, with their paths.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.keyboard_ungrab().released  # doctest: +SKIP
            2
        """
        result: UngrabWire = cast(UngrabWire, self._command_request(COMMAND_KEYBOARD_UNGRAB, {}))
        return ungrabSummary_parse(result)

    def cursor_hide(self) -> bool:
        """Ask the helper to hide the cursor.

        Returns:
            False if the helper says it cannot hide or show the cursor; True
            otherwise, including when it does not say.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.cursor_hide()  # doctest: +SKIP
            False
        """
        result: CursorSupportWire = cast(
            CursorSupportWire, self._command_request(COMMAND_CURSOR_HIDE, {})
        )
        return bool(result.get("supported", True))

    def cursor_show(self) -> bool:
        """Ask the helper to show the cursor.

        Returns:
            False if the helper says it cannot hide or show the cursor; True
            otherwise, including when it does not say.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.cursor_show()  # doctest: +SKIP
            False
        """
        result: CursorSupportWire = cast(
            CursorSupportWire, self._command_request(COMMAND_CURSOR_SHOW, {})
        )
        return bool(result.get("supported", True))

    def inputEvents_read(self) -> InputEventBatch:
        """Drain the input events the helper has captured since the last read.

        Returns:
            The captured button and key events, oldest first, with the
            modifier state held when they were drained. Empty when nothing
            was captured.

        Raises:
            RuntimeError: If the connection fails.
            KeyError: If the helper sends a button or key event without its
                required keys.

        Example:
            >>> batch = helper.inputEvents_read()  # doctest: +SKIP
            >>> [record.eventType.value for record in batch.events]  # doctest: +SKIP
            ['key_press', 'key_release']
        """
        result: InputEventsWire = cast(
            InputEventsWire, self._command_request(COMMAND_INPUT_EVENTS_READ, {})
        )
        return inputEventBatch_parse(result)

    def mouseEvent_inject(self, event: MouseEvent) -> None:
        """Inject a mouse move or button event through the helper.

        Args:
            event: The event to inject. A move needs a position; a button
                event needs a button.

        Raises:
            RuntimeError: If the helper rejects the event or the connection
                fails.

        Example:
            >>> from tx2tx.common.types import EventType, Position
            >>> press = MouseEvent(EventType.MOUSE_BUTTON_PRESS, position=Position(3, 4), button=1)
            >>> helper.mouseEvent_inject(press)  # doctest: +SKIP
        """
        self._command_request(COMMAND_INJECT_MOUSE, mouseEvent_serialize(event))

    def keyEvent_inject(self, event: KeyEvent) -> None:
        """Inject a key press or release through the helper.

        Args:
            event: The event to inject. Its keycode is written to the helper's
                virtual keyboard unchanged.

        Raises:
            RuntimeError: If the helper rejects the event or the connection
                fails.

        Example:
            >>> from tx2tx.common.types import EventType
            >>> press = KeyEvent(EventType.KEY_PRESS, keycode=30)
            >>> helper.keyEvent_inject(press)  # doctest: +SKIP
        """
        self._command_request(COMMAND_INJECT_KEY, keyEvent_serialize(event))

    def sessionNative_check(self) -> bool:
        """Ask the helper whether it runs on a native session.

        Returns:
            True only if the helper says so; False when it does not say.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.sessionNative_check()  # doctest: +SKIP
            False
        """
        result: SessionWire = cast(
            SessionWire, self._command_request(COMMAND_SESSION_IS_NATIVE, {})
        )
        return bool(result.get("native", False))

    def connection_sync(self) -> None:
        """Round-trip a no-op command, so earlier commands are known handled.

        Raises:
            RuntimeError: If the connection fails.

        Example:
            >>> helper.connection_sync()  # doctest: +SKIP
        """
        self._command_request(COMMAND_SYNC, {})
