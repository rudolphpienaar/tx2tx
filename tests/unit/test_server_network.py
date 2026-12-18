"""Unit tests for the server's client routing."""

from __future__ import annotations

from unittest.mock import MagicMock

from tx2tx.protocol.message import Message, MessageType
from tx2tx.server.network import ClientConnection, ServerNetwork


class TestDuplicateNameRouting:
    """Two connections holding one name must not black-hole input.

    Example:
        pytest tests/unit/test_server_network.py::TestDuplicateNameRouting
    """

    def test_newestConnection_receivesMessage(self) -> None:
        """A message for a duplicated name goes to the newest connection."""
        network: ServerNetwork = ServerNetwork("localhost", 0)
        staleSocket = MagicMock()
        staleClient = ClientConnection(staleSocket, ("127.0.0.1", 10001))
        staleClient.name = "west"
        newSocket = MagicMock()
        newClient = ClientConnection(newSocket, ("127.0.0.1", 10002))
        newClient.name = "west"
        network.clients.extend([staleClient, newClient])

        sent: bool = network.messageToClient_send("west", Message(MessageType.KEEPALIVE, {}))

        assert sent
        staleSocket.sendall.assert_not_called()
        newSocket.sendall.assert_called_once()

    def test_sendFailure_disconnectsClient(self) -> None:
        """A client whose socket fails on send is dropped."""
        network: ServerNetwork = ServerNetwork("localhost", 0)
        brokenSocket = MagicMock()
        brokenSocket.sendall.side_effect = OSError("broken pipe")
        client = ClientConnection(brokenSocket, ("127.0.0.1", 10001))
        client.name = "west"
        network.clients.append(client)

        sent: bool = network.messageToClient_send("west", Message(MessageType.KEEPALIVE, {}))

        assert not sent
        assert network.clients_count() == 0
