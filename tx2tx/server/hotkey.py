"""The jump hotkey: a prefix key, then an action key, switches context.

Pressing the prefix (``Ctrl+/`` by default) arms the hotkey for a short time.
Pressing and then releasing an action key while it is armed selects a context
to jump to, or asks for the keyboard grab to be re-taken. Every key event
that belongs to the sequence is removed from the stream, so none of it is
forwarded to a client.

Key components:
    - JumpHotkeyAction: what a completed sequence asks for.
    - HotkeyScan: the events that survive filtering, and the action if any.
    - jumpHotkeyEvents_process: run one tick's events through the hotkey.
    - keyEventMatchesJumpToken_check: match one key event against a key.

Typical usage:
    scan = jumpHotkeyEvents_process(events, modifierState, jumpHotkey, state)
    if scan.action is not None:
        ...
    forward(scan.events)

Dependencies:
    ``tx2tx.common.types``, ``tx2tx.server.keys`` and ``tx2tx.server.state``.
    Progress through a sequence is kept in ``ServerState`` so it survives
    from one tick to the next. Times are seconds from ``time.time()``.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Literal

from tx2tx.common.types import EventType, KeyEvent, ScreenContext
from tx2tx.input.backend import InputEvent
from tx2tx.server.keys import JumpHotkeyRuntimeConfig
from tx2tx.server.state import ServerState

logger: logging.Logger = logging.getLogger(__name__)

JumpHotkeyAction = ScreenContext | Literal["keyboard_resync"]

KEYBOARD_RESYNC_ACTION: Literal["keyboard_resync"] = "keyboard_resync"
_KEYBOARD_RESYNC_KEYSYM_LOWER: int = 0x006B
_KEYBOARD_RESYNC_KEYSYM_UPPER: int = 0x004B
_KEYBOARD_RESYNC_KEYCODE_FALLBACKS: frozenset[int] = frozenset({45})


@dataclass(frozen=True)
class HotkeyScan:
    """Result of running one tick's input events through the jump hotkey.

    Attributes:
        events: Events that are not part of a hotkey sequence, in their
            original order.
        action: What a sequence completed this tick asks for, or None.

    Example:
        >>> HotkeyScan(events=[], action=ScreenContext.WEST).action
        <ScreenContext.WEST: 'west'>
    """

    events: list[InputEvent]
    action: JumpHotkeyAction | None


@dataclass(frozen=True)
class _ReleaseOutcome:
    """What one key release meant to the jump hotkey.

    Attributes:
        consumed: Whether the release belongs to a sequence and must not be
            forwarded.
        action: Action the release completed, or None.
    """

    consumed: bool
    action: JumpHotkeyAction | None


def keyEventMatchesJumpToken_check(
    event: KeyEvent,
    expectedKeysym: int,
    altKeysyms: set[int] | frozenset[int],
    fallbackKeycodes: set[int] | frozenset[int],
) -> bool:
    """Report whether a key event is a given key of the hotkey sequence.

    Args:
        event: Key event to test.
        expectedKeysym: Keysym of the key.
        altKeysyms: Other keysyms the key may be reported as.
        fallbackKeycodes: X11 keycodes accepted regardless of keysym.

    Returns:
        True if the event's keysym or keycode identifies the key.

    Example:
        >>> slash = KeyEvent(eventType=EventType.KEY_PRESS, keycode=61, keysym=None)
        >>> keyEventMatchesJumpToken_check(slash, 0x2F, {0x1F}, {61})
        True
        >>> keyEventMatchesJumpToken_check(slash, 0x2F, {0x1F}, set())
        False
    """
    if event.keysym is not None and event.keysym == expectedKeysym:
        return True
    if event.keysym is not None and event.keysym in altKeysyms:
        return True
    return event.keycode in fallbackKeycodes


def jumpHotkeyEvents_process(
    inputEvents: list[InputEvent],
    modifierState: int,
    jumpHotkey: JumpHotkeyRuntimeConfig,
    state: ServerState,
) -> HotkeyScan:
    """Run one tick's input events through the jump hotkey.

    Args:
        inputEvents: Events captured this tick, in order.
        modifierState: X11 modifier state to use for key events that carry
            none of their own.
        jumpHotkey: Resolved hotkey binding.
        state: Server state; its jump-hotkey fields are read and updated.

    Returns:
        The events to forward and the action a completed sequence asks for.
        With the hotkey disabled, the events unchanged and no action.

    Example:
        >>> binding = JumpHotkeyRuntimeConfig(
        ...     enabled=True, prefixKeysym=0x2F, prefixModifierMask=0x4, timeoutSeconds=0.8,
        ...     actionKeysymsToContext={0x31: ScreenContext.WEST},
        ... )
        >>> sequence = [
        ...     KeyEvent(eventType=EventType.KEY_PRESS, keycode=0, keysym=0x2F, state=0x4),
        ...     KeyEvent(eventType=EventType.KEY_PRESS, keycode=0, keysym=0x31, state=0),
        ...     KeyEvent(eventType=EventType.KEY_RELEASE, keycode=0, keysym=0x31, state=0),
        ... ]
        >>> scan = jumpHotkeyEvents_process(sequence, 0x4, binding, ServerState())
        >>> (scan.events, scan.action)
        ([], <ScreenContext.WEST: 'west'>)
    """
    if not jumpHotkey.enabled:
        return HotkeyScan(events=inputEvents, action=None)

    _armExpiry_apply(state)

    filteredEvents: list[InputEvent] = []
    action: JumpHotkeyAction | None = None
    now: float = time.time()

    for inputEvent in inputEvents:
        if not isinstance(inputEvent, KeyEvent):
            filteredEvents.append(inputEvent)
            continue

        if inputEvent.eventType == EventType.KEY_RELEASE:
            outcome: _ReleaseOutcome = _keyRelease_process(inputEvent, jumpHotkey, state, now)
            if outcome.action is not None:
                action = outcome.action
            if not outcome.consumed:
                filteredEvents.append(inputEvent)
            continue

        if inputEvent.eventType != EventType.KEY_PRESS:
            filteredEvents.append(inputEvent)
            continue

        if not _keyPress_process(inputEvent, modifierState, jumpHotkey, state, now):
            filteredEvents.append(inputEvent)

    return HotkeyScan(events=filteredEvents, action=action)


def _armExpiry_apply(state: ServerState) -> None:
    """Disarm the hotkey once its timeout has passed.

    Args:
        state: Server state whose arming fields are cleared when expired.
    """
    if time.time() <= state.jumpHotkeyArmedUntil:
        return
    state.jumpHotkeyArmedUntil = 0.0
    state.jumpHotkeyPendingTargetContext = None


def _keyRelease_process(
    keyEvent: KeyEvent,
    jumpHotkey: JumpHotkeyRuntimeConfig,
    state: ServerState,
    now: float,
) -> _ReleaseOutcome:
    """Decide what one key release means to the hotkey.

    Args:
        keyEvent: The release event.
        jumpHotkey: Resolved hotkey binding.
        state: Server state; arming and swallow fields are updated.
        now: Current time, in seconds since the epoch.

    Returns:
        Whether the release is consumed, and the action it completes if any.
    """
    releasedContext: ScreenContext | None = _actionContext_resolve(keyEvent, jumpHotkey)
    if (
        releasedContext is not None
        and now <= state.jumpHotkeyArmedUntil
        and state.jumpHotkeyPendingTargetContext is not None
        and releasedContext == state.jumpHotkeyPendingTargetContext
    ):
        state.jumpHotkeyArmedUntil = 0.0
        state.jumpHotkeyPendingTargetContext = None
        logger.info("[HOTKEY] Action captured: %s", releasedContext.value.upper())
        return _ReleaseOutcome(consumed=True, action=releasedContext)

    if _keyboardResyncRelease_check(keyEvent, state, now):
        state.jumpHotkeyArmedUntil = 0.0
        state.jumpHotkeyPendingTargetContext = None
        logger.info("[HOTKEY] Action captured: KEYBOARD_RESYNC")
        return _ReleaseOutcome(consumed=True, action=KEYBOARD_RESYNC_ACTION)

    return _ReleaseOutcome(consumed=_swallowedRelease_apply(keyEvent, state), action=None)


def _keyPress_process(
    keyEvent: KeyEvent,
    modifierState: int,
    jumpHotkey: JumpHotkeyRuntimeConfig,
    state: ServerState,
    now: float,
) -> bool:
    """Decide whether one key press belongs to a hotkey sequence.

    The prefix arms the hotkey. While armed, every press is consumed, and a
    press of an action key records the context to jump to on its release.

    Args:
        keyEvent: The press event.
        modifierState: X11 modifier state to use if the event carries none.
        jumpHotkey: Resolved hotkey binding.
        state: Server state; arming and swallow fields are updated.
        now: Current time, in seconds since the epoch.

    Returns:
        True if the press is consumed and must not be forwarded.
    """
    if _prefixPress_check(keyEvent, modifierState, jumpHotkey):
        state.jumpHotkeyArmedUntil = now + jumpHotkey.timeoutSeconds
        state.jumpHotkeyPendingTargetContext = None
        _keysymSwallow_add(keyEvent.keysym, state)
        logger.info("[HOTKEY] Prefix captured")
        return True

    if now > state.jumpHotkeyArmedUntil:
        return False

    pressedContext: ScreenContext | None = _actionContext_resolve(keyEvent, jumpHotkey)
    if pressedContext is not None:
        state.jumpHotkeyPendingTargetContext = pressedContext
    _keysymSwallow_add(keyEvent.keysym, state)
    return True


def _actionContext_resolve(
    keyEvent: KeyEvent,
    jumpHotkey: JumpHotkeyRuntimeConfig,
) -> ScreenContext | None:
    """Find the context an action key selects.

    Args:
        keyEvent: Key event to look up, by keysym first and then by keycode.
        jumpHotkey: Resolved hotkey binding.

    Returns:
        The context, or None if the key is not an action key.
    """
    if keyEvent.keysym is not None and keyEvent.keysym in jumpHotkey.actionKeysymsToContext:
        return jumpHotkey.actionKeysymsToContext[keyEvent.keysym]
    if keyEvent.keycode in jumpHotkey.actionKeycodesToContext:
        return jumpHotkey.actionKeycodesToContext[keyEvent.keycode]
    return None


def _keyboardResyncRelease_check(keyEvent: KeyEvent, state: ServerState, now: float) -> bool:
    """Report whether a release completes the keyboard-resync sequence.

    Args:
        keyEvent: The release event.
        state: Server state; the hotkey must still be armed.
        now: Current time, in seconds since the epoch.

    Returns:
        True if the hotkey is armed and the key is ``k``.
    """
    if now > state.jumpHotkeyArmedUntil:
        return False
    return keyEventMatchesJumpToken_check(
        event=keyEvent,
        expectedKeysym=_KEYBOARD_RESYNC_KEYSYM_LOWER,
        altKeysyms={_KEYBOARD_RESYNC_KEYSYM_UPPER},
        fallbackKeycodes=_KEYBOARD_RESYNC_KEYCODE_FALLBACKS,
    )


def _prefixPress_check(
    keyEvent: KeyEvent,
    modifierState: int,
    jumpHotkey: JumpHotkeyRuntimeConfig,
) -> bool:
    """Report whether a press is the hotkey prefix with its modifiers held.

    Args:
        keyEvent: The press event.
        modifierState: X11 modifier state to use if the event carries none.
        jumpHotkey: Resolved hotkey binding.

    Returns:
        True if the key is the prefix and every required modifier is held.
    """
    prefixMatches: bool = keyEventMatchesJumpToken_check(
        event=keyEvent,
        expectedKeysym=jumpHotkey.prefixKeysym,
        altKeysyms=jumpHotkey.prefixAltKeysyms,
        fallbackKeycodes=jumpHotkey.prefixKeycodes,
    )
    if not prefixMatches:
        return False
    eventState: int = keyEvent.state if keyEvent.state is not None else modifierState
    return (eventState & jumpHotkey.prefixModifierMask) == jumpHotkey.prefixModifierMask


def _swallowedRelease_apply(keyEvent: KeyEvent, state: ServerState) -> bool:
    """Consume the release of a key whose press the hotkey consumed.

    Args:
        keyEvent: The release event.
        state: Server state; the keysym is removed from the swallow set.

    Returns:
        True if the release was awaited and is now consumed.
    """
    if keyEvent.keysym is None:
        return False
    if keyEvent.keysym not in state.jumpHotkeySwallowKeysyms:
        return False
    state.jumpHotkeySwallowKeysyms.discard(keyEvent.keysym)
    return True


def _keysymSwallow_add(keysym: int | None, state: ServerState) -> None:
    """Remember that the release of a consumed key press must be swallowed.

    Args:
        keysym: Keysym of the consumed press; None is ignored.
        state: Server state whose swallow set gains the keysym.
    """
    if keysym is None:
        return
    state.jumpHotkeySwallowKeysyms.add(keysym)
