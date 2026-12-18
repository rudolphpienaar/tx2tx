"""Server polling-loop orchestration layer.

This module isolates deterministic orchestration performed once per server
polling tick. It does not encode transition-policy decisions directly; instead,
it coordinates transport intake, disconnect policy, pointer telemetry sampling,
and context dispatch through explicit callback contracts.

Design goals:
1. Keep functions single-responsibility and easy to test.
2. Keep runtime control flow shallow and explicit.
3. Separate orchestration mechanics from context-specific behavior.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal, Protocol

from tx2tx.common.config import Config
from tx2tx.common.settings import settings
from tx2tx.common.types import Position, Screen, ScreenContext
from tx2tx.input.backend import DisplayBackend, InputCapturer, InputEvent
from tx2tx.input.pointer import PointerTracker
from tx2tx.protocol.message import Message
from tx2tx.server.network import ClientConnection, ServerNetwork

_LAST_POS_LOG_TIME: float = 0.0
_MIN_POLL_INTERVAL_SECONDS: float = 0.005
JumpHotkeyAction = ScreenContext | Literal["keyboard_resync"]


class JumpHotkeyConfigProtocol(Protocol):
    """Runtime jump-hotkey configuration contract.

    The polling loop intentionally depends on a minimal interface to reduce
    coupling with the full config model.
    """

    enabled: bool
    prefixKeysym: int
    prefixAltKeysyms: set[int]
    prefixKeycodes: set[int]
    prefixModifierMask: int
    timeoutSeconds: float
    actionKeysymsToContext: dict[int, ScreenContext]
    actionKeycodesToContext: dict[int, ScreenContext]


class ServerStateProtocol(Protocol):
    """Shared server-state read contract.

    The polling loop requires only current logical context.
    """

    context: ScreenContext


class LoggerProtocol(Protocol):
    """Logger contract used by orchestration helpers."""

    def debug(self, msg: str, *args: object) -> None:
        """Emit debug-level message."""
        ...

    def warning(self, msg: str, *args: object) -> None:
        """Emit warning-level message."""
        ...


class ClientMessageHandleProtocol(Protocol):
    """Callback contract for handling one inbound client message."""

    def __call__(
        self,
        client: ClientConnection,
        message: Message,
        network: ServerNetwork,
    ) -> None:
        """Handle one inbound message from one connected client."""
        ...


class CenterContextProcessProtocol(Protocol):
    """Callback contract for CENTER-context processing."""

    def __call__(
        self,
        network: ServerNetwork,
        displayManager: DisplayBackend,
        pointerTracker: PointerTracker,
        screenGeometry: Screen,
        position: Position,
        velocity: float,
        contextToClient: dict[ScreenContext, str],
    ) -> None:
        """Execute one CENTER-context processing step."""
        ...


class RemoteContextProcessProtocol(Protocol):
    """Callback contract for REMOTE-context processing."""

    def __call__(
        self,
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
    ) -> None:
        """Execute one REMOTE-context processing step."""
        ...


class JumpHotkeyEventsProcessProtocol(Protocol):
    """Callback contract for jump-hotkey event parsing."""

    def __call__(
        self,
        inputEvents: list[InputEvent],
        modifierState: int,
        jumpHotkey: JumpHotkeyConfigProtocol,
    ) -> tuple[list[InputEvent], JumpHotkeyAction | None]:
        """Parse jump-hotkey input sequence.

        Returns parsed residual events and optional hotkey action.
        """
        ...


class JumpHotkeyActionApplyProtocol(Protocol):
    """Callback contract for applying a resolved jump-hotkey action."""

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
        """Apply jump action and return whether transition was applied."""
        ...


@dataclass
class PollingLoopCallbacks:
    """Callback bundle used by polling-loop orchestration.

    Attributes:
        clientMessage_handle:
            Handler for one decoded inbound client message.
        centerContext_process:
            CENTER-context behavior executor.
        remoteContext_process:
            REMOTE-context behavior executor.
        jumpHotkeyEvents_process:
            Parser for jump-hotkey sequence extraction.
        jumpHotkeyAction_apply:
            Action applier for resolved jump target.
    """

    clientMessage_handle: ClientMessageHandleProtocol
    centerContext_process: CenterContextProcessProtocol
    remoteContext_process: RemoteContextProcessProtocol
    jumpHotkeyEvents_process: JumpHotkeyEventsProcessProtocol
    jumpHotkeyAction_apply: JumpHotkeyActionApplyProtocol


@dataclass
class PollingLoopDependencies:
    """Dependency bundle consumed by one polling-loop iteration.

    Attributes:
        network:
            Server transport/controller for connections and messaging.
        displayManager:
            Active display backend abstraction.
        pointerTracker:
            Pointer telemetry source for position and velocity.
        screenGeometry:
            Authoritative local screen dimensions.
        config:
            Loaded runtime configuration.
        contextToClient:
            Mapping from logical screen context to configured client name.
        panicKeysyms:
            Panic-key keysyms that force CENTER safety return.
        panicModifiers:
            Required modifier mask for panic-key activation.
        x11native:
            Whether session is native X11.
        inputCapturer:
            Keyboard/mouse input capture interface.
        jumpHotkey:
            Runtime jump-hotkey configuration.
        dieOnDisconnect:
            Whether server should stop when a client disconnects.
        clientCountPrevious:
            Previous tick client count for disconnect-edge detection.
    """

    network: ServerNetwork
    displayManager: DisplayBackend
    pointerTracker: PointerTracker
    screenGeometry: Screen
    config: Config
    contextToClient: dict[ScreenContext, str]
    panicKeysyms: set[int]
    panicModifiers: int
    x11native: bool
    inputCapturer: InputCapturer
    jumpHotkey: JumpHotkeyConfigProtocol
    dieOnDisconnect: bool = False
    clientCountPrevious: int | None = None


def pollingLoop_process(
    deps: PollingLoopDependencies,
    callbacks: PollingLoopCallbacks,
    serverState: ServerStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Execute one server polling-loop iteration.

    Processing sequence:
    1. Accept/process network input.
    2. Apply disconnect policy.
    3. Skip pointer/context work when no clients are connected.
    4. Sample and log pointer telemetry.
    5. Dispatch to CENTER/REMOTE context handler path.
    6. Sleep using configured poll interval.

    Args:
        deps:
            Runtime dependency bundle.
        callbacks:
            Behavior callbacks for network and context operations.
        serverState:
            Shared runtime state exposing current context.
        logger:
            Logger used for telemetry and policy warnings.
    """
    networkMessages_process(deps, callbacks)
    shouldContinue: bool = disconnectPolicy_apply(deps, logger)
    if not shouldContinue:
        return

    if deps.network.clients_count() <= 0:
        loopDelay_sleep(deps)
        return

    position, velocity = pointerState_sample(deps)
    pointerTelemetry_log(position, velocity, deps.screenGeometry, logger)

    contextHandled: bool = contextDispatch_process(
        deps=deps,
        callbacks=callbacks,
        serverState=serverState,
        position=position,
        velocity=velocity,
    )
    if contextHandled:
        loopDelay_sleep(deps)
        return

    loopDelay_sleep(deps)


def networkMessages_process(deps: PollingLoopDependencies, callbacks: PollingLoopCallbacks) -> None:
    """Process transport side effects for one polling tick.

    This function accepts pending connections and drains inbound client data.

    Args:
        deps:
            Runtime dependency bundle.
        callbacks:
            Callback bundle containing client message handler.
    """
    deps.network.connections_accept()

    def message_handler(client: ClientConnection, message: Message) -> None:
        callbacks.clientMessage_handle(client, message, deps.network)

    deps.network.clientData_receive(message_handler)


def disconnectPolicy_apply(deps: PollingLoopDependencies, logger: LoggerProtocol) -> bool:
    """Apply optional shutdown-on-disconnect policy.

    Args:
        deps:
            Runtime dependency bundle.
        logger:
            Logger used when shutdown policy is triggered.

    Returns:
        `True` when loop should continue, `False` when server is stopped.
    """
    if not deps.dieOnDisconnect:
        deps.clientCountPrevious = deps.network.clients_count()
        return True

    previousClientCount: int = (
        deps.network.clients_count()
        if deps.clientCountPrevious is None
        else deps.clientCountPrevious
    )
    currentClientCount: int = deps.network.clients_count()
    deps.clientCountPrevious = currentClientCount
    if currentClientCount >= previousClientCount:
        return True

    logger.warning("[NETWORK] Client disconnected and --die-on-disconnect is set. Shutting down.")
    deps.network.isRunning = False
    return False


def pointerState_sample(deps: PollingLoopDependencies) -> tuple[Position, float]:
    """Sample pointer position and instantaneous velocity.

    Args:
        deps:
            Runtime dependency bundle.

    Returns:
        Tuple of sampled `(position, velocity)`.
    """
    position: Position = deps.pointerTracker.position_query()
    velocity: float = deps.pointerTracker.velocity_calculate()
    return position, velocity


def pointerTelemetry_log(
    position: Position,
    velocity: float,
    screenGeometry: Screen,
    logger: LoggerProtocol,
) -> None:
    """Emit pointer telemetry logs for diagnostics.

    Position logs are rate-limited to reduce steady-state noise. Near-edge logs
    remain high-fidelity to support transition debugging.

    Args:
        position:
            Current pointer position.
        velocity:
            Current pointer velocity.
        screenGeometry:
            Local screen geometry used for bounds checks.
        logger:
            Logger used for telemetry output.
    """
    global _LAST_POS_LOG_TIME

    now: float = time.time()
    if (now - _LAST_POS_LOG_TIME) >= 0.5:
        logger.debug(
            "[POS] x=%s/%s y=%s/%s",
            position.x,
            screenGeometry.width - 1,
            position.y,
            screenGeometry.height - 1,
        )
        _LAST_POS_LOG_TIME = now

    nearEdge: bool = pointerNearEdge_check(position, screenGeometry)
    if nearEdge:
        logger.debug("[EDGE] pos=(%s,%s) vel=%.1f", position.x, position.y, velocity)


def pointerNearEdge_check(position: Position, screenGeometry: Screen) -> bool:
    """Check whether pointer is near any local screen edge.

    Args:
        position:
            Current pointer position.
        screenGeometry:
            Local screen geometry.

    Returns:
        `True` when pointer is within 4 pixels of any edge.
    """
    nearHorizontalEdge: bool = position.x >= screenGeometry.width - 5 or position.x <= 4
    nearVerticalEdge: bool = position.y >= screenGeometry.height - 5 or position.y <= 4
    return nearHorizontalEdge or nearVerticalEdge


def contextDispatch_process(
    deps: PollingLoopDependencies,
    callbacks: PollingLoopCallbacks,
    serverState: ServerStateProtocol,
    position: Position,
    velocity: float,
) -> bool:
    """Dispatch context-specific processing for one polling tick.

    Args:
        deps:
            Runtime dependency bundle.
        callbacks:
            Callback bundle for CENTER and REMOTE handlers.
        serverState:
            Shared server state exposing current context.
        position:
            Current pointer position.
        velocity:
            Current pointer velocity.

    Returns:
        `True` when caller should treat the tick as already handled.
    """
    if serverState.context == ScreenContext.CENTER:
        return centerContextDispatch_process(deps, callbacks, position, velocity)

    remoteContextDispatch_process(deps, callbacks, position, velocity)
    return False


def centerContextDispatch_process(
    deps: PollingLoopDependencies,
    callbacks: PollingLoopCallbacks,
    position: Position,
    velocity: float,
) -> bool:
    """Execute CENTER-context processing path.

    Jump-hotkey handling is evaluated first because it may consume input and
    perform immediate context transition.

    Args:
        deps:
            Runtime dependency bundle.
        callbacks:
            Callback bundle containing CENTER and jump-hotkey handlers.
        position:
            Current pointer position.
        velocity:
            Current pointer velocity.

    Returns:
        `True` when jump-hotkey path handled this polling tick.
    """
    jumpHandled: bool = centerJumpHotkey_process(deps, callbacks, position)
    if jumpHandled:
        return True

    callbacks.centerContext_process(
        network=deps.network,
        displayManager=deps.displayManager,
        pointerTracker=deps.pointerTracker,
        screenGeometry=deps.screenGeometry,
        position=position,
        velocity=velocity,
        contextToClient=deps.contextToClient,
    )
    return False


def centerJumpHotkey_process(
    deps: PollingLoopDependencies,
    callbacks: PollingLoopCallbacks,
    position: Position,
) -> bool:
    """Evaluate and apply jump-hotkey actions while in CENTER context.

    Args:
        deps:
            Runtime dependency bundle.
        callbacks:
            Callback bundle containing hotkey parse/apply functions.
        position:
            Current pointer position used by action applier.

    Returns:
        `True` when a jump action is resolved and applied.
    """
    if not deps.jumpHotkey.enabled:
        return False

    inputEvents, modifierState = deps.inputCapturer.inputEvents_read()
    _, jumpAction = callbacks.jumpHotkeyEvents_process(
        inputEvents=inputEvents,
        modifierState=modifierState,
        jumpHotkey=deps.jumpHotkey,
    )
    if jumpAction is None:
        return False

    _ = callbacks.jumpHotkeyAction_apply(
        action=jumpAction,
        network=deps.network,
        displayManager=deps.displayManager,
        pointerTracker=deps.pointerTracker,
        screenGeometry=deps.screenGeometry,
        position=position,
        contextToClient=deps.contextToClient,
    )
    return True


def remoteContextDispatch_process(
    deps: PollingLoopDependencies,
    callbacks: PollingLoopCallbacks,
    position: Position,
    velocity: float,
) -> None:
    """Execute REMOTE-context processing path.

    Args:
        deps:
            Runtime dependency bundle.
        callbacks:
            Callback bundle containing remote context handler.
        position:
            Current pointer position.
        velocity:
            Current pointer velocity.
    """
    callbacks.remoteContext_process(
        network=deps.network,
        displayManager=deps.displayManager,
        pointerTracker=deps.pointerTracker,
        screenGeometry=deps.screenGeometry,
        config=deps.config,
        position=position,
        velocity=velocity,
        contextToClient=deps.contextToClient,
        x11native=deps.x11native,
        inputCapturer=deps.inputCapturer,
        panicKeysyms=deps.panicKeysyms,
        panicModifiers=deps.panicModifiers,
        jumpHotkey=deps.jumpHotkey,
    )


def loopDelay_sleep(deps: PollingLoopDependencies) -> None:
    """Sleep for configured polling-loop delay.

    Args:
        deps:
            Runtime dependency bundle.
    """
    configuredIntervalSeconds: float = (
        deps.config.server.pollIntervalMs / settings.POLL_INTERVAL_DIVISOR
    )
    sleepIntervalSeconds: float = max(_MIN_POLL_INTERVAL_SECONDS, configuredIntervalSeconds)
    time.sleep(sleepIntervalSeconds)
