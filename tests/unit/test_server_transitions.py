"""Unit tests for entering, working in and leaving a remote context."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest

from tx2tx.common.config import Config
from tx2tx.common.types import EventType, KeyEvent, Position, Screen, ScreenContext
from tx2tx.server import transitions
from tx2tx.server.keys import JumpHotkeyRuntimeConfig, PanicKeyBinding
from tx2tx.server.placement import revertEntryPosition_get
from tx2tx.server.session import ServerSession

SCREEN: Screen = Screen(width=3840, height=2160)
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
    cast(Mock, session.network).clients = []
    session.state.context = context
    if context != ScreenContext.CENTER:
        session.state.activeRemoteClientName = session.contextToClient.get(context)
    return session


@pytest.fixture(autouse=True)
def _sleep_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the settle delays so the tests run instantly.

    Args:
        monkeypatch: Pytest patcher, used to replace ``time.sleep``.
    """
    monkeypatch.setattr(transitions.time, "sleep", lambda _: None)


class TestRevertEntryPosition:
    """The pointer re-enters beside the edge it left through.

    Example:
        pytest tests/unit/test_server_transitions.py::TestRevertEntryPosition
    """

    def test_entryPositionMapping_resolvesExpectedEdges(self) -> None:
        """Each context maps to a point 30 px inside its own edge."""
        current: Position = Position(x=1000, y=1200)
        assert revertEntryPosition_get(ScreenContext.WEST, current, SCREEN) == Position(30, 1200)
        assert revertEntryPosition_get(ScreenContext.EAST, current, SCREEN) == Position(3810, 1200)
        assert revertEntryPosition_get(ScreenContext.NORTH, current, SCREEN) == Position(1000, 30)
        assert revertEntryPosition_get(ScreenContext.SOUTH, current, SCREEN) == Position(1000, 2130)


class TestCenterContextRevert:
    """Taking control back to the local desktop.

    Example:
        pytest tests/unit/test_server_transitions.py::TestCenterContextRevert
    """

    def test_revertFromRemote_updatesStateAndWarps(self) -> None:
        """A revert resets state, releases grabs, shows and warps the cursor."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        session.state.lastSentPosition = Position(x=99, y=88)

        transitions.centerContext_revert(session, Position(x=100, y=777))

        assert session.state.context == ScreenContext.CENTER
        assert session.state.lastSentPosition is None
        assert session.state.activeRemoteClientName is None
        assert session.state.lastCenterSwitchTime > 0.0
        display = cast(Mock, session.displayManager)
        display.keyboard_ungrab.assert_called_once()
        display.pointer_ungrab.assert_called_once()
        display.cursor_show.assert_called_once()
        display.cursorPosition_set.assert_called_once_with(Position(x=3810, y=777))
        cast(Mock, session.pointerTracker).tracking_reset.assert_called_once()

    def test_revertNoop_whenAlreadyCenter(self) -> None:
        """A revert in CENTER touches nothing."""
        session: ServerSession = _session_create()

        transitions.centerContext_revert(session, Position(x=10, y=20))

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

        transitions.centerContext_revert(session, Position(x=5, y=5))

        assert session.state.context == ScreenContext.CENTER
        display.cursor_show.assert_called_once()


class TestRemoteContextEnter:
    """Handing control to a client.

    Example:
        pytest tests/unit/test_server_transitions.py::TestRemoteContextEnter
    """

    def test_enter_parksGrabsAndHides(self) -> None:
        """Entering WEST parks beside the east edge and grabs input."""
        session: ServerSession = _session_create()

        entered: bool = transitions.remoteContext_enter(
            session, ScreenContext.WEST, Position(x=0, y=400)
        )

        assert entered
        assert session.state.context == ScreenContext.WEST
        assert session.state.activeRemoteClientName == "tabmux"
        display = cast(Mock, session.displayManager)
        display.cursorPosition_set.assert_called_once_with(Position(x=3810, y=400))
        display.keyboard_grab.assert_called_once()
        display.pointer_grab.assert_called_once()
        display.cursor_hide.assert_called_once()

    def test_enter_blocked_whenClientNotConnected(self) -> None:
        """Without a connected client nothing changes."""
        session: ServerSession = _session_create()
        cast(Mock, session.network).clientByName_get.return_value = None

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

    def test_keyboardForwarded_toContextClient(self) -> None:
        """A captured key press is sent to the client of the context."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=38, state=0)
        capturer = cast(Mock, session.inputCapturer)
        capturer.inputEvents_read.return_value = ([keyEvent], 0)

        transitions.remoteContext_process(session, Position(x=200, y=300), velocity=0.0)

        assert capturer.inputEvents_read.call_count == 1
        sends = cast(Mock, session.network).messageToClient_send.call_args_list
        assert [call.args[0] for call in sends] == ["penguin", "penguin"]
        assert session.state.lastSentPosition == Position(x=200, y=300)

    def test_panicKey_revertsToCenter(self) -> None:
        """The panic key takes control back and forwards nothing."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        session.state.lastSentPosition = Position(x=200, y=300)
        panicEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=96, keysym=F12_KEYSYM, state=0)
        cast(Mock, session.inputCapturer).inputEvents_read.return_value = ([panicEvent], 0)

        transitions.remoteContext_process(session, Position(x=200, y=300), velocity=0.0)

        assert session.state.context == ScreenContext.CENTER
        cast(Mock, session.network).messageToClient_send.assert_not_called()

    def test_sendFailure_revertsToCenter(self) -> None:
        """A failed pointer send takes control back before reading input."""
        session: ServerSession = _session_create(ScreenContext.EAST)
        cast(Mock, session.network).messageToClient_send.return_value = False

        transitions.remoteContext_process(session, Position(x=200, y=300), velocity=0.0)

        assert session.state.context == ScreenContext.CENTER
        cast(Mock, session.inputCapturer).inputEvents_read.assert_not_called()
