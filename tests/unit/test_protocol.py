"""Unit tests for protocol message serialization/deserialization."""

from __future__ import annotations

import pytest

from tx2tx.common.types import (
    Direction,
    EventType,
    KeyEvent,
    MouseEvent,
    NormalizedPoint,
    Position,
    ScreenTransition,
)
from tx2tx.protocol.message import Message, MessageBuilder, MessageParser, MessageType


class TestMessageSerialization:
    """Test Message JSON serialization.

    Example:
        pytest tests/unit/test_protocol.py::TestMessageSerialization
    """

    def test_serialize_deserialize_round_trip(self) -> None:
        """Test message can be serialized and deserialized."""
        msg = Message(msgType=MessageType.HELLO, payload={"version": "2.0.0", "test": "data"})

        jsonStr = msg.json_serialize()
        restored = Message.json_deserialize(jsonStr)

        assert restored.msgType == msg.msgType
        assert restored.payload == msg.payload

    def test_serialize_contains_msg_type(self) -> None:
        """Test serialized message contains msgType field."""
        msg = Message(msgType=MessageType.KEEPALIVE, payload={})
        jsonStr = msg.json_serialize()

        assert '"msg_type": "keepalive"' in jsonStr


class TestMessageBuilder:
    """Test MessageBuilder creates correct messages.

    Example:
        pytest tests/unit/test_protocol.py::TestMessageBuilder
    """

    def test_hello_message(self) -> None:
        """Test HELLO message creation."""
        msg = MessageBuilder.helloMessage_create(
            version="2.0.0", screenWidth=1920, screenHeight=1080
        )

        assert msg.msgType == MessageType.HELLO
        assert msg.payload["version"] == "2.0.0"
        assert msg.payload["screen_width"] == 1920
        assert msg.payload["screen_height"] == 1080

    def test_hello_message_with_client_name(self) -> None:
        """Test HELLO message creation with client name."""
        msg = MessageBuilder.helloMessage_create(
            version="2.0.0", screenWidth=1920, screenHeight=1080, clientName="phomux"
        )

        assert msg.msgType == MessageType.HELLO
        assert msg.payload["client_name"] == "phomux"

    def test_hello_message_without_screen(self) -> None:
        """Test HELLO message without screen dimensions."""
        msg = MessageBuilder.helloMessage_create(version="2.0.0")

        assert msg.msgType == MessageType.HELLO
        assert msg.payload["version"] == "2.0.0"
        assert "screen_width" not in msg.payload

    def test_screen_info_message(self) -> None:
        """Test SCREEN_INFO message creation."""
        msg = MessageBuilder.screenInfoMessage_create(width=2560, height=1440)

        assert msg.msgType == MessageType.SCREEN_INFO
        assert msg.payload["width"] == 2560
        assert msg.payload["height"] == 1440

    def test_screen_enter_message(self) -> None:
        """Test SCREEN_ENTER message creation."""
        transition = ScreenTransition(direction=Direction.LEFT, position=Position(x=0, y=500))
        msg = MessageBuilder.screenEnterMessage_create(transition)

        assert msg.msgType == MessageType.SCREEN_ENTER
        assert msg.payload["direction"] == "left"
        assert msg.payload["x"] == 0
        assert msg.payload["y"] == 500

    def test_mouse_event_with_normalized_point(self) -> None:
        """Test MOUSE_EVENT with normalized coordinates."""
        event = MouseEvent(
            eventType=EventType.MOUSE_MOVE, normalizedPoint=NormalizedPoint(x=0.5, y=0.75)
        )
        msg = MessageBuilder.mouseEventMessage_create(event)

        assert msg.msgType == MessageType.MOUSE_EVENT
        assert msg.payload["event_type"] == "mouse_move"
        assert msg.payload["norm_x"] == 0.5
        assert msg.payload["norm_y"] == 0.75
        assert "x" not in msg.payload  # Should use norm_x, not x

    def test_mouse_event_with_pixel_position(self) -> None:
        """Test MOUSE_EVENT with pixel coordinates (fallback)."""
        event = MouseEvent(
            eventType=EventType.MOUSE_BUTTON_PRESS, position=Position(x=100, y=200), button=1
        )
        msg = MessageBuilder.mouseEventMessage_create(event)

        assert msg.msgType == MessageType.MOUSE_EVENT
        assert msg.payload["event_type"] == "mouse_button_press"
        assert msg.payload["x"] == 100
        assert msg.payload["y"] == 200
        assert msg.payload["button"] == 1

    def test_mouse_event_hide_signal(self) -> None:
        """Test MOUSE_EVENT hide signal (negative coordinates)."""
        event = MouseEvent(
            eventType=EventType.MOUSE_MOVE, normalizedPoint=NormalizedPoint(x=-1.0, y=-1.0)
        )
        msg = MessageBuilder.mouseEventMessage_create(event)

        assert msg.payload["norm_x"] == -1.0
        assert msg.payload["norm_y"] == -1.0

    def test_key_event_message(self) -> None:
        """Test KEY_EVENT message creation."""
        event = KeyEvent(eventType=EventType.KEY_PRESS, keycode=65, keysym=0x0041)  # 'A'
        msg = MessageBuilder.keyEventMessage_create(event)

        assert msg.msgType == MessageType.KEY_EVENT
        assert msg.payload["event_type"] == "key_press"
        assert msg.payload["keycode"] == 65
        assert msg.payload["keysym"] == 0x0041

    def test_keepalive_message(self) -> None:
        """Test KEEPALIVE message creation."""
        msg = MessageBuilder.keepaliveMessage_create()

        assert msg.msgType == MessageType.KEEPALIVE
        assert msg.payload == {}

    def test_error_message(self) -> None:
        """Test ERROR message creation."""
        msg = MessageBuilder.errorMessage_create("Connection failed")

        assert msg.msgType == MessageType.ERROR
        assert msg.payload["error"] == "Connection failed"


class TestMessageParser:
    """Test MessageParser extracts correct data.

    Example:
        pytest tests/unit/test_protocol.py::TestMessageParser
    """

    def test_parse_mouse_event_normalized(self) -> None:
        """Test parsing MOUSE_EVENT with normalized coordinates."""
        msg = Message(
            msgType=MessageType.MOUSE_EVENT,
            payload={"event_type": "mouse_move", "norm_x": 0.5, "norm_y": 0.75},
        )

        event = MessageParser.mouseEvent_parse(msg)

        assert event.eventType == EventType.MOUSE_MOVE
        assert event.normalizedPoint is not None
        assert event.normalizedPoint.x == 0.5
        assert event.normalizedPoint.y == 0.75
        assert event.position is None

    def test_parse_mouse_event_pixels(self) -> None:
        """Test parsing MOUSE_EVENT with pixel coordinates."""
        msg = Message(
            msgType=MessageType.MOUSE_EVENT,
            payload={"event_type": "mouse_button_press", "x": 100, "y": 200, "button": 1},
        )

        event = MessageParser.mouseEvent_parse(msg)

        assert event.eventType == EventType.MOUSE_BUTTON_PRESS
        assert event.position is not None
        assert event.position.x == 100
        assert event.position.y == 200
        assert event.button == 1
        assert event.normalizedPoint is None

    def test_parse_mouse_event_missing_coords(self) -> None:
        """Test parsing MOUSE_EVENT without coordinates raises error."""
        msg = Message(msgType=MessageType.MOUSE_EVENT, payload={"event_type": "mouse_move"})

        with pytest.raises(ValueError, match="must contain either"):
            MessageParser.mouseEvent_parse(msg)

    def test_parse_key_event(self) -> None:
        """Test parsing KEY_EVENT."""
        msg = Message(
            msgType=MessageType.KEY_EVENT,
            payload={"event_type": "key_press", "keycode": 65, "keysym": 0x0041},
        )

        event = MessageParser.keyEvent_parse(msg)

        assert event.eventType == EventType.KEY_PRESS
        assert event.keycode == 65
        assert event.keysym == 0x0041

    def test_parse_key_event_without_keysym(self) -> None:
        """Test parsing KEY_EVENT without keysym."""
        msg = Message(
            msgType=MessageType.KEY_EVENT, payload={"event_type": "key_release", "keycode": 65}
        )

        event = MessageParser.keyEvent_parse(msg)

        assert event.eventType == EventType.KEY_RELEASE
        assert event.keycode == 65
        assert event.keysym is None

    def test_parse_screen_transition(self) -> None:
        """Test parsing SCREEN_ENTER/LEAVE."""
        msg = Message(
            msgType=MessageType.SCREEN_ENTER, payload={"direction": "left", "x": 0, "y": 540}
        )

        transition = MessageParser.screenTransition_parse(msg)

        assert transition.direction == Direction.LEFT
        assert transition.position.x == 0
        assert transition.position.y == 540


class TestProtocolRoundTrip:
    """Test complete message round-trip (build → serialize → deserialize → parse).

    Example:
        pytest tests/unit/test_protocol.py::TestProtocolRoundTrip
    """

    def test_mouse_move_round_trip(self) -> None:
        """Test MOUSE_MOVE with normalized coordinates survives round-trip."""
        # Build
        originalEvent = MouseEvent(
            eventType=EventType.MOUSE_MOVE, normalizedPoint=NormalizedPoint(x=0.3, y=0.7)
        )
        msg = MessageBuilder.mouseEventMessage_create(originalEvent)

        # Serialize
        jsonStr = msg.json_serialize()

        # Deserialize
        restoredMsg = Message.json_deserialize(jsonStr)

        # Parse
        restoredEvent = MessageParser.mouseEvent_parse(restoredMsg)

        assert restoredEvent.eventType == originalEvent.eventType
        assert restoredEvent.normalizedPoint.x == originalEvent.normalizedPoint.x
        assert restoredEvent.normalizedPoint.y == originalEvent.normalizedPoint.y

    def test_screen_transition_round_trip(self) -> None:
        """Test SCREEN_ENTER survives round-trip."""
        original = ScreenTransition(direction=Direction.RIGHT, position=Position(x=1919, y=500))
        msg = MessageBuilder.screenEnterMessage_create(original)

        jsonStr = msg.json_serialize()
        restoredMsg = Message.json_deserialize(jsonStr)
        restored = MessageParser.screenTransition_parse(restoredMsg)

        assert restored.direction == original.direction
        assert restored.position.x == original.position.x
        assert restored.position.y == original.position.y
