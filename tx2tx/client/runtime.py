"""Client startup sequence and receive/inject loop.

Runs the client from a parsed command line: prepare config, logging, backend
and display, connect to the server, then receive messages and inject the
events they carry until the connection is lost for good or the user
interrupts.

Key components:
    - ClientRuntimeResources: everything the running client holds.
    - client_run: start the client and run it to completion.
    - runtimeResources_initialize: perform every startup step before connecting.
    - runtimeLoop_run: connect, run the message loop, and always clean up.
    - messageLoop_run: receive and inject until the connection is lost.
    - loopStep_process: dispatch the messages that are waiting right now.

Typical usage:
    from tx2tx.client.cli import arguments_parse
    from tx2tx.client.runtime import client_run

    client_run(arguments_parse())

Dependencies:
    The other tx2tx.client modules, tx2tx.common (config, settings, types)
    and tx2tx.input (backend protocols and factory). ``args`` is the
    namespace of the tx2tx or stand-alone client command line.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from tx2tx import BUILD_LABEL
from tx2tx.client.bootstrap import (
    backendOptions_resolve,
    configWithSettings_load,
    displayConnection_establish,
    loggingWithConfig_setup,
    serverAddressWithConfig_parse,
    softwareCursor_create,
)
from tx2tx.client.cli import ServerAddress
from tx2tx.client.dispatch import serverMessage_handle
from tx2tx.client.network import ClientNetwork
from tx2tx.common.config import Config
from tx2tx.common.runtime_models import ClientBackendOptions
from tx2tx.common.settings import settings
from tx2tx.common.types import Screen
from tx2tx.input.backend import DisplayBackend, InputInjector
from tx2tx.input.factory import clientBackend_create
from tx2tx.protocol.message import Message

if TYPE_CHECKING:
    from tx2tx.x11.software_cursor import SoftwareCursor

logger = logging.getLogger(__name__)

EXIT_FAILURE: int = 1


@dataclass
class ClientRuntimeResources:
    """Everything the running client holds, gathered at startup.

    Attributes:
        config: Loaded client config.
        network: TCP transport to the server, not yet connected.
        eventInjector: Backend that replays input events.
        displayManager: Connected display backend.
        softwareCursor: Software cursor overlay, or ``None`` when not in use.
        reconnectEnabled: Whether a lost connection is retried.
        clientName: Name announced to the server, or ``None``.
        host: Server host.
        port: Server TCP port.
        screenGeometry: Local screen size in pixels, announced to the server.

    Example:
        >>> resources = runtimeResources_initialize(args)  # doctest: +SKIP
        >>> resources.screenGeometry  # doctest: +SKIP
        Screen(width=1920, height=1080)
    """

    config: Config
    network: ClientNetwork
    eventInjector: InputInjector
    displayManager: DisplayBackend
    softwareCursor: SoftwareCursor | None
    reconnectEnabled: bool
    clientName: str | None
    host: str
    port: int
    screenGeometry: Screen


def client_run(args: argparse.Namespace) -> None:
    """Start the client and run it until the connection ends.

    Args:
        args: Parsed tx2tx or stand-alone client command line.

    Example:
        >>> from tx2tx.client.cli import arguments_parse
        >>> client_run(arguments_parse())  # doctest: +SKIP
    """
    resources: ClientRuntimeResources = runtimeResources_initialize(args)
    runtimeLoop_run(resources)


def runtimeResources_initialize(args: argparse.Namespace) -> ClientRuntimeResources:
    """Perform every startup step that comes before connecting to the server.

    Loads the config, sets up logging, resolves the server address and the
    backend, connects to the display, checks that input can be injected, and
    creates the software cursor and the (unconnected) network transport. Any
    step that fails exits the process with status 1.

    Args:
        args: Parsed tx2tx or stand-alone client command line.

    Returns:
        The resources the message loop needs, with the display connected and
        the network not yet connected.

    Example:
        >>> resources = runtimeResources_initialize(args)  # doctest: +SKIP
        >>> resources.network.connectionStatus_check()  # doctest: +SKIP
        False
    """
    config: Config = configWithSettings_load(args)
    loggingWithConfig_setup(args, config)
    address: ServerAddress = serverAddressWithConfig_parse(config)
    _startupConfiguration_log(args, config, address)

    backendOptions: ClientBackendOptions = backendOptions_resolve(args, config)
    displayManager: DisplayBackend
    eventInjector: InputInjector
    displayManager, eventInjector = clientBackend_create(
        backendName=backendOptions.backendName,
        displayName=config.client.display,
        waylandHelper=backendOptions.waylandHelper,
    )
    screenGeometry: Screen = displayConnection_establish(displayManager)
    _injectionReadiness_validate(eventInjector, displayManager)

    softwareCursor: SoftwareCursor | None = softwareCursor_create(
        args=args,
        backendName=backendOptions.backendName,
        displayManager=displayManager,
    )

    network: ClientNetwork = ClientNetwork(
        host=address.host,
        port=address.port,
        reconnectEnabled=config.client.reconnect.enabled,
        reconnectMaxAttempts=config.client.reconnect.maxAttempts,
        reconnectDelay=config.client.reconnect.delaySeconds,
    )

    return ClientRuntimeResources(
        config=config,
        network=network,
        eventInjector=eventInjector,
        displayManager=displayManager,
        softwareCursor=softwareCursor,
        reconnectEnabled=config.client.reconnect.enabled,
        clientName=args.name,
        host=address.host,
        port=address.port,
        screenGeometry=screenGeometry,
    )


def _startupConfiguration_log(
    args: argparse.Namespace, config: Config, address: ServerAddress
) -> None:
    """Log the build, the client name, the server and the display in use.

    Args:
        args: Parsed command line, read for ``name``.
        config: Loaded config, read for the display name.
        address: Server the client is about to connect to.
    """
    logger.info("tx2tx client v%s", BUILD_LABEL)
    if args.name:
        logger.info("Client name: %s", args.name)
    logger.info("Connecting to %s:%s", address.host, address.port)
    logger.info("Display: %s", config.client.display or "$DISPLAY")


def _injectionReadiness_validate(
    eventInjector: InputInjector, displayManager: DisplayBackend
) -> None:
    """Exit unless the backend can inject input.

    Checked before connecting, so that a client that could only swallow
    events never announces itself to the server.

    Args:
        eventInjector: Backend that replays input events.
        displayManager: Connected display backend, closed before exiting.

    Raises:
        SystemExit: With status 1 if injection is not available.
    """
    if eventInjector.injectionReady_check():
        logger.info("Input injection ready")
        return

    logger.error("Input injection not available for selected backend")
    displayManager.connection_close()
    sys.exit(EXIT_FAILURE)


def runtimeLoop_run(resources: ClientRuntimeResources) -> None:
    """Connect to the server, run the message loop, and always clean up.

    The network and display connections are closed however the loop ends.

    Args:
        resources: Resources from ``runtimeResources_initialize``.

    Raises:
        SystemExit: With status 1 if the server cannot be reached.
        Exception: Any other error from the loop, after it has been logged.

    Example:
        >>> runtimeLoop_run(runtimeResources_initialize(args))  # doctest: +SKIP
    """
    try:
        resources.network.connection_establish(
            screenWidth=resources.screenGeometry.width,
            screenHeight=resources.screenGeometry.height,
            clientName=resources.clientName,
        )
        logger.info("Client running. Press Ctrl+C to stop.")
        messageLoop_run(resources)
    except ConnectionError as exc:
        logger.error("Failed to connect: %s", exc)
        sys.exit(EXIT_FAILURE)
    except Exception as exc:
        logger.error("Client error: %s", exc, exc_info=True)
        raise
    finally:
        resources.network.connection_close()
        if resources.softwareCursor is not None:
            resources.softwareCursor.window_destroy()
        resources.displayManager.connection_close()


def messageLoop_run(resources: ClientRuntimeResources) -> None:
    """Receive and inject messages until the connection is lost for good.

    Each pass dispatches the messages that are waiting, then sleeps for the
    settings' check interval. A connection error ends the loop unless
    reconnecting is enabled and succeeds.

    Args:
        resources: Resources whose network is connected.

    Example:
        >>> from unittest.mock import Mock
        >>> resources = Mock()
        >>> resources.network.connectionStatus_check.return_value = False
        >>> messageLoop_run(resources)
        >>> resources.network.messages_receive.called
        False
    """
    network: ClientNetwork = resources.network
    while network.connectionStatus_check():
        try:
            loopStep_process(resources)
            time.sleep(settings.RECONNECT_CHECK_INTERVAL)
        except ConnectionError as exc:
            logger.error("Connection error: %s", exc)
            if not resources.reconnectEnabled:
                break
            if network.reconnection_attempt():
                logger.info("Reconnected successfully")
                continue
            logger.error("Reconnection failed, exiting")
            break


def loopStep_process(resources: ClientRuntimeResources) -> None:
    """Dispatch every message that is waiting on the connection right now.

    Args:
        resources: Resources whose network is connected.

    A message whose payload cannot be read is logged and skipped.

    Raises:
        ConnectionError: If the connection is lost while receiving.

    Example:
        >>> from unittest.mock import Mock
        >>> from tx2tx.protocol.message import MessageBuilder
        >>> resources = Mock()
        >>> keepalive = MessageBuilder.keepaliveMessage_create()
        >>> resources.network.messages_receive.return_value = [keepalive]
        >>> loopStep_process(resources)
        >>> resources.eventInjector.keyEvent_inject.called
        False
    """
    messages: list[Message] = resources.network.messages_receive()
    for message in messages:
        try:
            serverMessage_handle(
                message,
                resources.eventInjector,
                resources.displayManager,
                resources.softwareCursor,
            )
        except (KeyError, TypeError, ValueError) as exc:
            # A payload with a missing or mistyped field is one bad message,
            # not a reason to stop serving the ones that follow.
            logger.error("Dropping malformed %s message: %r", message.msgType.value, exc)
