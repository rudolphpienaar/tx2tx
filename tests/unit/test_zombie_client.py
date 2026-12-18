from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from tx2tx.protocol.message import Message, MessageBuilder, MessageType
from tx2tx.server.main import clientMessage_handle
from tx2tx.server.network import ClientConnection, ServerNetwork


class TestZombieClient(unittest.TestCase):
    def test_zombie_client_blackhole_repro(self):
        """Verify duplicate-name routing prefers the newest connection."""
        server = ServerNetwork("localhost", 0)

        # Create "Zombie" client
        zombieSocket = MagicMock()
        zombieClient = ClientConnection(zombieSocket, ("127.0.0.1", 10001))
        zombieClient.name = "west"
        server.clients.append(zombieClient)

        # Create "New" client
        newSocket = MagicMock()
        newClient = ClientConnection(newSocket, ("127.0.0.1", 10002))
        newClient.name = "west"
        server.clients.append(newClient)

        # Verify duplicate-name routing uses newest connection.
        msg = Message(MessageType.KEEPALIVE, {})
        server.messageToClient_send("west", msg)
        zombieSocket.sendall.assert_not_called()
        newSocket.sendall.assert_called()

    def test_zombie_cleanup(self):
        """Verify that clientMessage_handle disconnects existing clients
        with the same name when a new HELLO is received.
        """
        server = MagicMock(spec=ServerNetwork)
        server.clients = []

        # 1. Setup Zombie Client
        zombieClient = MagicMock(spec=ClientConnection)
        zombieClient.name = "west"
        zombieClient.address = ("127.0.0.1", 10001)
        server.clients.append(zombieClient)

        # 2. Setup New Client (connecting now)
        newClient = MagicMock(spec=ClientConnection)
        newClient.name = None  # Not identified yet
        newClient.address = ("127.0.0.1", 10002)
        newClient.screenWidth = 1920
        newClient.screenHeight = 1080
        server.clients.append(newClient)

        # 3. Send HELLO from New Client
        helloMsg = MessageBuilder.helloMessage_create(
            clientName="WEST"
        )  # Check case insensitivity too

        # 4. Call handler
        clientMessage_handle(newClient, helloMsg, server)

        # 5. Verify New Client is named correctly
        self.assertEqual(newClient.name, "west")

        # 6. VERIFY: Zombie client was disconnected
        server.client_disconnect.assert_called_with(zombieClient)

        print("\nCONFIRMED: Zombie client disconnected upon name collision.")


if __name__ == "__main__":
    unittest.main()
