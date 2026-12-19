"""Mac virtual key codes and modifier flags, expressed as X11 values.

tx2tx carries keys on the wire as an X11 keycode, an X11 keysym and an X11
modifier mask. A Mac reports a virtual key code that names a physical key,
and a flags word. This module holds the tables that turn one into the other.
It imports nothing from Quartz, so it can be read and tested on any machine.

Key components:
    - KeyMapping: the X11 keycode and keysym of one Mac key.
    - keyMapping_get: look up a Mac virtual key code.
    - x11ModifierMask_get: Mac event flags to an X11 modifier mask.
    - modifierPressed_check: whether a flags-changed event is a press.
    - MAC_KEYCODE_CAPS_LOCK: the one modifier that reports as a toggle.

Typical usage:
    mapping = keyMapping_get(0x00)            # the A key
    mask = x11ModifierMask_get(event_flags)   # Control held -> 0x4

Dependencies:
    python-xlib, for keysym names only; no X server is contacted. Virtual key
    codes are the ``kVK_*`` constants of Carbon's ``HIToolbox/Events.h``. X11
    keycodes are Linux evdev codes plus 8, which is what X servers on Linux
    and Android use. The keysym is the unshifted symbol of the key on a US
    ANSI layout; keys that exist only on ISO or JIS keyboards are not mapped.
"""

from __future__ import annotations

from dataclasses import dataclass

from Xlib import XK

# X servers number keys as the kernel's evdev code plus this offset.
X11_KEYCODE_OFFSET: int = 8

# X11 core modifier bits (X.h).
X11_SHIFT_MASK: int = 0x01
X11_LOCK_MASK: int = 0x02
X11_CONTROL_MASK: int = 0x04
X11_MOD1_MASK: int = 0x08  # Alt
X11_MOD4_MASK: int = 0x40  # Super

# CGEventFlags bits (CGEventTypes.h).
MAC_FLAG_ALPHA_SHIFT: int = 0x00010000
MAC_FLAG_SHIFT: int = 0x00020000
MAC_FLAG_CONTROL: int = 0x00040000
MAC_FLAG_ALTERNATE: int = 0x00080000
MAC_FLAG_COMMAND: int = 0x00100000

MAC_KEYCODE_CAPS_LOCK: int = 0x39

_FLAG_TO_X11_MASK: tuple[tuple[int, int], ...] = (
    (MAC_FLAG_SHIFT, X11_SHIFT_MASK),
    (MAC_FLAG_ALPHA_SHIFT, X11_LOCK_MASK),
    (MAC_FLAG_CONTROL, X11_CONTROL_MASK),
    (MAC_FLAG_ALTERNATE, X11_MOD1_MASK),
    (MAC_FLAG_COMMAND, X11_MOD4_MASK),
)

# Per-key bits in the low word of the flags (NX_DEVICE*KEYMASK in IOKit's
# hidsystem/IOLLEvent.h), by Mac virtual key code. They tell a left key from
# its right twin, which the flags above cannot.
_MODIFIER_DEVICE_BITS: dict[int, int] = {
    0x3B: 0x0001,  # left control
    0x38: 0x0002,  # left shift
    0x3C: 0x0004,  # right shift
    0x37: 0x0008,  # left command
    0x36: 0x0010,  # right command
    0x3A: 0x0020,  # left option
    0x3D: 0x0040,  # right option
    0x3E: 0x2000,  # right control
}

# (Mac virtual key code, Linux evdev key code, X11 keysym name).
_KEY_ROWS: tuple[tuple[int, int, str], ...] = (
    # Letters.
    (0x00, 30, "a"),
    (0x0B, 48, "b"),
    (0x08, 46, "c"),
    (0x02, 32, "d"),
    (0x0E, 18, "e"),
    (0x03, 33, "f"),
    (0x05, 34, "g"),
    (0x04, 35, "h"),
    (0x22, 23, "i"),
    (0x26, 36, "j"),
    (0x28, 37, "k"),
    (0x25, 38, "l"),
    (0x2E, 50, "m"),
    (0x2D, 49, "n"),
    (0x1F, 24, "o"),
    (0x23, 25, "p"),
    (0x0C, 16, "q"),
    (0x0F, 19, "r"),
    (0x01, 31, "s"),
    (0x11, 20, "t"),
    (0x20, 22, "u"),
    (0x09, 47, "v"),
    (0x0D, 17, "w"),
    (0x07, 45, "x"),
    (0x10, 21, "y"),
    (0x06, 44, "z"),
    # Digit row.
    (0x12, 2, "1"),
    (0x13, 3, "2"),
    (0x14, 4, "3"),
    (0x15, 5, "4"),
    (0x17, 6, "5"),
    (0x16, 7, "6"),
    (0x1A, 8, "7"),
    (0x1C, 9, "8"),
    (0x19, 10, "9"),
    (0x1D, 11, "0"),
    (0x1B, 12, "minus"),
    (0x18, 13, "equal"),
    # Punctuation.
    (0x21, 26, "bracketleft"),
    (0x1E, 27, "bracketright"),
    (0x2A, 43, "backslash"),
    (0x29, 39, "semicolon"),
    (0x27, 40, "apostrophe"),
    (0x32, 41, "grave"),
    (0x2B, 51, "comma"),
    (0x2F, 52, "period"),
    (0x2C, 53, "slash"),
    # Editing and whitespace.
    (0x24, 28, "Return"),
    (0x30, 15, "Tab"),
    (0x31, 57, "space"),
    (0x33, 14, "BackSpace"),
    (0x35, 1, "Escape"),
    (0x75, 111, "Delete"),
    (0x72, 110, "Insert"),  # the Insert key of a PC keyboard reports as Help
    (0x6E, 127, "Menu"),
    # Navigation.
    (0x73, 102, "Home"),
    (0x77, 107, "End"),
    (0x74, 104, "Prior"),
    (0x79, 109, "Next"),
    (0x7B, 105, "Left"),
    (0x7C, 106, "Right"),
    (0x7D, 108, "Down"),
    (0x7E, 103, "Up"),
    # Modifiers. Command is Super and Option is Alt, as the keys sit.
    (0x38, 42, "Shift_L"),
    (0x3C, 54, "Shift_R"),
    (0x3B, 29, "Control_L"),
    (0x3E, 97, "Control_R"),
    (0x3A, 56, "Alt_L"),
    (0x3D, 100, "Alt_R"),
    (0x37, 125, "Super_L"),
    (0x36, 126, "Super_R"),
    (MAC_KEYCODE_CAPS_LOCK, 58, "Caps_Lock"),
    # Function keys.
    (0x7A, 59, "F1"),
    (0x78, 60, "F2"),
    (0x63, 61, "F3"),
    (0x76, 62, "F4"),
    (0x60, 63, "F5"),
    (0x61, 64, "F6"),
    (0x62, 65, "F7"),
    (0x64, 66, "F8"),
    (0x65, 67, "F9"),
    (0x6D, 68, "F10"),
    (0x67, 87, "F11"),
    (0x6F, 88, "F12"),
    (0x69, 183, "F13"),
    (0x6B, 184, "F14"),
    (0x71, 185, "F15"),
    (0x6A, 186, "F16"),
    (0x40, 187, "F17"),
    (0x4F, 188, "F18"),
    (0x50, 189, "F19"),
    (0x5A, 190, "F20"),
    # Keypad. Clear sits where a PC keyboard has Num Lock.
    (0x47, 69, "Clear"),
    (0x51, 117, "KP_Equal"),
    (0x4B, 98, "KP_Divide"),
    (0x43, 55, "KP_Multiply"),
    (0x4E, 74, "KP_Subtract"),
    (0x45, 78, "KP_Add"),
    (0x4C, 96, "KP_Enter"),
    (0x41, 83, "KP_Decimal"),
    (0x52, 82, "KP_0"),
    (0x53, 79, "KP_1"),
    (0x54, 80, "KP_2"),
    (0x55, 81, "KP_3"),
    (0x56, 75, "KP_4"),
    (0x57, 76, "KP_5"),
    (0x58, 77, "KP_6"),
    (0x59, 71, "KP_7"),
    (0x5B, 72, "KP_8"),
    (0x5C, 73, "KP_9"),
)


@dataclass(frozen=True)
class KeyMapping:
    """The X11 identity of one Mac key.

    Attributes:
        x11Keycode: Keycode of the same physical key on an evdev X server.
        keysym: Unshifted X11 keysym of the key on a US layout.

    Example:
        >>> KeyMapping(x11Keycode=38, keysym=0x61).keysym
        97
    """

    x11Keycode: int
    keysym: int


def _keyMappings_build() -> dict[int, KeyMapping]:
    """Resolve the key rows into mappings indexed by Mac virtual key code.

    Returns:
        One mapping per row of ``_KEY_ROWS``.
    """
    mappings: dict[int, KeyMapping] = {}
    for macKeycode, evdevCode, keysymName in _KEY_ROWS:
        mappings[macKeycode] = KeyMapping(
            x11Keycode=evdevCode + X11_KEYCODE_OFFSET,
            keysym=XK.string_to_keysym(keysymName),
        )
    return mappings


_KEY_MAPPINGS: dict[int, KeyMapping] = _keyMappings_build()


def keyMapping_get(macKeycode: int) -> KeyMapping | None:
    """Look up the X11 keycode and keysym of a Mac key.

    Args:
        macKeycode: Mac virtual key code, a ``kVK_*`` value.

    Returns:
        The mapping, or None for a key this table does not cover.

    Example:
        >>> keyMapping_get(0x00)
        KeyMapping(x11Keycode=38, keysym=97)
        >>> keyMapping_get(0x0A) is None
        True
    """
    return _KEY_MAPPINGS.get(macKeycode)


def macKeycodes_list() -> list[int]:
    """List every Mac virtual key code the table covers.

    Returns:
        The key codes, in ascending order.

    Example:
        >>> macKeycodes_list()[:3]
        [0, 1, 2]
    """
    return sorted(_KEY_MAPPINGS)


def x11ModifierMask_get(flags: int) -> int:
    """Convert Mac event flags to an X11 modifier mask.

    Args:
        flags: ``CGEventFlags`` of an event.

    Returns:
        The X11 mask: Shift, Lock, Control, Mod1 for Option and Mod4 for
        Command.

    Example:
        >>> hex(x11ModifierMask_get(MAC_FLAG_CONTROL | MAC_FLAG_SHIFT))
        '0x5'
    """
    mask: int = 0
    for macFlag, x11Mask in _FLAG_TO_X11_MASK:
        if flags & macFlag:
            mask |= x11Mask
    return mask


def modifierPressed_check(macKeycode: int, flags: int) -> bool | None:
    """Tell whether a flags-changed event is a modifier press or a release.

    A Mac reports modifier keys as a change of flags, not as key down and key
    up. The flags carry one bit per physical modifier key; the key is down
    exactly when its bit is set.

    Args:
        macKeycode: Mac virtual key code of the modifier that changed.
        flags: ``CGEventFlags`` of the flags-changed event.

    Returns:
        True for a press, False for a release, and None if the key is not a
        modifier with a per-key bit (Caps Lock and Fn are not).

    Example:
        >>> modifierPressed_check(0x38, 0x00020102)
        True
        >>> modifierPressed_check(0x38, 0x00000100)
        False
        >>> modifierPressed_check(MAC_KEYCODE_CAPS_LOCK, 0x00010100) is None
        True
    """
    deviceBit: int | None = _MODIFIER_DEVICE_BITS.get(macKeycode)
    if deviceBit is None:
        return None
    return bool(flags & deviceBit)
