"""Messages exchanged between a tx2tx server and its clients.

Every message is an envelope of a type and a payload, sent as one JSON object.
This module defines the envelope, builds messages from input events and screen
transitions, and parses them back.

Key components:
    - MessageType: the kinds of message.
    - Message: the envelope, with its JSON serialization.
    - MessageBuilder: creates messages from events and other data.
    - MessageParser: recovers events and transitions from messages.

Typical usage:
    event = KeyEvent(eventType=EventType.KEY_PRESS, keycode=38)
    line = MessageBuilder.keyEventMessage_create(event).json_serialize()
    received = MessageParser.keyEvent_parse(Message.json_deserialize(line))

Dependencies:
    tx2tx.common.types and the standard library. On the wire a message is
    ``{"msg_type": <string>, "payload": <object>}``; payload keys are
    snake_case. Payloads are not validated: a peer is trusted to send the keys
    its message type requires.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from typing import NotRequired, TypedDict, cast

from tx2tx.common.types import (
    Direction,
    EventType,
    KeyEvent,
    MouseEvent,
    NormalizedPoint,
    Position,
    ScreenTransition,
)

DEFAULT_HELLO_VERSION: str = "0.1.0"


class MessageType(Enum):
    """Kinds of protocol message.

    The values are the strings sent as ``msg_type``.

    Attributes:
        HELLO: Handshake carrying version, and optionally screen size and
            client name.
        SCREEN_INFO: Screen dimensions.
        SCREEN_ENTER: The pointer entered the receiving screen.
        SCREEN_LEAVE: The pointer left the receiving screen.
        MOUSE_EVENT: Pointer motion or a button event.
        KEY_EVENT: A key press or release.
        KEEPALIVE: Empty message that shows the connection is alive.
        ERROR: An error description.

    Example:
        >>> MessageType("keepalive")
        <MessageType.KEEPALIVE: 'keepalive'>
    """

    HELLO = "hello"
    SCREEN_INFO = "screen_info"
    SCREEN_ENTER = "screen_enter"
    SCREEN_LEAVE = "screen_leave"
    MOUSE_EVENT = "mouse_event"
    KEY_EVENT = "key_event"
    KEEPALIVE = "keepalive"
    ERROR = "error"


class _Envelope(TypedDict):
    """A message as it appears on the wire.

    Attributes:
        msg_type: A ``MessageType`` value.
        payload: The message's data.
    """

    msg_type: str
    payload: dict[str, object]


class _MousePayload(TypedDict):
    """Payload of a ``MOUSE_EVENT`` message.

    Attributes:
        event_type: An ``EventType`` value.
        norm_x: Horizontal position as a fraction of the screen width.
        norm_y: Vertical position as a fraction of the screen height.
        x: Horizontal position in pixels, when no fractions are sent.
        y: Vertical position in pixels, when no fractions are sent.
        button: Button number, for button events.
    """

    event_type: str
    norm_x: NotRequired[float]
    norm_y: NotRequired[float]
    x: NotRequired[int]
    y: NotRequired[int]
    button: NotRequired[int | None]


class _KeyPayload(TypedDict):
    """Payload of a ``KEY_EVENT`` message.

    Attributes:
        event_type: An ``EventType`` value.
        keycode: Hardware keycode.
        keysym: X11 keysym, when the sender resolved one.
    """

    event_type: str
    keycode: int
    keysym: NotRequired[int | None]


class _TransitionPayload(TypedDict):
    """Payload of a ``SCREEN_ENTER`` or ``SCREEN_LEAVE`` message.

    Attributes:
        direction: A ``Direction`` value.
        x: Horizontal pointer position in pixels.
        y: Vertical pointer position in pixels.
    """

    direction: str
    x: int
    y: int


@dataclass
class Message:
    """A protocol message: a type and its payload.

    Attributes:
        msgType: What kind of message this is.
        payload: The message's data, keyed by snake_case names; the keys
            depend on ``msgType``.

    Example:
        >>> Message(msgType=MessageType.ERROR, payload={"error": "busy"}).json_serialize()
        '{"msg_type": "error", "payload": {"error": "busy"}}'
    """

    msgType: MessageType
    payload: dict[str, object]

    def json_serialize(self) -> str:
        """Encode the message as a JSON object.

        Returns:
            JSON text with ``msg_type`` and ``payload`` members.

        Example:
            >>> Message(msgType=MessageType.KEEPALIVE, payload={}).json_serialize()
            '{"msg_type": "keepalive", "payload": {}}'
        """
        envelope: _Envelope = {"msg_type": self.msgType.value, "payload": self.payload}
        return json.dumps(envelope)

    @staticmethod
    def json_deserialize(data: str) -> Message:
        """Decode a message from its JSON form.

        Args:
            data: JSON text as ``json_serialize`` produces it.

        Returns:
            The decoded message.

        Raises:
            json.JSONDecodeError: If ``data`` is not valid JSON.
            KeyError: If ``msg_type`` or ``payload`` is missing.
            ValueError: If ``msg_type`` is not a known message type.

        Example:
            >>> message = Message.json_deserialize('{"msg_type": "keepalive", "payload": {}}')
            >>> message.msgType
            <MessageType.KEEPALIVE: 'keepalive'>
        """
        envelope: _Envelope = json.loads(data)
        msgType: MessageType = MessageType(envelope["msg_type"])
        return Message(msgType=msgType, payload=envelope["payload"])


class MessageBuilder:
    """Creates protocol messages from events and other data.

    All methods are static; the class is a namespace.

    Example:
        >>> MessageBuilder.keepaliveMessage_create().msgType
        <MessageType.KEEPALIVE: 'keepalive'>
    """

    @staticmethod
    def helloMessage_create(
        version: str = DEFAULT_HELLO_VERSION,
        screenWidth: int | None = None,
        screenHeight: int | None = None,
        clientName: str | None = None,
    ) -> Message:
        """Create the handshake message that opens a connection.

        Args:
            version: Protocol version the sender speaks.
            screenWidth: Sender's screen width in pixels. Sent only if
                ``screenHeight`` is given too.
            screenHeight: Sender's screen height in pixels. Sent only if
                ``screenWidth`` is given too.
            clientName: Name the client is configured under on the server.
                Omitted from the payload if None.

        Returns:
            A ``HELLO`` message.

        Example:
            >>> hello = MessageBuilder.helloMessage_create(
            ...     version="2.0.0", screenWidth=1920, screenHeight=1080, clientName="laptop"
            ... )
            >>> hello.payload["client_name"], hello.payload["screen_width"]
            ('laptop', 1920)
        """
        payload: dict[str, object] = {"version": version}
        if screenWidth is not None and screenHeight is not None:
            payload["screen_width"] = screenWidth
            payload["screen_height"] = screenHeight
        if clientName is not None:
            payload["client_name"] = clientName

        return Message(msgType=MessageType.HELLO, payload=payload)

    @staticmethod
    def screenInfoMessage_create(width: int, height: int) -> Message:
        """Create a message announcing screen dimensions.

        Args:
            width: Screen width in pixels.
            height: Screen height in pixels.

        Returns:
            A ``SCREEN_INFO`` message.

        Example:
            >>> MessageBuilder.screenInfoMessage_create(1920, 1080).payload
            {'width': 1920, 'height': 1080}
        """
        return Message(msgType=MessageType.SCREEN_INFO, payload={"width": width, "height": height})

    @staticmethod
    def screenEnterMessage_create(transition: ScreenTransition) -> Message:
        """Create a message telling a screen that the pointer has entered it.

        Args:
            transition: The edge crossed and the pointer position, in pixels.

        Returns:
            A ``SCREEN_ENTER`` message.

        Example:
            >>> transition = ScreenTransition(Direction.LEFT, Position(x=0, y=500))
            >>> MessageBuilder.screenEnterMessage_create(transition).payload
            {'direction': 'left', 'x': 0, 'y': 500}
        """
        return Message(
            msgType=MessageType.SCREEN_ENTER,
            payload={
                "direction": transition.direction.value,
                "x": transition.position.x,
                "y": transition.position.y,
            },
        )

    @staticmethod
    def mouseEventMessage_create(event: MouseEvent) -> Message:
        """Create a message carrying a mouse event.

        The event's normalized point is sent when it has one, because it is
        independent of screen resolution; otherwise its pixel position is.

        Args:
            event: Motion or button event to send.

        Returns:
            A ``MOUSE_EVENT`` message.

        Raises:
            ValueError: If the event has neither a normalized point nor a
                pixel position.

        Example:
            >>> move = MouseEvent(EventType.MOUSE_MOVE, normalizedPoint=NormalizedPoint(0.5, 0.25))
            >>> MessageBuilder.mouseEventMessage_create(move).payload
            {'event_type': 'mouse_move', 'norm_x': 0.5, 'norm_y': 0.25}
        """
        payload: dict[str, object] = {
            "event_type": event.eventType.value,
        }

        if event.normalizedPoint is not None:
            payload["norm_x"] = event.normalizedPoint.x
            payload["norm_y"] = event.normalizedPoint.y
        elif event.position is not None:
            payload["x"] = event.position.x
            payload["y"] = event.position.y
        else:
            raise ValueError("MouseEvent must have either position or normalized_point")

        if event.button is not None:
            payload["button"] = event.button

        return Message(msgType=MessageType.MOUSE_EVENT, payload=payload)

    @staticmethod
    def keyEventMessage_create(event: KeyEvent) -> Message:
        """Create a message carrying a key event.

        The event's modifier state is not sent; it is meaningful only on the
        server.

        Args:
            event: Key press or release to send.

        Returns:
            A ``KEY_EVENT`` message, with ``keysym`` only if the event has one.

        Example:
            >>> press = KeyEvent(eventType=EventType.KEY_PRESS, keycode=38, keysym=97)
            >>> MessageBuilder.keyEventMessage_create(press).payload
            {'event_type': 'key_press', 'keycode': 38, 'keysym': 97}
        """
        payload: dict[str, object] = {
            "event_type": event.eventType.value,
            "keycode": event.keycode,
        }
        if event.keysym is not None:
            payload["keysym"] = event.keysym

        return Message(msgType=MessageType.KEY_EVENT, payload=payload)

    @staticmethod
    def keepaliveMessage_create() -> Message:
        """Create the empty message that shows a connection is alive.

        Returns:
            A ``KEEPALIVE`` message with an empty payload.

        Example:
            >>> MessageBuilder.keepaliveMessage_create().payload
            {}
        """
        return Message(msgType=MessageType.KEEPALIVE, payload={})

    @staticmethod
    def errorMessage_create(error: str) -> Message:
        """Create a message reporting an error to the peer.

        Args:
            error: Description of what went wrong.

        Returns:
            An ``ERROR`` message.

        Example:
            >>> MessageBuilder.errorMessage_create("server full").payload
            {'error': 'server full'}
        """
        return Message(msgType=MessageType.ERROR, payload={"error": error})


class MessageParser:
    """Recovers events and transitions from protocol messages.

    All methods are static; the class is a namespace. Payloads are trusted,
    not validated: a missing required key raises ``KeyError``.

    Example:
        >>> message = Message(MessageType.KEY_EVENT, {"event_type": "key_press", "keycode": 38})
        >>> MessageParser.keyEvent_parse(message).keycode
        38
    """

    @staticmethod
    def mouseEvent_parse(msg: Message) -> MouseEvent:
        """Recover a mouse event from a ``MOUSE_EVENT`` message.

        Normalized coordinates (``norm_x``, ``norm_y``) are used when present;
        otherwise pixel coordinates (``x``, ``y``), which older peers and
        button events send.

        Args:
            msg: Message whose payload describes a mouse event.

        Returns:
            The event, located by a normalized point or by a pixel position.

        Raises:
            ValueError: If the payload has neither pair of coordinates.

        Example:
            >>> message = Message(
            ...     MessageType.MOUSE_EVENT,
            ...     {"event_type": "mouse_button_press", "x": 10, "y": 20, "button": 1},
            ... )
            >>> event = MessageParser.mouseEvent_parse(message)
            >>> event.position, event.button
            (Position(x=10, y=20), 1)
        """
        payload: _MousePayload = cast(_MousePayload, msg.payload)
        eventType: EventType = EventType(payload["event_type"])

        if "norm_x" in payload and "norm_y" in payload:
            return MouseEvent(
                eventType=eventType,
                normalizedPoint=NormalizedPoint(x=payload["norm_x"], y=payload["norm_y"]),
                button=payload.get("button"),
            )
        elif "x" in payload and "y" in payload:
            return MouseEvent(
                eventType=eventType,
                position=Position(x=payload["x"], y=payload["y"]),
                button=payload.get("button"),
            )
        else:
            raise ValueError("MouseEvent message must contain either (norm_x, norm_y) or (x, y)")

    @staticmethod
    def keyEvent_parse(msg: Message) -> KeyEvent:
        """Recover a key event from a ``KEY_EVENT`` message.

        Args:
            msg: Message whose payload describes a key event.

        Returns:
            The event, with ``keysym`` None if the payload has none and
            ``state`` always None.

        Example:
            >>> payload = {"event_type": "key_release", "keycode": 38}
            >>> event = MessageParser.keyEvent_parse(Message(MessageType.KEY_EVENT, payload))
            >>> event.eventType, event.keycode, event.keysym
            (<EventType.KEY_RELEASE: 'key_release'>, 38, None)
        """
        payload: _KeyPayload = cast(_KeyPayload, msg.payload)
        return KeyEvent(
            eventType=EventType(payload["event_type"]),
            keycode=payload["keycode"],
            keysym=payload.get("keysym"),
        )

    @staticmethod
    def screenTransition_parse(msg: Message) -> ScreenTransition:
        """Recover a screen transition from a ``SCREEN_ENTER`` or ``SCREEN_LEAVE`` message.

        Args:
            msg: Message whose payload describes a boundary crossing.

        Returns:
            The edge crossed and the pointer position in pixels.

        Example:
            >>> message = Message(MessageType.SCREEN_ENTER, {"direction": "left", "x": 0, "y": 500})
            >>> MessageParser.screenTransition_parse(message).direction
            <Direction.LEFT: 'left'>
        """
        payload: _TransitionPayload = cast(_TransitionPayload, msg.payload)
        return ScreenTransition(
            direction=Direction(payload["direction"]),
            position=Position(x=payload["x"], y=payload["y"]),
        )
