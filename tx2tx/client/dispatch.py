"""Turn server protocol messages into locally injected input events.

The server sends mouse positions as fractions of its client's screen, so that
the two machines need not share a resolution. This module converts them to
local pixels, drives cursor visibility, and hands mouse and key events to the
backend injector.

Key components:
    - serverMessage_handle: route one message by its type.
    - mouseMessage_handle: inject one mouse message.
    - mouseEventForInjection_build: convert a protocol mouse event to pixels.
    - keyMessage_handle: inject one key message.

Typical usage:
    for message in network.messages_receive():
        serverMessage_handle(message, injector, displayManager, softwareCursor)

Dependencies:
    tx2tx.common.types, tx2tx.protocol.message and the backend protocols in
    tx2tx.input.backend. Normalized coordinates run from 0.0 to 1.0; a
    negative coordinate is the server's signal to hide the cursor.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from tx2tx.common.types import EventType, KeyEvent, MouseEvent, NormalizedPoint, Position, Screen
from tx2tx.input.backend import DisplayBackend, InputInjector
from tx2tx.protocol.message import Message, MessageParser, MessageType

if TYPE_CHECKING:
    from tx2tx.x11.software_cursor import SoftwareCursor

logger = logging.getLogger(__name__)

HIDE_SIGNAL_LIMIT: float = 0.0


def serverMessage_handle(
    message: Message,
    injector: InputInjector | None = None,
    displayManager: DisplayBackend | None = None,
    softwareCursor: SoftwareCursor | None = None,
) -> None:
    """Route one server message to the handler for its type.

    Handshake, screen-info and screen enter/leave messages are only logged.
    Mouse and key messages are injected. Any other type is logged and dropped.

    Args:
        message: Incoming protocol message.
        injector: Backend that replays input, or ``None`` if unavailable.
        displayManager: Local display backend, or ``None`` if unavailable.
        softwareCursor: Software cursor overlay, or ``None`` when not in use.

    Example:
        >>> from unittest.mock import Mock
        >>> from tx2tx.common.types import EventType, KeyEvent
        >>> from tx2tx.protocol.message import MessageBuilder
        >>> injector = Mock()
        >>> keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=38)
        >>> serverMessage_handle(MessageBuilder.keyEventMessage_create(keyEvent), injector)
        >>> injector.keyEvent_inject.call_count
        1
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
    """Inject the mouse event carried by one message.

    The message is dropped with a warning when the injector or the display is
    missing, and when the injector rejects the event. A hide signal updates
    cursor visibility and injects nothing.

    Args:
        message: Protocol message of type ``MOUSE_EVENT``.
        injector: Backend that replays input, or ``None`` if unavailable.
        displayManager: Local display backend, or ``None`` if unavailable.
        softwareCursor: Software cursor overlay, or ``None`` when not in use.

    Raises:
        ValueError: If the payload has neither normalized nor pixel
            coordinates, or names an unknown event type.

    Example:
        >>> from unittest.mock import Mock
        >>> from tx2tx.common.types import EventType, MouseEvent, Position
        >>> from tx2tx.protocol.message import MessageBuilder
        >>> injector = Mock()
        >>> press = MouseEvent(EventType.MOUSE_BUTTON_PRESS, position=Position(5, 7), button=1)
        >>> message = MessageBuilder.mouseEventMessage_create(press)
        >>> mouseMessage_handle(message, injector, Mock(), None)
        >>> injector.mouseEvent_inject.call_args.args[0].position
        Position(x=5, y=7)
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
    """Convert a protocol mouse event into one ready for local injection.

    An event that already carries a pixel position is returned unchanged. A
    normalized event with a negative coordinate is the hide signal: the
    cursor is hidden and nothing is to be injected. Any other normalized
    event shows the cursor and is rebuilt with a pixel position on the local
    screen.

    Args:
        mouseEvent: Mouse event parsed from the wire.
        displayManager: Local display backend, asked for the screen geometry
            and told to show or hide the cursor.
        softwareCursor: Software cursor overlay to keep in step, or ``None``.

    Returns:
        The event to inject, or ``None`` when the event was a hide signal.

    Example:
        >>> from unittest.mock import Mock
        >>> from tx2tx.common.types import EventType, NormalizedPoint, Screen
        >>> display = Mock()
        >>> display.screenGeometry_get.return_value = Screen(width=1920, height=1080)
        >>> move = MouseEvent(EventType.MOUSE_MOVE, normalizedPoint=NormalizedPoint(0.5, 0.5))
        >>> mouseEventForInjection_build(move, display, None).position
        Position(x=960, y=540)
        >>> hide = MouseEvent(EventType.MOUSE_MOVE, normalizedPoint=NormalizedPoint(-1.0, -1.0))
        >>> mouseEventForInjection_build(hide, display, None) is None
        True
    """
    if mouseEvent.normalizedPoint is None:
        return mouseEvent

    normPoint: NormalizedPoint = mouseEvent.normalizedPoint
    if normPoint.x < HIDE_SIGNAL_LIMIT or normPoint.y < HIDE_SIGNAL_LIMIT:
        if softwareCursor is not None:
            softwareCursor.cursor_hide()
        displayManager.cursor_hide()
        logger.info("Cursor hidden")
        return None

    clientScreen: Screen = displayManager.screenGeometry_get()
    pixelPosition: Position = clientScreen.coordinates_denormalize(normPoint)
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
    """Inject the key event carried by one message.

    The message is dropped with a warning when there is no injector.

    Args:
        message: Protocol message of type ``KEY_EVENT``.
        injector: Backend that replays input, or ``None`` if unavailable.

    Example:
        >>> from unittest.mock import Mock
        >>> from tx2tx.protocol.message import MessageBuilder
        >>> injector = Mock()
        >>> release = KeyEvent(eventType=EventType.KEY_RELEASE, keycode=38)
        >>> keyMessage_handle(MessageBuilder.keyEventMessage_create(release), injector)
        >>> injector.keyEvent_inject.call_args.args[0].keycode
        38
    """
    if injector is None:
        logger.warning("Received key event but injector not available")
        return

    keyEvent: KeyEvent = MessageParser.keyEvent_parse(message)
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
