"""TCP server for tx2tx event broadcasting"""

from __future__ import annotations

import logging
import select
import socket
from collections.abc import Callable

from tx2tx.protocol.message import Message, MessageBuilder

logger = logging.getLogger(__name__)

# Maximum buffer size to prevent memory exhaustion (1MB)
MAX_BUFFER_SIZE = 1024 * 1024


class ClientConnection:
    """Represents a connected client"""

    def __init__(self, clientSocket: socket.socket, address: tuple[str, int]) -> None:
        """Initialize client connection

        Args:
            clientSocket: clientSocket value.
            address: address value.

        Returns:
            Result value.
        """
        self.socket: socket.socket = clientSocket
        self.address: tuple[str, int] = address
        self.buffer: str = ""
        self.screenWidth: int | None = None
        self.screenHeight: int | None = None
        self.name: str | None = None

    def message_send(self, message: Message) -> None:
        """Send message to client

        Args:
            message: message value.

        Returns:
            None.
        """
        data = message.json_serialize() + "\n"
        self.socket.sendall(data.encode("utf-8"))
        # Removed debug log - too noisy

    def data_receive(self) -> list[Message]:
        """Receive data from client and parse into messages

        Args:
            None.

        Returns:
            Result value.
        """
        try:
            data = self.socket.recv(4096)
            if not data:
                raise ConnectionError("Connection closed by client")

            decoded = data.decode("utf-8")

            # Check buffer size to prevent memory exhaustion
            if len(self.buffer) + len(decoded) > MAX_BUFFER_SIZE:
                logger.error(
                    f"Buffer overflow from {self.address}: buffer size would exceed {MAX_BUFFER_SIZE} bytes"
                )
                raise ConnectionError("Buffer size limit exceeded")

            self.buffer += decoded

            # Parse complete messages (newline-delimited)
            messages: list[Message] = []
            while "\n" in self.buffer:
                line, self.buffer = self.buffer.split("\n", 1)
                if line.strip():
                    try:
                        msg = Message.json_deserialize(line)
                        messages.append(msg)
                        # Removed debug log - too noisy
                    except Exception as e:
                        logger.error(f"Failed to parse message from {self.address}: {e}")

            return messages

        except (OSError, UnicodeDecodeError) as e:
            raise ConnectionError(f"Socket error: {e}")

    def connection_close(self) -> None:
        """Close connection to client

        Args:
            None.

        Returns:
            Result value.
        """
        """Close connection to client"""
        try:
            self.socket.close()
        except Exception as e:
            logger.error(f"Error closing connection to {self.address}: {e}")


class ServerNetwork:
    """TCP server for accepting and managing client connections"""

    def __init__(self, host: str, port: int, maxClients: int = 1) -> None:
        """Initialize server network

        Args:
            host: host value.
            port: port value.
            maxClients: maxClients value.

        Returns:
            Result value.
        """
        self.host: str = host
        self.port: int = port
        self.maxClients: int = maxClients
        self.serverSocket: socket.socket | None = None
        self.clients: list[ClientConnection] = []
        self.isRunning: bool = False

    def server_start(self) -> None:
        """Start TCP server and begin listening for connections

        Args:
            None.

        Returns:
            Result value.
        """
        self.serverSocket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.serverSocket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.serverSocket.bind((self.host, self.port))
        self.serverSocket.listen(self.maxClients)
        self.serverSocket.setblocking(False)
        self.isRunning = True

        logger.info(f"Server listening on {self.host}:{self.port}")

    def server_stop(self) -> None:
        """Stop server and close all connections

        Args:
            None.

        Returns:
            Result value.
        """
        """Stop server and close all connections"""
        self.isRunning = False

        # Close all client connections
        for client in self.clients[:]:
            self.client_disconnect(client)

        # Close server socket
        if self.serverSocket:
            try:
                self.serverSocket.close()
            except Exception as e:
                logger.error(f"Error closing server socket: {e}")
            finally:
                self.serverSocket = None

        logger.info("Server stopped")

    def connections_accept(self) -> None:
        """Accept pending client connections (non-blocking)

        Args:
            None.

        Returns:
            Result value.
        """
        """Accept pending client connections (non-blocking)"""
        if not self.serverSocket:
            return

        # Use select to check if there's a pending connection
        readable, _, _ = select.select([self.serverSocket], [], [], 0)
        if not readable:
            return

        try:
            clientSocket, address = self.serverSocket.accept()
            clientSocket.setblocking(False)

            # Check if we've reached max clients
            if len(self.clients) >= self.maxClients:
                logger.warning(f"Max clients reached, rejecting {address}")
                clientSocket.close()
                return

            client = ClientConnection(clientSocket, address)
            self.clients.append(client)

            # Send hello message
            helloMsg = MessageBuilder.helloMessage_create()
            client.message_send(helloMsg)

            logger.info(f"Client connected: {address}")

        except Exception as e:
            logger.error(f"Error accepting connection: {e}")

    def client_disconnect(self, client: ClientConnection) -> None:
        """Disconnect a client

        Args:
            client: client value.

        Returns:
            Result value.
        """
        if client in self.clients:
            self.clients.remove(client)
            client.connection_close()
            logger.info(f"Client disconnected: {client.address}")

    def clientData_receive(
        self, message_handler: Callable[[ClientConnection, Message], None]
    ) -> None:
        """Receive data from all connected clients (non-blocking)

        Args:
            message_handler: message_handler value.

        Returns:
            Result value.
        """
        for client in self.clients[:]:
            # Check if client has data available
            try:
                readable, _, _ = select.select([client.socket], [], [], 0)
                if not readable:
                    continue

                messages = client.data_receive()
                for message in messages:
                    message_handler(client, message)

            except ConnectionError as e:
                logger.warning(f"Client {client.address} connection error: {e}")
                self.client_disconnect(client)
            except Exception as e:
                logger.error(f"Error receiving from {client.address}: {e}")
                self.client_disconnect(client)

    def messageToAll_broadcast(self, message: Message) -> None:
        """Broadcast message to all connected clients

        Args:
            message: message value.

        Returns:
            Result value.
        """
        for client in self.clients[:]:
            try:
                client.message_send(message)
            except Exception as e:
                logger.error(f"Error sending to {client.address}: {e}")
                self.client_disconnect(client)

    def messageToClient_send(self, clientName: str, message: Message) -> bool:
        """Send message to a specific client by name

        Args:
            clientName: Name of client to send to
            message: Message to send

        Returns:
            True if sent, False if client not found
        """
        targetClient: ClientConnection | None = self.clientByName_get(clientName)

        if targetClient:
            try:
                targetClient.message_send(message)
                return True
            except Exception as e:
                logger.error(f"Error sending to {targetClient.address}: {e}")
                self.client_disconnect(targetClient)
                return False
        return False

    def clientByName_get(self, clientName: str) -> ClientConnection | None:
        """Resolve a target client for a configured client name.

        Args:
            clientName: Configured client name.

        Returns:
            Matching client connection or None.
        """
        matchedClients: list[ClientConnection] = [
            client for client in self.clients if client.name == clientName
        ]
        if len(matchedClients) == 1:
            return matchedClients[0]
        if len(matchedClients) > 1:
            selectedClient: ClientConnection = matchedClients[-1]
            logger.warning(
                "Multiple clients matched '%s'; routing to most recent %s",
                clientName,
                selectedClient.address,
            )
            return selectedClient

        return None

    def clients_count(self) -> int:
        """Get number of connected clients

        Args:
            None.

        Returns:
            Result value.
        """
        return len(self.clients)
