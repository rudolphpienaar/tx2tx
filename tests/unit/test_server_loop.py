"""End-to-end test of the server loop over a real localhost socket."""

from __future__ import annotations

import json
import socket
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

from tx2tx.common.config import Config
from tx2tx.common.types import PointerDelta, Position, Screen, ScreenContext
from tx2tx.input.pointer import PointerTracker
from tx2tx.protocol.message import MessageBuilder
from tx2tx.server.keys import JumpHotkeyRuntimeConfig, PanicKeyBinding
from tx2tx.server.loop import loopTick_process
from tx2tx.server.network import ServerNetwork
from tx2tx.server.session import ServerSession

SCREEN: Screen = Screen(width=1920, height=1080)
CLIENT: Screen = Screen(width=1280, height=800)
MAX_TICKS: int = 200
POLL_INTERVAL_MS: int = 5
RECEIVE_BYTES: int = 65536


def _session_create(display: Mock) -> ServerSession:
    """Build a session with a mock display and a real network listener.

    Args:
        display: Mock display backend whose pointer position the test drives.

    Returns:
        A session listening on an ephemeral localhost port, with ``tablet``
        configured to the west.
    """
    config = cast(
        Config,
        SimpleNamespace(server=SimpleNamespace(pollIntervalMs=POLL_INTERVAL_MS)),
    )
    capturer = Mock()
    capturer.inputEvents_read.return_value = ([], 0)
    return ServerSession(
        config=config,
        displayManager=display,
        inputCapturer=capturer,
        pointerTracker=PointerTracker(displayManager=display, edgeThreshold=0),
        screenGeometry=SCREEN,
        network=ServerNetwork(host="127.0.0.1", port=0, maxClients=1),
        contextToClient={ScreenContext.WEST: "tablet"},
        panicKey=PanicKeyBinding(keysyms=frozenset({0xFF14}), modifierMask=0),
        jumpHotkey=JumpHotkeyRuntimeConfig(enabled=False),
    )


def _ticks_run(session: ServerSession, untilContext: ScreenContext) -> None:
    """Run loop ticks until the session reaches a context.

    Args:
        session: Session to drive.
        untilContext: Context to wait for; the test fails if it is not
            reached within ``MAX_TICKS`` ticks.

    Raises:
        AssertionError: If the context is not reached in time.
    """
    for _ in range(MAX_TICKS):
        if session.state.context == untilContext:
            return
        loopTick_process(session)
    raise AssertionError(f"context {untilContext} not reached")


class TestServerLoop:
    """The loop hands control to a client at the edge and takes it back.

    Example:
        pytest tests/unit/test_server_loop.py::TestServerLoop
    """

    def test_edgeCrossing_entersRemote_andBoundaryReturns(self) -> None:
        """West edge enters WEST; pushing back out east returns to CENTER."""
        display = Mock()
        display.pointerPosition_get.return_value = Position(x=900, y=500)
        session: ServerSession = _session_create(display)
        session.network.server_start()
        serverSocket = session.network.serverSocket
        assert serverSocket is not None
        client = socket.create_connection(serverSocket.getsockname())
        try:
            hello = MessageBuilder.helloMessage_create(
                screenWidth=1280, screenHeight=800, clientName="Tablet"
            )
            client.sendall((hello.json_serialize() + "\n").encode())
            for _ in range(MAX_TICKS):
                loopTick_process(session)
                if session.network.clientByName_get("tablet") is not None:
                    break
            assert session.network.clientByName_get("tablet") is not None

            display.pointerDelta_read.return_value = PointerDelta(dx=0, dy=0)
            display.pointerPosition_get.return_value = Position(x=0, y=540)
            _ticks_run(session, ScreenContext.WEST)
            display.cursorPosition_set.assert_called_with(Position(x=960, y=540))
            display.keyboard_grab.assert_called_once()
            display.cursor_hide.assert_called_once()

            display.pointerDelta_read.return_value = PointerDelta(dx=-300, dy=20)
            loopTick_process(session)
            display.pointerDelta_read.return_value = PointerDelta(dx=0, dy=0)
            loopTick_process(session)
            session.state.lastRemoteSwitchTime = 0.0
            display.pointerDelta_read.return_value = PointerDelta(dx=400, dy=0)
            _ticks_run(session, ScreenContext.CENTER)
            display.keyboard_ungrab.assert_called()
            display.cursor_show.assert_called()
            display.cursorPosition_set.assert_called_with(Position(x=30, y=567))

            client.settimeout(1.0)
            lines = client.recv(RECEIVE_BYTES).decode().strip().split("\n")
            received = [json.loads(line) for line in lines]
            assert received[0]["msg_type"] == "hello"
            moves = [m["payload"] for m in received if m["msg_type"] == "mouse_event"]
            pixels = [
                (int(m["norm_x"] * CLIENT.width), int(m["norm_y"] * CLIENT.height))
                for m in moves[:-1]
            ]
            assert pixels == [(1279, 400), (979, 420)]
            assert moves[-1]["norm_x"] == -1.0
        finally:
            client.close()
            session.network.server_stop()

    def test_onlyClientLeaving_returnsControl(self) -> None:
        """When the client in control disconnects and none is left, control returns."""
        display = Mock()
        display.pointerPosition_get.return_value = Position(x=900, y=500)
        session: ServerSession = _session_create(display)
        session.network.server_start()
        serverSocket = session.network.serverSocket
        assert serverSocket is not None
        client = socket.create_connection(serverSocket.getsockname())
        try:
            hello = MessageBuilder.helloMessage_create(
                screenWidth=1280, screenHeight=800, clientName="Tablet"
            )
            client.sendall((hello.json_serialize() + "\n").encode())
            for _ in range(MAX_TICKS):
                loopTick_process(session)
                if session.network.clientByName_get("tablet") is not None:
                    break
            display.pointerDelta_read.return_value = PointerDelta(dx=0, dy=0)
            display.pointerPosition_get.return_value = Position(x=0, y=540)
            _ticks_run(session, ScreenContext.WEST)

            client.close()
            _ticks_run(session, ScreenContext.CENTER)

            assert session.network.clients_count() == 0
            display.keyboard_ungrab.assert_called()
            display.pointer_ungrab.assert_called()
            display.cursor_show.assert_called()
        finally:
            client.close()
            session.network.server_stop()

    def test_inputQueuedWithNoClient_isDiscarded(self) -> None:
        """With no client connected the capturer is still drained every tick."""
        display = Mock()
        session: ServerSession = _session_create(display)
        session.network.server_start()
        try:
            loopTick_process(session)
            capturer = cast(Mock, session.inputCapturer)
            capturer.inputEvents_read.assert_called_once()
            assert session.state.context == ScreenContext.CENTER
        finally:
            session.network.server_stop()
