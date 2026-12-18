"""Unit tests for client runtime mouse event conversion behavior."""

from __future__ import annotations

from tx2tx.client.runtime import mouseEventForInjection_build
from tx2tx.common.types import EventType, MouseEvent, NormalizedPoint, Screen


class _FakeDisplayBackend:
    """Fake display backend for runtime mouse conversion tests."""

    def __init__(self, screen: Screen) -> None:
        """Initialize backend state."""
        self._screen: Screen = screen
        self.cursorHideCalls: int = 0
        self.cursorShowCalls: int = 0

    def screenGeometry_get(self) -> Screen:
        """Return fake screen geometry."""
        return self._screen

    def cursor_hide(self) -> None:
        """Record cursor hide call."""
        self.cursorHideCalls += 1

    def cursor_show(self) -> None:
        """Record cursor show call."""
        self.cursorShowCalls += 1


class _FakeSoftwareCursor:
    """Fake software cursor for runtime mouse conversion tests."""

    def __init__(self) -> None:
        """Initialize fake cursor state."""
        self.showCalls: int = 0
        self.hideCalls: int = 0
        self.moves: list[tuple[int, int]] = []

    def cursor_show(self) -> None:
        """Record show call."""
        self.showCalls += 1

    def cursor_hide(self) -> None:
        """Record hide call."""
        self.hideCalls += 1

    def position_move(self, x: int, y: int) -> None:
        """Record cursor move."""
        self.moves.append((x, y))


class TestMouseEventForInjectionBuild:
    """Tests for remote mouse normalization and software cursor behavior."""

    def test_hide_signal_hides_software_cursor(self) -> None:
        """Negative normalized signal should hide both hardware and software cursor."""
        displayBackend = _FakeDisplayBackend(screen=Screen(width=1920, height=1080))
        softwareCursor = _FakeSoftwareCursor()
        mouseEvent = MouseEvent(
            eventType=EventType.MOUSE_MOVE,
            normalizedPoint=NormalizedPoint(x=-1.0, y=-1.0),
        )

        resultEvent = mouseEventForInjection_build(
            mouseEvent=mouseEvent,
            displayManager=displayBackend,
            softwareCursor=softwareCursor,
        )

        assert resultEvent is None
        assert displayBackend.cursorHideCalls == 1
        assert displayBackend.cursorShowCalls == 0
        assert softwareCursor.hideCalls == 1
        assert softwareCursor.showCalls == 0
        assert softwareCursor.moves == []

    def test_normalized_move_shows_and_moves_software_cursor(self) -> None:
        """Visible normalized move should show and move software cursor."""
        displayBackend = _FakeDisplayBackend(screen=Screen(width=1920, height=1080))
        softwareCursor = _FakeSoftwareCursor()
        mouseEvent = MouseEvent(
            eventType=EventType.MOUSE_MOVE,
            normalizedPoint=NormalizedPoint(x=0.5, y=0.5),
        )

        resultEvent = mouseEventForInjection_build(
            mouseEvent=mouseEvent,
            displayManager=displayBackend,
            softwareCursor=softwareCursor,
        )

        assert resultEvent is not None
        assert resultEvent.position is not None
        assert resultEvent.position.x == 960
        assert resultEvent.position.y == 540
        assert displayBackend.cursorShowCalls == 1
        assert displayBackend.cursorHideCalls == 0
        assert softwareCursor.showCalls == 1
        assert softwareCursor.hideCalls == 0
        assert softwareCursor.moves == [(960, 540)]
