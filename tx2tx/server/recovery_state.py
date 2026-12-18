"""Server recovery and CENTER revert policy.

This module owns the state and display recovery sequence used when server logic
must force a return from REMOTE to CENTER context. The workflow keeps input
unlocking and cursor restoration deterministic while isolating side-effect-heavy
operations from runtime orchestration code.
"""

from __future__ import annotations

import time
from typing import Protocol

from tx2tx.common.types import Position, Screen, ScreenContext
from tx2tx.input.backend import DisplayBackend
from tx2tx.input.pointer import PointerTracker
from tx2tx.server.state import RuntimeStateProtocol

__all__ = [
    "centerRevertEntryPosition_get",
    "cursorShowForCenterRevert_apply",
    "cursorWarpForCenterRevert_attempt",
    "displayUngrabForCenterRevert_attempt",
    "localInputUnlock_bestEffort",
    "runtimeStateForCenterRevert_update",
    "state_revertToCenter",
]

_REVERT_ENTRY_OFFSET_PX: int = 30
_UNGRAB_SETTLE_SECONDS: float = 0.05
_CURSOR_SHOW_SETTLE_SECONDS: float = 0.05


class LoggerProtocol(Protocol):
    """Minimal logger contract for recovery policy."""

    def info(self, msg: str, *args: object) -> None:
        """Emit info-level message."""
        ...

    def warning(self, msg: str, *args: object) -> None:
        """Emit warning-level message."""
        ...

    def error(self, msg: str, *args: object) -> None:
        """Emit error-level message."""
        ...


def state_revertToCenter(
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    position: Position,
    pointerTracker: PointerTracker,
    runtimeState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Revert runtime from REMOTE context back to CENTER safely.

    Args:
        displayManager:
            Active display backend.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        pointerTracker:
            Pointer tracker to reset after revert.
        runtimeState:
            Mutable runtime-state instance.
        logger:
            Runtime logger.
    """
    if runtimeState.context == ScreenContext.CENTER:
        return

    logger.warning("[SAFETY] Reverting from %s to CENTER", runtimeState.context.value.upper())

    previousContext: ScreenContext = runtimeStateForCenterRevert_update(runtimeState)
    entryPosition: Position = centerRevertEntryPosition_get(
        previousContext=previousContext,
        currentPosition=position,
        screenGeometry=screenGeometry,
    )

    try:
        displayUngrabForCenterRevert_attempt(displayManager, logger)
        cursorShowForCenterRevert_apply(displayManager)
        cursorWarpForCenterRevert_attempt(displayManager, entryPosition, logger)
        pointerTracker.tracking_reset()
        logger.info(
            "[STATE] → CENTER (revert) - Cursor at (%s, %s)", entryPosition.x, entryPosition.y
        )
    except Exception as exc:
        logger.error("Emergency revert failed: %s", exc)
        localInputUnlock_bestEffort(displayManager)


def runtimeStateForCenterRevert_update(runtimeState: RuntimeStateProtocol) -> ScreenContext:
    """Update runtime state fields for forced transition into CENTER.

    Args:
        runtimeState:
            Mutable runtime-state instance.

    Returns:
        Previous context before switching to CENTER.
    """
    runtimeState.boundaryCrossed_clear()
    runtimeState.lastSentPosition = None
    runtimeState.activeRemoteClientName = None

    previousContext: ScreenContext = runtimeState.context
    runtimeState.context = ScreenContext.CENTER
    runtimeState.lastCenterSwitchTime = time.time()
    return previousContext


def centerRevertEntryPosition_get(
    previousContext: ScreenContext,
    currentPosition: Position,
    screenGeometry: Screen,
) -> Position:
    """Calculate safe CENTER entry position based on previous REMOTE context.

    Args:
        previousContext:
            Context prior to revert.
        currentPosition:
            Current pointer position.
        screenGeometry:
            Local screen geometry.

    Returns:
        Entry position located safely inside local display bounds.
    """
    if previousContext == ScreenContext.WEST:
        return Position(x=_REVERT_ENTRY_OFFSET_PX, y=currentPosition.y)
    if previousContext == ScreenContext.EAST:
        return Position(x=screenGeometry.width - _REVERT_ENTRY_OFFSET_PX, y=currentPosition.y)
    if previousContext == ScreenContext.NORTH:
        return Position(x=currentPosition.x, y=_REVERT_ENTRY_OFFSET_PX)
    return Position(x=currentPosition.x, y=screenGeometry.height - _REVERT_ENTRY_OFFSET_PX)


def displayUngrabForCenterRevert_attempt(
    displayManager: DisplayBackend,
    logger: LoggerProtocol,
) -> None:
    """Attempt keyboard/pointer ungrab sequence before CENTER warp.

    Args:
        displayManager:
            Active display backend.
        logger:
            Runtime logger.
    """
    try:
        displayManager.keyboard_ungrab()
        displayManager.pointer_ungrab()
        displayManager.connection_sync()
        time.sleep(_UNGRAB_SETTLE_SECONDS)
    except Exception as exc:
        logger.warning("Ungrab failed: %s", exc)


def cursorShowForCenterRevert_apply(displayManager: DisplayBackend) -> None:
    """Ensure cursor is visible before final CENTER entry warp.

    Args:
        displayManager:
            Active display backend.
    """
    displayManager.cursor_show()
    displayManager.connection_sync()
    time.sleep(_CURSOR_SHOW_SETTLE_SECONDS)


def cursorWarpForCenterRevert_attempt(
    displayManager: DisplayBackend,
    entryPosition: Position,
    logger: LoggerProtocol,
) -> None:
    """Attempt final cursor warp to post-revert CENTER entry position.

    Args:
        displayManager:
            Active display backend.
        entryPosition:
            Calculated safe CENTER entry position.
        logger:
            Runtime logger.
    """
    try:
        logger.info(
            "[WARP RETURN] Teleporting to entry position (%s, %s)",
            entryPosition.x,
            entryPosition.y,
        )
        displayManager.cursorPosition_set(entryPosition)
        displayManager.connection_sync()
    except Exception as exc:
        logger.error("Warp failed during revert: %s", exc)


def localInputUnlock_bestEffort(displayManager: DisplayBackend) -> None:
    """Best-effort local input unlock fallback for failed revert sequence.

    Args:
        displayManager:
            Active display backend.
    """
    try:
        displayManager.cursor_show()
        displayManager.keyboard_ungrab()
        displayManager.pointer_ungrab()
    except Exception:
        pass
