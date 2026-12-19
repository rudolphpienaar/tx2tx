"""TCP transport between the tx2tx client and its server.

Owns the client's socket: connecting with retries, announcing the client with
a hello message, sending and receiving protocol messages, and reconnecting
after a lost connection.

Key components:
    - ClientNetwork: the client's connection to one server.

Typical usage:
    network = ClientNetwork(host="192.168.1.100", port=24800)
    network.connection_establish(screenWidth=1920, screenHeight=1080)
    while network.connectionStatus_check():
        for message in network.messages_receive():
            ...
    network.connection_close()

Dependencies:
    Standard library sockets and tx2tx.protocol.message. On the wire a
    message is one line of UTF-8 JSON ended by a newline.
"""

from __future__ import annotations

import codecs
import contextlib
import logging
import select
import socket
import time

from tx2tx.protocol.message import Message, MessageBuilder

logger = logging.getLogger(__name__)

BYTES_PER_MEBIBYTE: int = 1024 * 1024
# A server that never sends a newline must not be able to exhaust memory. The
# cap is applied to the decoded text, so it counts characters, not bytes.
MAX_BUFFER_SIZE: int = BYTES_PER_MEBIBYTE
RECEIVE_CHUNK_BYTES: int = 4096
POLL_TIMEOUT_SECONDS: float = 0
DEFAULT_RECONNECT_MAX_ATTEMPTS: int = 5
DEFAULT_RECONNECT_DELAY_SECONDS: float = 2.0
MESSAGE_DELIMITER: str = "\n"
WIRE_ENCODING: str = "utf-8"


class ClientNetwork:
    """The client's TCP connection to one tx2tx server.

    Connecting is retried up to a limit, with a delay between attempts. The
    screen size and client name given at the first connect are remembered, so
    that a reconnect announces the client in the same way.

    Attributes:
        host: Server host name or IP address.
        port: Server TCP port.
        reconnectEnabled: Whether failed and lost connections are retried.
        reconnectMaxAttempts: Most connect attempts made in a row.
        reconnectDelay: Pause between connect attempts, in seconds.
        socket: The connected socket, or ``None`` when not connected.
        buffer: Received text not yet ended by a newline.
        isConnected: Whether the last socket operation left the link usable.
        reconnectAttempts: Failed connect attempts since the last success.

    Example:
        >>> network = ClientNetwork(host="localhost", port=24800)
        >>> network.connectionStatus_check()
        False
    """

    def __init__(
        self,
        host: str,
        port: int,
        reconnectEnabled: bool = True,
        reconnectMaxAttempts: int = DEFAULT_RECONNECT_MAX_ATTEMPTS,
        reconnectDelay: float = DEFAULT_RECONNECT_DELAY_SECONDS,
    ) -> None:
        """Record where to connect and how to retry; does not connect.

        Args:
            host: Server host name or IP address.
            port: Server TCP port.
            reconnectEnabled: Whether failed and lost connections are retried.
            reconnectMaxAttempts: Most connect attempts made in a row.
            reconnectDelay: Pause between connect attempts, in seconds.
        """
        self.host: str = host
        self.port: int = port
        self.reconnectEnabled: bool = reconnectEnabled
        self.reconnectMaxAttempts: int = reconnectMaxAttempts
        self.reconnectDelay: float = reconnectDelay

        self.socket: socket.socket | None = None
        self.buffer: str = ""
        # Decodes across chunks, so a character split between two reads is
        # completed by the second and not rejected in the first.
        self._decoder: codecs.IncrementalDecoder = codecs.getincrementaldecoder(WIRE_ENCODING)()
        self.isConnected: bool = False
        self.reconnectAttempts: int = 0

        self._helloScreenWidth: int | None = None
        self._helloScreenHeight: int | None = None
        self._helloClientName: str | None = None

    def connection_establish(
        self,
        screenWidth: int | None = None,
        screenHeight: int | None = None,
        clientName: str | None = None,
    ) -> None:
        """Connect to the server and send the hello message.

        Attempts are repeated, with the configured delay, until one succeeds
        or the attempt limit is reached. With reconnecting disabled a single
        attempt is made.

        Args:
            screenWidth: Local screen width in pixels, announced in the
                hello. ``None`` keeps the value from an earlier call.
            screenHeight: Local screen height in pixels, announced in the
                hello. ``None`` keeps the value from an earlier call.
            clientName: Name announced in the hello. ``None`` keeps the value
                from an earlier call.

        Raises:
            ConnectionError: If no attempt succeeds.

        Example:
            >>> network = ClientNetwork(host="192.168.1.100", port=24800)
            >>> network.connection_establish(1920, 1080, "laptop")  # doctest: +SKIP
            >>> network.connectionStatus_check()  # doctest: +SKIP
            True
        """
        self._helloMetadata_store(screenWidth, screenHeight, clientName)
        while self._reconnectAttempts_check():
            if self._connectionAttempt_try():
                return
        raise ConnectionError(
            f"Failed to connect to {self.host}:{self.port} after "
            f"{self.reconnectMaxAttempts} attempts"
        )

    def _helloMetadata_store(
        self,
        screenWidth: int | None,
        screenHeight: int | None,
        clientName: str | None,
    ) -> None:
        """Remember what the hello announces, for this connect and later ones.

        Args:
            screenWidth: Screen width in pixels; ``None`` leaves it unchanged.
            screenHeight: Screen height in pixels; ``None`` leaves it unchanged.
            clientName: Client name; ``None`` leaves it unchanged.
        """
        if screenWidth is not None:
            self._helloScreenWidth = screenWidth
        if screenHeight is not None:
            self._helloScreenHeight = screenHeight
        if clientName is not None:
            self._helloClientName = clientName

    def _reconnectAttempts_check(self) -> bool:
        """Check whether another connect attempt is allowed.

        Returns:
            ``True`` while fewer attempts have failed than the limit.
        """
        return self.reconnectAttempts < self.reconnectMaxAttempts

    def _connectionAttempt_try(self) -> bool:
        """Make one attempt to connect and send the hello.

        Returns:
            ``True`` if the socket connected and the hello was sent.
        """
        try:
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket.connect((self.host, self.port))
            self.socket.setblocking(False)
            # Text left over from an earlier connection is not part of this one.
            self.buffer = ""
            self._decoder.reset()
            self.isConnected = True
            self.reconnectAttempts = 0
            logger.info("Connected to server %s:%s", self.host, self.port)
            self._helloMessage_send()
            return True
        except OSError as exc:
            self._connectionFailure_handle(exc)
            return False

    def _helloMessage_send(self) -> None:
        """Send the hello message with the remembered screen size and name."""
        helloMsg: Message = MessageBuilder.helloMessage_create(
            screenWidth=self._helloScreenWidth,
            screenHeight=self._helloScreenHeight,
            clientName=self._helloClientName,
        )
        self.message_send(helloMsg)

    def _connectionFailure_handle(self, error: Exception) -> None:
        """Count a failed connect attempt and wait before the next one.

        With reconnecting disabled the attempt count is set to its limit, so
        that the caller stops after this one failure. There is no wait after
        the last attempt.

        Args:
            error: What went wrong, for the log.
        """
        self.reconnectAttempts += 1
        logger.warning(
            "Connection attempt %s/%s failed: %s",
            self.reconnectAttempts,
            self.reconnectMaxAttempts,
            error,
        )
        self._socket_discard()

        if self.reconnectAttempts >= self.reconnectMaxAttempts:
            return
        if not self.reconnectEnabled:
            self.reconnectAttempts = self.reconnectMaxAttempts
            return
        time.sleep(self.reconnectDelay)

    def _socket_discard(self) -> None:
        """Close the socket after a failed attempt and forget it."""
        if self.socket is None:
            return
        # A close error is of no use here: the attempt has already failed and
        # that failure has been logged.
        with contextlib.suppress(Exception):
            self.socket.close()
        self.socket = None
        self.isConnected = False

    def connection_close(self) -> None:
        """Close the connection to the server.

        Safe to call when not connected, and more than once.

        Example:
            >>> network = ClientNetwork(host="localhost", port=24800)
            >>> network.connection_close()
            >>> network.connectionStatus_check()
            False
        """
        self.isConnected = False
        if self.socket is not None:
            try:
                self.socket.close()
            except Exception as exc:
                logger.error("Error closing socket: %s", exc)
            finally:
                self.socket = None
        logger.info("Connection closed")

    def message_send(self, message: Message) -> None:
        """Send one protocol message to the server.

        Args:
            message: Message to send.

        Raises:
            ConnectionError: If not connected, or the write fails. A failed
                write marks the connection as lost.

        Example:
            >>> network = ClientNetwork(host="localhost", port=24800)
            >>> network.message_send(MessageBuilder.keepaliveMessage_create())
            Traceback (most recent call last):
                ...
            ConnectionError: Not connected to server
        """
        if not self.isConnected or self.socket is None:
            raise ConnectionError("Not connected to server")

        try:
            data: str = message.json_serialize() + MESSAGE_DELIMITER
            self.socket.sendall(data.encode(WIRE_ENCODING))
        except OSError as exc:
            self.isConnected = False
            raise ConnectionError(f"Failed to send message: {exc}") from exc

    def messages_receive(self) -> list[Message]:
        """Read whatever the server has sent, without waiting.

        At most one chunk is read from the socket per call; a message or a
        character split across chunks is kept until the rest arrives.

        Returns:
            Complete messages in arrival order. Empty if nothing is waiting
            or no message is complete yet. Lines that do not parse are logged
            and skipped.

        Raises:
            ConnectionError: If not connected, the server closed the
                connection, the socket fails, the data is not UTF-8, or the
                unparsed text would exceed ``MAX_BUFFER_SIZE``. All but the
                first mark the connection as lost.

        Example:
            >>> network = ClientNetwork(host="localhost", port=24800)
            >>> network.messages_receive()
            Traceback (most recent call last):
                ...
            ConnectionError: Not connected to server
        """
        if not self.isConnected or self.socket is None:
            raise ConnectionError("Not connected to server")

        try:
            readable, _, _ = select.select([self.socket], [], [], POLL_TIMEOUT_SECONDS)
            if not readable:
                return []

            data: bytes = self.socket.recv(RECEIVE_CHUNK_BYTES)
            if not data:
                self.isConnected = False
                raise ConnectionError("Connection closed by server")

            decoded: str = self._decoder.decode(data)
            self._bufferOverflow_validate(decoded)
            self.buffer += decoded
            return self._bufferMessages_parse()
        except (OSError, UnicodeDecodeError) as exc:
            self.isConnected = False
            raise ConnectionError(f"Socket error: {exc}") from exc

    def _bufferOverflow_validate(self, decoded: str) -> None:
        """Refuse a chunk that would grow the buffer past its cap.

        Args:
            decoded: Newly received text, not yet added to the buffer.

        Raises:
            ConnectionError: If the buffer would exceed ``MAX_BUFFER_SIZE``.
                The connection is marked as lost.
        """
        if len(self.buffer) + len(decoded) <= MAX_BUFFER_SIZE:
            return
        logger.error("Buffer overflow: buffer size would exceed %s bytes", MAX_BUFFER_SIZE)
        self.isConnected = False
        raise ConnectionError("Buffer size limit exceeded")

    def _bufferMessages_parse(self) -> list[Message]:
        """Take every complete line out of the buffer and parse it.

        Returns:
            Parsed messages in order. Blank lines are skipped; a line that
            does not parse is logged and skipped.
        """
        messages: list[Message] = []
        while MESSAGE_DELIMITER in self.buffer:
            line: str
            line, self.buffer = self.buffer.split(MESSAGE_DELIMITER, 1)
            if not line.strip():
                continue
            try:
                message: Message = Message.json_deserialize(line)
                messages.append(message)
                logger.debug("Received from server: %s", message.msgType.value)
            except Exception as exc:
                logger.error("Failed to parse message: %s", exc)
        return messages

    def reconnection_attempt(self) -> bool:
        """Drop the current connection and connect again.

        The hello announces the same screen size and client name as before.

        Returns:
            ``True`` if the connection was re-established. ``False`` if
            reconnecting is disabled or every attempt failed.

        Example:
            >>> network = ClientNetwork("localhost", 24800, reconnectEnabled=False)
            >>> network.reconnection_attempt()
            False
        """
        if not self.reconnectEnabled:
            return False

        logger.info("Attempting to reconnect...")
        self.connection_close()
        self.reconnectAttempts = 0

        try:
            self.connection_establish(
                screenWidth=self._helloScreenWidth,
                screenHeight=self._helloScreenHeight,
                clientName=self._helloClientName,
            )
            return True
        except ConnectionError as exc:
            logger.error("Reconnection failed: %s", exc)
            return False

    def connectionStatus_check(self) -> bool:
        """Report whether the connection is believed to be usable.

        Returns:
            ``True`` when a socket is open and no operation on it has failed.

        Example:
            >>> ClientNetwork(host="localhost", port=24800).connectionStatus_check()
            False
        """
        return self.isConnected and self.socket is not None
