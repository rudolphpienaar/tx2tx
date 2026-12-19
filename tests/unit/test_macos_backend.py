"""Unit tests for the macOS display backend and event tap, with Quartz faked."""

from __future__ import annotations

import pytest

pytest.importorskip("Quartz")

from types import SimpleNamespace

import Quartz

from tx2tx.common.types import EventType, KeyEvent, PointerDelta, Position, Screen
from tx2tx.input.factory import clientBackend_create, serverBackend_create
from tx2tx.macos.backend import MacDisplayBackend, MacInputCapturer
from tx2tx.macos.event_tap import EventTap
from tx2tx.macos.events import TapEvent, TapEventKind

MAC_KEYCODE_A: int = 0x00
MAIN_DISPLAY_ID: int = 7


class _QuartzRecorder:
    """Stands in for the Quartz calls the display backend makes.

    Attributes:
        pointer: Where the fake pointer is.
        calls: Names of the state-changing calls made, in order.
    """

    def __init__(self, pointer: Position) -> None:
        """Start with the pointer at a position and no calls made.

        Args:
            pointer: Initial pointer position.
        """
        self.pointer: Position = pointer
        self.calls: list[str] = []

    def quartz_install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the Quartz functions the backend uses with this recorder.

        Args:
            monkeypatch: Pytest patcher that restores Quartz afterwards.
        """
        quartz = Quartz
        monkeypatch.setattr(quartz, "CGMainDisplayID", lambda: MAIN_DISPLAY_ID)
        monkeypatch.setattr(
            quartz,
            "CGDisplayBounds",
            lambda displayId: SimpleNamespace(size=SimpleNamespace(width=1728.0, height=1117.0)),
        )
        monkeypatch.setattr(quartz, "CGEventCreate", lambda source: None)
        monkeypatch.setattr(
            quartz,
            "CGEventGetLocation",
            lambda event: SimpleNamespace(x=self.pointer.x + 0.5, y=self.pointer.y + 0.25),
        )
        monkeypatch.setattr(quartz, "CGPoint", lambda x, y: Position(x=x, y=y))
        monkeypatch.setattr(quartz, "CGWarpMouseCursorPosition", self._pointer_warp)
        monkeypatch.setattr(
            quartz,
            "CGAssociateMouseAndMouseCursorPosition",
            lambda connected: self.calls.append("associate"),
        )
        monkeypatch.setattr(
            quartz, "CGDisplayHideCursor", lambda displayId: self.calls.append("hide")
        )
        monkeypatch.setattr(
            quartz, "CGDisplayShowCursor", lambda displayId: self.calls.append("show")
        )

    def _pointer_warp(self, point: Position) -> None:
        """Move the fake pointer.

        Args:
            point: Destination.
        """
        self.pointer = point
        self.calls.append("warp")


@pytest.fixture(name="recorder")
def _recorder_install(monkeypatch: pytest.MonkeyPatch) -> _QuartzRecorder:
    """Install a Quartz recorder with the pointer at (100, 200).

    Args:
        monkeypatch: Pytest patcher.

    Returns:
        The installed recorder.
    """
    quartzRecorder = _QuartzRecorder(pointer=Position(x=100, y=200))
    quartzRecorder.quartz_install(monkeypatch)
    return quartzRecorder


class TestMacDisplayBackend:
    """Geometry, pointer and cursor control of the macOS backend.

    Example:
        pytest tests/unit/test_macos_backend.py::TestMacDisplayBackend
    """

    def test_screenGeometry(self, recorder: _QuartzRecorder) -> None:
        """The screen is the main display's bounds in whole points."""
        assert MacDisplayBackend().screenGeometry_get() == Screen(width=1728, height=1117)

    def test_pointerPositionIsTruncated(self, recorder: _QuartzRecorder) -> None:
        """Fractional pointer coordinates are truncated to whole points."""
        assert MacDisplayBackend().pointerPosition_get() == Position(x=100, y=200)

    def test_pointerDeltaComesFromWithheldMotion(self, recorder: _QuartzRecorder) -> None:
        """Movement is the sum of the deltas of motion withheld while grabbed."""
        backend = MacDisplayBackend()
        tap = backend.eventTap_get()
        anchor = Position(x=96, y=203)
        tap.tapEvent_process(TapEvent(kind=TapEventKind.MOTION, deltaX=50, deltaY=50))
        backend.pointer_grab()
        tap.tapEvent_process(TapEvent(kind=TapEventKind.MOTION, deltaX=3, deltaY=-1))
        tap.tapEvent_process(TapEvent(kind=TapEventKind.MOTION, deltaX=1, deltaY=-2))

        assert backend.pointerDelta_read(anchor) == PointerDelta(dx=4, dy=-3)
        assert backend.pointerDelta_read(anchor) == PointerDelta(dx=0, dy=0)
        assert recorder.calls == []

    def test_grabStartsMovementFromZero(self, recorder: _QuartzRecorder) -> None:
        """Movement left over from one grab is not carried into the next."""
        backend = MacDisplayBackend()
        tap = backend.eventTap_get()
        backend.pointer_grab()
        tap.tapEvent_process(TapEvent(kind=TapEventKind.MOTION, deltaX=9, deltaY=9))
        backend.pointer_ungrab()
        backend.pointer_grab()

        assert backend.pointerDelta_read(Position(x=0, y=0)) == PointerDelta(dx=0, dy=0)

    def test_cursorHideAndShowAreBalanced(self, recorder: _QuartzRecorder) -> None:
        """Repeated hides and shows reach Quartz once each."""
        backend = MacDisplayBackend()
        backend._backgroundCursorControl = True
        backend.cursor_hide()
        backend.cursor_hide()
        backend.cursor_show()
        backend.cursor_show()
        assert recorder.calls == ["hide", "show"]

    def test_cursorStaysVisibleWithoutBackgroundControl(self, recorder: _QuartzRecorder) -> None:
        """Without background cursor control no hide is attempted."""
        backend = MacDisplayBackend()
        backend.cursor_hide()
        backend.cursor_show()
        assert recorder.calls == []

    def test_grabsSwitchTheTap(self, recorder: _QuartzRecorder) -> None:
        """Grabs decide which tap events are withheld from the desktop."""
        backend = MacDisplayBackend()
        tap = backend.eventTap_get()
        key = TapEvent(kind=TapEventKind.KEY_DOWN, keycode=MAC_KEYCODE_A)
        motion = TapEvent(kind=TapEventKind.MOTION)
        assert (tap.tapEvent_process(key), tap.tapEvent_process(motion)) == (False, False)
        backend.keyboard_grab()
        assert (tap.tapEvent_process(key), tap.tapEvent_process(motion)) == (True, False)
        backend.pointer_grab()
        assert (tap.tapEvent_process(key), tap.tapEvent_process(motion)) == (True, True)
        backend.keyboard_ungrab()
        backend.pointer_ungrab()
        assert (tap.tapEvent_process(key), tap.tapEvent_process(motion)) == (False, False)

    def test_capturerDrainsTheTap(self, recorder: _QuartzRecorder) -> None:
        """The capturer returns each captured event once."""
        backend = MacDisplayBackend()
        capturer = MacInputCapturer(displayBackend=backend)
        backend.eventTap_get().tapEvent_process(
            TapEvent(kind=TapEventKind.KEY_DOWN, keycode=MAC_KEYCODE_A)
        )
        events, modifierState = capturer.inputEvents_read()
        assert [type(event) for event in events] == [KeyEvent]
        assert events[0].eventType == EventType.KEY_PRESS
        assert modifierState == 0
        assert capturer.inputEvents_read() == ([], 0)


class TestEventTap:
    """Creation, callback and shutdown of the event tap.

    Example:
        pytest tests/unit/test_macos_backend.py::TestEventTap
    """

    def test_startFailsWithoutPermission(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A refused tap is reported with what to allow, and can be retried."""
        monkeypatch.setattr(Quartz, "CGEventTapCreate", lambda *args: None)
        tap = EventTap()
        with pytest.raises(RuntimeError, match="Accessibility"):
            tap.tap_start()
        with pytest.raises(RuntimeError, match="Accessibility"):
            tap.tap_start()
        tap.tap_stop()

    def test_callbackWithholdsGrabbedEvents(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The callback returns None for a grabbed event and records it."""
        quartz = Quartz
        monkeypatch.setattr(quartz, "CGEventGetFlags", lambda event: 0)
        monkeypatch.setattr(
            quartz,
            "CGEventGetIntegerValueField",
            lambda event, field: MAC_KEYCODE_A if field == quartz.kCGKeyboardEventKeycode else 0,
        )
        tap = EventTap()
        event = object()
        assert tap._tapCallback_handle(None, quartz.kCGEventKeyDown, event, None) is event
        tap.keyboardGrab_set(True)
        assert tap._tapCallback_handle(None, quartz.kCGEventKeyDown, event, None) is None
        events, _ = tap.events_drain()
        assert len(events) == 2

    def test_callbackReenablesADisabledTap(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When the system disables the tap the callback enables it again."""
        quartz = Quartz
        enabled: list[bool] = []
        monkeypatch.setattr(quartz, "CGEventTapEnable", lambda port, on: enabled.append(on))
        tap = EventTap()
        event = object()
        result = tap._tapCallback_handle(None, quartz.kCGEventTapDisabledByTimeout, event, None)
        assert result is event
        assert enabled == [True]
        tap._stopping = True
        tap._tapCallback_handle(None, quartz.kCGEventTapDisabledByUserInput, event, None)
        assert enabled == [True]

    def test_unhandledEventTypePassesThrough(self) -> None:
        """An event type outside the mask is let through untouched."""
        tap = EventTap()
        event = object()
        unhandledType: int = 14  # NX_SYSDEFINED, the media keys
        assert tap._tapCallback_handle(None, unhandledType, event, None) is event
        assert tap.events_drain() == ([], 0)


class TestFactory:
    """Selection of the macOS backend by name.

    Example:
        pytest tests/unit/test_macos_backend.py::TestFactory
    """

    def test_serverBackendIsMac(self) -> None:
        """The name ``macos`` yields the Mac display backend and capturer."""
        display, capturer = serverBackend_create(
            "MacOS",
            displayName=None,
            overlayEnabled=False,
            x11native=False,
            waylandHelper=None,
            waylandScreenWidth=None,
            waylandScreenHeight=None,
        )
        assert isinstance(display, MacDisplayBackend)
        assert isinstance(capturer, MacInputCapturer)

    def test_clientBackendIsRefused(self) -> None:
        """A Mac cannot be a client: there is no injector."""
        with pytest.raises(ValueError, match="Unsupported backend"):
            clientBackend_create("macos", displayName=None, waylandHelper=None)
