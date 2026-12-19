"""Translate Linux evdev key codes to X11 keysyms.

The Wayland helper reports keys as evdev key codes, while the tx2tx protocol
prefers X11 keysyms, which survive a difference in keyboard layout between the
two machines. This module derives a keysym from the evdev key name
(``KEY_ENTER`` gives ``Return``, ``KEY_A`` gives ``a``). Only unshifted
letters, digits, function keys and the named keys in
``_SPECIAL_KEYSYM_BY_BASE`` are covered.

Key components:
    - keysymNameFromKeyBase_get: evdev key name, less its ``KEY_`` prefix, to
      X11 keysym name.
    - keynameMapping_build: evdev's ``(code, names)`` pairs to a
      keycode-to-name table.
    - keysymMapping_build: keycode-to-name table to keycode-to-keysym table.
    - keysymFromEvdevKeycode_get: evdev key code to X11 keysym, using tables
      built on first use.
    - evdevKeycodeFromKeysym_get: the reverse, for injection.

Typical usage:
    keysym = keysymFromEvdevKeycode_get(linuxKeycode)
    if keysym is None:
        ...  # fall back to the raw keycode

Dependencies:
    python-evdev (``evdev.ecodes``) and python-xlib (``Xlib.XK``), both
    imported on first use; if either is missing every lookup returns None.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Protocol

_KEY_NAME_PREFIX: str = "KEY_"
_FUNCTION_KEY_PREFIX: str = "F"
# X11's NoSymbol: what Xlib returns for a keysym name it does not know.
_NO_SYMBOL: int = 0

_keycodeToKeysym: dict[int, int] | None = None
_keysymToKeycode: dict[int, int] | None = None

_SPECIAL_KEYSYM_BY_BASE: dict[str, str] = {
    "ENTER": "Return",
    "ESC": "Escape",
    "SPACE": "space",
    "TAB": "Tab",
    "BACKSPACE": "BackSpace",
    "MINUS": "minus",
    "EQUAL": "equal",
    "LEFTBRACE": "bracketleft",
    "RIGHTBRACE": "bracketright",
    "SEMICOLON": "semicolon",
    "APOSTROPHE": "apostrophe",
    "GRAVE": "grave",
    "BACKSLASH": "backslash",
    "COMMA": "comma",
    "DOT": "period",
    "SLASH": "slash",
    "LEFTSHIFT": "Shift_L",
    "RIGHTSHIFT": "Shift_R",
    "LEFTCTRL": "Control_L",
    "RIGHTCTRL": "Control_R",
    "LEFTALT": "Alt_L",
    "RIGHTALT": "Alt_R",
    "LEFTMETA": "Super_L",
    "RIGHTMETA": "Super_R",
    "CAPSLOCK": "Caps_Lock",
    "DELETE": "Delete",
    "INSERT": "Insert",
    "HOME": "Home",
    "END": "End",
    "PAGEUP": "Page_Up",
    "PAGEDOWN": "Page_Down",
    "UP": "Up",
    "DOWN": "Down",
    "LEFT": "Left",
    "RIGHT": "Right",
    "PRINT": "Print",
    "PAUSE": "Pause",
}


class KeysymResolver(Protocol):
    """Anything that resolves an X11 keysym name, as the ``Xlib.XK`` module does.

    Attributes:
        string_to_keysym: Maps a keysym name such as ``"Return"`` to its
            keysym, or to 0 when the name is unknown. The spelling is Xlib's.

    Example:
        >>> from types import SimpleNamespace
        >>> resolver: KeysymResolver = SimpleNamespace(string_to_keysym=lambda name: 0)
        >>> resolver.string_to_keysym("Return")
        0
    """

    string_to_keysym: Callable[[str], int]


def keysymNameFromKeyBase_get(base: str) -> str | None:
    """Map an evdev key name, without its ``KEY_`` prefix, to an X11 keysym name.

    Args:
        base: Key name without the ``KEY_`` prefix, such as ``"ENTER"``.

    Returns:
        The X11 keysym name: the table entry for a named key, the lowercase
        letter for a single letter, and the name itself for a number or a
        function key. None for any other key.

    Example:
        >>> keysymNameFromKeyBase_get("ENTER")
        'Return'
        >>> keysymNameFromKeyBase_get("A")
        'a'
        >>> keysymNameFromKeyBase_get("7"), keysymNameFromKeyBase_get("F5")
        ('7', 'F5')
        >>> keysymNameFromKeyBase_get("VOLUMEUP") is None
        True
    """
    if base in _SPECIAL_KEYSYM_BY_BASE:
        return _SPECIAL_KEYSYM_BY_BASE[base]
    if len(base) == 1 and base.isalpha():
        return base.lower()
    if base.isdigit():
        return base
    if base.startswith(_FUNCTION_KEY_PREFIX) and base[1:].isdigit():
        return base
    return None


def _mappingTables_init() -> bool:
    """Build the keycode tables on first use.

    Returns:
        True when the tables are available; False when evdev or Xlib cannot
        be imported, in which case nothing is cached and the next call tries
        again.
    """
    try:
        from evdev import ecodes
        from Xlib import XK
    except Exception:
        return False

    global _keycodeToKeysym, _keysymToKeycode
    if _keycodeToKeysym is not None and _keysymToKeycode is not None:
        return True

    keysymMapping: dict[int, int] = keysymMapping_build(
        keynameMapping_build(ecodes.KEY.items()), XK
    )
    reverseMapping: dict[int, int] = {}
    for code in sorted(keysymMapping):
        reverseMapping.setdefault(keysymMapping[code], code)

    _keycodeToKeysym = keysymMapping
    _keysymToKeycode = reverseMapping
    return True


def keynameMapping_build(keyItems: Iterable[tuple[object, object]]) -> dict[int, str]:
    """Build a keycode-to-name table from evdev's ``(code, names)`` pairs.

    ``evdev.ecodes.KEY`` maps each key code to its name, or to a list of
    names when several share the code.

    Args:
        keyItems: Pairs of an integer key code and either one name or a list
            or tuple of names, as ``evdev.ecodes.KEY.items()`` yields them.

    Returns:
        A table from keycode to one ``KEY_*`` name: of several names, the
        first that has a keysym, or else the first. A pair is skipped unless
        its code is an integer and it has a name starting with ``KEY_``.

    Example:
        >>> keynameMapping_build([(30, "KEY_A"), (113, ["KEY_MIN_INTERESTING", "KEY_MUTE"])])
        {30: 'KEY_A', 113: 'KEY_MIN_INTERESTING'}
        >>> keynameMapping_build([(28, ["KEY_ALIAS", "KEY_ENTER"]), (272, "BTN_LEFT")])
        {28: 'KEY_ENTER'}
        >>> keynameMapping_build([("KEY_A", 30)])
        {}
    """
    keynameMapping: dict[int, str] = {}
    for code, names in keyItems:
        if not isinstance(code, int) or isinstance(code, bool):
            continue
        candidates: list[object] = list(names) if isinstance(names, (list, tuple)) else [names]
        keyNames: list[str] = [
            name
            for name in candidates
            if isinstance(name, str) and name.startswith(_KEY_NAME_PREFIX)
        ]
        if not keyNames:
            continue
        keynameMapping[code] = next(
            (
                name
                for name in keyNames
                if keysymNameFromKeyBase_get(name[len(_KEY_NAME_PREFIX) :]) is not None
            ),
            keyNames[0],
        )
    return keynameMapping


def keysymMapping_build(keynameMapping: dict[int, str], xkModule: KeysymResolver) -> dict[int, int]:
    """Build a keycode-to-keysym table from a keycode-to-name table.

    Args:
        keynameMapping: Table from evdev keycode to ``KEY_*`` name.
        xkModule: The imported ``Xlib.XK`` module, or anything else with its
            ``string_to_keysym``.

    Returns:
        A table from keycode to X11 keysym, holding only the keys that have a
        keysym name the resolver knows.

    Example:
        >>> from types import SimpleNamespace
        >>> resolver = SimpleNamespace(string_to_keysym={"a": 97, "Return": 65293}.get)
        >>> keysymMapping_build({30: "KEY_A", 28: "KEY_ENTER", 113: "KEY_MUTE"}, resolver)
        {30: 97, 28: 65293}
    """
    keysymMapping: dict[int, int] = {}
    for code, keyName in keynameMapping.items():
        base: str = keyName[len(_KEY_NAME_PREFIX) :]
        keysymName: str | None = keysymNameFromKeyBase_get(base)
        if keysymName is None:
            continue
        keysym: int | None = xkModule.string_to_keysym(keysymName)
        if keysym is not None and keysym != _NO_SYMBOL:
            keysymMapping[code] = keysym
    return keysymMapping


def keysymFromEvdevKeycode_get(keycode: int) -> int | None:
    """Resolve the X11 keysym for an evdev keycode.

    Args:
        keycode: Linux evdev key code.

    Returns:
        The X11 keysym, or None when the tables are unavailable or hold no
        keysym for the keycode.

    Example:
        >>> keysymFromEvdevKeycode_get(-1) is None
        True
    """
    if not _mappingTables_init():
        return None
    assert _keycodeToKeysym is not None
    return _keycodeToKeysym.get(keycode)


def evdevKeycodeFromKeysym_get(keysym: int) -> int | None:
    """Resolve the evdev keycode of the key that carries an X11 keysym.

    Args:
        keysym: X11 keysym, as a key event carries it: the unshifted symbol
            of the key.

    Returns:
        The lowest evdev key code whose key has that keysym, or None when the
        tables are unavailable or no key has it.

    Example:
        >>> evdevKeycodeFromKeysym_get(-1) is None
        True
    """
    if not _mappingTables_init():
        return None
    assert _keysymToKeycode is not None
    return _keysymToKeycode.get(keysym)
