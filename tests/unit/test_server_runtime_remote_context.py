"""Unit tests for REMOTE context input forwarding behavior."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

from tx2tx.common.types import EventType, KeyEvent, Position, Screen, ScreenContext
from tx2tx.server import runtime
from tx2tx.server.runtime import JumpHotkeyRuntimeConfig
from tx2tx.server.state import serverState


class TestRemoteContextProcess:
    """Tests for remoteContext_process behavior."""

    def teardown_method(self) -> None:
        """Reset global server state after each test.

        Returns:
            None.
        """
        serverState.state_reset()

    def test_keyboardForwarded_whenWarpEnforcementActive(self, monkeypatch) -> None:
        """Key events must still forward when warp enforcement path is active.

        Returns:
            None.
        """
        serverState.context = ScreenContext.EAST
        contextToClient: dict[ScreenContext, str] = {ScreenContext.EAST: "penguin"}
        position: Position = Position(x=200, y=300)
        screenGeometry: Screen = Screen(width=3840, height=2160)
        config = SimpleNamespace(server=SimpleNamespace(velocityThreshold=50))

        inputEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=38, state=0)
        inputCapturer = Mock()
        inputCapturer.inputEvents_read.return_value = ([inputEvent], 0)

        remoteInputEventsSend = Mock()

        monkeypatch.setattr(runtime, "remoteWarpEnforcement_apply", lambda **_: True)
        monkeypatch.setattr(runtime, "panicKey_check", lambda *args, **kwargs: False)
        monkeypatch.setattr(runtime, "remoteInputEvents_send", remoteInputEventsSend)

        runtime.remoteContext_process(
            network=Mock(),
            displayManager=Mock(),
            pointerTracker=Mock(),
            screenGeometry=screenGeometry,
            config=config,
            position=position,
            velocity=0.0,
            contextToClient=contextToClient,
            x11native=False,
            inputCapturer=inputCapturer,
            panicKeysyms=set(),
            panicModifiers=0,
            jumpHotkey=JumpHotkeyRuntimeConfig(
                enabled=False,
                prefixKeysym=0,
                prefixAltKeysyms=set(),
                prefixKeycodes=set(),
                prefixModifierMask=0,
                timeoutSeconds=0.0,
                actionKeysymsToContext={},
                actionKeycodesToContext={},
            ),
        )

        assert inputCapturer.inputEvents_read.call_count == 1
        remoteInputEventsSend.assert_called_once()
        sendKwargs = remoteInputEventsSend.call_args.kwargs
        assert sendKwargs["targetClientName"] == "penguin"
        assert len(sendKwargs["inputEvents"]) == 1
