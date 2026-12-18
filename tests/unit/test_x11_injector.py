"""Unit tests for X11 event injector focus behavior."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tx2tx.common.types import EventType, KeyEvent
from tx2tx.x11.display import DisplayManager
from tx2tx.x11.injector import EventInjector

MAPPED_KEYCODE: int = 38
ALT_MODIFIER_MASK: int = 0x8
NO_CHILD_WINDOW: int = 0


@dataclass(frozen=True)
class _FakeInputCall:
    """One call the injector made to ``xtest.fake_input``.

    Attributes:
        display: Display the event was sent to.
        eventType: X11 event type code.
        detail: Keycode or button of the event.
    """

    display: object
    eventType: int
    detail: int


def _fakeWindow_create(childWindow: object = NO_CHILD_WINDOW) -> Mock:
    """Build a fake X11 window that records focus requests.

    Args:
        childWindow: What a pointer query reports as the child under the
            pointer; 0 for none.

    Returns:
        A mock with only ``set_input_focus`` and ``query_pointer``.
    """
    window = Mock(spec=["set_input_focus", "query_pointer"])
    window.query_pointer.return_value = SimpleNamespace(child=childWindow)
    return window


def _fakeDisplay_create(childWindow: object) -> Mock:
    """Build a fake X11 display whose root reports a pointer child window.

    Args:
        childWindow: Child the root window reports under the pointer; 0 for
            none.

    Returns:
        A mock with only ``screen``, ``keysym_to_keycode`` and ``sync``. Every
        keysym maps to ``MAPPED_KEYCODE``.
    """
    root = Mock(spec=["query_pointer"])
    root.query_pointer.return_value = SimpleNamespace(child=childWindow)
    display = Mock(spec=["screen", "keysym_to_keycode", "sync"])
    display.screen.return_value = SimpleNamespace(root=root)
    display.keysym_to_keycode.return_value = MAPPED_KEYCODE
    return display


def _injector_create(fakeDisplay: Mock) -> EventInjector:
    """Build an injector over a display manager that returns a fake display.

    Args:
        fakeDisplay: Display the manager hands out.

    Returns:
        The injector under test.
    """
    displayManager = Mock(spec=DisplayManager)
    displayManager.display_get.return_value = fakeDisplay
    return EventInjector(displayManager)


@pytest.fixture(name="fakeCalls")
def _fakeInput_record(monkeypatch: pytest.MonkeyPatch) -> list[_FakeInputCall]:
    """Replace ``xtest.fake_input`` with a recorder.

    Args:
        monkeypatch: pytest's patching fixture.

    Returns:
        The list that each injected event is appended to.
    """
    fakeCalls: list[_FakeInputCall] = []

    def _fake_input(display: object, eventType: int, detail: int) -> None:
        """Record one fake input request instead of sending it.

        Args:
            display: Display the event was sent to.
            eventType: X11 event type code.
            detail: Keycode or button of the event.
        """
        fakeCalls.append(_FakeInputCall(display, eventType, detail))

    monkeypatch.setattr("tx2tx.x11.injector.xtest.fake_input", _fake_input)
    return fakeCalls


class TestEventInjectorFocus:
    """Tests for pointer-window focus behavior during key injection.

    Example:
        pytest tests/unit/test_x11_injector.py -k TestEventInjectorFocus
    """

    def test_key_event_focuses_pointer_child_window(self, fakeCalls: list[_FakeInputCall]) -> None:
        """Key injection should focus the pointer child window first."""
        childWindow = _fakeWindow_create()
        fakeDisplay = _fakeDisplay_create(childWindow=childWindow)
        injector = _injector_create(fakeDisplay)

        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=12, keysym=0x0061)
        injector.keyEvent_inject(keyEvent)

        assert childWindow.set_input_focus.call_count == 1
        assert len(fakeCalls) == 1
        assert fakeCalls[0].detail == MAPPED_KEYCODE
        assert fakeDisplay.sync.call_count == 1

    def test_key_event_without_pointer_child_still_injects(
        self, fakeCalls: list[_FakeInputCall]
    ) -> None:
        """Key injection should continue when pointer has no child window."""
        fakeDisplay = _fakeDisplay_create(childWindow=NO_CHILD_WINDOW)
        injector = _injector_create(fakeDisplay)

        keyEvent = KeyEvent(eventType=EventType.KEY_RELEASE, keycode=44, keysym=None)
        injector.keyEvent_inject(keyEvent)

        assert len(fakeCalls) == 1
        assert fakeCalls[0].detail == 44
        assert fakeDisplay.sync.call_count == 1

    def test_key_event_focuses_deepest_pointer_window(
        self, fakeCalls: list[_FakeInputCall]
    ) -> None:
        """Key injection should focus the deepest window under pointer."""
        leafWindow = _fakeWindow_create(childWindow=NO_CHILD_WINDOW)
        frameWindow = _fakeWindow_create(childWindow=leafWindow)
        fakeDisplay = _fakeDisplay_create(childWindow=frameWindow)
        injector = _injector_create(fakeDisplay)

        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=24, keysym=None)
        injector.keyEvent_inject(keyEvent)

        assert frameWindow.set_input_focus.call_count == 0
        assert leafWindow.set_input_focus.call_count == 1
        assert len(fakeCalls) == 1

    def test_key_event_prefers_existing_focus_window(self, fakeCalls: list[_FakeInputCall]) -> None:
        """Key injection should prefer existing focus over pointer child."""
        childWindow = _fakeWindow_create()
        fakeDisplay = _fakeDisplay_create(childWindow=childWindow)
        injector = _injector_create(fakeDisplay)

        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=24, keysym=None)
        injector.keyEvent_inject(keyEvent)

        assert childWindow.set_input_focus.call_count == 1
        assert len(fakeCalls) == 1

    def test_key_event_with_alt_modifier_does_not_force_refocus(
        self, fakeCalls: list[_FakeInputCall]
    ) -> None:
        """Modified key events should not reassign focus before injection."""
        childWindow = _fakeWindow_create()
        fakeDisplay = _fakeDisplay_create(childWindow=childWindow)
        injector = _injector_create(fakeDisplay)

        keyEvent = KeyEvent(
            eventType=EventType.KEY_PRESS, keycode=9, keysym=None, state=ALT_MODIFIER_MASK
        )
        injector.keyEvent_inject(keyEvent)

        assert childWindow.set_input_focus.call_count == 0
        assert len(fakeCalls) == 1
