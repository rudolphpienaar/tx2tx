"""The server's polling loop, one tick at a time.

Each tick services the network and runs the rules for the current context:
edge detection on the sampled pointer in ``CENTER``, relative motion and
event forwarding while a client has control. The loop then sleeps for the configured
poll interval. With no client connected there is nothing to hand control to,
so the pointer is not even sampled.

Key components:
    - loopTick_process: run one tick.

Typical usage:
    while session.network.isRunning:
        loopTick_process(session)

Dependencies:
    The server's ``handshake``, ``hotkey``, ``placement``, ``session`` and
    ``transitions`` modules, and ``tx2tx.common.settings`` for the poll
    interval's unit.
"""

from __future__ import annotations

import logging
import time

from tx2tx.common.settings import settings
from tx2tx.common.types import Position, ScreenContext
from tx2tx.protocol.message import Message
from tx2tx.server.handshake import clientMessage_handle
from tx2tx.server.hotkey import HotkeyScan, jumpHotkeyEvents_process
from tx2tx.server.network import ClientConnection
from tx2tx.server.placement import pointerNearEdge_check
from tx2tx.server.session import ServerSession
from tx2tx.server.transitions import (
    centerContext_process,
    jumpHotkeyAction_apply,
    remoteContext_process,
)

logger: logging.Logger = logging.getLogger(__name__)

MIN_POLL_INTERVAL_SECONDS: float = 0.005
POSITION_LOG_INTERVAL_SECONDS: float = 0.5


def loopTick_process(session: ServerSession) -> None:
    """Run one tick of the server loop, then sleep for the poll interval.

    Args:
        session: Running server. If ``dieOnDisconnect`` is set and a client
            has gone, ``session.network.isRunning`` is cleared and the tick
            returns at once.

    Raises:
        Exception: Whatever a display backend or the network raises that the
            transition rules do not themselves recover from.

    Example:
        >>> loopTick_process(session)  # doctest: +SKIP
    """
    _networkMessages_process(session)
    if not _disconnectPolicy_apply(session):
        return

    if session.state.context != ScreenContext.CENTER:
        # Runs even with no client connected: this is what notices that the
        # client in control has gone and gives the desktop its input back.
        remoteContext_process(session)
    elif session.network.clients_count() <= 0:
        # Nobody to hand control to. Discard what the capturer queued, so it
        # is not replayed to the first client that connects.
        session.inputCapturer.inputEvents_read()
    else:
        position: Position = session.pointerTracker.position_query()
        velocity: float = session.pointerTracker.velocity_calculate()
        _pointerTelemetry_log(session, position, velocity)
        if not _centerJumpHotkey_process(session):
            centerContext_process(session, position, velocity)

    _pollInterval_sleep(session)


def _networkMessages_process(session: ServerSession) -> None:
    """Accept pending connections and handle everything clients have sent.

    Args:
        session: Running server.
    """
    session.network.connections_accept()

    def message_handle(client: ClientConnection, message: Message) -> None:
        """Route one received message to the handshake handler.

        Args:
            client: Connection the message arrived on.
            message: The message.
        """
        clientMessage_handle(client, message, session.network)

    session.network.clientData_receive(message_handle)


def _disconnectPolicy_apply(session: ServerSession) -> bool:
    """Stop the server if a client has gone and it was asked to die then.

    Args:
        session: Running server; ``clientCountPrevious`` is updated.

    Returns:
        True if the loop should carry on; False if the server was stopped.
    """
    currentClientCount: int = session.network.clients_count()
    previousClientCount: int = (
        currentClientCount if session.clientCountPrevious is None else session.clientCountPrevious
    )
    session.clientCountPrevious = currentClientCount
    if not session.dieOnDisconnect or currentClientCount >= previousClientCount:
        return True

    logger.warning("[NETWORK] Client disconnected and --die-on-disconnect is set. Shutting down.")
    session.network.isRunning = False
    return False


def _pointerTelemetry_log(session: ServerSession, position: Position, velocity: float) -> None:
    """Write the pointer position to the debug log, rate-limited.

    Args:
        session: Running server; ``lastPositionLogTime`` is updated.
        position: Pointer position sampled this tick.
        velocity: Pointer speed, in pixels per second.
    """
    now: float = time.time()
    if (now - session.lastPositionLogTime) >= POSITION_LOG_INTERVAL_SECONDS:
        logger.debug(
            "[POS] x=%s/%s y=%s/%s",
            position.x,
            session.screenGeometry.width - 1,
            position.y,
            session.screenGeometry.height - 1,
        )
        session.lastPositionLogTime = now

    if pointerNearEdge_check(position, session.screenGeometry):
        logger.debug("[EDGE] pos=(%s,%s) vel=%.1f", position.x, position.y, velocity)


def _centerJumpHotkey_process(session: ServerSession) -> bool:
    """Look for a jump-hotkey sequence while the local desktop has control.

    Args:
        session: Running server.

    Returns:
        True if a sequence completed and its action was applied, in which
        case edge detection is skipped for this tick.
    """
    # Read even when the hotkey is off: a capturer may queue input while the
    # desktop has control, and what is left unread would be replayed to the
    # next client entered.
    inputEvents, modifierState = session.inputCapturer.inputEvents_read()
    if not session.jumpHotkey.enabled:
        return False

    scan: HotkeyScan = jumpHotkeyEvents_process(
        inputEvents=inputEvents,
        modifierState=modifierState,
        jumpHotkey=session.jumpHotkey,
        state=session.state,
    )
    if scan.action is None:
        return False

    jumpHotkeyAction_apply(session, scan.action)
    return True


def _pollInterval_sleep(session: ServerSession) -> None:
    """Sleep until the next tick is due.

    Args:
        session: Running server; ``config.server.pollIntervalMs`` gives the
            interval in milliseconds, with a floor of
            ``MIN_POLL_INTERVAL_SECONDS``.
    """
    configuredIntervalSeconds: float = (
        session.config.server.pollIntervalMs / settings.POLL_INTERVAL_DIVISOR
    )
    time.sleep(max(MIN_POLL_INTERVAL_SECONDS, configuredIntervalSeconds))
