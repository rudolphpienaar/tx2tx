"""Unit tests for server handshake/control-plane message handling."""

from __future__ import annotations

from unittest.mock import Mock

from tx2tx.protocol.message import Message, MessageBuilder, MessageType
from tx2tx.server import server_handshake
from tx2tx.server.network import ClientConnection, ServerNetwork


class TestServerHandshake:
    """Tests for server handshake policy module."""

    def test_helloMessage_setsGeometryAndName(self) -> None:
        """HELLO payload should set geometry and normalized client name."""
        client = Mock(spec=ClientConnection)
        client.address = ("127.0.0.1", 9999)
        client.name = None
        client.screenWidth = None
        client.screenHeight = None

        network = Mock(spec=ServerNetwork)
        network.clients = [client]

        logger = Mock()

        helloMessage: Message = MessageBuilder.helloMessage_create(
            version="0.1.0",
            screenWidth=1920,
            screenHeight=1080,
            clientName="PENGUIN",
        )

        server_handshake.clientMessage_handle(
            client=client,
            message=helloMessage,
            network=network,
            logger=logger,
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

        logger = Mock()

        helloMessage: Message = MessageBuilder.helloMessage_create(clientName="WEST")

        server_handshake.clientMessage_handle(
            client=newClient,
            message=helloMessage,
            network=network,
            logger=logger,
        )

        network.client_disconnect.assert_called_once_with(staleClient)
        assert newClient.name == "west"

    def test_keepaliveMessage_logsDebugOnly(self) -> None:
        """KEEPALIVE should not mutate client/network state."""
        client = Mock(spec=ClientConnection)
        client.address = ("127.0.0.1", 9999)

        network = Mock(spec=ServerNetwork)
        network.clients = [client]

        logger = Mock()

        keepaliveMessage: Message = Message(msgType=MessageType.KEEPALIVE, payload={})
        server_handshake.clientMessage_handle(
            client=client,
            message=keepaliveMessage,
            network=network,
            logger=logger,
        )

        network.client_disconnect.assert_not_called()
        logger.debug.assert_called_once_with("Keepalive received")
