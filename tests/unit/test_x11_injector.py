"""Unit tests for X11 event injector focus behavior."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from tx2tx.common.types import EventType, KeyEvent
from tx2tx.x11.injector import EventInjector


class _FakeWindow:
    """Fake X11 window object with focus tracking."""

    def __init__(self, childWindow: Any = 0) -> None:
        """Initialize fake window state."""
        self.focusCalls: int = 0
        self._childWindow: Any = childWindow

    def set_input_focus(self, _revertTo: int, _time: int) -> None:
        """Record focus requests."""
        self.focusCalls += 1

    def query_pointer(self) -> SimpleNamespace:
        """Return pointer reply with child window."""
        return SimpleNamespace(child=self._childWindow)


class _FakeRoot:
    """Fake X11 root window with pointer query support."""

    def __init__(self, childWindow: Any) -> None:
        """Initialize fake root with pointer child window."""
        self._childWindow = childWindow

    def query_pointer(self) -> SimpleNamespace:
        """Return pointer reply with child window."""
        return SimpleNamespace(child=self._childWindow)


class _FakeDisplay:
    """Fake X11 display object for EventInjector tests."""

    def __init__(self, childWindow: Any) -> None:
        """Initialize fake display state."""
        self._root = _FakeRoot(childWindow=childWindow)
        self.syncCalls: int = 0
        self.keysymCalls: list[int] = []

    def query_extension(self, _name: str) -> object:
        """Return fake extension object."""
        return object()

    def screen(self) -> SimpleNamespace:
        """Return fake screen with fake root."""
        return SimpleNamespace(root=self._root)

    def keysym_to_keycode(self, keysym: int) -> int:
        """Return fallback keycode mapping for keysym."""
        self.keysymCalls.append(keysym)
        return 38

    def sync(self) -> None:
        """Record sync calls."""
        self.syncCalls += 1


class _FakeDisplayManager:
    """Fake display manager returning a fake display."""

    def __init__(self, display: _FakeDisplay) -> None:
        """Initialize fake display manager."""
        self._display = display

    def display_get(self) -> _FakeDisplay:
        """Return fake display."""
        return self._display


class TestEventInjectorFocus:
    """Tests for pointer-window focus behavior during key injection."""

    def test_key_event_focuses_pointer_child_window(self, monkeypatch) -> None:
        """Key injection should focus the pointer child window first."""
        childWindow = _FakeWindow()
        fakeDisplay = _FakeDisplay(childWindow=childWindow)
        injector = EventInjector(cast(Any, _FakeDisplayManager(fakeDisplay)))

        fakeCalls: list[tuple[Any, int, int]] = []

        def _fake_input(display: Any, eventType: int, detail: int) -> None:
            fakeCalls.append((display, eventType, detail))

        monkeypatch.setattr("tx2tx.x11.injector.xtest.fake_input", _fake_input)

        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=12, keysym=0x0061)
        injector.keyEvent_inject(keyEvent)

        assert childWindow.focusCalls == 1
        assert len(fakeCalls) == 1
        assert fakeCalls[0][2] == 38
        assert fakeDisplay.syncCalls == 1

    def test_key_event_without_pointer_child_still_injects(self, monkeypatch) -> None:
        """Key injection should continue when pointer has no child window."""
        fakeDisplay = _FakeDisplay(childWindow=0)
        injector = EventInjector(cast(Any, _FakeDisplayManager(fakeDisplay)))

        fakeCalls: list[tuple[Any, int, int]] = []

        def _fake_input(display: Any, eventType: int, detail: int) -> None:
            fakeCalls.append((display, eventType, detail))

        monkeypatch.setattr("tx2tx.x11.injector.xtest.fake_input", _fake_input)

        keyEvent = KeyEvent(eventType=EventType.KEY_RELEASE, keycode=44, keysym=None)
        injector.keyEvent_inject(keyEvent)

        assert len(fakeCalls) == 1
        assert fakeCalls[0][2] == 44
        assert fakeDisplay.syncCalls == 1

    def test_key_event_focuses_deepest_pointer_window(self, monkeypatch) -> None:
        """Key injection should focus the deepest window under pointer."""
        leafWindow = _FakeWindow(childWindow=0)
        frameWindow = _FakeWindow(childWindow=leafWindow)
        fakeDisplay = _FakeDisplay(childWindow=frameWindow)
        injector = EventInjector(cast(Any, _FakeDisplayManager(fakeDisplay)))

        fakeCalls: list[tuple[Any, int, int]] = []

        def _fake_input(display: Any, eventType: int, detail: int) -> None:
            fakeCalls.append((display, eventType, detail))

        monkeypatch.setattr("tx2tx.x11.injector.xtest.fake_input", _fake_input)

        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=24, keysym=None)
        injector.keyEvent_inject(keyEvent)

        assert frameWindow.focusCalls == 0
        assert leafWindow.focusCalls == 1
        assert len(fakeCalls) == 1

    def test_key_event_prefers_existing_focus_window(self, monkeypatch) -> None:
        """Key injection should prefer existing focus over pointer child."""
        childWindow = _FakeWindow()
        fakeDisplay = _FakeDisplay(childWindow=childWindow)
        injector = EventInjector(cast(Any, _FakeDisplayManager(fakeDisplay)))

        fakeCalls: list[tuple[Any, int, int]] = []

        def _fake_input(display: Any, eventType: int, detail: int) -> None:
            fakeCalls.append((display, eventType, detail))

        monkeypatch.setattr("tx2tx.x11.injector.xtest.fake_input", _fake_input)

        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=24, keysym=None)
        injector.keyEvent_inject(keyEvent)

        assert childWindow.focusCalls == 1
        assert len(fakeCalls) == 1

    def test_key_event_with_alt_modifier_does_not_force_refocus(self, monkeypatch) -> None:
        """Modified key events should not reassign focus before injection."""
        childWindow = _FakeWindow()
        fakeDisplay = _FakeDisplay(childWindow=childWindow)
        injector = EventInjector(cast(Any, _FakeDisplayManager(fakeDisplay)))

        fakeCalls: list[tuple[Any, int, int]] = []

        def _fake_input(display: Any, eventType: int, detail: int) -> None:
            fakeCalls.append((display, eventType, detail))

        monkeypatch.setattr("tx2tx.x11.injector.xtest.fake_input", _fake_input)

        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=9, keysym=None, state=0x8)
        injector.keyEvent_inject(keyEvent)

        assert childWindow.focusCalls == 0
        assert len(fakeCalls) == 1
