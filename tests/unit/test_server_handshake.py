"""Unit tests for server handshake/control-plane message handling."""

from __future__ import annotations

import logging
from unittest.mock import Mock

import pytest

from tx2tx.protocol.message import Message, MessageBuilder, MessageType
from tx2tx.server import handshake
from tx2tx.server.network import ClientConnection, ServerNetwork


class TestServerHandshake:
    """Tests for server handshake policy module.

    Example:
        pytest tests/unit/test_server_handshake.py::TestServerHandshake
    """

    def test_helloMessage_setsGeometryAndName(self) -> None:
        """HELLO payload should set geometry and normalized client name."""
        client = Mock(spec=ClientConnection)
        client.address = ("127.0.0.1", 9999)
        client.name = None
        client.screenWidth = None
        client.screenHeight = None

        network = Mock(spec=ServerNetwork)
        network.clients = [client]

        helloMessage: Message = MessageBuilder.helloMessage_create(
            version="0.1.0",
            screenWidth=1920,
            screenHeight=1080,
            clientName="PENGUIN",
        )

        handshake.clientMessage_handle(
            client=client,
            message=helloMessage,
            network=network,
        )

        assert client.screenWidth == 1920
        assert client.screenHeight == 1080
        assert client.name == "penguin"

    def test_helloMessage_disconnectsDuplicateNameClients(self) -> None:
        """HELLO with duplicate name must disconnect stale client entry."""
        staleClient = Mock(spec=ClientConnection)
        staleClient.name = "west"
        staleClient.address = ("127.0.0.1", 10001)

        newClient = Mock(spec=ClientConnection)
        newClient.name = None
        newClient.address = ("127.0.0.1", 10002)
        newClient.screenWidth = None
        newClient.screenHeight = None

        network = Mock(spec=ServerNetwork)
        network.clients = [staleClient, newClient]

        helloMessage: Message = MessageBuilder.helloMessage_create(clientName="WEST")

        handshake.clientMessage_handle(
            client=newClient,
            message=helloMessage,
            network=network,
        )

        network.client_disconnect.assert_called_once_with(staleClient)
        assert newClient.name == "west"

    def test_keepaliveMessage_logsDebugOnly(self, caplog: pytest.LogCaptureFixture) -> None:
        """KEEPALIVE should not mutate client/network state."""
        client = Mock(spec=ClientConnection)
        client.address = ("127.0.0.1", 9999)

        network = Mock(spec=ServerNetwork)
        network.clients = [client]

        keepaliveMessage: Message = Message(msgType=MessageType.KEEPALIVE, payload={})
        with caplog.at_level(logging.DEBUG, logger="tx2tx.server.handshake"):
            handshake.clientMessage_handle(
                client=client,
                message=keepaliveMessage,
                network=network,
            )

        network.client_disconnect.assert_not_called()
        assert "Keepalive received" in caplog.messages
