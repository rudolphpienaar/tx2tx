"""TCP side of the server: the listener and its connected clients.

Clients connect over TCP and exchange newline-delimited JSON messages with
the server. Nothing here blocks: the listener and every client socket are
polled with a zero timeout, so the server loop can call in on every tick.

Key components:
    - ClientConnection: one connected client and its receive buffer.
    - ServerNetwork: the listening socket and the list of clients.
    - MessageHandler: signature of the callback given received messages.

Typical usage:
    network = ServerNetwork(host="0.0.0.0", port=24800, maxClients=2)
    network.server_start()
    network.connections_accept()
    network.clientData_receive(message_handle)
    network.messageToClient_send("tablet", message)
    network.server_stop()

Dependencies:
    Standard library sockets and ``tx2tx.protocol.message``. Messages are
    UTF-8 JSON, one per line. Connections are neither authenticated nor
    encrypted.
"""

from __future__ import annotations

import codecs
import logging
import select
import socket
from collections.abc import Callable

from tx2tx.protocol.message import Message, MessageBuilder

logger: logging.Logger = logging.getLogger(__name__)

MAX_BUFFER_SIZE: int = 1024 * 1024
RECEIVE_CHUNK_BYTES: int = 4096
MESSAGE_DELIMITER: str = "\n"
MESSAGE_ENCODING: str = "utf-8"

ClientAddress = tuple[str, int]


class ClientConnection:
    """One connected client.

    Attributes:
        socket: The client's non-blocking TCP socket.
        address: Remote ``(host, port)``.
        buffer: Received text not yet ending in a complete message.
        screenWidth: Client's screen width in pixels, once its hello says.
        screenHeight: Client's screen height in pixels, once its hello says.
        name: Lower-case client name, once its hello says; input is routed
            by this.

    Example:
        >>> from unittest.mock import Mock
        >>> client = ClientConnection(Mock(), ("127.0.0.1", 40000))
        >>> (client.name, client.buffer)
        (None, '')
    """

    def __init__(self, clientSocket: socket.socket, address: ClientAddress) -> None:
        """Wrap an accepted socket.

        Args:
            clientSocket: Accepted, non-blocking client socket.
            address: Remote ``(host, port)``.
        """
        self.socket: socket.socket = clientSocket
        self.address: ClientAddress = address
        self.buffer: str = ""
        # Decodes across chunks, so a character split between two reads is
        # completed by the second and not rejected in the first.
        self._decoder: codecs.IncrementalDecoder = codecs.getincrementaldecoder(MESSAGE_ENCODING)()
        self.screenWidth: int | None = None
        self.screenHeight: int | None = None
        self.name: str | None = None

    def message_send(self, message: Message) -> None:
        """Send one message to the client.

        Args:
            message: Message to serialize and send, followed by a newline.

        Raises:
            OSError: If the socket cannot take the data.

        Example:
            >>> from unittest.mock import Mock
            >>> from tx2tx.protocol.message import MessageType
            >>> client = ClientConnection(Mock(), ("127.0.0.1", 40000))
            >>> client.message_send(Message(MessageType.KEEPALIVE, {}))
            >>> client.socket.sendall.call_count
            1
        """
        data: str = message.json_serialize() + MESSAGE_DELIMITER
        self.socket.sendall(data.encode(MESSAGE_ENCODING))

    def data_receive(self) -> list[Message]:
        """Read what the client has sent and return the complete messages.

        Call only when the socket is readable. A partial trailing message,
        or character, stays buffered for the next call; a line that is not a valid
        message is logged and dropped.

        Returns:
            Complete messages received, in order; possibly none.

        Raises:
            ConnectionError: If the client closed the connection, the socket
                failed, the data is not UTF-8, or the buffer would exceed
                ``MAX_BUFFER_SIZE``.

        Example:
            >>> from unittest.mock import Mock
            >>> client = ClientConnection(Mock(), ("127.0.0.1", 40000))
            >>> client.socket.recv.return_value = b'{"type": "keepalive", "pay'
            >>> client.data_receive()
            []
            >>> client.buffer
            '{"type": "keepalive", "pay'
        """
        try:
            data: bytes = self.socket.recv(RECEIVE_CHUNK_BYTES)
            if not data:
                raise ConnectionError("Connection closed by client")

            decoded: str = self._decoder.decode(data)
            if len(self.buffer) + len(decoded) > MAX_BUFFER_SIZE:
                logger.error(
                    "Buffer overflow from %s: buffer size would exceed %s bytes",
                    self.address,
                    MAX_BUFFER_SIZE,
                )
                raise ConnectionError("Buffer size limit exceeded")
            self.buffer += decoded
            return self._bufferedMessages_parse()
        except (OSError, UnicodeDecodeError) as error:
            raise ConnectionError(f"Socket error: {error}") from error

    def _bufferedMessages_parse(self) -> list[Message]:
        """Take every complete line out of the buffer and parse it.

        Returns:
            Messages parsed from the complete lines, in order.
        """
        messages: list[Message] = []
        while MESSAGE_DELIMITER in self.buffer:
            line, self.buffer = self.buffer.split(MESSAGE_DELIMITER, 1)
            if not line.strip():
                continue
            try:
                messages.append(Message.json_deserialize(line))
            except Exception as error:
                logger.error("Failed to parse message from %s: %s", self.address, error)
        return messages

    def connection_close(self) -> None:
        """Close the client's socket. A failure to close is logged.

        Example:
            >>> from unittest.mock import Mock
            >>> client = ClientConnection(Mock(), ("127.0.0.1", 40000))
            >>> client.connection_close()
            >>> client.socket.close.call_count
            1
        """
        try:
            self.socket.close()
        except Exception as error:
            logger.error("Error closing connection to %s: %s", self.address, error)


MessageHandler = Callable[[ClientConnection, Message], None]


class ServerNetwork:
    """The server's listening socket and its connected clients.

    Attributes:
        host: Address the listener binds to.
        port: TCP port the listener binds to.
        maxClients: Most clients connected at once; further connections are
            refused.
        serverSocket: The listening socket, or None while stopped.
        clients: Connected clients, oldest first.
        isRunning: True from ``server_start`` until ``server_stop`` or until
            something clears it to end the server loop.

    Example:
        >>> network = ServerNetwork(host="127.0.0.1", port=0, maxClients=2)
        >>> (network.isRunning, network.clients_count())
        (False, 0)
    """

    def __init__(self, host: str, port: int, maxClients: int = 1) -> None:
        """Describe a listener; nothing is opened until ``server_start``.

        Args:
            host: Address to bind to.
            port: TCP port to bind to.
            maxClients: Most clients connected at once.
        """
        self.host: str = host
        self.port: int = port
        self.maxClients: int = maxClients
        self.serverSocket: socket.socket | None = None
        self.clients: list[ClientConnection] = []
        self.isRunning: bool = False

    def server_start(self) -> None:
        """Open the listening socket and start accepting connections.

        Raises:
            OSError: If the address cannot be bound.

        Example:
            >>> network = ServerNetwork(host="127.0.0.1", port=0)
            >>> network.server_start()
            >>> network.isRunning
            True
            >>> network.server_stop()
        """
        self.serverSocket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.serverSocket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.serverSocket.bind((self.host, self.port))
        self.serverSocket.listen(self.maxClients)
        self.serverSocket.setblocking(False)
        self.isRunning = True

        logger.info("Server listening on %s:%s", self.host, self.port)

    def server_stop(self) -> None:
        """Disconnect every client and close the listening socket.

        Safe to call when already stopped.

        Example:
            >>> network = ServerNetwork(host="127.0.0.1", port=0)
            >>> network.server_stop()
            >>> network.isRunning
            False
        """
        self.isRunning = False

        for client in self.clients[:]:
            self.client_disconnect(client)

        if self.serverSocket:
            try:
                self.serverSocket.close()
            except Exception as error:
                logger.error("Error closing server socket: %s", error)
            finally:
                self.serverSocket = None

        logger.info("Server stopped")

    def connections_accept(self) -> None:
        """Accept one pending connection, if there is one, and greet it.

        A connection beyond ``maxClients`` is closed at once. Errors are
        logged, not raised.

        Example:
            >>> network = ServerNetwork(host="127.0.0.1", port=0)
            >>> network.connections_accept()
            >>> network.clients_count()
            0
        """
        if not self.serverSocket:
            return

        readable, _, _ = select.select([self.serverSocket], [], [], 0)
        if not readable:
            return

        try:
            clientSocket, address = self.serverSocket.accept()
            clientSocket.setblocking(False)

            if len(self.clients) >= self.maxClients:
                logger.warning("Max clients reached, rejecting %s", address)
                clientSocket.close()
                return

            client: ClientConnection = ClientConnection(clientSocket, address)
            self.clients.append(client)
            client.message_send(MessageBuilder.helloMessage_create())

            logger.info("Client connected: %s", address)
        except Exception as error:
            logger.error("Error accepting connection: %s", error)

    def client_disconnect(self, client: ClientConnection) -> None:
        """Close a client's connection and forget it.

        Args:
            client: Client to drop; ignored if it is not connected.

        Example:
            >>> from unittest.mock import Mock
            >>> network = ServerNetwork(host="127.0.0.1", port=0)
            >>> client = ClientConnection(Mock(), ("127.0.0.1", 40000))
            >>> network.clients.append(client)
            >>> network.client_disconnect(client)
            >>> network.clients_count()
            0
        """
        if client in self.clients:
            self.clients.remove(client)
            client.connection_close()
            logger.info("Client disconnected: %s", client.address)

    def clientData_receive(self, messageHandler: MessageHandler) -> None:
        """Hand every message that clients have sent to a handler.

        A client whose connection fails, or whose message makes the handler
        raise, is disconnected.

        Args:
            messageHandler: Called once per message with the client it came
                from.

        Example:
            >>> network = ServerNetwork(host="127.0.0.1", port=0)
            >>> network.clientData_receive(lambda client, message: None)
        """
        for client in self.clients[:]:
            try:
                readable, _, _ = select.select([client.socket], [], [], 0)
                if not readable:
                    continue
                for message in client.data_receive():
                    messageHandler(client, message)
            except ConnectionError as error:
                logger.warning("Client %s connection error: %s", client.address, error)
                self.client_disconnect(client)
            except Exception as error:
                logger.error("Error receiving from %s: %s", client.address, error)
                self.client_disconnect(client)

    def messageToClient_send(self, clientName: str, message: Message) -> bool:
        """Send a message to the client with a given name.

        Args:
            clientName: Lower-case client name.
            message: Message to send.

        Returns:
            True if the message was sent; False if no such client is
            connected or the send failed, in which case the client has been
            disconnected.

        Example:
            >>> from tx2tx.protocol.message import MessageType
            >>> network = ServerNetwork(host="127.0.0.1", port=0)
            >>> network.messageToClient_send("tablet", Message(MessageType.KEEPALIVE, {}))
            False
        """
        targetClient: ClientConnection | None = self.clientByName_get(clientName)
        if targetClient is None:
            return False
        try:
            targetClient.message_send(message)
        except Exception as error:
            logger.error("Error sending to %s: %s", targetClient.address, error)
            self.client_disconnect(targetClient)
            return False
        return True

    def clientByName_get(self, clientName: str) -> ClientConnection | None:
        """Find the connected client with a given name.

        Args:
            clientName: Lower-case client name.

        Returns:
            The client, or None. If several connections hold the name, the
            most recent one.

        Example:
            >>> from unittest.mock import Mock
            >>> network = ServerNetwork(host="127.0.0.1", port=0)
            >>> client = ClientConnection(Mock(), ("127.0.0.1", 40000))
            >>> client.name = "tablet"
            >>> network.clients.append(client)
            >>> network.clientByName_get("tablet") is client
            True
        """
        matchedClients: list[ClientConnection] = [
            client for client in self.clients if client.name == clientName
        ]
        if not matchedClients:
            return None
        selectedClient: ClientConnection = matchedClients[-1]
        if len(matchedClients) > 1:
            logger.warning(
                "Multiple clients matched '%s'; routing to most recent %s",
                clientName,
                selectedClient.address,
            )
        return selectedClient

    def clients_count(self) -> int:
        """Count the connected clients.

        Returns:
            Number of connected clients.

        Example:
            >>> ServerNetwork(host="127.0.0.1", port=0).clients_count()
            0
        """
        return len(self.clients)
