"""Unit tests for the Mac key table and tap-event translation."""

from __future__ import annotations

from Xlib import XK

from tx2tx.common.types import EventType, KeyEvent, MouseEvent, Position
from tx2tx.macos.events import (
    SCROLL_CLICKS_MAX,
    SCROLL_POINTS_PER_CLICK,
    X11_BUTTON_WHEEL_DOWN,
    X11_BUTTON_WHEEL_LEFT,
    X11_BUTTON_WHEEL_UP,
    TapEvent,
    TapEventKind,
    TapEventTranslator,
)
from tx2tx.macos.keymap import (
    MAC_FLAG_ALPHA_SHIFT,
    MAC_FLAG_ALTERNATE,
    MAC_FLAG_COMMAND,
    MAC_FLAG_CONTROL,
    MAC_FLAG_SHIFT,
    MAC_KEYCODE_CAPS_LOCK,
    X11_CONTROL_MASK,
    X11_LOCK_MASK,
    X11_MOD1_MASK,
    X11_MOD4_MASK,
    X11_SHIFT_MASK,
    keyMapping_get,
    macKeycodes_list,
    modifierPressed_check,
    x11ModifierMask_get,
)

MAC_KEYCODE_A: int = 0x00
MAC_KEYCODE_SLASH: int = 0x2C
MAC_KEYCODE_SHIFT_LEFT: int = 0x38
MAC_KEYCODE_SHIFT_RIGHT: int = 0x3C
MAC_KEYCODE_FN: int = 0x3F
MAC_KEYCODE_ISO_SECTION: int = 0x0A
DEVICE_BIT_SHIFT_LEFT: int = 0x0002
DEVICE_BIT_SHIFT_RIGHT: int = 0x0004
X11_KEYCODE_A: int = 38
X11_KEYCODE_SLASH: int = 61


class TestKeymap:
    """The Mac key table and modifier conversion.

    Example:
        pytest tests/unit/test_macos_events.py::TestKeymap
    """

    def test_everyKeyHasAKeysym(self) -> None:
        """No row names a keysym python-xlib does not know."""
        for macKeycode in macKeycodes_list():
            mapping = keyMapping_get(macKeycode)
            assert mapping is not None
            assert mapping.keysym != XK.NoSymbol, hex(macKeycode)

    def test_x11KeycodesAndKeysymsAreUnique(self) -> None:
        """No two Mac keys claim the same X11 keycode or keysym."""
        mappings = [keyMapping_get(macKeycode) for macKeycode in macKeycodes_list()]
        keycodes = [mapping.x11Keycode for mapping in mappings if mapping is not None]
        keysyms = [mapping.keysym for mapping in mappings if mapping is not None]
        assert len(set(keycodes)) == len(keycodes)
        assert len(set(keysyms)) == len(keysyms)

    def test_knownKeys(self) -> None:
        """A letter and the jump-hotkey prefix key map to their evdev positions."""
        letter = keyMapping_get(MAC_KEYCODE_A)
        slash = keyMapping_get(MAC_KEYCODE_SLASH)
        assert letter is not None and slash is not None
        assert (letter.x11Keycode, letter.keysym) == (X11_KEYCODE_A, XK.XK_a)
        assert (slash.x11Keycode, slash.keysym) == (X11_KEYCODE_SLASH, XK.XK_slash)

    def test_unmappedKey(self) -> None:
        """A key outside the US ANSI table has no mapping."""
        assert keyMapping_get(MAC_KEYCODE_ISO_SECTION) is None

    def test_modifierMask(self) -> None:
        """Each Mac modifier flag becomes its X11 mask bit."""
        assert x11ModifierMask_get(0) == 0
        assert x11ModifierMask_get(MAC_FLAG_SHIFT) == X11_SHIFT_MASK
        assert x11ModifierMask_get(MAC_FLAG_ALPHA_SHIFT) == X11_LOCK_MASK
        assert x11ModifierMask_get(MAC_FLAG_CONTROL) == X11_CONTROL_MASK
        assert x11ModifierMask_get(MAC_FLAG_ALTERNATE) == X11_MOD1_MASK
        assert x11ModifierMask_get(MAC_FLAG_COMMAND) == X11_MOD4_MASK

    def test_modifierPressedUsesTheKeysOwnBit(self) -> None:
        """Releasing one Shift while the other is held reads as a release."""
        flags: int = MAC_FLAG_SHIFT | DEVICE_BIT_SHIFT_RIGHT
        assert modifierPressed_check(MAC_KEYCODE_SHIFT_RIGHT, flags) is True
        assert modifierPressed_check(MAC_KEYCODE_SHIFT_LEFT, flags) is False
        assert modifierPressed_check(MAC_KEYCODE_FN, flags) is None


class TestTapEventTranslator:
    """Translation of tap events into forwarded input events.

    Example:
        pytest tests/unit/test_macos_events.py::TestTapEventTranslator
    """

    def test_keyDownAndUp(self) -> None:
        """A key becomes a press and a release with keycode, keysym and state."""
        translator = TapEventTranslator()
        down = translator.tapEvent_translate(
            TapEvent(kind=TapEventKind.KEY_DOWN, keycode=MAC_KEYCODE_A, flags=MAC_FLAG_CONTROL)
        )
        up = translator.tapEvent_translate(
            TapEvent(kind=TapEventKind.KEY_UP, keycode=MAC_KEYCODE_A)
        )
        assert down == [
            KeyEvent(
                eventType=EventType.KEY_PRESS,
                keycode=X11_KEYCODE_A,
                keysym=XK.XK_a,
                state=X11_CONTROL_MASK,
            )
        ]
        assert up == [
            KeyEvent(
                eventType=EventType.KEY_RELEASE, keycode=X11_KEYCODE_A, keysym=XK.XK_a, state=0
            )
        ]

    def test_autorepeatIsDropped(self) -> None:
        """A held key's repeats are not forwarded; the client repeats itself."""
        translator = TapEventTranslator()
        repeat = TapEvent(kind=TapEventKind.KEY_DOWN, keycode=MAC_KEYCODE_A, autorepeat=True)
        assert translator.tapEvent_translate(repeat) == []

    def test_unmappedKeyIsDropped(self) -> None:
        """A key without a mapping produces nothing."""
        translator = TapEventTranslator()
        event = TapEvent(kind=TapEventKind.KEY_DOWN, keycode=MAC_KEYCODE_ISO_SECTION)
        assert translator.tapEvent_translate(event) == []

    def test_modifierPressAndRelease(self) -> None:
        """A flags change becomes a modifier press, then a release."""
        translator = TapEventTranslator()
        pressed = translator.tapEvent_translate(
            TapEvent(
                kind=TapEventKind.FLAGS_CHANGED,
                keycode=MAC_KEYCODE_SHIFT_LEFT,
                flags=MAC_FLAG_SHIFT | DEVICE_BIT_SHIFT_LEFT,
            )
        )
        released = translator.tapEvent_translate(
            TapEvent(kind=TapEventKind.FLAGS_CHANGED, keycode=MAC_KEYCODE_SHIFT_LEFT, flags=0)
        )
        assert [(e.eventType, e.keysym, e.state) for e in pressed if isinstance(e, KeyEvent)] == [
            (EventType.KEY_PRESS, XK.XK_Shift_L, 0)
        ]
        assert [(e.eventType, e.keysym, e.state) for e in released if isinstance(e, KeyEvent)] == [
            (EventType.KEY_RELEASE, XK.XK_Shift_L, X11_SHIFT_MASK)
        ]
        assert translator.modifierState_get() == 0

    def test_capsLockIsATap(self) -> None:
        """Caps Lock, which reports only a toggle, becomes press then release."""
        translator = TapEventTranslator()
        events = translator.tapEvent_translate(
            TapEvent(
                kind=TapEventKind.FLAGS_CHANGED,
                keycode=MAC_KEYCODE_CAPS_LOCK,
                flags=MAC_FLAG_ALPHA_SHIFT,
            )
        )
        assert [e.eventType for e in events] == [EventType.KEY_PRESS, EventType.KEY_RELEASE]
        assert translator.modifierState_get() == X11_LOCK_MASK

    def test_fnProducesNothing(self) -> None:
        """Fn has no keysym and is not forwarded."""
        translator = TapEventTranslator()
        event = TapEvent(kind=TapEventKind.FLAGS_CHANGED, keycode=MAC_KEYCODE_FN)
        assert translator.tapEvent_translate(event) == []

    def test_buttonNumbers(self) -> None:
        """Quartz buttons 0, 1 and 2 are X11 buttons 1, 3 and 2."""
        translator = TapEventTranslator()
        position = Position(x=5, y=6)
        buttons = [
            translator.tapEvent_translate(
                TapEvent(kind=TapEventKind.BUTTON_DOWN, buttonNumber=number, position=position)
            )
            for number in (0, 1, 2)
        ]
        assert buttons == [
            [MouseEvent(eventType=EventType.MOUSE_BUTTON_PRESS, position=position, button=x11)]
            for x11 in (1, 3, 2)
        ]

    def test_unknownButtonIsDropped(self) -> None:
        """A button with no X11 number produces nothing."""
        translator = TapEventTranslator()
        event = TapEvent(kind=TapEventKind.BUTTON_UP, buttonNumber=17)
        assert translator.tapEvent_translate(event) == []

    def test_motionProducesNothing(self) -> None:
        """Pointer motion is polled by the backend, not forwarded from the tap."""
        translator = TapEventTranslator()
        assert translator.tapEvent_translate(TapEvent(kind=TapEventKind.MOTION)) == []

    def test_wheelClicks(self) -> None:
        """Wheel clicks become press and release pairs of the wheel buttons."""
        translator = TapEventTranslator()
        events = translator.tapEvent_translate(
            TapEvent(kind=TapEventKind.SCROLL, scrollLinesY=-2, scrollLinesX=1)
        )
        assert [(e.eventType, e.button) for e in events if isinstance(e, MouseEvent)] == [
            (EventType.MOUSE_BUTTON_PRESS, X11_BUTTON_WHEEL_DOWN),
            (EventType.MOUSE_BUTTON_RELEASE, X11_BUTTON_WHEEL_DOWN),
            (EventType.MOUSE_BUTTON_PRESS, X11_BUTTON_WHEEL_DOWN),
            (EventType.MOUSE_BUTTON_RELEASE, X11_BUTTON_WHEEL_DOWN),
            (EventType.MOUSE_BUTTON_PRESS, X11_BUTTON_WHEEL_LEFT),
            (EventType.MOUSE_BUTTON_RELEASE, X11_BUTTON_WHEEL_LEFT),
        ]

    def test_wheelClicksAreCapped(self) -> None:
        """One event never produces more than the click limit."""
        translator = TapEventTranslator()
        events = translator.tapEvent_translate(
            TapEvent(kind=TapEventKind.SCROLL, scrollLinesY=SCROLL_CLICKS_MAX * 5)
        )
        assert len(events) == SCROLL_CLICKS_MAX * 2

    def test_trackpadScrollAccumulates(self) -> None:
        """Trackpad points add up across events until they make a click."""
        translator = TapEventTranslator()
        half = TapEvent(
            kind=TapEventKind.SCROLL,
            scrollContinuous=True,
            scrollPointsY=SCROLL_POINTS_PER_CLICK / 2,
        )
        assert translator.tapEvent_translate(half) == []
        events = translator.tapEvent_translate(half)
        assert [e.button for e in events if isinstance(e, MouseEvent)] == [
            X11_BUTTON_WHEEL_UP,
            X11_BUTTON_WHEEL_UP,
        ]
        assert translator.tapEvent_translate(half) == []
