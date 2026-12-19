"""Context transitions: entering a client's screen, working there, coming back.

In ``CENTER`` the pointer is watched for a confirmed crossing of a screen
edge. Crossing one enters the remote context on that side: the local pointer
is parked at the centre of the screen and hidden, keyboard and pointer are
grabbed, and a virtual pointer is placed on the client's screen. From then on
the motion of the local mouse moves that virtual pointer, in the client's own
pixels, and captured events go to the client. Pushing the virtual pointer
past the edge that faces the server, the panic key, the jump hotkey or any
failure to deliver brings control back to the local desktop.

Key components:
    - centerContext_process: one tick of work in ``CENTER``.
    - remoteContext_process: one tick of work in a remote context.
    - remoteContext_enter: hand control to the client on one side.
    - centerContext_revert: take control back, whatever state things are in.
    - jumpHotkeyAction_apply: carry out a completed jump-hotkey sequence.
    - remoteTargetClientName_get: name the client the current context feeds.

Typical usage:
    if session.state.context == ScreenContext.CENTER:
        centerContext_process(session, position, velocity)
    else:
        remoteContext_process(session)

Dependencies:
    ``tx2tx.common``, ``tx2tx.input``, ``tx2tx.protocol`` and the server's
    ``hotkey``, ``keys``, ``placement``, ``session`` and ``state`` modules.
    The virtual pointer is in the client's pixels; the wire carries it as
    fractions of the client's screen.
"""

from __future__ import annotations

import logging
import time

from tx2tx.common.settings import settings
from tx2tx.common.types import (
    EventType,
    KeyEvent,
    MouseEvent,
    NormalizedPoint,
    PointerDelta,
    Position,
    Screen,
    ScreenContext,
    ScreenTransition,
)
from tx2tx.input.backend import DisplayBackend, InputEvent
from tx2tx.protocol.message import Message, MessageBuilder
from tx2tx.server.hotkey import (
    KEYBOARD_RESYNC_ACTION,
    HotkeyScan,
    JumpHotkeyAction,
    jumpHotkeyEvents_process,
)
from tx2tx.server.keys import panicKey_check
from tx2tx.server.network import ClientConnection
from tx2tx.server.placement import (
    REMOTE_RETURN_GUARD_SECONDS,
    RETURN_PUSH_PX,
    RemotePoint,
    RemoteStep,
    contextFromDirection_get,
    parkingPosition_get,
    remoteEntryPoint_get,
    remotePoint_normalize,
    remotePoint_step,
    revertEntryPosition_get,
)
from tx2tx.server.session import ServerSession
from tx2tx.server.state import ServerState

logger: logging.Logger = logging.getLogger(__name__)

UNGRAB_SETTLE_SECONDS: float = 0.05
CURSOR_SHOW_SETTLE_SECONDS: float = 0.05
# A pointer position outside 0.0-1.0 tells the client to hide its cursor.
CURSOR_HIDE_POINT: NormalizedPoint = NormalizedPoint(x=-1.0, y=-1.0)


def remoteTargetClientName_get(
    contextToClient: dict[ScreenContext, str],
    state: ServerState,
) -> str | None:
    """Name the client that input in the current context should go to.

    The configured mapping wins over whatever name the state remembers, and
    the state is corrected to match, so a stale name can never route input to
    the wrong side.

    Args:
        contextToClient: Remote context to configured client name.
        state: Server state; ``activeRemoteClientName`` may be corrected.

    Returns:
        The client name, or None if the context has no client and none is
        remembered.

    Example:
        >>> state = ServerState(context=ScreenContext.WEST, activeRemoteClientName="stale")
        >>> remoteTargetClientName_get({ScreenContext.WEST: "tablet"}, state)
        'tablet'
        >>> state.activeRemoteClientName
        'tablet'
    """
    contextTargetName: str | None = contextToClient.get(state.context)
    if contextTargetName is None:
        return state.activeRemoteClientName
    if state.activeRemoteClientName != contextTargetName:
        if state.activeRemoteClientName is not None:
            logger.warning(
                "Correcting stale remote target '%s' -> '%s' for context '%s'",
                state.activeRemoteClientName,
                contextTargetName,
                state.context.value,
            )
        state.activeRemoteClientName = contextTargetName
    return contextTargetName


def remoteContext_enter(
    session: ServerSession,
    targetContext: ScreenContext,
    position: Position,
    centerEntry: bool = False,
) -> bool:
    """Hand keyboard and mouse to the client configured for one side.

    Args:
        session: Running server.
        targetContext: Context to enter. ``CENTER`` is accepted and does
            nothing.
        position: Local pointer position at the moment of the transition;
            it decides where along the client's facing edge the virtual
            pointer appears.
        centerEntry: Start the virtual pointer at the centre of the client's
            screen instead; used for hotkey jumps.

    Returns:
        True if the context was entered (or was ``CENTER``); False if no
        client is configured or connected for that side, in which case
        nothing has changed.

    Raises:
        Exception: Whatever the display backend raises while warping,
            grabbing or hiding the cursor. The context has already been
            switched when this happens; callers must recover.

    Example:
        >>> from unittest.mock import Mock
        >>> session = Mock(contextToClient={}, state=ServerState())
        >>> remoteContext_enter(session, ScreenContext.WEST, Position(x=0, y=10))
        False
    """
    if targetContext == ScreenContext.CENTER:
        return True

    targetClient: ClientConnection | None = _transitionTarget_resolve(session, targetContext)
    if targetClient is None or targetClient.name is None:
        return False

    clientScreen: Screen = _clientScreen_resolve(session, targetClient)
    entryPoint: RemotePoint = remoteEntryPoint_get(
        targetContext=targetContext,
        position=position,
        serverScreen=session.screenGeometry,
        clientScreen=clientScreen,
        centerEntry=centerEntry,
    )
    parkingPosition: Position = parkingPosition_get(session.screenGeometry)

    state: ServerState = session.state
    state.context = targetContext
    state.activeRemoteClientName = targetClient.name
    state.remoteScreen = clientScreen
    state.remotePoint = entryPoint
    state.returnPush = 0
    logger.debug("[CONTEXT] Changed to %s", targetContext.value.upper())
    logger.info(
        "[ENTER] %s at (%s, %s) on %sx%s",
        targetClient.name,
        entryPoint.x,
        entryPoint.y,
        clientScreen.width,
        clientScreen.height,
    )

    displayManager: DisplayBackend = session.displayManager
    displayManager.cursorPosition_set(parkingPosition)
    displayManager.keyboard_grab()
    displayManager.pointer_grab()
    displayManager.cursor_hide()
    # Discard motion from before the grab so it does not move the client.
    displayManager.pointerDelta_read(parkingPosition)

    session.pointerTracker.tracking_reset()
    state.lastRemoteSwitchTime = time.time()
    _remotePoint_send(session, targetClient.name, entryPoint)
    logger.info("[STATE] → %s context", targetContext.value.upper())
    return True


def _transitionTarget_resolve(
    session: ServerSession, targetContext: ScreenContext
) -> ClientConnection | None:
    """Find the connected client configured for a context.

    Args:
        session: Running server.
        targetContext: Remote context about to be entered.

    Returns:
        The client's connection, or None (after logging why) if no client is
        configured for the context or that client is not connected.
    """
    targetClientName: str | None = session.contextToClient.get(targetContext)
    if not targetClientName:
        logger.error("No client configured for %s", targetContext.value)
        return None

    targetClient: ClientConnection | None = session.network.clientByName_get(targetClientName)
    if targetClient is None:
        logger.error(
            "Transition blocked: target '%s' unresolved. Connected clients: %s",
            targetClientName,
            [client.name for client in session.network.clients],
        )
        return None
    return targetClient


def _clientScreen_resolve(session: ServerSession, client: ClientConnection) -> Screen:
    """Find the size of a client's screen.

    Args:
        session: Running server.
        client: Connection whose hello may have reported a screen size.

    Returns:
        The client's reported screen size; if it reported none, the server's
        own size, which keeps the pointer usable though not pixel-exact.
    """
    if client.screenWidth and client.screenHeight:
        return Screen(width=client.screenWidth, height=client.screenHeight)
    logger.warning("Client %s reported no screen size; assuming the server's", client.name)
    return session.screenGeometry


def centerContext_revert(session: ServerSession) -> None:
    """Take keyboard and mouse back to the local desktop.

    This is the one way back to ``CENTER``, used for ordinary returns and for
    every failure. State is switched first so that a failing display call
    cannot leave the server believing a client still has control; each
    display step is then attempted and its failure logged, never raised.

    The local pointer reappears beside the edge it left through, at the
    height (or width) proportional to where the virtual pointer was.

    Args:
        session: Running server. Does nothing if already in ``CENTER``.

    Example:
        >>> from unittest.mock import Mock
        >>> session = Mock(state=ServerState())
        >>> centerContext_revert(session)
        >>> session.displayManager.keyboard_ungrab.called
        False
    """
    state: ServerState = session.state
    if state.context == ScreenContext.CENTER:
        return

    logger.warning("[SAFETY] Reverting from %s to CENTER", state.context.value.upper())

    previousContext: ScreenContext = state.context
    clientScreen: Screen = state.remoteScreen or session.screenGeometry
    lastPoint: RemotePoint = state.remotePoint or RemotePoint(
        x=clientScreen.width // 2, y=clientScreen.height // 2
    )
    state.remote_clear()
    state.context = ScreenContext.CENTER
    state.lastCenterSwitchTime = time.time()

    entryPosition: Position = revertEntryPosition_get(
        previousContext=previousContext,
        point=lastPoint,
        clientScreen=clientScreen,
        serverScreen=session.screenGeometry,
    )

    displayManager: DisplayBackend = session.displayManager
    try:
        _grabs_release(displayManager)
        displayManager.cursor_show()
        displayManager.connection_sync()
        time.sleep(CURSOR_SHOW_SETTLE_SECONDS)
        _entryPosition_warp(displayManager, entryPosition)
        session.pointerTracker.tracking_reset()
        logger.info(
            "[STATE] → CENTER (revert) - Cursor at (%s, %s)", entryPosition.x, entryPosition.y
        )
    except Exception as error:
        logger.error("Emergency revert failed: %s", error)
        _localInput_unlock(displayManager)


def _grabs_release(displayManager: DisplayBackend) -> None:
    """Release the keyboard and pointer grabs and let the display settle.

    Args:
        displayManager: Display backend. A failure is logged, not raised.
    """
    try:
        displayManager.keyboard_ungrab()
        displayManager.pointer_ungrab()
        displayManager.connection_sync()
        time.sleep(UNGRAB_SETTLE_SECONDS)
    except Exception as error:
        logger.warning("Ungrab failed: %s", error)


def _entryPosition_warp(displayManager: DisplayBackend, entryPosition: Position) -> None:
    """Move the local pointer to where it re-enters the desktop.

    Args:
        displayManager: Display backend. A failure is logged, not raised.
        entryPosition: Target position, in pixels.
    """
    try:
        logger.info(
            "[WARP RETURN] Teleporting to entry position (%s, %s)",
            entryPosition.x,
            entryPosition.y,
        )
        displayManager.cursorPosition_set(entryPosition)
        displayManager.connection_sync()
    except Exception as error:
        logger.error("Warp failed during revert: %s", error)


def _localInput_unlock(displayManager: DisplayBackend) -> None:
    """Make a last attempt to give the user their cursor and input back.

    Args:
        displayManager: Display backend. Failures are logged at debug level:
            this runs only after another failure has already been reported.
    """
    try:
        displayManager.keyboard_ungrab()
        displayManager.pointer_ungrab()
        displayManager.cursor_show()
    except Exception as error:
        logger.debug("Best-effort input unlock failed: %s", error)


def jumpHotkeyAction_apply(session: ServerSession, action: JumpHotkeyAction) -> bool:
    """Carry out what a completed jump-hotkey sequence asked for.

    Args:
        session: Running server.
        action: A context to jump to, or the keyboard-resync request.

    Returns:
        True if the action was carried out or needed nothing; False if the
        requested context has no connected client.

    Raises:
        Exception: Whatever the display backend raises while re-grabbing the
            keyboard or entering the requested context.

    Example:
        >>> from unittest.mock import Mock
        >>> session = Mock(state=ServerState())
        >>> jumpHotkeyAction_apply(session, "keyboard_resync")
        True
        >>> session.displayManager.keyboard_grab.call_count
        1
    """
    if action == KEYBOARD_RESYNC_ACTION:
        logger.info("[HOTKEY] Forcing keyboard re-sync")
        session.displayManager.keyboard_ungrab()
        session.displayManager.keyboard_grab()
        return True

    state: ServerState = session.state
    targetContext: ScreenContext = action
    if targetContext == ScreenContext.CENTER:
        if state.context != ScreenContext.CENTER:
            logger.info("[HOTKEY] Jumping to CENTER")
            centerContext_revert(session)
        return True

    if state.context not in (ScreenContext.CENTER, targetContext):
        logger.info(
            "[HOTKEY] Switching remote context %s -> %s",
            state.context.value.upper(),
            targetContext.value.upper(),
        )
        centerContext_revert(session)

    if state.context == targetContext:
        return True

    logger.info("[HOTKEY] Jumping to %s", targetContext.value.upper())
    return remoteContext_enter(
        session,
        targetContext,
        parkingPosition_get(session.screenGeometry),
        centerEntry=True,
    )


def centerContext_process(session: ServerSession, position: Position, velocity: float) -> None:
    """Do one tick of work while the local desktop has control.

    Watches for a confirmed edge crossing and enters the remote context on
    that side. Nothing happens for a short time after a return, so the
    pointer arriving back cannot immediately cross again.

    Args:
        session: Running server.
        position: Pointer position sampled this tick.
        velocity: Pointer speed, in pixels per second.

    Example:
        >>> from unittest.mock import Mock
        >>> session = Mock(state=ServerState(), screenGeometry=Screen(width=100, height=100))
        >>> session.pointerTracker.boundary_detect.return_value = None
        >>> centerContext_process(session, Position(x=50, y=50), velocity=0.0)
        >>> session.state.context
        <ScreenContext.CENTER: 'center'>
    """
    if (time.time() - session.state.lastCenterSwitchTime) < settings.HYSTERESIS_DELAY_SEC:
        return

    transition: ScreenTransition | None = session.pointerTracker.boundary_detect(
        position, session.screenGeometry
    )
    if transition is None:
        return

    targetContext: ScreenContext | None = contextFromDirection_get(transition.direction)
    if targetContext is None:
        logger.error("Invalid transition direction: %s", transition.direction)
        return

    logger.info(
        "[TRANSITION] Boundary crossed: pos=(%s,%s), velocity=%.1fpx/s, direction=%s, CENTER → %s",
        transition.position.x,
        transition.position.y,
        velocity,
        transition.direction.value.upper(),
        targetContext.value.upper(),
    )
    _edgeTransition_attempt(session, targetContext, transition.position)


def _edgeTransition_attempt(
    session: ServerSession,
    targetContext: ScreenContext,
    transitionPosition: Position,
) -> None:
    """Enter a remote context after an edge crossing, recovering on failure.

    Args:
        session: Running server.
        targetContext: Context on the side that was crossed.
        transitionPosition: Where the pointer crossed the edge.
    """
    try:
        startTime: float = time.time()
        if not remoteContext_enter(session, targetContext, transitionPosition):
            return
        logger.info("[TIMING] transition_enter: %.3f sec", time.time() - startTime)
    except Exception as error:
        logger.error("Transition failed: %s", error, exc_info=True)
        _localInput_unlock(session.displayManager)
        session.state.context = ScreenContext.CENTER
        session.state.remote_clear()
        session.state.lastCenterSwitchTime = time.time()
        logger.warning("Reverted to CENTER after failed transition")


def remoteContext_process(session: ServerSession) -> None:
    """Do one tick of work while a client has control.

    In order: make sure the context still has a client, move the virtual
    pointer by the local mouse's motion, return to the local desktop if it
    has been pushed far enough past the edge facing the server, send the
    pointer if it moved, then forward captured keyboard and button events.
    Any step that gives control back ends the tick.

    Args:
        session: Running server.

    Example:
        >>> from unittest.mock import Mock
        >>> session = Mock(contextToClient={}, state=ServerState(context=ScreenContext.EAST))
        >>> session.inputCapturer.inputEvents_read.return_value = ([], 0)
        >>> session.screenGeometry = Screen(width=100, height=100)
        >>> remoteContext_process(session)
        >>> session.state.context
        <ScreenContext.CENTER: 'center'>
    """
    state: ServerState = session.state
    targetClientName: str | None = remoteTargetClientName_get(session.contextToClient, state)
    targetConnected: bool = (
        targetClientName is not None
        and session.network.clientByName_get(targetClientName) is not None
    )
    if (
        targetClientName is None
        or not targetConnected
        or state.remotePoint is None
        or state.remoteScreen is None
    ):
        # Drain the capturer so stale events are not replayed after the revert.
        session.inputCapturer.inputEvents_read()
        logger.error("Active context %s has no connected client, reverting", state.context.value)
        centerContext_revert(session)
        return

    try:
        delta: PointerDelta = session.displayManager.pointerDelta_read(
            parkingPosition_get(session.screenGeometry)
        )
    except Exception as error:
        logger.error("Pointer motion could not be read: %s. Reverting.", error)
        centerContext_revert(session)
        return

    step: RemoteStep = remotePoint_step(state.context, state.remotePoint, delta, state.remoteScreen)
    if step.overshoot > 0:
        state.returnPush += step.overshoot
    elif delta.dx != 0 or delta.dy != 0:
        state.returnPush = 0

    remoteSwitchAgeSeconds: float = time.time() - state.lastRemoteSwitchTime
    if state.returnPush >= RETURN_PUSH_PX and remoteSwitchAgeSeconds >= REMOTE_RETURN_GUARD_SECONDS:
        state.remotePoint = step.point
        _remoteReturn_process(session, targetClientName)
        return

    if step.point != state.remotePoint:
        if not _remotePoint_send(session, targetClientName, step.point):
            return
        state.remotePoint = step.point

    _remoteInput_process(session, targetClientName)


def _remoteReturn_process(session: ServerSession, targetClientName: str) -> None:
    """Return to the local desktop because the pointer was pushed back out.

    Args:
        session: Running server.
        targetClientName: Client being left; it is told to hide its cursor.
    """
    logger.info("[BOUNDARY] Returning from %s", session.state.context.value.upper())
    try:
        hideEvent: MouseEvent = MouseEvent(
            eventType=EventType.MOUSE_MOVE,
            normalizedPoint=CURSOR_HIDE_POINT,
        )
        session.network.messageToClient_send(
            targetClientName, MessageBuilder.mouseEventMessage_create(hideEvent)
        )
        centerContext_revert(session)
    except Exception as error:
        logger.error("Return transition failed: %s", error, exc_info=True)
        session.state.context = ScreenContext.CENTER
        session.state.remote_clear()
        _localInput_unlock(session.displayManager)


def _remotePoint_send(session: ServerSession, targetClientName: str, point: RemotePoint) -> bool:
    """Send the virtual pointer's position to the active client.

    Args:
        session: Running server; ``state.remoteScreen`` must be set.
        targetClientName: Client to send to.
        point: Virtual pointer, in the client's pixels.

    Returns:
        True if the send succeeded; False if it failed and control has been
        taken back.
    """
    clientScreen: Screen = session.state.remoteScreen or session.screenGeometry
    logger.debug("[MOUSE] Sending pos (%s, %s) to %s", point.x, point.y, targetClientName)
    moveEvent: MouseEvent = MouseEvent(
        eventType=EventType.MOUSE_MOVE,
        normalizedPoint=remotePoint_normalize(point, clientScreen),
    )
    moveMessage: Message = MessageBuilder.mouseEventMessage_create(moveEvent)
    if session.network.messageToClient_send(targetClientName, moveMessage):
        return True

    logger.error(
        "Failed to send movement to '%s'. Connected clients: %s. Reverting.",
        targetClientName,
        [client.name for client in session.network.clients],
    )
    centerContext_revert(session)
    return False


def _remoteInput_process(session: ServerSession, targetClientName: str) -> None:
    """Read captured events and forward them, honouring hotkey and panic key.

    Args:
        session: Running server.
        targetClientName: Client to forward to.
    """
    inputEvents, modifierState = session.inputCapturer.inputEvents_read()

    scan: HotkeyScan = jumpHotkeyEvents_process(
        inputEvents=inputEvents,
        modifierState=modifierState,
        jumpHotkey=session.jumpHotkey,
        state=session.state,
    )
    if scan.action is not None:
        jumpHotkeyAction_apply(session, scan.action)
        return

    if panicKey_check(scan.events, session.panicKey, modifierState):
        logger.warning("[PANIC] Panic key pressed - forcing return to CENTER")
        centerContext_revert(session)
        return

    remoteInputEvents_send(session, targetClientName, scan.events)


def remoteInputEvents_send(
    session: ServerSession,
    targetClientName: str,
    inputEvents: list[InputEvent],
) -> None:
    """Forward captured keyboard and button events to the active client.

    Button events are sent at the virtual pointer's position, not at the
    position of the hidden local pointer.

    Args:
        session: Running server.
        targetClientName: Client to forward to.
        inputEvents: Events to send, in order. Mouse events that are not
            button events are skipped; motion travels separately.

    Example:
        >>> from unittest.mock import Mock
        >>> session = Mock(screenGeometry=Screen(width=100, height=100))
        >>> press = KeyEvent(eventType=EventType.KEY_PRESS, keycode=38, state=0)
        >>> remoteInputEvents_send(session, "tablet", [press])
        >>> session.network.messageToClient_send.call_args.args[0]
        'tablet'
    """
    for event in inputEvents:
        message: Message | None = _inputEventMessage_build(event, session.state)
        if message is None:
            continue
        if session.network.messageToClient_send(targetClientName, message):
            continue
        logger.error("Failed to send %s to %s", event.eventType.value, targetClientName)
        centerContext_revert(session)
        break


def _inputEventMessage_build(event: InputEvent, state: ServerState) -> Message | None:
    """Turn one captured event into a protocol message.

    Args:
        event: Captured key or mouse event.
        state: Server state, for the virtual pointer a button event is
            reported at.

    Returns:
        The message, or None for a mouse event that is not a button event or
        that arrives when no virtual pointer exists.
    """
    if isinstance(event, KeyEvent):
        logger.debug("[KEY] %s keycode=%s", event.eventType.value, event.keycode)
        return MessageBuilder.keyEventMessage_create(event)
    if event.button is None or state.remotePoint is None or state.remoteScreen is None:
        return None
    buttonEvent: MouseEvent = MouseEvent(
        eventType=event.eventType,
        normalizedPoint=remotePoint_normalize(state.remotePoint, state.remoteScreen),
        button=event.button,
    )
    logger.debug("[BUTTON] %s button=%s", event.eventType.value, event.button)
    return MessageBuilder.mouseEventMessage_create(buttonEvent)
