"""Unit tests for Wayland key tables and key injection codes."""

from __future__ import annotations

import pytest

pytest.importorskip("evdev")

from evdev import ecodes
from Xlib import XK

from tx2tx.common.types import EventType, KeyEvent
from tx2tx.wayland.backend import evdevKeycode_resolve
from tx2tx.wayland.helper_daemon import UInputManager
from tx2tx.wayland.keysym_mapping import (
    evdevKeycodeFromKeysym_get,
    keysymFromEvdevKeycode_get,
)

X11_KEYCODE_OFFSET: int = 8
KEYSYM_UPPERCASE_A: int = 0x41


class TestKeysymTables:
    """The tables built from evdev's real code-to-name layout.

    Example:
        pytest tests/unit/test_wayland_keys.py::TestKeysymTables
    """

    def test_keycodeResolvesToKeysym(self) -> None:
        """Letters, named keys and modifiers each have a keysym."""
        assert keysymFromEvdevKeycode_get(ecodes.KEY_A) == XK.XK_a
        assert keysymFromEvdevKeycode_get(ecodes.KEY_ENTER) == XK.XK_Return
        assert keysymFromEvdevKeycode_get(ecodes.KEY_LEFTSHIFT) == XK.XK_Shift_L
        assert keysymFromEvdevKeycode_get(ecodes.KEY_SLASH) == XK.XK_slash

    def test_keyWithoutKeysym(self) -> None:
        """A key outside the covered set has no keysym."""
        assert keysymFromEvdevKeycode_get(ecodes.KEY_VOLUMEUP) is None

    def test_keysymResolvesToKeycode(self) -> None:
        """The reverse table finds the key that carries a keysym."""
        assert evdevKeycodeFromKeysym_get(XK.XK_a) == ecodes.KEY_A
        assert evdevKeycodeFromKeysym_get(XK.XK_Return) == ecodes.KEY_ENTER
        assert evdevKeycodeFromKeysym_get(KEYSYM_UPPERCASE_A) is None


class TestInjectionKeycode:
    """Conversion of a received key event to the code uinput takes.

    Example:
        pytest tests/unit/test_wayland_keys.py::TestInjectionKeycode
    """

    def test_keysymWins(self) -> None:
        """A known keysym decides the key whatever keycode came with it."""
        event = KeyEvent(eventType=EventType.KEY_PRESS, keycode=200, keysym=XK.XK_a)
        assert evdevKeycode_resolve(event) == ecodes.KEY_A

    def test_x11KeycodeIsShiftedDown(self) -> None:
        """Without a usable keysym the X11 keycode loses its offset of 8."""
        x11Keycode: int = ecodes.KEY_A + X11_KEYCODE_OFFSET
        plain = KeyEvent(eventType=EventType.KEY_PRESS, keycode=x11Keycode)
        shifted = KeyEvent(
            eventType=EventType.KEY_PRESS, keycode=x11Keycode, keysym=KEYSYM_UPPERCASE_A
        )
        assert evdevKeycode_resolve(plain) == ecodes.KEY_A
        assert evdevKeycode_resolve(shifted) == ecodes.KEY_A

    def test_keycodeBelowOffsetIsRefused(self) -> None:
        """A keycode that cannot be an X11 keycode yields no key."""
        event = KeyEvent(eventType=EventType.KEY_PRESS, keycode=X11_KEYCODE_OFFSET)
        assert evdevKeycode_resolve(event) is None


class TestVirtualKeyboardKeys:
    """The key codes the virtual keyboard is created with.

    Example:
        pytest tests/unit/test_wayland_keys.py::TestVirtualKeyboardKeys
    """

    def test_keyboardHasKeysAndNoButtons(self) -> None:
        """Every keyboard key is offered; pointer buttons are not."""
        manager: UInputManager = UInputManager.__new__(UInputManager)
        codes: list[int] = manager._keycodes_collect()
        assert ecodes.KEY_A in codes
        assert ecodes.KEY_ENTER in codes
        assert ecodes.BTN_LEFT not in codes
        assert ecodes.KEY_MAX not in codes
        assert codes == sorted(set(codes))
