"""Server transition-policy implementation.

This module owns CENTER<->REMOTE transition policy and REMOTE-mode dispatch
behavior. It is intentionally isolated from polling-loop mechanics so the
runtime loop can stay orchestration-focused.

Policy responsibilities:
1. Resolve edge-triggered context transitions.
2. Enter and leave REMOTE context with safety invariants.
3. Route pointer and input events to the correct client.
4. Enforce early-wayland warp and return-boundary behavior.
5. Apply jump-hotkey actions and panic-key fallbacks.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

from tx2tx.common.config import Config
from tx2tx.common.settings import settings
from tx2tx.common.types import (
    Direction,
    EventType,
    KeyEvent,
    MouseEvent,
    NormalizedPoint,
    Position,
    Screen,
    ScreenContext,
)
from tx2tx.input.backend import DisplayBackend, InputCapturer, InputEvent
from tx2tx.input.pointer import PointerTracker
from tx2tx.protocol.message import Message, MessageBuilder
from tx2tx.server.network import ClientConnection, ServerNetwork
from tx2tx.server.runtime_loop import JumpHotkeyAction, JumpHotkeyConfigProtocol
from tx2tx.server.state import RuntimeStateProtocol

_REMOTE_RETURN_GUARD_SECONDS: float = 0.6

__all__ = [
    "TransitionCallbacks",
    "centerContext_process",
    "contextFromDirection_get",
    "jumpHotkeyAction_apply",
    "remoteContextEnter_process",
    "remoteContext_process",
    "remoteInputEvents_send",
    "remoteMotionPosition_send",
    "remoteReturnBoundary_check",
    "remoteReturn_process",
    "remoteTargetClientName_get",
    "remoteWarpEnforcement_apply",
    "transitionParkingPosition_get",
    "transitionTargetClient_resolve",
]


class LoggerProtocol(Protocol):
    """Minimal logging contract used by transition policy."""

    def debug(self, msg: str, *args: object) -> None:
        """Emit debug-level log message."""
        ...

    def info(self, msg: str, *args: object) -> None:
        """Emit info-level log message."""
        ...

    def warning(self, msg: str, *args: object) -> None:
        """Emit warning-level log message."""
        ...

    def error(self, msg: str, *args: object, exc_info: bool = False) -> None:
        """Emit error-level log message."""
        ...


class PanicKeyCheckProtocol(Protocol):
    """Panic-key evaluator callback contract."""

    def __call__(
        self,
        events: list[InputEvent],
        panicKeysyms: set[int],
        requiredModifiers: int,
        currentModifiers: int,
    ) -> bool:
        """Return True when panic key sequence is active."""
        ...


class JumpHotkeyEventsProcessProtocol(Protocol):
    """Jump-hotkey parser callback contract."""

    def __call__(
        self,
        inputEvents: list[InputEvent],
        modifierState: int,
        jumpHotkey: JumpHotkeyConfigProtocol,
    ) -> tuple[list[InputEvent], JumpHotkeyAction | None]:
        """Return filtered events and optional jump action."""
        ...


class JumpHotkeyActionApplyProtocol(Protocol):
    """Jump-hotkey action callback contract."""

    def __call__(
        self,
        action: JumpHotkeyAction,
        network: ServerNetwork,
        displayManager: DisplayBackend,
        pointerTracker: PointerTracker,
        screenGeometry: Screen,
        position: Position,
        contextToClient: dict[ScreenContext, str],
    ) -> bool:
        """Apply resolved jump action and return handled state."""
        ...


class StateRevertToCenterProtocol(Protocol):
    """CENTER revert callback contract."""

    def __call__(
        self,
        displayManager: DisplayBackend,
        screenGeometry: Screen,
        position: Position,
        pointerTracker: PointerTracker,
    ) -> None:
        """Revert server from REMOTE context back to CENTER."""
        ...


class RemoteWarpEnforcementApplyProtocol(Protocol):
    """REMOTE warp-enforcement callback contract."""

    def __call__(
        self,
        displayManager: DisplayBackend,
        screenGeometry: Screen,
        position: Position,
        x11native: bool,
    ) -> bool:
        """Return True when enforcement warps pointer and consumes step."""
        ...


class RemoteInputEventsSendProtocol(Protocol):
    """REMOTE input-forwarding callback contract."""

    def __call__(
        self,
        network: ServerNetwork,
        targetClientName: str,
        screenGeometry: Screen,
        inputEvents: list[InputEvent],
        displayManager: DisplayBackend,
        pointerTracker: PointerTracker,
        position: Position,
    ) -> None:
        """Forward input events to remote destination."""
        ...


@dataclass
class TransitionCallbacks:
    """Injected behavior hooks required by transition policy.

    Attributes:
        panicKey_check:
            Panic-key evaluator.
        jumpHotkeyEvents_process:
            Jump-hotkey parser.
        jumpHotkeyAction_apply:
            Jump-hotkey action applier.
        state_revertToCenter:
            CENTER safety revert routine.
        remoteWarpEnforcement_apply:
            REMOTE warp-enforcement routine.
        remoteInputEvents_send:
            REMOTE input-forwarding routine.
    """

    panicKey_check: PanicKeyCheckProtocol
    jumpHotkeyEvents_process: JumpHotkeyEventsProcessProtocol
    jumpHotkeyAction_apply: JumpHotkeyActionApplyProtocol
    state_revertToCenter: StateRevertToCenterProtocol
    remoteWarpEnforcement_apply: RemoteWarpEnforcementApplyProtocol
    remoteInputEvents_send: RemoteInputEventsSendProtocol


def contextFromDirection_get(direction: Direction) -> ScreenContext | None:
    """Convert pointer boundary direction to logical target context.

    Args:
        direction:
            Boundary transition direction.

    Returns:
        Target logical context or `None` when direction is unsupported.
    """
    directionToContext: dict[Direction, ScreenContext] = {
        Direction.LEFT: ScreenContext.WEST,
        Direction.RIGHT: ScreenContext.EAST,
        Direction.TOP: ScreenContext.NORTH,
        Direction.BOTTOM: ScreenContext.SOUTH,
    }
    return directionToContext.get(direction)


def transitionTargetClient_resolve(
    network: ServerNetwork,
    newContext: ScreenContext,
    contextToClient: dict[ScreenContext, str],
    logger: LoggerProtocol,
) -> tuple[str, ClientConnection] | None:
    """Resolve connected target client for a requested context.

    Args:
        network:
            Active server network.
        newContext:
            Desired destination context.
        contextToClient:
            Configured context-to-client routing map.
        logger:
            Runtime logger.

    Returns:
        `(targetClientName, target_client_connection)` or `None`.
    """
    targetClientName: str | None = contextToClient.get(newContext)
    if not targetClientName:
        logger.error("No client configured for %s", newContext.value)
        return None

    targetClient: ClientConnection | None = network.clientByName_get(targetClientName)
    if targetClient is None:
        connectedNames: list[str | None] = [client.name for client in network.clients]
        logger.error(
            "Transition blocked: target '%s' unresolved. Connected clients: %s",
            targetClientName,
            connectedNames,
        )
        return None
    return targetClientName, targetClient


def transitionParkingPosition_get(
    direction: Direction,
    transitionPosition: Position,
    screenGeometry: Screen,
) -> Position:
    """Compute local parking position after CENTER->REMOTE transition.

    Args:
        direction:
            Boundary direction that triggered transition.
        transitionPosition:
            Pointer position at boundary crossing.
        screenGeometry:
            Local screen geometry.

    Returns:
        Cursor parking position near opposite edge for compositor containment.
    """
    parkingOffset: int = 30
    if direction == Direction.LEFT:
        return Position(x=screenGeometry.width - parkingOffset, y=transitionPosition.y)
    if direction == Direction.RIGHT:
        return Position(x=parkingOffset, y=transitionPosition.y)
    if direction == Direction.TOP:
        return Position(x=transitionPosition.x, y=screenGeometry.height - parkingOffset)
    return Position(x=transitionPosition.x, y=parkingOffset)


def _parkingPositionFromContext_get(
    targetContext: ScreenContext,
    position: Position,
    screenGeometry: Screen,
    centerParkingEnabled: bool = False,
) -> Position:
    """Resolve parking position for explicit target context.

    Args:
        targetContext:
            Destination context.
        position:
            Current pointer position.
        screenGeometry:
            Local screen geometry.
        centerParkingEnabled:
            Whether to park at local screen center instead of context seam.

    Returns:
        Parking position for immediate REMOTE context entry.
    """
    if centerParkingEnabled:
        return Position(
            x=screenGeometry.width // 2,
            y=screenGeometry.height // 2,
        )
    if targetContext == ScreenContext.WEST:
        return Position(x=screenGeometry.width - 30, y=position.y)
    if targetContext == ScreenContext.EAST:
        return Position(x=30, y=position.y)
    if targetContext == ScreenContext.NORTH:
        return Position(x=position.x, y=screenGeometry.height - 30)
    return Position(x=position.x, y=30)


def remoteContextEnter_process(
    network: ServerNetwork,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    targetContext: ScreenContext,
    position: Position,
    contextToClient: dict[ScreenContext, str],
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
    centerParkingEnabled: bool = False,
) -> bool:
    """Transition from CENTER into specific REMOTE context.

    Args:
        network:
            Active server network.
        displayManager:
            Display backend used for pointer/input grabs.
        pointerTracker:
            Pointer tracker to reset after warp.
        screenGeometry:
            Local screen geometry.
        targetContext:
            Destination REMOTE context.
        position:
            Current pointer position.
        contextToClient:
            Context-to-client routing map.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.
        centerParkingEnabled:
            Whether to park pointer at local screen center on entry.

    Returns:
        `True` when transition succeeds, otherwise `False`.
    """
    if targetContext == ScreenContext.CENTER:
        return True

    resolvedTarget: tuple[str, ClientConnection] | None = transitionTargetClient_resolve(
        network=network,
        newContext=targetContext,
        contextToClient=contextToClient,
        logger=logger,
    )
    if resolvedTarget is None:
        return False

    targetClientName: str = resolvedTarget[0]
    warpPos: Position = _parkingPositionFromContext_get(
        targetContext=targetContext,
        position=position,
        screenGeometry=screenGeometry,
        centerParkingEnabled=centerParkingEnabled,
    )

    serverState.context = targetContext
    serverState.activeRemoteClientName = targetClientName
    logger.debug("[CONTEXT] Changed to %s", targetContext.value.upper())
    logger.info(
        "[WARP] Parking cursor at (%s, %s) for %s",
        warpPos.x,
        warpPos.y,
        targetContext.value,
    )

    displayManager.cursorPosition_set(warpPos)
    displayManager.keyboard_grab()
    displayManager.pointer_grab()
    displayManager.cursor_hide()

    pointerTracker.tracking_reset()
    serverState.lastSentPosition = None
    serverState.lastRemoteSwitchTime = time.time()
    logger.info("[STATE] → %s context", targetContext.value.upper())
    return True


def jumpHotkeyAction_apply(
    action: JumpHotkeyAction,
    network: ServerNetwork,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    position: Position,
    contextToClient: dict[ScreenContext, str],
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
    state_revertToCenter: StateRevertToCenterProtocol,
) -> bool:
    """Apply jump-hotkey transition request.

    Args:
        action:
            Requested hotkey action (`ScreenContext` jump or keyboard re-sync).
        network:
            Active server network.
        displayManager:
            Display backend.
        pointerTracker:
            Pointer tracker.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        contextToClient:
            Context-to-client routing map.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.
        state_revertToCenter:
            Callback used for safety reversion to CENTER.

    Returns:
        `True` when request was handled.
    """
    if action == "keyboard_resync":
        logger.info("[HOTKEY] Forcing keyboard re-sync")
        displayManager.keyboard_ungrab()
        displayManager.keyboard_grab()
        return True

    targetContext: ScreenContext = action
    if targetContext == ScreenContext.CENTER:
        if serverState.context != ScreenContext.CENTER:
            logger.info("[HOTKEY] Jumping to CENTER")
            state_revertToCenter(displayManager, screenGeometry, position, pointerTracker)
        return True

    if serverState.context != ScreenContext.CENTER and serverState.context != targetContext:
        logger.info(
            "[HOTKEY] Switching remote context %s -> %s",
            serverState.context.value.upper(),
            targetContext.value.upper(),
        )
        state_revertToCenter(displayManager, screenGeometry, position, pointerTracker)
        position = pointerTracker.position_query()

    if serverState.context == targetContext:
        return True

    logger.info("[HOTKEY] Jumping to %s", targetContext.value.upper())
    return remoteContextEnter_process(
        network=network,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        targetContext=targetContext,
        position=position,
        contextToClient=contextToClient,
        serverState=serverState,
        logger=logger,
        centerParkingEnabled=True,
    )


def centerContext_process(
    network: ServerNetwork,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    position: Position,
    velocity: float,
    contextToClient: dict[ScreenContext, str],
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Process CENTER-context boundary transitions.

    Args:
        network:
            Active server network.
        displayManager:
            Display backend.
        pointerTracker:
            Pointer tracker.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        velocity:
            Current pointer velocity.
        contextToClient:
            Context-to-client routing map.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.
    """
    if _hysteresisActive_check(serverState):
        return

    transition = pointerTracker.boundary_detect(position, screenGeometry)
    if transition is None:
        return

    targetContext: ScreenContext | None = contextFromDirection_get(transition.direction)
    if targetContext is None:
        logger.error("Invalid transition direction: %s", transition.direction)
        return

    _transitionTelemetry_log(
        transition.position,
        transition.direction,
        velocity,
        targetContext,
        logger,
    )
    _transitionEnter_attempt(
        network=network,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        transitionPosition=transition.position,
        targetContext=targetContext,
        contextToClient=contextToClient,
        serverState=serverState,
        logger=logger,
    )


def _hysteresisActive_check(serverState: RuntimeStateProtocol) -> bool:
    """Check whether center transition hysteresis is currently active.

    Args:
        serverState:
            Mutable server state singleton.

    Returns:
        `True` when hysteresis delay has not elapsed.
    """
    elapsedSinceCenterSwitch: float = time.time() - serverState.lastCenterSwitchTime
    return elapsedSinceCenterSwitch < settings.HYSTERESIS_DELAY_SEC


def _transitionTelemetry_log(
    transitionPosition: Position,
    transitionDirection: Direction,
    velocity: float,
    targetContext: ScreenContext,
    logger: LoggerProtocol,
) -> None:
    """Emit transition telemetry for edge crossing event.

    Args:
        transitionPosition:
            Boundary crossing position.
        transitionDirection:
            Crossing direction.
        velocity:
            Pointer velocity at crossing.
        targetContext:
            Destination context.
        logger:
            Runtime logger.
    """
    logger.info(
        "[TRANSITION] Boundary crossed: pos=(%s,%s), velocity=%.1fpx/s, direction=%s, CENTER → %s",
        transitionPosition.x,
        transitionPosition.y,
        velocity,
        transitionDirection.value.upper(),
        targetContext.value.upper(),
    )


def _transitionEnter_attempt(
    network: ServerNetwork,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    transitionPosition: Position,
    targetContext: ScreenContext,
    contextToClient: dict[ScreenContext, str],
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Attempt REMOTE context entry and apply safety rollback on failure.

    Args:
        network:
            Active server network.
        displayManager:
            Display backend.
        pointerTracker:
            Pointer tracker.
        screenGeometry:
            Local screen geometry.
        transitionPosition:
            Boundary crossing position.
        targetContext:
            Desired destination context.
        contextToClient:
            Context-to-client routing map.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.
    """
    try:
        startTime: float = time.time()
        transitionSuccess: bool = remoteContextEnter_process(
            network=network,
            displayManager=displayManager,
            pointerTracker=pointerTracker,
            screenGeometry=screenGeometry,
            targetContext=targetContext,
            position=transitionPosition,
            contextToClient=contextToClient,
            serverState=serverState,
            logger=logger,
            centerParkingEnabled=False,
        )
        if not transitionSuccess:
            return
        logger.info("[TIMING] transition_enter: %.3f sec", time.time() - startTime)
    except Exception as exc:
        logger.error("Transition failed: %s", exc, exc_info=True)
        _transitionFailure_recover(displayManager, serverState, logger)


def _transitionFailure_recover(
    displayManager: DisplayBackend,
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Recover to CENTER state after transition setup failure.

    Args:
        displayManager:
            Display backend.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.
    """
    try:
        displayManager.keyboard_ungrab()
        displayManager.pointer_ungrab()
        displayManager.cursor_show()
    except Exception:
        pass
    serverState.context = ScreenContext.CENTER
    serverState.activeRemoteClientName = None
    serverState.lastCenterSwitchTime = time.time()
    logger.warning("Reverted to CENTER after failed transition")


def remoteTargetClientName_get(
    contextToClient: dict[ScreenContext, str],
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> str | None:
    """Resolve active remote target client name from state and mapping.

    Args:
        contextToClient:
            Context-to-client routing map.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.

    Returns:
        Active target client name or `None`.
    """
    contextTargetName: str | None = contextToClient.get(serverState.context)
    if contextTargetName is not None:
        if serverState.activeRemoteClientName != contextTargetName:
            if serverState.activeRemoteClientName is not None:
                logger.warning(
                    "Correcting stale remote target '%s' -> '%s' for context '%s'",
                    serverState.activeRemoteClientName,
                    contextTargetName,
                    serverState.context.value,
                )
            serverState.activeRemoteClientName = contextTargetName
        return contextTargetName
    return serverState.activeRemoteClientName


def remoteWarpEnforcement_apply(
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    position: Position,
    x11native: bool,
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> bool:
    """Enforce early REMOTE warp when compositor drifts pointer post-transition.

    Args:
        displayManager:
            Display backend.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        x11native:
            Native X11 mode flag.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.

    Returns:
        `True` when enforcement warped pointer and caller should return early.
    """
    if not settings.REMOTE_WARP_ENFORCEMENT_ENABLED:
        return False
    if x11native or displayManager.sessionNative_check():
        return False
    if (time.time() - serverState.lastRemoteSwitchTime) >= 0.5:
        return False

    targetPos: Position | None = _remoteEnforcementTargetPosition_get(
        serverState.context,
        position,
        screenGeometry,
    )
    if targetPos is None:
        return False
    if abs(position.x - targetPos.x) <= 100:
        return False

    logger.info(
        "[ENFORCE] Cursor at (%s,%s), enforcing warp to (%s,%s)",
        position.x,
        position.y,
        targetPos.x,
        targetPos.y,
    )
    displayManager.cursorPosition_set(targetPos)
    time.sleep(0.01)
    return True


def _remoteEnforcementTargetPosition_get(
    context: ScreenContext,
    position: Position,
    screenGeometry: Screen,
) -> Position | None:
    """Resolve temporary enforcement target for current REMOTE context.

    Args:
        context:
            Active remote context.
        position:
            Current pointer position.
        screenGeometry:
            Local screen geometry.

    Returns:
        Enforcement target position or `None` when not applicable.
    """
    if context == ScreenContext.WEST:
        return Position(x=screenGeometry.width - 3, y=position.y)
    if context == ScreenContext.EAST:
        return Position(x=2, y=position.y)
    return None


def remoteReturnBoundary_check(
    context: ScreenContext,
    position: Position,
    screenGeometry: Screen,
) -> bool:
    """Check if pointer reached REMOTE->CENTER return boundary.

    Args:
        context:
            Active remote context.
        position:
            Current pointer position.
        screenGeometry:
            Local screen geometry.

    Returns:
        `True` when return boundary is reached.
    """
    if context == ScreenContext.WEST:
        return position.x >= screenGeometry.width - 1
    if context == ScreenContext.EAST:
        return position.x <= 0
    if context == ScreenContext.NORTH:
        return position.y >= screenGeometry.height - 1
    if context == ScreenContext.SOUTH:
        return position.y <= 0
    return False


def remoteReturn_process(
    network: ServerNetwork,
    targetClientName: str | None,
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    position: Position,
    pointerTracker: PointerTracker,
    state_revertToCenter: StateRevertToCenterProtocol,
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Process REMOTE->CENTER return transition.

    Args:
        network:
            Active server network.
        targetClientName:
            Current destination client name.
        displayManager:
            Display backend.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        pointerTracker:
            Pointer tracker.
        state_revertToCenter:
            CENTER safety revert callback.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.
    """
    logger.info(
        "[BOUNDARY] Returning from %s at (%s, %s)",
        serverState.context.value.upper(),
        position.x,
        position.y,
    )
    try:
        _remoteSoftwareCursor_hide(network, targetClientName)
        state_revertToCenter(displayManager, screenGeometry, position, pointerTracker)
    except Exception as exc:
        logger.error("Return transition failed: %s", exc, exc_info=True)
        serverState.context = ScreenContext.CENTER
        _localInputUnlock_bestEffort(displayManager)


def _remoteSoftwareCursor_hide(
    network: ServerNetwork,
    targetClientName: str | None,
) -> None:
    """Hide remote software cursor during REMOTE->CENTER return.

    Args:
        network:
            Active server network.
        targetClientName:
            Current destination client name.
    """
    if targetClientName is None:
        return
    hideEvent = MouseEvent(
        eventType=EventType.MOUSE_MOVE,
        normalizedPoint=NormalizedPoint(x=-1.0, y=-1.0),
    )
    hideMsg = MessageBuilder.mouseEventMessage_create(hideEvent)
    network.messageToClient_send(targetClientName, hideMsg)


def _localInputUnlock_bestEffort(displayManager: DisplayBackend) -> None:
    """Best-effort local input unlock used after transition failure.

    Args:
        displayManager:
            Display backend.
    """
    try:
        displayManager.cursor_show()
        displayManager.keyboard_ungrab()
        displayManager.pointer_ungrab()
    except Exception:
        pass


def remoteMotionPosition_send(
    network: ServerNetwork,
    targetClientName: str,
    screenGeometry: Screen,
    position: Position,
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    state_revertToCenter: StateRevertToCenterProtocol,
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> bool:
    """Send pointer move event to active remote client when position changed.

    Args:
        network:
            Active server network.
        targetClientName:
            Destination client name.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        displayManager:
            Display backend.
        pointerTracker:
            Pointer tracker.
        state_revertToCenter:
            CENTER safety revert callback.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.

    Returns:
        `True` when caller may continue event processing.
    """
    if not serverState.positionChanged_check(position):
        return True

    logger.debug("[MOUSE] Sending pos (%s, %s) to %s", position.x, position.y, targetClientName)
    normalizedPoint: NormalizedPoint = screenGeometry.coordinates_normalize(position)
    mouseEvent = MouseEvent(
        eventType=EventType.MOUSE_MOVE,
        normalizedPoint=normalizedPoint,
    )
    moveMsg: Message = MessageBuilder.mouseEventMessage_create(mouseEvent)
    if network.messageToClient_send(targetClientName, moveMsg):
        serverState.lastSentPosition_update(position)
        return True

    connectedNames: list[str | None] = [client.name for client in network.clients]
    logger.error(
        "Failed to send movement to '%s'. Connected clients: %s. Reverting.",
        targetClientName,
        connectedNames,
    )
    state_revertToCenter(displayManager, screenGeometry, position, pointerTracker)
    return False


def remoteInputEvents_send(
    network: ServerNetwork,
    targetClientName: str,
    screenGeometry: Screen,
    inputEvents: list[InputEvent],
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    position: Position,
    state_revertToCenter: StateRevertToCenterProtocol,
    logger: LoggerProtocol,
) -> None:
    """Forward captured keyboard/button events to active remote client.

    Args:
        network:
            Active server network.
        targetClientName:
            Destination client name.
        screenGeometry:
            Local screen geometry.
        inputEvents:
            Captured input event list.
        displayManager:
            Display backend.
        pointerTracker:
            Pointer tracker.
        position:
            Current pointer position.
        state_revertToCenter:
            CENTER safety revert callback.
        logger:
            Runtime logger.
    """
    for event in inputEvents:
        message: Message | None = _inputEventMessage_build(event, screenGeometry, logger)
        if message is None:
            continue
        if network.messageToClient_send(targetClientName, message):
            continue
        logger.error("Failed to send %s to %s", event.eventType.value, targetClientName)
        state_revertToCenter(displayManager, screenGeometry, position, pointerTracker)
        break


def _inputEventMessage_build(
    event: InputEvent,
    screenGeometry: Screen,
    logger: LoggerProtocol,
) -> Message | None:
    """Build outbound protocol message for one captured input event.

    Args:
        event:
            Captured input event.
        screenGeometry:
            Local screen geometry.
        logger:
            Runtime logger.

    Returns:
        Outbound protocol message or `None` when event is unsupported.
    """
    if isinstance(event, MouseEvent) and event.position:
        normalizedPosition: NormalizedPoint = screenGeometry.coordinates_normalize(event.position)
        normalizedEvent = MouseEvent(
            eventType=event.eventType,
            normalizedPoint=normalizedPosition,
            button=event.button,
        )
        logger.debug("[BUTTON] %s button=%s", event.eventType.value, event.button)
        return MessageBuilder.mouseEventMessage_create(normalizedEvent)
    if isinstance(event, KeyEvent):
        logger.debug("[KEY] %s keycode=%s", event.eventType.value, event.keycode)
        return MessageBuilder.keyEventMessage_create(event)
    return None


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
    callbacks: TransitionCallbacks,
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Execute one REMOTE-context processing step.

    Args:
        network:
            Active server network.
        displayManager:
            Display backend.
        pointerTracker:
            Pointer tracker.
        screenGeometry:
            Local screen geometry.
        config:
            Loaded server config.
        position:
            Current pointer position.
        velocity:
            Current pointer velocity.
        contextToClient:
            Context-to-client routing map.
        x11native:
            Native X11 mode flag.
        inputCapturer:
            Input capture backend.
        panicKeysyms:
            Panic-key keysyms.
        panicModifiers:
            Panic-key modifier mask.
        jumpHotkey:
            Runtime jump-hotkey config.
        callbacks:
            Behavior callbacks for panic/jump/revert operations.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.
    """
    targetClientName: str | None = remoteTargetClientName_get(
        contextToClient=contextToClient,
        serverState=serverState,
        logger=logger,
    )
    if targetClientName is None:
        _remoteUnmappedTarget_recover(
            inputCapturer=inputCapturer,
            displayManager=displayManager,
            screenGeometry=screenGeometry,
            position=position,
            pointerTracker=pointerTracker,
            callbacks=callbacks,
            serverState=serverState,
            logger=logger,
        )
        return

    if _remoteWarpEnforcedAndHandled(
        displayManager=displayManager,
        screenGeometry=screenGeometry,
        position=position,
        x11native=x11native,
        targetClientName=targetClientName,
        network=network,
        inputCapturer=inputCapturer,
        panicKeysyms=panicKeysyms,
        panicModifiers=panicModifiers,
        jumpHotkey=jumpHotkey,
        contextToClient=contextToClient,
        pointerTracker=pointerTracker,
        callbacks=callbacks,
        serverState=serverState,
        logger=logger,
    ):
        return

    if _remoteReturnTriggered_check(
        context=serverState.context,
        position=position,
        screenGeometry=screenGeometry,
        velocity=velocity,
        velocityThreshold=config.server.velocityThreshold,
        remoteSwitchAgeSeconds=(time.time() - serverState.lastRemoteSwitchTime),
    ):
        remoteReturn_process(
            network=network,
            targetClientName=targetClientName,
            displayManager=displayManager,
            screenGeometry=screenGeometry,
            position=position,
            pointerTracker=pointerTracker,
            state_revertToCenter=callbacks.state_revertToCenter,
            serverState=serverState,
            logger=logger,
        )
        return

    motionSent: bool = remoteMotionPosition_send(
        network=network,
        targetClientName=targetClientName,
        screenGeometry=screenGeometry,
        position=position,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        state_revertToCenter=callbacks.state_revertToCenter,
        serverState=serverState,
        logger=logger,
    )
    if not motionSent:
        return

    _remoteInputPhase_process(
        network=network,
        targetClientName=targetClientName,
        inputCapturer=inputCapturer,
        panicKeysyms=panicKeysyms,
        panicModifiers=panicModifiers,
        jumpHotkey=jumpHotkey,
        contextToClient=contextToClient,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        position=position,
        callbacks=callbacks,
        logger=logger,
    )


def _remoteUnmappedTarget_recover(
    inputCapturer: InputCapturer,
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    position: Position,
    pointerTracker: PointerTracker,
    callbacks: TransitionCallbacks,
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Recover when current REMOTE context has no resolvable target client.

    Args:
        inputCapturer:
            Input capture backend.
        displayManager:
            Display backend.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        pointerTracker:
            Pointer tracker.
        callbacks:
            Behavior callbacks.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.
    """
    _, _ = inputCapturer.inputEvents_read()
    logger.error(
        "Active context %s has no connected client, reverting",
        serverState.context.value,
    )
    callbacks.state_revertToCenter(displayManager, screenGeometry, position, pointerTracker)


def _remoteWarpEnforcedAndHandled(
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    position: Position,
    x11native: bool,
    targetClientName: str,
    network: ServerNetwork,
    inputCapturer: InputCapturer,
    panicKeysyms: set[int],
    panicModifiers: int,
    jumpHotkey: JumpHotkeyConfigProtocol,
    contextToClient: dict[ScreenContext, str],
    pointerTracker: PointerTracker,
    callbacks: TransitionCallbacks,
    serverState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> bool:
    """Handle early-return branch when REMOTE warp enforcement is applied.

    Args:
        displayManager:
            Display backend.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        x11native:
            Native X11 mode flag.
        targetClientName:
            Destination client name.
        network:
            Active server network.
        inputCapturer:
            Input capture backend.
        panicKeysyms:
            Panic-key keysyms.
        panicModifiers:
            Panic-key modifier mask.
        jumpHotkey:
            Runtime jump-hotkey config.
        contextToClient:
            Context-to-client routing map.
        pointerTracker:
            Pointer tracker.
        callbacks:
            Behavior callbacks.
        serverState:
            Mutable server state singleton.
        logger:
            Runtime logger.

    Returns:
        `True` when branch consumed processing and caller should return.
    """
    warpEnforced: bool = callbacks.remoteWarpEnforcement_apply(
        displayManager=displayManager,
        screenGeometry=screenGeometry,
        position=position,
        x11native=x11native,
    )
    if not warpEnforced:
        return False

    _remoteInputPhase_process(
        network=network,
        targetClientName=targetClientName,
        inputCapturer=inputCapturer,
        panicKeysyms=panicKeysyms,
        panicModifiers=panicModifiers,
        jumpHotkey=jumpHotkey,
        contextToClient=contextToClient,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        position=position,
        callbacks=callbacks,
        logger=logger,
    )
    return True


def _remoteReturnTriggered_check(
    context: ScreenContext,
    position: Position,
    screenGeometry: Screen,
    velocity: float,
    velocityThreshold: float,
    remoteSwitchAgeSeconds: float,
) -> bool:
    """Evaluate whether REMOTE->CENTER return boundary and velocity are satisfied.

    Args:
        context:
            Active remote context.
        position:
            Current pointer position.
        screenGeometry:
            Local screen geometry.
        velocity:
            Current pointer velocity.
        velocityThreshold:
            Configured threshold for edge resistance.
        remoteSwitchAgeSeconds:
            Elapsed seconds since entering current REMOTE context.

    Returns:
        `True` when return conditions are satisfied.
    """
    if remoteSwitchAgeSeconds < _REMOTE_RETURN_GUARD_SECONDS:
        return False
    atReturnBoundary: bool = remoteReturnBoundary_check(context, position, screenGeometry)
    if not atReturnBoundary:
        return False
    return velocity >= (velocityThreshold * 0.5)


def _remoteInputPhase_process(
    network: ServerNetwork,
    targetClientName: str,
    inputCapturer: InputCapturer,
    panicKeysyms: set[int],
    panicModifiers: int,
    jumpHotkey: JumpHotkeyConfigProtocol,
    contextToClient: dict[ScreenContext, str],
    displayManager: DisplayBackend,
    pointerTracker: PointerTracker,
    screenGeometry: Screen,
    position: Position,
    callbacks: TransitionCallbacks,
    logger: LoggerProtocol,
) -> None:
    """Process REMOTE input phase: capture, hotkey/panic checks, and forwarding.

    Args:
        network:
            Active server network.
        targetClientName:
            Destination client name.
        inputCapturer:
            Input capture backend.
        panicKeysyms:
            Panic-key keysyms.
        panicModifiers:
            Panic-key modifier mask.
        jumpHotkey:
            Runtime jump-hotkey config.
        contextToClient:
            Context-to-client routing map.
        displayManager:
            Display backend.
        pointerTracker:
            Pointer tracker.
        screenGeometry:
            Local screen geometry.
        position:
            Current pointer position.
        callbacks:
            Behavior callbacks.
        logger:
            Runtime logger.
    """
    inputEvents, modifierState = inputCapturer.inputEvents_read()

    filteredEvents, jumpAction = callbacks.jumpHotkeyEvents_process(
        inputEvents=inputEvents,
        modifierState=modifierState,
        jumpHotkey=jumpHotkey,
    )
    if jumpAction is not None:
        _ = callbacks.jumpHotkeyAction_apply(
            action=jumpAction,
            network=network,
            displayManager=displayManager,
            pointerTracker=pointerTracker,
            screenGeometry=screenGeometry,
            position=position,
            contextToClient=contextToClient,
        )
        return

    panicPressed: bool = callbacks.panicKey_check(
        filteredEvents,
        panicKeysyms,
        panicModifiers,
        modifierState,
    )
    if panicPressed:
        logger.warning("[PANIC] Panic key pressed - forcing return to CENTER")
        callbacks.state_revertToCenter(displayManager, screenGeometry, position, pointerTracker)
        return

    callbacks.remoteInputEvents_send(
        network=network,
        targetClientName=targetClientName,
        screenGeometry=screenGeometry,
        inputEvents=filteredEvents,
        displayManager=displayManager,
        pointerTracker=pointerTracker,
        position=position,
    )
