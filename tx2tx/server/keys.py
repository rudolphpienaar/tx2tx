"""Key names, and the panic-key and jump-hotkey bindings parsed from config.

The configuration names keys the way a person would (``F12``, ``Ctrl+/``).
The server matches captured key events by X11 keysym, falling back to X11
keycodes for capture paths that report no keysym. This module owns the name
tables and turns the configured names into bindings ready for matching.

Key components:
    - KEY_NAME_TO_KEYSYM: key name to X11 keysym.
    - MODIFIER_MASKS: modifier name to X11 modifier-state bit.
    - PanicKeyBinding: keysyms and modifier mask that force a return to the
      local desktop.
    - JumpHotkeyRuntimeConfig: resolved prefix and action keys of the jump
      hotkey.
    - panicKeyConfig_parse: build the panic-key binding from config.
    - panicKey_check: test captured events against the panic-key binding.
    - jumpHotkeyConfig_parse: build the jump-hotkey binding from config.

Typical usage:
    panicKey = panicKeyConfig_parse(config)
    jumpHotkey = jumpHotkeyConfig_parse(config)
    if panicKey_check(events, panicKey, modifierState):
        ...

Dependencies:
    ``tx2tx.common``. Keysym values are those of ``X11/keysymdef.h``; keycodes
    are X11 keycodes of a standard PC keyboard (evdev code plus 8).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from tx2tx.common.config import Config, JumpHotkeyConfig, PanicKeyConfig
from tx2tx.common.types import EventType, KeyEvent, ScreenContext
from tx2tx.input.backend import InputEvent

logger: logging.Logger = logging.getLogger(__name__)

KEY_NAME_TO_KEYSYM: dict[str, int] = {
    "F1": 0xFFBE,
    "F2": 0xFFBF,
    "F3": 0xFFC0,
    "F4": 0xFFC1,
    "F5": 0xFFC2,
    "F6": 0xFFC3,
    "F7": 0xFFC4,
    "F8": 0xFFC5,
    "F9": 0xFFC6,
    "F10": 0xFFC7,
    "F11": 0xFFC8,
    "F12": 0xFFC9,
    "Scroll_Lock": 0xFF14,
    "Pause": 0xFF13,
    "Break": 0xFF13,
    "Escape": 0xFF1B,
    "Esc": 0xFF1B,
    "Print": 0xFF61,
    "Print_Screen": 0xFF61,
    "Insert": 0xFF63,
    "Delete": 0xFFFF,
    "Home": 0xFF50,
    "End": 0xFF57,
    "Page_Up": 0xFF55,
    "Page_Down": 0xFF56,
    "BackSpace": 0xFF08,
    "Tab": 0xFF09,
    "Return": 0xFF0D,
    "Enter": 0xFF0D,
    "space": 0x0020,
    "Space": 0x0020,
    "slash": 0x002F,
    "/": 0x002F,
    "0": 0x0030,
    "1": 0x0031,
    "2": 0x0032,
    "Left": 0xFF51,
    "Up": 0xFF52,
    "Right": 0xFF53,
    "Down": 0xFF54,
    "Shift_L": 0xFFE1,
    "Shift_R": 0xFFE2,
    "Control_L": 0xFFE3,
    "Control_R": 0xFFE4,
    "Alt_L": 0xFFE9,
    "Alt_R": 0xFFEA,
    "Super_L": 0xFFEB,
    "Super_R": 0xFFEC,
}

MODIFIER_MASKS: dict[str, int] = {
    "Shift": 0x1,
    "Lock": 0x2,
    "Ctrl": 0x4,
    "Control": 0x4,
    "Alt": 0x8,
    "Mod1": 0x8,
    "Mod2": 0x10,
    "Mod3": 0x20,
    "Mod4": 0x40,
    "Mod5": 0x80,
}

SCROLL_LOCK_KEYSYM: int = 0xFF14
PAUSE_KEYSYM: int = 0xFF13
# Ctrl+/ reaches some capture paths as the control character ^_ instead of slash.
CONTROL_UNDERSCORE_KEYSYM: int = 0x1F
MILLISECONDS_PER_SECOND: float = 1000.0
JUMP_TIMEOUT_MINIMUM_SECONDS: float = 0.1

_DIGIT_KEYCODES: dict[str, int] = {
    "1": 10,
    "2": 11,
    "3": 12,
    "4": 13,
    "5": 14,
    "6": 15,
    "7": 16,
    "8": 17,
    "9": 18,
    "0": 19,
}
_SLASH_KEY_NAMES: frozenset[str] = frozenset({"/", "slash", "SLASH"})
_KEYPAD_SLASH_KEY_NAMES: frozenset[str] = frozenset({"KP_Divide", "KPSLASH"})
_SLASH_KEYCODE: int = 61
_KEYPAD_SLASH_KEYCODE: int = 106


@dataclass(frozen=True)
class PanicKeyBinding:
    """Keys that force an immediate return to the local desktop.

    Attributes:
        keysyms: X11 keysyms, any one of which triggers the panic.
        modifierMask: X11 modifier bits that must all be held; 0 for none.

    Example:
        >>> PanicKeyBinding(keysyms=frozenset({0xFFC9}), modifierMask=0x4).modifierMask
        4
    """

    keysyms: frozenset[int]
    modifierMask: int


@dataclass(frozen=True)
class JumpHotkeyRuntimeConfig:
    """Resolved keys of the jump hotkey: a prefix, then an action key.

    Attributes:
        enabled: Whether the jump hotkey is active at all.
        prefixKeysym: Keysym of the prefix key.
        prefixAltKeysyms: Other keysyms the prefix may be reported as.
        prefixKeycodes: X11 keycodes accepted for the prefix when the event
            carries no usable keysym.
        prefixModifierMask: X11 modifier bits that must be held with the
            prefix; 0 for none.
        timeoutSeconds: How long the prefix stays armed, in seconds.
        actionKeysymsToContext: Action-key keysym to the context it selects.
        actionKeycodesToContext: Action-key X11 keycode to the context it
            selects, for events without a usable keysym.

    Example:
        >>> JumpHotkeyRuntimeConfig(enabled=False).timeoutSeconds
        0.0
    """

    enabled: bool
    prefixKeysym: int = 0
    prefixAltKeysyms: set[int] = field(default_factory=set)
    prefixKeycodes: set[int] = field(default_factory=set)
    prefixModifierMask: int = 0
    timeoutSeconds: float = 0.0
    actionKeysymsToContext: dict[int, ScreenContext] = field(default_factory=dict)
    actionKeycodesToContext: dict[int, ScreenContext] = field(default_factory=dict)


DEFAULT_PANIC_KEY: PanicKeyBinding = PanicKeyBinding(
    keysyms=frozenset({SCROLL_LOCK_KEYSYM, PAUSE_KEYSYM}), modifierMask=0
)


def panicKeyConfig_parse(config: Config) -> PanicKeyBinding:
    """Build the panic-key binding from the server configuration.

    Anything unusable in the configuration (an unknown key name, a missing
    section) falls back to Scroll Lock or Pause with no modifiers, so a bad
    config never leaves the server without a panic key.

    Args:
        config: Loaded configuration; ``config.server.panicKey`` is read.

    Returns:
        The binding to test captured key events against.

    Example:
        >>> from types import SimpleNamespace
        >>> from tx2tx.common.config import PanicKeyConfig
        >>> server = SimpleNamespace(panicKey=PanicKeyConfig(key="F12", modifiers=["Ctrl"]))
        >>> binding = panicKeyConfig_parse(SimpleNamespace(server=server))
        >>> (sorted(binding.keysyms), binding.modifierMask)
        ([65481], 4)
    """
    try:
        panicConfig: PanicKeyConfig = config.server.panicKey
        return _panicKeyBinding_build(panicConfig.key, panicConfig.modifiers)
    except Exception as error:
        logger.warning("Failed to parse panic key config: %s, using defaults", error)
        return DEFAULT_PANIC_KEY


def _panicKeyBinding_build(keyName: str, modifiers: list[str]) -> PanicKeyBinding:
    """Resolve one configured key name and its modifiers into a binding.

    Args:
        keyName: Key name from ``KEY_NAME_TO_KEYSYM``, or a keysym written as
            an integer literal such as ``0xff14``.
        modifiers: Modifier names from ``MODIFIER_MASKS``; unknown names are
            logged and ignored.

    Returns:
        The binding, or the default binding if the key name is unknown.
    """
    keysym: int
    if keyName in KEY_NAME_TO_KEYSYM:
        keysym = KEY_NAME_TO_KEYSYM[keyName]
    else:
        try:
            keysym = int(keyName, 0)
        except ValueError:
            logger.warning("Unknown panic key '%s', using defaults", keyName)
            return DEFAULT_PANIC_KEY

    modifierMask: int = 0
    for modifier in modifiers:
        if modifier in MODIFIER_MASKS:
            modifierMask |= MODIFIER_MASKS[modifier]
        else:
            logger.warning("Unknown modifier '%s' in panic key config", modifier)

    logger.info(
        "Panic key configured: %s (keysym=0x%x, mask=0x%x)",
        "+".join([*modifiers, keyName]),
        keysym,
        modifierMask,
    )
    return PanicKeyBinding(keysyms=frozenset({keysym}), modifierMask=modifierMask)


def panicKey_check(
    events: list[InputEvent],
    panicKey: PanicKeyBinding,
    currentModifiers: int,
) -> bool:
    """Report whether the panic key was pressed among captured events.

    Args:
        events: Input events captured this tick.
        panicKey: Binding to test against.
        currentModifiers: X11 modifier state to use for key events that carry
            none of their own.

    Returns:
        True if any key press matches a panic keysym with every required
        modifier held.

    Example:
        >>> press = KeyEvent(eventType=EventType.KEY_PRESS, keycode=96, keysym=0xFFC9, state=0)
        >>> binding = PanicKeyBinding(keysyms=frozenset({0xFFC9}), modifierMask=0)
        >>> panicKey_check([press], binding, currentModifiers=0)
        True
        >>> panicKey_check([press], PanicKeyBinding(frozenset({0xFFC9}), 0x4), 0)
        False
    """
    for event in events:
        if not isinstance(event, KeyEvent) or event.eventType != EventType.KEY_PRESS:
            continue
        eventState: int = event.state if event.state is not None else currentModifiers
        if (eventState & panicKey.modifierMask) != panicKey.modifierMask:
            continue
        if event.keysym in panicKey.keysyms:
            return True
    return False


def keysymFromKeyName_get(keyName: str) -> int | None:
    """Resolve a configured key name to an X11 keysym.

    Args:
        keyName: Key name, matched exactly and then in lower case, or a
            keysym written as an integer literal.

    Returns:
        The keysym, or None if the name is unknown.

    Example:
        >>> hex(keysymFromKeyName_get("F12"))
        '0xffc9'
        >>> keysymFromKeyName_get("SPACE")
        32
        >>> keysymFromKeyName_get("nonsense") is None
        True
    """
    if keyName in KEY_NAME_TO_KEYSYM:
        return KEY_NAME_TO_KEYSYM[keyName]
    keyNameLower: str = keyName.lower()
    if keyNameLower in KEY_NAME_TO_KEYSYM:
        return KEY_NAME_TO_KEYSYM[keyNameLower]
    try:
        return int(keyName, 0)
    except ValueError:
        return None


def keycodeFallbacksFromKeyName_get(keyName: str) -> set[int]:
    """List the X11 keycodes that stand in for a key when no keysym arrives.

    Args:
        keyName: Configured key name; surrounding whitespace is ignored.

    Returns:
        Keycodes for the digits and the slash keys; empty for any other name.

    Example:
        >>> keycodeFallbacksFromKeyName_get("1")
        {10}
        >>> sorted(keycodeFallbacksFromKeyName_get("/"))
        [61, 106]
    """
    normalizedKeyName: str = keyName.strip()
    if normalizedKeyName in _DIGIT_KEYCODES:
        return {_DIGIT_KEYCODES[normalizedKeyName]}
    if normalizedKeyName in _SLASH_KEY_NAMES:
        return {_SLASH_KEYCODE, _KEYPAD_SLASH_KEYCODE}
    if normalizedKeyName in _KEYPAD_SLASH_KEY_NAMES:
        return {_KEYPAD_SLASH_KEYCODE}
    return set()


def prefixAltKeysymsFromKeyName_get(keyName: str) -> set[int]:
    """List other keysyms a prefix key may be reported as.

    Args:
        keyName: Configured prefix key name; surrounding whitespace is ignored.

    Returns:
        The control character for ``Ctrl+/`` when the prefix is slash; empty
        otherwise.

    Example:
        >>> prefixAltKeysymsFromKeyName_get("/")
        {31}
    """
    if keyName.strip() in _SLASH_KEY_NAMES:
        return {CONTROL_UNDERSCORE_KEYSYM}
    return set()


def jumpHotkeyConfig_parse(config: Config) -> JumpHotkeyRuntimeConfig:
    """Build the jump-hotkey binding from the server configuration.

    Args:
        config: Loaded configuration; ``config.server.jumpHotkey`` is read.

    Returns:
        The resolved binding. It is disabled if the configuration disables
        it, the prefix key is unknown, or no action key resolves.

    Example:
        >>> from types import SimpleNamespace
        >>> from tx2tx.common.config import JumpHotkeyConfig
        >>> jump = JumpHotkeyConfig(
        ...     enabled=True, prefixKey="/", prefixModifiers=["Ctrl"], timeoutMs=800,
        ...     westKey="1", eastKey="2", centerKey="0",
        ... )
        >>> server = SimpleNamespace(jumpHotkey=jump)
        >>> parsed = jumpHotkeyConfig_parse(SimpleNamespace(server=server))
        >>> (parsed.enabled, parsed.prefixModifierMask, parsed.actionKeycodesToContext[10])
        (True, 4, <ScreenContext.WEST: 'west'>)
    """
    jumpConfig: JumpHotkeyConfig = config.server.jumpHotkey
    if not jumpConfig.enabled:
        return JumpHotkeyRuntimeConfig(enabled=False)

    prefixKeysym: int | None = keysymFromKeyName_get(jumpConfig.prefixKey)
    if prefixKeysym is None:
        logger.warning(
            "Unknown jump-hotkey prefix key '%s'; disabling jump hotkey", jumpConfig.prefixKey
        )
        return JumpHotkeyRuntimeConfig(enabled=False)

    prefixModifierMask: int = 0
    for modifierName in jumpConfig.prefixModifiers:
        if modifierName in MODIFIER_MASKS:
            prefixModifierMask |= MODIFIER_MASKS[modifierName]
        else:
            logger.warning("Unknown jump-hotkey modifier '%s' ignored", modifierName)

    actionKeysymsToContext: dict[int, ScreenContext] = {}
    actionKeycodesToContext: dict[int, ScreenContext] = {}
    actionKeys: dict[ScreenContext, str] = {
        ScreenContext.WEST: jumpConfig.westKey,
        ScreenContext.EAST: jumpConfig.eastKey,
        ScreenContext.CENTER: jumpConfig.centerKey,
    }
    for targetContext, keyName in actionKeys.items():
        actionKeysym: int | None = keysymFromKeyName_get(keyName)
        if actionKeysym is None:
            logger.warning("Unknown jump-hotkey action key '%s' ignored", keyName)
            continue
        actionKeysymsToContext[actionKeysym] = targetContext
        for fallbackKeycode in keycodeFallbacksFromKeyName_get(keyName):
            actionKeycodesToContext[fallbackKeycode] = targetContext

    if not actionKeysymsToContext:
        logger.warning("Jump hotkey enabled but no valid action keys resolved; disabling")
        return JumpHotkeyRuntimeConfig(enabled=False)

    logger.info(
        "Jump hotkey enabled: prefix=%s+%s timeout_ms=%s",
        "+".join(jumpConfig.prefixModifiers) or "(none)",
        jumpConfig.prefixKey,
        jumpConfig.timeoutMs,
    )
    return JumpHotkeyRuntimeConfig(
        enabled=True,
        prefixKeysym=prefixKeysym,
        prefixAltKeysyms=prefixAltKeysymsFromKeyName_get(jumpConfig.prefixKey),
        prefixKeycodes=keycodeFallbacksFromKeyName_get(jumpConfig.prefixKey),
        prefixModifierMask=prefixModifierMask,
        timeoutSeconds=max(
            JUMP_TIMEOUT_MINIMUM_SECONDS, jumpConfig.timeoutMs / MILLISECONDS_PER_SECOND
        ),
        actionKeysymsToContext=actionKeysymsToContext,
        actionKeycodesToContext=actionKeycodesToContext,
    )
