"""Wayland evdev-to-keysym mapping helpers."""

from __future__ import annotations

_KEYCODE_TO_KEYNAME: dict[int, str] | None = None
_KEYCODE_TO_KEYSYM: dict[int, int] | None = None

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


def keysymNameFromKeyBase_get(base: str) -> str | None:
    """Map an evdev KEY_* base token to an X11 keysym name.

    Args:
        base: Key name without KEY_ prefix.

    Returns:
        X11 keysym name or None when unsupported.
    """
    if base in _SPECIAL_KEYSYM_BY_BASE:
        return _SPECIAL_KEYSYM_BY_BASE[base]
    if len(base) == 1 and base.isalpha():
        return base.lower()
    if base.isdigit():
        return base
    if base.startswith("F") and base[1:].isdigit():
        return base
    return None


def _mappingTables_init() -> bool:
    """Initialize evdev->keysym caches lazily.

    Returns:
        True when mapping tables are available.
    """
    try:
        from evdev import ecodes
        from Xlib import XK
    except Exception:
        return False

    global _KEYCODE_TO_KEYNAME, _KEYCODE_TO_KEYSYM
    if _KEYCODE_TO_KEYSYM is not None and _KEYCODE_TO_KEYNAME is not None:
        return True

    keynameMapping: dict[int, str] = keynameMapping_build(ecodes.KEY.items())
    keysymMapping: dict[int, int] = keysymMapping_build(keynameMapping, XK)

    _KEYCODE_TO_KEYNAME = keynameMapping
    _KEYCODE_TO_KEYSYM = keysymMapping
    return True


def keynameMapping_build(keyItems) -> dict[int, str]:
    """Build mapping from evdev keycode to key name.

    Args:
        keyItems: Iterable of `(name, value)` tuples from evdev `ecodes.KEY`.

    Returns:
        Keycode-to-name map.
    """
    keynameMapping: dict[int, str] = {}
    for name, value in keyItems:
        if not isinstance(name, str) or not name.startswith("KEY_"):
            continue
        if isinstance(value, int):
            keynameMapping.setdefault(value, name)
            continue
        if isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, int):
                    keynameMapping.setdefault(item, name)
    return keynameMapping


def keysymMapping_build(keynameMapping: dict[int, str], xkModule) -> dict[int, int]:
    """Build mapping from evdev keycode to X11 keysym integer.

    Args:
        keynameMapping: Keycode-to-name map.
        xkModule: Imported `Xlib.XK` module.

    Returns:
        Keycode-to-keysym map.
    """
    keysymMapping: dict[int, int] = {}
    for code, keyName in keynameMapping.items():
        base: str = keyName[4:]
        keysymName: str | None = keysymNameFromKeyBase_get(base)
        if keysymName is None:
            continue
        keysym: int = xkModule.string_to_keysym(keysymName)
        if keysym != 0:
            keysymMapping[code] = keysym
    return keysymMapping


def keysymFromEvdevKeycode_get(keycode: int) -> int | None:
    """Resolve X11 keysym from evdev keycode.

    Args:
        keycode: evdev keycode.

    Returns:
        X11 keysym integer or None.
    """
    initializedOk: bool = _mappingTables_init()
    if not initializedOk:
        return None

    from Xlib import XK

    assert _KEYCODE_TO_KEYSYM is not None
    assert _KEYCODE_TO_KEYNAME is not None
    keysym: int | None = _KEYCODE_TO_KEYSYM.get(keycode)
    if keysym is not None:
        return keysym

    keyName: str | None = _KEYCODE_TO_KEYNAME.get(keycode)
    if keyName is None or not keyName.startswith("KEY_"):
        return None

    base: str = keyName[4:]
    keysymName = keysymNameFromKeyBase_get(base)
    if keysymName is None:
        return None
    fallbackKeysym: int = XK.string_to_keysym(keysymName)
    if fallbackKeysym == 0:
        return None
    return fallbackKeysym
