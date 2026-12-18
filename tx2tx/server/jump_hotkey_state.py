"""Jump-hotkey state machine policy.

This module owns jump-hotkey parsing and state transitions. It evaluates
captured input events, updates runtime jump-hotkey state, and returns both
filtered passthrough events and optional resolved context action.
"""

from __future__ import annotations

import time
from typing import Literal, Protocol

from tx2tx.common.types import EventType, KeyEvent, ScreenContext
from tx2tx.input.backend import InputEvent
from tx2tx.server.runtime_loop import JumpHotkeyAction, JumpHotkeyConfigProtocol
from tx2tx.server.state import RuntimeStateProtocol

__all__ = [
    "jumpHotkeyEvents_process",
    "keyEventMatchesJumpToken_check",
]


class LoggerProtocol(Protocol):
    """Minimal logger contract for jump-hotkey processing."""

    def info(self, msg: str, *args: object) -> None:
        """Emit info-level message."""
        ...


_KEYBOARD_RESYNC_ACTION: Literal["keyboard_resync"] = "keyboard_resync"
_KEYBOARD_RESYNC_KEYSYM_LOWER: int = 0x006B
_KEYBOARD_RESYNC_KEYSYM_UPPER: int = 0x004B
_KEYBOARD_RESYNC_KEYCODE_FALLBACKS: set[int] = {45}


def keyEventMatchesJumpToken_check(
    event: KeyEvent,
    expectedKeysym: int,
    altKeysyms: set[int],
    fallbackKeycodes: set[int],
) -> bool:
    """Check whether one key event matches configured jump token.

    Args:
        event:
            Key event under evaluation.
        expectedKeysym:
            Primary keysym configured for token.
        altKeysyms:
            Alternate accepted keysyms.
        fallbackKeycodes:
            Accepted fallback keycodes.

    Returns:
        `True` when event matches token.
    """
    if event.keysym is not None and event.keysym == expectedKeysym:
        return True
    if event.keysym is not None and event.keysym in altKeysyms:
        return True
    if event.keycode in fallbackKeycodes:
        return True
    return False


def jumpHotkeyEvents_process(
    inputEvents: list[InputEvent],
    modifierState: int,
    jumpHotkey: JumpHotkeyConfigProtocol,
    runtimeState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> tuple[list[InputEvent], JumpHotkeyAction | None]:
    """Process jump-hotkey prefix/action sequence for one input batch.

    Args:
        inputEvents:
            Captured input events for current poll iteration.
        modifierState:
            Fallback modifier mask when event state is missing.
        jumpHotkey:
            Runtime jump-hotkey configuration.
        runtimeState:
            Mutable runtime state storing hotkey sequence state.
        logger:
            Logger used for hotkey telemetry.

    Returns:
        Tuple of `(filteredEvents, action_or_none)`.
    """
    if not jumpHotkey.enabled:
        return inputEvents, None

    _jumpHotkeyArmExpiry_apply(runtimeState)

    filteredEvents: list[InputEvent] = []
    action: JumpHotkeyAction | None = None
    now: float = time.time()

    for inputEvent in inputEvents:
        if not isinstance(inputEvent, KeyEvent):
            filteredEvents.append(inputEvent)
            continue

        keyEvent: KeyEvent = inputEvent
        if keyEvent.eventType == EventType.KEY_RELEASE:
            eventConsumed, resolvedAction = _keyRelease_process(
                keyEvent=keyEvent,
                jumpHotkey=jumpHotkey,
                runtimeState=runtimeState,
                now=now,
                logger=logger,
            )
            if resolvedAction is not None:
                action = resolvedAction
            if eventConsumed:
                continue
            filteredEvents.append(keyEvent)
            continue

        if keyEvent.eventType != EventType.KEY_PRESS:
            filteredEvents.append(keyEvent)
            continue

        keyPressConsumed: bool = _keyPress_process(
            keyEvent=keyEvent,
            modifierState=modifierState,
            jumpHotkey=jumpHotkey,
            runtimeState=runtimeState,
            now=now,
            logger=logger,
        )
        if keyPressConsumed:
            continue
        filteredEvents.append(keyEvent)

    return filteredEvents, action


def _jumpHotkeyArmExpiry_apply(runtimeState: RuntimeStateProtocol) -> None:
    """Expire armed jump-hotkey window when timeout elapsed.

    Args:
        runtimeState:
            Mutable runtime state storing jump-hotkey sequence fields.
    """
    now: float = time.time()
    if now <= runtimeState.jumpHotkeyArmedUntil:
        return
    runtimeState.jumpHotkeyArmedUntil = 0.0
    runtimeState.jumpHotkeyPendingTargetContext = None


def _keyRelease_process(
    keyEvent: KeyEvent,
    jumpHotkey: JumpHotkeyConfigProtocol,
    runtimeState: RuntimeStateProtocol,
    now: float,
    logger: LoggerProtocol,
) -> tuple[bool, JumpHotkeyAction | None]:
    """Process one key-release event for jump-hotkey state machine.

    Args:
        keyEvent:
            Key-release event.
        jumpHotkey:
            Runtime jump-hotkey configuration.
        runtimeState:
            Mutable runtime state.
        now:
            Current monotonic wall-clock timestamp.
        logger:
            Logger used for hotkey telemetry.

    Returns:
        Tuple `(eventConsumed, resolvedAction)`.
    """
    resolvedTargetContext: ScreenContext | None = _releaseContext_resolve(
        keyEvent,
        jumpHotkey,
    )
    if _pendingReleaseMatches_check(resolvedTargetContext, runtimeState, now):
        assert resolvedTargetContext is not None
        runtimeState.jumpHotkeyArmedUntil = 0.0
        runtimeState.jumpHotkeyPendingTargetContext = None
        logger.info("[HOTKEY] Action captured: %s", resolvedTargetContext.value.upper())
        return True, resolvedTargetContext
    if _keyboardResyncReleaseMatches_check(keyEvent, runtimeState, now):
        runtimeState.jumpHotkeyArmedUntil = 0.0
        runtimeState.jumpHotkeyPendingTargetContext = None
        logger.info("[HOTKEY] Action captured: KEYBOARD_RESYNC")
        return True, _KEYBOARD_RESYNC_ACTION

    if _swallowedRelease_apply(keyEvent, runtimeState):
        return True, None

    return False, None


def _keyPress_process(
    keyEvent: KeyEvent,
    modifierState: int,
    jumpHotkey: JumpHotkeyConfigProtocol,
    runtimeState: RuntimeStateProtocol,
    now: float,
    logger: LoggerProtocol,
) -> bool:
    """Process one key-press event for jump-hotkey state machine.

    Args:
        keyEvent:
            Key-press event.
        modifierState:
            Fallback modifier state.
        jumpHotkey:
            Runtime jump-hotkey configuration.
        runtimeState:
            Mutable runtime state.
        now:
            Current wall-clock timestamp.
        logger:
            Logger used for telemetry.

    Returns:
        `True` when event is consumed by jump-hotkey flow.
    """
    if _prefixPressMatches_check(keyEvent, modifierState, jumpHotkey):
        runtimeState.jumpHotkeyArmedUntil = now + jumpHotkey.timeoutSeconds
        runtimeState.jumpHotkeyPendingTargetContext = None
        _keysymSwallow_add(keyEvent.keysym, runtimeState)
        logger.info("[HOTKEY] Prefix captured")
        return True

    if now > runtimeState.jumpHotkeyArmedUntil:
        return False

    pressedContext: ScreenContext | None = _pressedContext_resolve(keyEvent, jumpHotkey)
    if pressedContext is not None:
        runtimeState.jumpHotkeyPendingTargetContext = pressedContext
    _keysymSwallow_add(keyEvent.keysym, runtimeState)
    return True


def _releaseContext_resolve(
    keyEvent: KeyEvent,
    jumpHotkey: JumpHotkeyConfigProtocol,
) -> ScreenContext | None:
    """Resolve target context from action key release event.

    Args:
        keyEvent:
            Key-release event.
        jumpHotkey:
            Runtime jump-hotkey configuration.

    Returns:
        Resolved target context or `None`.
    """
    if keyEvent.keysym is not None and keyEvent.keysym in jumpHotkey.actionKeysymsToContext:
        return jumpHotkey.actionKeysymsToContext[keyEvent.keysym]
    if keyEvent.keycode in jumpHotkey.actionKeycodesToContext:
        return jumpHotkey.actionKeycodesToContext[keyEvent.keycode]
    return None


def _pressedContext_resolve(
    keyEvent: KeyEvent,
    jumpHotkey: JumpHotkeyConfigProtocol,
) -> ScreenContext | None:
    """Resolve target context from action key press event.

    Args:
        keyEvent:
            Key-press event.
        jumpHotkey:
            Runtime jump-hotkey configuration.

    Returns:
        Resolved target context or `None`.
    """
    if keyEvent.keysym is not None and keyEvent.keysym in jumpHotkey.actionKeysymsToContext:
        return jumpHotkey.actionKeysymsToContext[keyEvent.keysym]
    if keyEvent.keycode in jumpHotkey.actionKeycodesToContext:
        return jumpHotkey.actionKeycodesToContext[keyEvent.keycode]
    return None


def _pendingReleaseMatches_check(
    resolvedTargetContext: ScreenContext | None,
    runtimeState: RuntimeStateProtocol,
    now: float,
) -> bool:
    """Check whether released action matches pending armed context.

    Args:
        resolvedTargetContext:
            Context resolved from current release event.
        runtimeState:
            Mutable runtime state.
        now:
            Current wall-clock timestamp.

    Returns:
        `True` when release completes armed jump sequence.
    """
    if now > runtimeState.jumpHotkeyArmedUntil:
        return False
    if runtimeState.jumpHotkeyPendingTargetContext is None:
        return False
    if resolvedTargetContext is None:
        return False
    return resolvedTargetContext == runtimeState.jumpHotkeyPendingTargetContext


def _keyboardResyncReleaseMatches_check(
    keyEvent: KeyEvent,
    runtimeState: RuntimeStateProtocol,
    now: float,
) -> bool:
    """Check whether release resolves keyboard re-sync jump action.

    Args:
        keyEvent:
            Candidate key-release event.
        runtimeState:
            Mutable runtime state.
        now:
            Current wall-clock timestamp.

    Returns:
        `True` when event resolves keyboard re-sync action.
    """
    if now > runtimeState.jumpHotkeyArmedUntil:
        return False
    return keyEventMatchesJumpToken_check(
        event=keyEvent,
        expectedKeysym=_KEYBOARD_RESYNC_KEYSYM_LOWER,
        altKeysyms={_KEYBOARD_RESYNC_KEYSYM_UPPER},
        fallbackKeycodes=_KEYBOARD_RESYNC_KEYCODE_FALLBACKS,
    )


def _prefixPressMatches_check(
    keyEvent: KeyEvent,
    modifierState: int,
    jumpHotkey: JumpHotkeyConfigProtocol,
) -> bool:
    """Check whether key press matches configured jump prefix.

    Args:
        keyEvent:
            Key-press event.
        modifierState:
            Fallback modifier state.
        jumpHotkey:
            Runtime jump-hotkey configuration.

    Returns:
        `True` when event is recognized as prefix press.
    """
    eventState: int = keyEvent.state if keyEvent.state is not None else modifierState
    prefixTokenMatches: bool = keyEventMatchesJumpToken_check(
        event=keyEvent,
        expectedKeysym=jumpHotkey.prefixKeysym,
        altKeysyms=jumpHotkey.prefixAltKeysyms,
        fallbackKeycodes=jumpHotkey.prefixKeycodes,
    )
    if not prefixTokenMatches:
        return False
    if jumpHotkey.prefixModifierMask == 0:
        return True
    return (eventState & jumpHotkey.prefixModifierMask) == jumpHotkey.prefixModifierMask


def _swallowedRelease_apply(
    keyEvent: KeyEvent,
    runtimeState: RuntimeStateProtocol,
) -> bool:
    """Consume release events for previously swallowed keysyms.

    Args:
        keyEvent:
            Key-release event.
        runtimeState:
            Mutable runtime state.

    Returns:
        `True` when event is consumed.
    """
    if keyEvent.keysym is None:
        return False
    if keyEvent.keysym not in runtimeState.jumpHotkeySwallowKeysyms:
        return False
    runtimeState.jumpHotkeySwallowKeysyms.discard(keyEvent.keysym)
    return True


def _keysymSwallow_add(keysym: int | None, runtimeState: RuntimeStateProtocol) -> None:
    """Track keysym for swallow-on-release behavior.

    Args:
        keysym:
            Keysym to swallow on release.
        runtimeState:
            Mutable runtime state.
    """
    if keysym is None:
        return
    runtimeState.jumpHotkeySwallowKeysyms.add(keysym)
