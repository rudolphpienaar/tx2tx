"""Messages the server receives from its clients.

Clients send very little: a hello that names them and reports their screen
size, and keepalives. The name is what the server routes input by, so a new
connection that claims a name already in use replaces the older one.

Key components:
    - clientMessage_handle: act on one message from a client.

Typical usage:
    network.clientData_receive(
        lambda client, message: clientMessage_handle(client, message, network)
    )

Dependencies:
    ``tx2tx.protocol.message`` and ``tx2tx.server.network``. Client names are
    compared in lower case.
"""

from __future__ import annotations

import logging

from tx2tx.protocol.message import Message, MessageType
from tx2tx.server.network import ClientConnection, ServerNetwork

logger: logging.Logger = logging.getLogger(__name__)

_SCREEN_WIDTH_KEY: str = "screen_width"
_SCREEN_HEIGHT_KEY: str = "screen_height"
_CLIENT_NAME_KEY: str = "client_name"
_VERSION_KEY: str = "version"


def clientMessage_handle(
    client: ClientConnection,
    message: Message,
    network: ServerNetwork,
) -> None:
    """Act on one message received from a client.

    Args:
        client: Connection the message arrived on.
        message: The message. A hello updates the connection; a keepalive is
            noted; anything else is logged and ignored.
        network: Server network, used to drop an older connection that holds
            the same name.

    Example:
        >>> from unittest.mock import Mock
        >>> from tx2tx.protocol.message import MessageBuilder
        >>> client = ClientConnection(Mock(), ("127.0.0.1", 9))
        >>> network = ServerNetwork(host="127.0.0.1", port=0)
        >>> hello = MessageBuilder.helloMessage_create(clientName="Tablet")
        >>> clientMessage_handle(client, hello, network)
        >>> client.name
        'tablet'
    """
    logger.info("Received %s from %s", message.msgType.value, client.address)

    if message.msgType == MessageType.HELLO:
        _helloMessage_handle(client, message, network)
        return
    if message.msgType == MessageType.KEEPALIVE:
        logger.debug("Keepalive received")
        return
    if message.msgType == MessageType.SCREEN_ENTER:
        logger.warning("Received deprecated SCREEN_ENTER message from client (ignored)")
        return

    logger.warning("Unexpected message type: %s", message.msgType.value)


def _helloMessage_handle(
    client: ClientConnection,
    message: Message,
    network: ServerNetwork,
) -> None:
    """Record what a client's hello says about it.

    Args:
        client: Connection to update with screen size and name.
        message: The hello message.
        network: Server network, used to drop older same-named connections.
    """
    payload: dict[str, object] = message.payload
    _clientGeometry_apply(client, payload)
    _clientName_apply(client, payload, network)

    logger.info(
        "Client handshake: version=%s, screen=%sx%s, name=%s",
        payload.get(_VERSION_KEY),
        client.screenWidth,
        client.screenHeight,
        client.name,
    )


def _clientGeometry_apply(client: ClientConnection, payload: dict[str, object]) -> None:
    """Copy the client's screen size from a hello payload, if it has one.

    Args:
        client: Connection to update.
        payload: Hello payload; both dimensions must be present as integers
            or numeric strings, in pixels, or nothing is changed.
    """
    if _SCREEN_WIDTH_KEY not in payload or _SCREEN_HEIGHT_KEY not in payload:
        return
    screenWidthRaw: object = payload[_SCREEN_WIDTH_KEY]
    screenHeightRaw: object = payload[_SCREEN_HEIGHT_KEY]
    if not isinstance(screenWidthRaw, (int, str)):
        return
    if not isinstance(screenHeightRaw, (int, str)):
        return
    client.screenWidth = int(screenWidthRaw)
    client.screenHeight = int(screenHeightRaw)


def _clientName_apply(
    client: ClientConnection,
    payload: dict[str, object],
    network: ServerNetwork,
) -> None:
    """Name the connection from a hello payload and evict older namesakes.

    Args:
        client: Connection to name.
        payload: Hello payload; without a name nothing is changed.
        network: Server network whose other connections with the same
            lower-cased name are disconnected.
    """
    if _CLIENT_NAME_KEY not in payload:
        return

    normalizedName: str = str(payload[_CLIENT_NAME_KEY]).lower()
    client.name = normalizedName

    for existingClient in list(network.clients):
        if existingClient is client or existingClient.name != normalizedName:
            continue
        logger.warning(
            "Duplicate client name '%s' detected. Disconnecting old connection from %s.",
            normalizedName,
            existingClient.address,
        )
        network.client_disconnect(existingClient)
