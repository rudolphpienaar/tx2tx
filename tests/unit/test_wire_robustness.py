"""Unit tests for how both ends treat awkward data on the connection."""

from __future__ import annotations

import json
import select
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tx2tx.client.network import ClientNetwork
from tx2tx.client.runtime import loopStep_process
from tx2tx.common.types import EventType, KeyEvent
from tx2tx.protocol.message import Message, MessageBuilder, MessageType
from tx2tx.server.network import ClientConnection

CLIENT_NAME: str = "café"


def _helloLine_build() -> bytes:
    """Build one hello message whose client name holds a two-byte character.

    Returns:
        The message as UTF-8 bytes, newline included, with the character
        written literally and not as a JSON escape.
    """
    hello: Message = MessageBuilder.helloMessage_create(
        screenWidth=800, screenHeight=600, clientName=CLIENT_NAME
    )
    wire = json.loads(hello.json_serialize())
    return (json.dumps(wire, ensure_ascii=False) + "\n").encode("utf-8")


def _chunks_split(line: bytes) -> tuple[bytes, bytes]:
    """Cut a message in the middle of its two-byte character.

    Args:
        line: Encoded message containing ``CLIENT_NAME``.

    Returns:
        The two halves; neither is valid UTF-8 on its own.
    """
    cut: int = line.index("é".encode()) + 1
    return line[:cut], line[cut:]


class TestSplitCharacter:
    """A multibyte character that arrives across two reads.

    Example:
        pytest tests/unit/test_wire_robustness.py::TestSplitCharacter
    """

    def test_serverKeepsTheConnection(self) -> None:
        """The server completes the character with the second read."""
        first, second = _chunks_split(_helloLine_build())
        client = ClientConnection(Mock(), ("127.0.0.1", 40000))
        client.socket.recv.side_effect = [first, second]  # type: ignore[attr-defined]

        assert client.data_receive() == []
        messages = client.data_receive()

        assert [message.msgType for message in messages] == [MessageType.HELLO]
        assert CLIENT_NAME in json.dumps(messages[0].payload, ensure_ascii=False)

    def test_clientKeepsTheConnection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The client completes the character with the second read."""
        first, second = _chunks_split(_helloLine_build())
        network = ClientNetwork(host="localhost", port=24800)
        network.socket = Mock()
        network.socket.recv.side_effect = [first, second]
        network.isConnected = True
        monkeypatch.setattr(select, "select", lambda r, w, x, timeout: (r, [], []))

        assert network.messages_receive() == []
        messages = network.messages_receive()

        assert [message.msgType for message in messages] == [MessageType.HELLO]
        assert network.isConnected


class TestMalformedPayload:
    """A message that parses as JSON but lacks what its type needs.

    Example:
        pytest tests/unit/test_wire_robustness.py::TestMalformedPayload
    """

    def test_clientSkipsItAndCarriesOn(self) -> None:
        """The bad message is dropped; the next one is still injected."""
        malformed = Message(msgType=MessageType.KEY_EVENT, payload={})
        valid = MessageBuilder.keyEventMessage_create(
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=38)
        )
        injector = Mock()
        resources = SimpleNamespace(
            network=Mock(),
            eventInjector=injector,
            displayManager=Mock(),
            softwareCursor=None,
        )
        resources.network.messages_receive.return_value = [malformed, valid]

        loopStep_process(resources)  # type: ignore[arg-type]

        assert injector.keyEvent_inject.call_count == 1
