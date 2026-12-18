"""tx2tx server runtime orchestration and transition policy.

This module defines the server-side runtime behavior for mixed-display input
sharing. It is responsible for:
1. Parsing runtime key policy (panic and jump hotkeys).
2. Resolving context transitions between CENTER and REMOTE logical screens.
3. Forwarding normalized pointer and keyboard/mouse events to active clients.
4. Enforcing safety invariants that prevent stuck grabs or local-only input.

The polling mechanics are delegated to `tx2tx.server.runtime_loop`; this module
provides the context-specific behavior callbacks consumed by that loop.

Compatibility API:
1. `arguments_parse`
2. `clientMessage_handle`
3. `logging_setup`
4. `server_run`

All other symbols are internal runtime wiring helpers or policy adapters.
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass
from functools import partial

from tx2tx.common.config import Config
from tx2tx.common.types import (
    EventType,
    KeyEvent,
    Position,
    Screen,
    ScreenContext,
)
from tx2tx.input.backend import DisplayBackend, InputCapturer, InputEvent
from tx2tx.input.pointer import PointerTracker
from tx2tx.protocol.message import Message
from tx2tx.server import jump_hotkey_state as jumpHotkeyStatePolicy
from tx2tx.server import recovery_state as recoveryStatePolicy
from tx2tx.server import server_cli as serverCliPolicy
from tx2tx.server import server_handshake as serverHandshakePolicy
from tx2tx.server import server_logging as serverLoggingPolicy
from tx2tx.server import server_runtime_coordinator as runtimeCoordinatorPolicy
from tx2tx.server import transition_state as transitionPolicy
from tx2tx.server.network import ClientConnection, ServerNetwork
from tx2tx.server.runtime_loop import (
    JumpHotkeyAction,
    JumpHotkeyConfigProtocol,
    PollingLoopCallbacks,
    PollingLoopDependencies,
    pollingLoop_process,
)
from tx2tx.server.server_runtime_coordinator import ServerRunCallbacks
from tx2tx.server.state import RuntimeStateProtocol, serverState
from tx2tx.server.transition_state import TransitionCallbacks

logger = logging.getLogger(__name__)

__all__ = [
    "JumpHotkeyRuntimeConfig",
    "arguments_parse",
    "clientMessage_handle",
    "jumpHotkeyConfig_parse",
    "jumpHotkeyEvents_process",
    "logging_setup",
    "panicKeyConfig_parse",
    "panicKey_check",
    "remoteContext_process",
    "remoteInputEvents_send",
    "remoteWarpEnforcement_apply",
    "server_run",
    "state_revertToCenter",
]

# Keysym lookup table for common key names
# See /usr/include/X11/keysymdef.h for full list
KEY_NAME_TO_KEYSYM = {
    # Function keys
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
    # Special keys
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
    # Arrow keys
    "Left": 0xFF51,
    "Up": 0xFF52,
    "Right": 0xFF53,
    "Down": 0xFF54,
    # Modifier keys (for reference, not typically used as panic key)
    "Shift_L": 0xFFE1,
    "Shift_R": 0xFFE2,
    "Control_L": 0xFFE3,
    "Control_R": 0xFFE4,
    "Alt_L": 0xFFE9,
    "Alt_R": 0xFFEA,
    "Super_L": 0xFFEB,
    "Super_R": 0xFFEC,
}

# Modifier key masks (from X11)
MODIFIER_MASKS = {
    "Shift": 0x1,
    "Lock": 0x2,  # Caps Lock
    "Ctrl": 0x4,
    "Control": 0x4,
    "Alt": 0x8,
    "Mod1": 0x8,
    "Mod2": 0x10,  # Num Lock typically
    "Mod3": 0x20,
    "Mod4": 0x40,  # Super/Windows key typically
    "Mod5": 0x80,
}

# Default panic keysyms (used if config parsing fails)
DEFAULT_PANIC_KEYSYMS = {0xFF14, 0xFF13}  # Scroll_Lock, Pause


@dataclass
class JumpHotkeyRuntimeConfig:
    """Runtime-resolved jump hotkey configuration.

    Attributes:
        enabled: Whether jump hotkeys are enabled.
        prefixKeysym: Keysym for prefix key.
        prefixAltKeysyms: Alternate keysyms for prefix matching.
        prefixKeycodes: Keycode fallbacks for prefix key.
        prefixModifierMask: Modifier mask required for prefix.
        timeoutSeconds: Sequence timeout window.
        actionKeysymsToContext: Mapping from suffix keysym to target context.
        actionKeycodesToContext: Mapping from suffix keycode to target context.
    """

    enabled: bool
    prefixKeysym: int
    prefixAltKeysyms: set[int]
    prefixKeycodes: set[int]
    prefixModifierMask: int
    timeoutSeconds: float
    actionKeysymsToContext: dict[int, ScreenContext]
    actionKeycodesToContext: dict[int, ScreenContext]


def panicKeyConfig_parse(config: Config) -> tuple[set[int], int]:
    """Parse panic-key configuration into executable runtime values.

    The panic key is a safety escape that forces immediate return to CENTER
    context when remote control becomes unstable or disconnected.

    Args:
        config:
            Loaded server configuration.

    Returns:
        Tuple of `(panicKeysyms, required_modifier_mask)`.
    """
    try:
        panicCfg = config.server.panicKey
        keyName = panicCfg.key
        modifiers = panicCfg.modifiers

        # Look up keysym
        if keyName in KEY_NAME_TO_KEYSYM:
            keysym = KEY_NAME_TO_KEYSYM[keyName]
        else:
            # Try to parse as hex (e.g., "0xff14")
            try:
                keysym = int(keyName, 0)
            except ValueError:
                logger.warning(f"Unknown panic key '{keyName}', using defaults")
                return DEFAULT_PANIC_KEYSYMS, 0

        # Calculate modifier mask
        modMask = 0
        for mod in modifiers:
            if mod in MODIFIER_MASKS:
                modMask |= MODIFIER_MASKS[mod]
            else:
                logger.warning(f"Unknown modifier '{mod}' in panic key config")

        logger.info(
            f"Panic key configured: {'+'.join(modifiers + [keyName])} (keysym=0x{keysym:x}, mask=0x{modMask:x})"
        )
        return {keysym}, modMask

    except Exception as e:
        logger.warning(f"Failed to parse panic key config: {e}, using defaults")
        return DEFAULT_PANIC_KEYSYMS, 0


def panicKey_check(
    events: list[InputEvent],
    panicKeysyms: set[int],
    requiredModifiers: int,
    currentModifiers: int,
) -> bool:
    """Evaluate input events for panic-key activation.

    Panic activation is matched on key press events, with optional required
    modifiers. Event-local modifier state is preferred when available.

    Args:
        events:
            Input events to inspect.
        panicKeysyms:
            Keysyms that trigger panic mode.
        requiredModifiers:
            Modifier mask that must be present for activation.
        currentModifiers:
            Fallback modifier mask when event state is unavailable.

    Returns:
        `True` when panic trigger is detected, otherwise `False`.
    """
    for event in events:
        if isinstance(event, KeyEvent) and event.eventType == EventType.KEY_PRESS:
            # Use event-specific state if available, otherwise fallback
            eventState = event.state if event.state is not None else currentModifiers

            # Check modifiers
            if requiredModifiers != 0:
                if (eventState & requiredModifiers) != requiredModifiers:
                    continue

            if event.keysym in panicKeysyms:
                return True
    return False


def keysymFromKeyName_get(keyName: str) -> int | None:
    """Resolve keysym integer from configured key name.

    Args:
        keyName: Configured key name.

    Returns:
        Keysym integer or None when unresolved.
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
    """Resolve likely X11 keycode fallbacks for a configured key token.

    Args:
        keyName: Configured key token.

    Returns:
        Candidate X11 keycodes for fallback matching.
    """
    normalizedKeyName: str = keyName.strip()
    digitKeycodeMap: dict[str, int] = {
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
    if normalizedKeyName in digitKeycodeMap:
        return {digitKeycodeMap[normalizedKeyName]}
    if normalizedKeyName in {"/", "slash", "SLASH"}:
        return {61, 106}
    if normalizedKeyName in {"KP_Divide", "KPSLASH"}:
        return {106}
    return set()


def prefixAltKeysymsFromKeyName_get(keyName: str) -> set[int]:
    """Resolve alternate keysyms accepted for jump prefix key.

    Args:
        keyName: Configured prefix key token.

    Returns:
        Alternate keysyms set.
    """
    normalizedKeyName: str = keyName.strip()
    if normalizedKeyName in {"/", "slash", "SLASH"}:
        # Ctrl+/ is commonly emitted as Ctrl+underscore in terminals (^_, 0x1f).
        return {0x1F}
    return set()


def jumpHotkeyConfig_parse(config: Config) -> JumpHotkeyRuntimeConfig:
    """Parse jump-hotkey config into runtime-resolved keysyms/modifiers.

    Args:
        config: Loaded config.

    Returns:
        Resolved runtime jump-hotkey configuration.
    """
    jumpCfg = config.server.jumpHotkey
    if not jumpCfg.enabled:
        return JumpHotkeyRuntimeConfig(
            enabled=False,
            prefixKeysym=0,
            prefixAltKeysyms=set(),
            prefixKeycodes=set(),
            prefixModifierMask=0,
            timeoutSeconds=0.0,
            actionKeysymsToContext={},
            actionKeycodesToContext={},
        )

    prefixKeysym: int | None = keysymFromKeyName_get(jumpCfg.prefixKey)
    if prefixKeysym is None:
        logger.warning(
            "Unknown jump-hotkey prefix key '%s'; disabling jump hotkey", jumpCfg.prefixKey
        )
        return JumpHotkeyRuntimeConfig(
            enabled=False,
            prefixKeysym=0,
            prefixAltKeysyms=set(),
            prefixKeycodes=set(),
            prefixModifierMask=0,
            timeoutSeconds=0.0,
            actionKeysymsToContext={},
            actionKeycodesToContext={},
        )

    prefixModifierMask: int = 0
    for modifierName in jumpCfg.prefixModifiers:
        if modifierName in MODIFIER_MASKS:
            prefixModifierMask |= MODIFIER_MASKS[modifierName]
        else:
            logger.warning("Unknown jump-hotkey modifier '%s' ignored", modifierName)

    actionKeysymsToContext: dict[int, ScreenContext] = {}
    actionKeycodesToContext: dict[int, ScreenContext] = {}
    actionPairs: list[tuple[str, ScreenContext]] = [
        (jumpCfg.westKey, ScreenContext.WEST),
        (jumpCfg.eastKey, ScreenContext.EAST),
        (jumpCfg.centerKey, ScreenContext.CENTER),
    ]
    for keyName, targetContext in actionPairs:
        actionKeysym: int | None = keysymFromKeyName_get(keyName)
        if actionKeysym is None:
            logger.warning("Unknown jump-hotkey action key '%s' ignored", keyName)
            continue
        actionKeysymsToContext[actionKeysym] = targetContext
        for fallbackKeycode in keycodeFallbacksFromKeyName_get(keyName):
            actionKeycodesToContext[fallbackKeycode] = targetContext

    if not actionKeysymsToContext:
        logger.warning("Jump hotkey enabled but no valid action keys resolved; disabling")
        return JumpHotkeyRuntimeConfig(
            enabled=False,
            prefixKeysym=0,
            prefixAltKeysyms=set(),
            prefixKeycodes=set(),
            prefixModifierMask=0,
            timeoutSeconds=0.0,
            actionKeysymsToContext={},
            actionKeycodesToContext={},
        )

    timeoutSeconds: float = max(0.1, jumpCfg.timeoutMs / 1000.0)
    logger.info(
        "Jump hotkey enabled: prefix=%s+%s timeout_ms=%s",
        "+".join(jumpCfg.prefixModifiers) or "(none)",
        jumpCfg.prefixKey,
        jumpCfg.timeoutMs,
    )
    return JumpHotkeyRuntimeConfig(
        enabled=True,
        prefixKeysym=prefixKeysym,
        prefixAltKeysyms=prefixAltKeysymsFromKeyName_get(jumpCfg.prefixKey),
        prefixKeycodes=keycodeFallbacksFromKeyName_get(jumpCfg.prefixKey),
        prefixModifierMask=prefixModifierMask,
        timeoutSeconds=timeoutSeconds,
        actionKeysymsToContext=actionKeysymsToContext,
        actionKeycodesToContext=actionKeycodesToContext,
    )


def jumpHotkeyEvents_process(
    inputEvents: list[InputEvent],
    modifierState: int,
    jumpHotkey: JumpHotkeyConfigProtocol,
    runtimeState: RuntimeStateProtocol = serverState,
) -> tuple[list[InputEvent], JumpHotkeyAction | None]:
    """Process jump-hotkey prefix sequence and filter consumed key events.

    Args:
        inputEvents: Captured input events.
        modifierState: Current modifier state fallback.
        jumpHotkey: Parsed jump-hotkey runtime config.

    Returns:
        Tuple of (filteredEvents, hotkey_action_or_none).
    """
    return jumpHotkeyStatePolicy.jumpHotkeyEvents_process(
        inputEvents=inputEvents,
        modifierState=modifierState,
        jumpHotkey=jumpHotkey,
        runtimeState=runtimeState,
        logger=logger,
    )


def state_revertToCenter(
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    position: Position,
    pointerTracker: PointerTracker,
    runtimeState: RuntimeStateProtocol = serverState,
) -> None:
    """Emergency revert to CENTER context (restore input and cursor).

    Args:
        displayManager:
            Active display backend.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        pointerTracker:
            Pointer tracker.
        runtimeState:
            Runtime-state instance.
    """
    recoveryStatePolicy.state_revertToCenter(
        displayManager=displayManager,
        screenGeometry=screenGeometry,
        position=position,
        pointerTracker=pointerTracker,
        runtimeState=runtimeState,
        logger=logger,
    )


def arguments_parse() -> argparse.Namespace:
    """Parse server command-line arguments.

    Returns:
        Parsed argparse namespace for server startup.
    """
    return serverCliPolicy.arguments_parse()


def logging_setup(level: str, logFormat: str, logFile: str | None) -> None:
    """Configure logging handlers and version-tagged format string.

    Args:
        level:
            Effective log level token (for example `INFO` or `DEBUG`).
        logFormat:
            Base log formatter string.
        logFile:
            Optional log file path; when set, file logging is added.
    """
    serverLoggingPolicy.logging_setup(
        level=level,
        logFormat=logFormat,
        logFile=logFile,
    )


def clientMessage_handle(
    client: ClientConnection, message: Message, network: ServerNetwork
) -> None:
    """Handle one message received from a connected client.

    This handler resolves handshake metadata (name, screen dimensions),
    de-duplicates zombie clients by logical name, and applies control-plane
    messages such as explicit return-to-center requests.

    Args:
        client:
            Client connection that originated the message.
        message:
            Decoded protocol message.
        network:
            Server network state/controller.
    """
    serverHandshakePolicy.clientMessage_handle(
        client=client,
        message=message,
        network=network,
        logger=logger,
    )


def transitionCallbacksWithState_create(runtimeState: RuntimeStateProtocol) -> TransitionCallbacks:
    """Create transition-policy callbacks bound to one runtime-state instance.

    Args:
        runtimeState: Explicit runtime-state instance.

    Returns:
        Transition callback bundle bound to provided state.
    """
    return TransitionCallbacks(
        panicKey_check=panicKey_check,
        jumpHotkeyEvents_process=partial(
            jumpHotkeyEventsProcessWithState_bound,
            runtimeState=runtimeState,
        ),
        jumpHotkeyAction_apply=partial(
            jumpHotkeyActionApplyWithState_bound,
            runtimeState=runtimeState,
        ),
        state_revertToCenter=partial(
            stateRevertToCenterWithState_bound,
            runtimeState=runtimeState,
        ),
        remoteWarpEnforcement_apply=partial(
            remoteWarpEnforcementApplyWithState_bound,
            runtimeState=runtimeState,
        ),
        remoteInputEvents_send=partial(
            remoteInputEventsSendWithState_bound,
            runtimeState=runtimeState,
        ),
    )


def remoteWarpEnforcement_apply(
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    position: Position,
    x11native: bool,
    runtimeState: RuntimeStateProtocol = serverState,
) -> bool:
    """Test seam and adapter for REMOTE warp-enforcement policy.

    Args:
        displayManager: Active display backend.
        screenGeometry: Local screen geometry.
        position: Current pointer position.
        x11native: Native X11 mode flag.
        runtimeState: Runtime-state instance.

    Returns:
        True when enforcement consumed current step.
    """
    return transitionPolicy.remoteWarpEnforcement_apply(
        displayManager=displayManager,
        screenGeometry=screenGeometry,
        position=position,
        x11native=x11native,
        serverState=runtimeState,
        logger=logger,
    )


def remoteInputEvents_send(
    network: ServerNetwork,
    targetClientName: str,
    screenGeometry: Screen,
    inputEvents: list[InputEvent],
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    position: Position,
    runtimeState: RuntimeStateProtocol = serverState,
) -> None:
    """Test seam and adapter for REMOTE input-forwarding policy.

    Args:
        network: Active server network.
        targetClientName: Destination client name.
        screenGeometry: Local screen geometry.
        inputEvents: Captured input events.
        displayManager: Active display backend.
        pointerTracker: Pointer tracker instance.
        position: Current pointer position.
        runtimeState: Runtime-state instance.
    """
    transitionPolicy.remoteInputEvents_send(
        network=network,
        targetClientName=targetClientName,
        screenGeometry=screenGeometry,
        inputEvents=inputEvents,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        position=position,
        state_revertToCenter=partial(
            stateRevertToCenterWithState_bound,
            runtimeState=runtimeState,
        ),
        logger=logger,
    )


def remoteContext_process(
    network: ServerNetwork,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    config: Config,
    position: Position,
    velocity: float,
    contextToClient: dict[ScreenContext, str],
    x11native: bool,
    inputCapturer: InputCapturer,
    panicKeysyms: set[int],
    panicModifiers: int,
    jumpHotkey: JumpHotkeyConfigProtocol,
    runtimeState: RuntimeStateProtocol = serverState,
) -> None:
    """Compatibility wrapper for one REMOTE-context processing step.

    Args:
        network: Active server network.
        displayManager: Active display backend.
        pointerTracker: Pointer tracker.
        screenGeometry: Local screen geometry.
        config: Loaded server config.
        position: Current pointer position.
        velocity: Current pointer velocity.
        contextToClient: Context-to-client routing map.
        x11native: Native X11 mode flag.
        inputCapturer: Input capture backend.
        panicKeysyms: Panic-key keysyms.
        panicModifiers: Panic-key modifier mask.
        jumpHotkey: Parsed jump-hotkey config.
        runtimeState: Runtime-state instance.
    """
    transitionPolicy.remoteContext_process(
        network=network,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        config=config,
        position=position,
        velocity=velocity,
        contextToClient=contextToClient,
        x11native=x11native,
        inputCapturer=inputCapturer,
        panicKeysyms=panicKeysyms,
        panicModifiers=panicModifiers,
        jumpHotkey=jumpHotkey,
        callbacks=transitionCallbacksWithState_create(runtimeState),
        serverState=runtimeState,
        logger=logger,
    )


def stateRevertToCenterWithState_bound(
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    position: Position,
    pointerTracker: PointerTracker,
    runtimeState: RuntimeStateProtocol,
) -> None:
    """Bind CENTER revert operation to explicit runtime state.

    Args:
        displayManager: Active display backend.
        screenGeometry: Local screen geometry.
        position: Current pointer position.
        pointerTracker: Pointer tracker instance.
        runtimeState: Explicit runtime-state instance.
    """
    state_revertToCenter(
        displayManager=displayManager,
        screenGeometry=screenGeometry,
        position=position,
        pointerTracker=pointerTracker,
        runtimeState=runtimeState,
    )


def remoteWarpEnforcementApplyWithState_bound(
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    position: Position,
    x11native: bool,
    runtimeState: RuntimeStateProtocol,
) -> bool:
    """Bind REMOTE warp enforcement operation to explicit runtime state.

    Args:
        displayManager: Active display backend.
        screenGeometry: Local screen geometry.
        position: Current pointer position.
        x11native: Native X11 mode flag.
        runtimeState: Explicit runtime-state instance.

    Returns:
        True when warp enforcement handled current step.
    """
    return remoteWarpEnforcement_apply(
        displayManager=displayManager,
        screenGeometry=screenGeometry,
        position=position,
        x11native=x11native,
        runtimeState=runtimeState,
    )


def remoteInputEventsSendWithState_bound(
    network: ServerNetwork,
    targetClientName: str,
    screenGeometry: Screen,
    inputEvents: list[InputEvent],
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    position: Position,
    runtimeState: RuntimeStateProtocol,
) -> None:
    """Bind REMOTE input forwarding operation to explicit runtime state.

    Args:
        network: Active server network.
        targetClientName: Destination client name.
        screenGeometry: Local screen geometry.
        inputEvents: Captured input events.
        displayManager: Active display backend.
        pointerTracker: Pointer tracker instance.
        position: Current pointer position.
        runtimeState: Explicit runtime-state instance.
    """
    remoteInputEvents_send(
        network=network,
        targetClientName=targetClientName,
        screenGeometry=screenGeometry,
        inputEvents=inputEvents,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        position=position,
        runtimeState=runtimeState,
    )


def centerContextProcessWithState_bound(
    network: ServerNetwork,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    position: Position,
    velocity: float,
    contextToClient: dict[ScreenContext, str],
    runtimeState: RuntimeStateProtocol,
) -> None:
    """Bind CENTER context processing to explicit runtime state.

    Args:
        network: Active server network.
        displayManager: Active display backend.
        pointerTracker: Pointer tracker instance.
        screenGeometry: Local screen geometry.
        position: Current pointer position.
        velocity: Current pointer velocity.
        contextToClient: Context-to-client routing map.
        runtimeState: Explicit runtime state instance.
    """
    transitionPolicy.centerContext_process(
        network=network,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        position=position,
        velocity=velocity,
        contextToClient=contextToClient,
        serverState=runtimeState,
        logger=logger,
    )


def remoteContextProcessWithState_bound(
    network: ServerNetwork,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    config: Config,
    position: Position,
    velocity: float,
    contextToClient: dict[ScreenContext, str],
    x11native: bool,
    inputCapturer: InputCapturer,
    panicKeysyms: set[int],
    panicModifiers: int,
    jumpHotkey: JumpHotkeyConfigProtocol,
    runtimeState: RuntimeStateProtocol,
) -> None:
    """Bind REMOTE context processing to explicit runtime state.

    Args:
        network: Active server network.
        displayManager: Active display backend.
        pointerTracker: Pointer tracker instance.
        screenGeometry: Local screen geometry.
        config: Loaded server config.
        position: Current pointer position.
        velocity: Current pointer velocity.
        contextToClient: Context-to-client routing map.
        x11native: Native X11 mode flag.
        inputCapturer: Input capture backend.
        panicKeysyms: Panic-key keysyms.
        panicModifiers: Panic-key modifier mask.
        jumpHotkey: Runtime jump-hotkey config.
        runtimeState: Explicit runtime state instance.
    """
    transitionPolicy.remoteContext_process(
        network=network,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        config=config,
        position=position,
        velocity=velocity,
        contextToClient=contextToClient,
        x11native=x11native,
        inputCapturer=inputCapturer,
        panicKeysyms=panicKeysyms,
        panicModifiers=panicModifiers,
        jumpHotkey=jumpHotkey,
        callbacks=transitionCallbacksWithState_create(runtimeState),
        serverState=runtimeState,
        logger=logger,
    )


def jumpHotkeyEventsProcessWithState_bound(
    inputEvents: list[InputEvent],
    modifierState: int,
    jumpHotkey: JumpHotkeyConfigProtocol,
    runtimeState: RuntimeStateProtocol,
) -> tuple[list[InputEvent], JumpHotkeyAction | None]:
    """Bind jump-hotkey event parsing to explicit runtime state.

    Args:
        inputEvents: Captured input events.
        modifierState: Fallback modifier state.
        jumpHotkey: Runtime jump-hotkey config.
        runtimeState: Explicit runtime state instance.

    Returns:
        Filtered input events and optional hotkey action.
    """
    return jumpHotkeyEvents_process(
        inputEvents=inputEvents,
        modifierState=modifierState,
        jumpHotkey=jumpHotkey,
        runtimeState=runtimeState,
    )


def jumpHotkeyActionApplyWithState_bound(
    action: JumpHotkeyAction,
    network: ServerNetwork,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    position: Position,
    contextToClient: dict[ScreenContext, str],
    runtimeState: RuntimeStateProtocol,
) -> bool:
    """Bind jump-hotkey action application to explicit runtime state.

    Args:
        action: Requested jump-hotkey action.
        network: Active server network.
        displayManager: Active display backend.
        pointerTracker: Pointer tracker instance.
        screenGeometry: Local screen geometry.
        position: Current pointer position.
        contextToClient: Context-to-client routing map.
        runtimeState: Explicit runtime state instance.

    Returns:
        True when action is handled.
    """
    return transitionPolicy.jumpHotkeyAction_apply(
        action=action,
        network=network,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        position=position,
        contextToClient=contextToClient,
        serverState=runtimeState,
        logger=logger,
        state_revertToCenter=partial(
            stateRevertToCenterWithState_bound,
            runtimeState=runtimeState,
        ),
    )


def _process_polling_loop(
    network: ServerNetwork,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    config: Config,
    contextToClient: dict[ScreenContext, str],
    panicKeysyms: set[int],
    panicModifiers: int,
    x11native: bool,
    inputCapturer: InputCapturer,
    jumpHotkey: JumpHotkeyConfigProtocol,
    dieOnDisconnect: bool = False,
    runtimeState: RuntimeStateProtocol = serverState,
) -> None:
    """Bridge runtime policies into the polling-loop orchestrator.

    This adapter constructs callback/dependency bundles for
    `runtime_loop.pollingLoop_process`, preserving backward compatibility with
    existing `server_run` wiring while centralizing loop mechanics.

    Args:
        network:
            Network controller for connected clients.
        displayManager:
            Active display backend implementation.
        pointerTracker:
            Pointer telemetry and edge detector.
        screenGeometry:
            Local screen dimensions.
        config:
            Loaded runtime configuration.
        contextToClient:
            Mapping from logical contexts to configured client names.
        panicKeysyms:
            Panic key keysyms.
        panicModifiers:
            Panic key required modifier mask.
        x11native:
            Whether session is native X11.
        inputCapturer:
            Input-event capture backend.
        jumpHotkey:
            Parsed jump-hotkey runtime config.
        dieOnDisconnect:
            Whether server exits after disconnect.
    """
    callbacks = PollingLoopCallbacks(
        clientMessage_handle=clientMessage_handle,
        centerContext_process=partial(
            centerContextProcessWithState_bound,
            runtimeState=runtimeState,
        ),
        remoteContext_process=partial(
            remoteContextProcessWithState_bound,
            runtimeState=runtimeState,
        ),
        jumpHotkeyEvents_process=partial(
            jumpHotkeyEventsProcessWithState_bound,
            runtimeState=runtimeState,
        ),
        jumpHotkeyAction_apply=partial(
            jumpHotkeyActionApplyWithState_bound,
            runtimeState=runtimeState,
        ),
    )
    deps = PollingLoopDependencies(
        network=network,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        config=config,
        contextToClient=contextToClient,
        panicKeysyms=panicKeysyms,
        panicModifiers=panicModifiers,
        x11native=x11native,
        inputCapturer=inputCapturer,
        jumpHotkey=jumpHotkey,
        dieOnDisconnect=dieOnDisconnect,
    )
    pollingLoop_process(
        deps=deps,
        callbacks=callbacks,
        serverState=runtimeState,
        logger=logger,
    )


def server_run(args: argparse.Namespace) -> None:
    """Initialize and run the tx2tx server main loop.

    Startup sequence:
    1. Load config and configure logging.
    2. Resolve backend/display/input components.
    3. Establish display connection and pointer tracker.
    4. Validate client positioning and initialize network transport.
    5. Enter polling loop until shutdown or fatal error.

    Args:
        args:
            Parsed CLI argument namespace.
    """
    callbacks: ServerRunCallbacks = ServerRunCallbacks(
        panicKeyConfig_parse=panicKeyConfig_parse,
        jumpHotkeyConfig_parse=jumpHotkeyConfig_parse,
        pollingLoop_process=_process_polling_loop,
        logging_setup=logging_setup,
    )
    runtimeCoordinatorPolicy.server_run(
        args=args,
        callbacks=callbacks,
        runtimeState=serverState,
        logger=logger,
    )
