"""Unit tests for entering, working in and leaving a remote context."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest

from tx2tx.common.config import Config
from tx2tx.common.types import (
    EventType,
    KeyEvent,
    MouseEvent,
    PointerDelta,
    Position,
    Screen,
    ScreenContext,
)
from tx2tx.server import transitions
from tx2tx.server.keys import JumpHotkeyRuntimeConfig, PanicKeyBinding
from tx2tx.server.placement import RETURN_PUSH_PX, RemotePoint
from tx2tx.server.session import ServerSession

SCREEN: Screen = Screen(width=3840, height=2160)
CLIENT_SCREEN: Screen = Screen(width=1280, height=800)
PARKING: Position = Position(x=1920, y=1080)
F12_KEYSYM: int = 0xFFC9


def _session_create(context: ScreenContext = ScreenContext.CENTER) -> ServerSession:
    """Build a session whose backends and network are mocks.

    Args:
        context: Context the session starts in.

    Returns:
        A session with ``penguin`` configured east and ``tabmux`` west.
    """
    config = cast(Config, SimpleNamespace(server=SimpleNamespace(velocityThreshold=50)))
    session: ServerSession = ServerSession(
        config=config,
        displayManager=Mock(),
        inputCapturer=Mock(),
        pointerTracker=Mock(),
        screenGeometry=SCREEN,
        network=Mock(),
        contextToClient={ScreenContext.EAST: "penguin", ScreenContext.WEST: "tabmux"},
        panicKey=PanicKeyBinding(keysyms=frozenset({F12_KEYSYM}), modifierMask=0),
        jumpHotkey=JumpHotkeyRuntimeConfig(enabled=False),
    )
    network = cast(Mock, session.network)
    network.clients = []
    network.clientByName_get.return_value = Mock(
        screenWidth=CLIENT_SCREEN.width, screenHeight=CLIENT_SCREEN.height
    )
    network.clientByName_get.side_effect = _client_fake
    cast(Mock, session.displayManager).pointerDelta_read.return_value = PointerDelta(dx=0, dy=0)
    cast(Mock, session.inputCapturer).inputEvents_read.return_value = ([], 0)
    session.state.context = context
    if context != ScreenContext.CENTER:
        session.state.activeRemoteClientName = session.contextToClient.get(context)
        session.state.remoteScreen = CLIENT_SCREEN
        session.state.remotePoint = RemotePoint(x=640, y=400)
    return session


def _client_fake(name: str) -> Mock:
    """Stand in for a connected client that reported its screen size.

    Args:
        name: Client name being looked up.

    Returns:
        A connection mock carrying the name and the test client screen.
    """
    client = Mock(screenWidth=CLIENT_SCREEN.width, screenHeight=CLIENT_SCREEN.height)
    client.name = name
    return client


def _sentPoints_get(session: ServerSession) -> list[Position]:
    """List the client pixel positions of every mouse message sent.

    Args:
        session: Session whose mock network recorded the sends.

    Returns:
        Positions in send order, as the client would denormalize them.
    """
    points: list[Position] = []
    for call in cast(Mock, session.network).messageToClient_send.call_args_list:
        payload = call.args[1].payload
        if "norm_x" not in payload:
            continue
        points.append(Position(x=int(payload["norm_x"] * 1280), y=int(payload["norm_y"] * 800)))
    return points


@pytest.fixture(autouse=True)
def _sleep_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the settle delays so the tests run instantly.

    Args:
        monkeypatch: Pytest patcher, used to replace ``time.sleep``.
    """
    monkeypatch.setattr(transitions.time, "sleep", lambda _: None)


class TestCenterContextRevert:
    """Taking control back to the local desktop.

    Example:
        pytest tests/unit/test_server_transitions.py::TestCenterContextRevert
    """

    def test_revertFromRemote_updatesStateAndWarps(self) -> None:
        """A revert resets state, releases grabs, shows and warps the cursor."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        session.state.remotePoint = RemotePoint(x=0, y=200)

        transitions.centerContext_revert(session)

        assert session.state.context == ScreenContext.CENTER
        assert session.state.remotePoint is None
        assert session.state.remoteScreen is None
        assert session.state.activeRemoteClientName is None
        assert session.state.lastCenterSwitchTime > 0.0
        display = cast(Mock, session.displayManager)
        display.keyboard_ungrab.assert_called_once()
        display.pointer_ungrab.assert_called_once()
        display.cursor_show.assert_called_once()
        display.cursorPosition_set.assert_called_once_with(Position(x=3810, y=540))
        cast(Mock, session.pointerTracker).tracking_reset.assert_called_once()

    def test_revertNoop_whenAlreadyCenter(self) -> None:
        """A revert in CENTER touches nothing."""
        session: ServerSession = _session_create()

        transitions.centerContext_revert(session)

        display = cast(Mock, session.displayManager)
        display.keyboard_ungrab.assert_not_called()
        display.pointer_ungrab.assert_not_called()
        display.cursorPosition_set.assert_not_called()
        cast(Mock, session.pointerTracker).tracking_reset.assert_not_called()

    def test_revertSurvives_whenUngrabFails(self) -> None:
        """A failing ungrab still ends in CENTER with the cursor shown."""
        session: ServerSession = _session_create(ScreenContext.WEST)
        display = cast(Mock, session.displayManager)
        display.keyboard_ungrab.side_effect = RuntimeError("display gone")

        transitions.centerContext_revert(session)

        assert session.state.context == ScreenContext.CENTER
        display.cursor_show.assert_called_once()


class TestRemoteContextEnter:
    """Handing control to a client.

    Example:
        pytest tests/unit/test_server_transitions.py::TestRemoteContextEnter
    """

    def test_enter_parksGrabsHidesAndPlacesPointer(self) -> None:
        """Entering WEST parks at the centre and appears on the client's east edge."""
        session: ServerSession = _session_create()

        entered: bool = transitions.remoteContext_enter(
            session, ScreenContext.WEST, Position(x=0, y=1080)
        )

        assert entered
        assert session.state.context == ScreenContext.WEST
        assert session.state.activeRemoteClientName == "tabmux"
        assert session.state.remoteScreen == CLIENT_SCREEN
        assert session.state.remotePoint == RemotePoint(x=1279, y=400)
        display = cast(Mock, session.displayManager)
        display.cursorPosition_set.assert_called_once_with(PARKING)
        display.keyboard_grab.assert_called_once()
        display.pointer_grab.assert_called_once()
        display.cursor_hide.assert_called_once()
        display.pointerDelta_read.assert_called_once_with(PARKING)
        assert _sentPoints_get(session) == [Position(x=1279, y=400)]

    def test_enter_usesServerScreen_whenClientReportedNone(self) -> None:
        """A client that reported no size is treated as server-sized."""
        session: ServerSession = _session_create()
        network = cast(Mock, session.network)
        network.clientByName_get.side_effect = None
        silent = Mock(screenWidth=None, screenHeight=None)
        silent.name = "penguin"
        network.clientByName_get.return_value = silent

        transitions.remoteContext_enter(session, ScreenContext.EAST, Position(x=3839, y=100))

        assert session.state.remoteScreen == SCREEN
        assert session.state.remotePoint == RemotePoint(x=0, y=100)

    def test_enter_blocked_whenClientNotConnected(self) -> None:
        """Without a connected client nothing changes."""
        session: ServerSession = _session_create()
        network = cast(Mock, session.network)
        network.clientByName_get.side_effect = None
        network.clientByName_get.return_value = None

        entered: bool = transitions.remoteContext_enter(
            session, ScreenContext.EAST, Position(x=3839, y=400)
        )

        assert not entered
        assert session.state.context == ScreenContext.CENTER
        cast(Mock, session.displayManager).keyboard_grab.assert_not_called()


class TestRemoteContextProcess:
    """One tick of work while a client has control.

    Example:
        pytest tests/unit/test_server_transitions.py::TestRemoteContextProcess
    """

    def test_mouseMotion_movesVirtualPointerInClientPixels(self) -> None:
        """Local motion moves the client's pointer by the same pixels."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        display = cast(Mock, session.displayManager)
        display.pointerDelta_read.return_value = PointerDelta(dx=12, dy=-7)

        transitions.remoteContext_process(session)

        display.pointerDelta_read.assert_called_once_with(PARKING)
        assert session.state.remotePoint == RemotePoint(x=652, y=393)
        assert _sentPoints_get(session) == [Position(x=652, y=393)]

    def test_noMotion_sendsNothing(self) -> None:
        """A still mouse produces no traffic."""
        session: ServerSession = _session_create(ScreenContext.EAST)

        transitions.remoteContext_process(session)

        cast(Mock, session.network).messageToClient_send.assert_not_called()

    def test_farEdge_isAWall(self) -> None:
        """Pushing against the edge away from the server never returns."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        cast(Mock, session.displayManager).pointerDelta_read.return_value = PointerDelta(
            dx=5000, dy=0
        )

        transitions.remoteContext_process(session)
        transitions.remoteContext_process(session)

        assert session.state.context == ScreenContext.EAST
        assert session.state.remotePoint == RemotePoint(x=1279, y=400)

    def test_pushPastFacingEdge_returnsToCenter(self) -> None:
        """Enough push past the edge facing the server gives control back."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        session.state.remotePoint = RemotePoint(x=3, y=200)
        cast(Mock, session.displayManager).pointerDelta_read.return_value = PointerDelta(
            dx=-(RETURN_PUSH_PX + 3), dy=0
        )

        transitions.remoteContext_process(session)

        assert session.state.context == ScreenContext.CENTER
        display = cast(Mock, session.displayManager)
        display.cursorPosition_set.assert_called_once_with(Position(x=3810, y=540))
        hide = cast(Mock, session.network).messageToClient_send.call_args_list[0].args[1]
        assert hide.payload["norm_x"] == -1.0

    def test_smallPush_doesNotReturn_andResetsWhenMovingAway(self) -> None:
        """A brush against the facing edge is forgotten once the mouse moves away."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        session.state.remotePoint = RemotePoint(x=0, y=200)
        display = cast(Mock, session.displayManager)

        display.pointerDelta_read.return_value = PointerDelta(dx=-(RETURN_PUSH_PX - 1), dy=0)
        transitions.remoteContext_process(session)
        assert session.state.context == ScreenContext.EAST
        assert session.state.returnPush == RETURN_PUSH_PX - 1

        display.pointerDelta_read.return_value = PointerDelta(dx=4, dy=0)
        transitions.remoteContext_process(session)
        assert session.state.returnPush == 0

    def test_pushDuringGuard_doesNotReturn(self) -> None:
        """Just after entering, the tail of the entering motion cannot bounce back."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        session.state.remotePoint = RemotePoint(x=0, y=200)
        session.state.lastRemoteSwitchTime = transitions.time.time()
        cast(Mock, session.displayManager).pointerDelta_read.return_value = PointerDelta(
            dx=-500, dy=0
        )

        transitions.remoteContext_process(session)

        assert session.state.context == ScreenContext.EAST

    def test_keyboardForwarded_toContextClient(self) -> None:
        """A captured key press is sent to the client of the context."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=38, state=0)
        cast(Mock, session.inputCapturer).inputEvents_read.return_value = ([keyEvent], 0)

        transitions.remoteContext_process(session)

        sends = cast(Mock, session.network).messageToClient_send.call_args_list
        assert [call.args[0] for call in sends] == ["penguin"]
        assert sends[0].args[1].payload["keycode"] == 38

    def test_buttonPress_isSentAtVirtualPointer(self) -> None:
        """A click lands where the client's pointer is, not where the local one hides."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        session.state.remotePoint = RemotePoint(x=100, y=50)
        click = MouseEvent(eventType=EventType.MOUSE_BUTTON_PRESS, position=PARKING, button=1)
        cast(Mock, session.inputCapturer).inputEvents_read.return_value = ([click], 0)

        transitions.remoteContext_process(session)

        assert _sentPoints_get(session) == [Position(x=100, y=50)]
        sent = cast(Mock, session.network).messageToClient_send.call_args.args[1]
        assert sent.payload["button"] == 1

    def test_panicKey_revertsToCenter(self) -> None:
        """The panic key takes control back and forwards nothing."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        panicEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=96, keysym=F12_KEYSYM, state=0)
        cast(Mock, session.inputCapturer).inputEvents_read.return_value = ([panicEvent], 0)

        transitions.remoteContext_process(session)

        assert session.state.context == ScreenContext.CENTER
        cast(Mock, session.network).messageToClient_send.assert_not_called()

    def test_sendFailure_revertsToCenter(self) -> None:
        """A failed pointer send takes control back before reading input."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        cast(Mock, session.network).messageToClient_send.return_value = False
        cast(Mock, session.displayManager).pointerDelta_read.return_value = PointerDelta(dx=5, dy=5)

        transitions.remoteContext_process(session)

        assert session.state.context == ScreenContext.CENTER
        cast(Mock, session.inputCapturer).inputEvents_read.assert_not_called()

    def test_deltaReadFailure_revertsToCenter(self) -> None:
        """A backend that cannot report motion gives control back."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        cast(Mock, session.displayManager).pointerDelta_read.side_effect = RuntimeError("helper")

        transitions.remoteContext_process(session)

        assert session.state.context == ScreenContext.CENTER
