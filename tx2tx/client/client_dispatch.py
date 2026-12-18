"""Client message-dispatch and event-injection policies.

This module translates protocol messages into local injection operations and
contains the mouse normalization policy used by the client runtime.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from tx2tx.common.types import EventType, MouseEvent
from tx2tx.input.backend import DisplayBackend, InputInjector
from tx2tx.protocol.message import Message, MessageParser, MessageType

if TYPE_CHECKING:
    from tx2tx.x11.software_cursor import SoftwareCursor

logger = logging.getLogger(__name__)

__all__ = [
    "keyMessage_handle",
    "mouseEventForInjection_build",
    "mouseMessage_handle",
    "serverMessage_handle",
]


def serverMessage_handle(
    message: Message,
    injector: InputInjector | None = None,
    displayManager: DisplayBackend | None = None,
    softwareCursor: SoftwareCursor | None = None,
) -> None:
    """Dispatch a single server message to the proper handler.

    Args:
        message:
            Incoming protocol message.
        injector:
            Optional injector used for input replay.
        displayManager:
            Optional display backend.
        softwareCursor:
            Optional software cursor overlay.
    """
    logger.info("Received %s from server", message.msgType.value)

    if message.msgType == MessageType.HELLO:
        logger.info("Server handshake: %s", message.payload)
        return
    if message.msgType == MessageType.SCREEN_INFO:
        logger.info("Server screen info: %s", message.payload)
        return
    if message.msgType == MessageType.SCREEN_LEAVE:
        logger.debug("Received SCREEN_LEAVE (informational)")
        return
    if message.msgType == MessageType.SCREEN_ENTER:
        logger.debug("Received SCREEN_ENTER (informational)")
        return
    if message.msgType == MessageType.MOUSE_EVENT:
        mouseMessage_handle(message, injector, displayManager, softwareCursor)
        return
    if message.msgType == MessageType.KEY_EVENT:
        keyMessage_handle(message, injector)
        return

    logger.debug("Message: %s", message.msgType.value)


def mouseMessage_handle(
    message: Message,
    injector: InputInjector | None,
    displayManager: DisplayBackend | None,
    softwareCursor: SoftwareCursor | None,
) -> None:
    """Handle incoming mouse event message.

    Args:
        message:
            Incoming protocol message.
        injector:
            Optional input injector.
        displayManager:
            Optional display backend.
        softwareCursor:
            Optional software cursor.
    """
    if injector is None or displayManager is None:
        logger.warning("Received mouse event but injector or display_manager not available")
        return

    mouseEvent: MouseEvent = MessageParser.mouseEvent_parse(message)
    actualEvent: MouseEvent | None = mouseEventForInjection_build(
        mouseEvent=mouseEvent,
        displayManager=displayManager,
        softwareCursor=softwareCursor,
    )
    if actualEvent is None:
        return

    try:
        injector.mouseEvent_inject(actualEvent)
    except ValueError as exc:
        logger.warning("Failed to inject mouse event: %s", exc)
        return

    if actualEvent.eventType == EventType.MOUSE_MOVE and actualEvent.position is not None:
        logger.debug("Cursor at (%s, %s)", actualEvent.position.x, actualEvent.position.y)
        return
    logger.info("Mouse %s: button=%s", actualEvent.eventType.value, actualEvent.button)


def mouseEventForInjection_build(
    mouseEvent: MouseEvent,
    displayManager: DisplayBackend,
    softwareCursor: SoftwareCursor | None,
) -> MouseEvent | None:
    """Build local injection mouse event from protocol mouse message.

    Args:
        mouseEvent:
            Parsed protocol mouse event.
        displayManager:
            Local display backend.
        softwareCursor:
            Optional software cursor overlay.

    Returns:
        Injection-ready mouse event, or `None` for consume-only signals.
    """
    if mouseEvent.normalizedPoint is None:
        return mouseEvent

    normPoint = mouseEvent.normalizedPoint
    if normPoint.x < 0 or normPoint.y < 0:
        if softwareCursor is not None:
            softwareCursor.cursor_hide()
        displayManager.cursor_hide()
        logger.info("Cursor hidden")
        return None

    clientScreen = displayManager.screenGeometry_get()
    pixelPosition = clientScreen.coordinates_denormalize(normPoint)
    if softwareCursor is not None:
        softwareCursor.cursor_show()
        softwareCursor.position_move(pixelPosition.x, pixelPosition.y)
    displayManager.cursor_show()
    return MouseEvent(
        eventType=mouseEvent.eventType,
        position=pixelPosition,
        button=mouseEvent.button,
    )


def keyMessage_handle(message: Message, injector: InputInjector | None) -> None:
    """Handle incoming key event message.

    Args:
        message:
            Incoming protocol message.
        injector:
            Optional input injector.
    """
    if injector is None:
        logger.warning("Received key event but injector not available")
        return

    keyEvent = MessageParser.keyEvent_parse(message)
    injector.keyEvent_inject(keyEvent)
    if keyEvent.keysym is not None:
        logger.info(
            "Key %s: keycode=%s keysym=%#x",
            keyEvent.eventType.value,
            keyEvent.keycode,
            keyEvent.keysym,
        )
        return
    logger.info("Key %s: keycode=%s", keyEvent.eventType.value, keyEvent.keycode)
