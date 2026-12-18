"""Client runtime coordinator.

This module orchestrates client startup, backend wiring, network session
lifecycle, and the receive/inject loop through explicit callback injection.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from tx2tx import BUILD_LABEL
from tx2tx.client.bootstrap import (
    backendOptions_resolve,
    configWithSettings_load,
    displayConnection_establish,
    loggingWithConfig_setup,
    serverAddressWithConfig_parse,
    softwareCursor_create,
)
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

__all__ = [
    "ClientRunCallbacks",
    "ClientRuntimeResources",
    "client_run",
    "messageLoopWithComponents_run",
    "messageLoop_run",
]


class LoggerProtocol(Protocol):
    """Minimal logger contract used by client runtime coordinator."""

    def info(self, msg: str, *args: object) -> None:
        """Emit info-level log message."""
        ...

    def warning(self, msg: str, *args: object) -> None:
        """Emit warning-level log message."""
        ...

    def error(self, msg: str, *args: object, exc_info: bool = False) -> None:
        """Emit error-level log message."""
        ...


class ServerAddressParseProtocol(Protocol):
    """Contract for server address parse callback."""

    def __call__(self, server: str) -> tuple[str, int]:
        """Parse host and port from server string."""
        ...


class LoggingSetupProtocol(Protocol):
    """Contract for logging setup callback."""

    def __call__(self, level: str, logFormat: str, logFile: str | None) -> None:
        """Configure runtime logging for client process."""
        ...


class ServerMessageHandleProtocol(Protocol):
    """Contract for single-message dispatch callback."""

    def __call__(
        self,
        message: Message,
        injector: InputInjector | None,
        displayManager: DisplayBackend | None,
        softwareCursor: SoftwareCursor | None,
    ) -> None:
        """Handle one incoming server message."""
        ...


@dataclass
class ClientRunCallbacks:
    """Callback bundle used by client runtime coordinator.

    Attributes:
        serverAddress_parse:
            Server-address parse callback.
        logging_setup:
            Logging setup callback.
        serverMessage_handle:
            Message dispatch callback.
    """

    serverAddress_parse: ServerAddressParseProtocol
    logging_setup: LoggingSetupProtocol
    serverMessage_handle: ServerMessageHandleProtocol


@dataclass
class ClientRuntimeResources:
    """Runtime resources required by client message loop.

    Attributes:
        config:
            Loaded client config.
        network:
            Client network transport.
        eventInjector:
            Backend input injector.
        displayManager:
            Backend display manager.
        softwareCursor:
            Optional software cursor.
        reconnectEnabled:
            Whether automatic reconnect is enabled.
        clientName:
            Optional client name.
        host:
            Target server host.
        port:
            Target server port.
        screenGeometry:
            Local screen geometry.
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


def client_run(
    args: argparse.Namespace,
    callbacks: ClientRunCallbacks,
    logger: LoggerProtocol,
) -> None:
    """Execute client startup and runtime loop lifecycle.

    Args:
        args:
            Parsed client CLI namespace.
        callbacks:
            Runtime callback bundle.
        logger:
            Runtime logger.
    """
    resources: ClientRuntimeResources = runtimeResources_initialize(args, callbacks, logger)
    runtimeLoop_run(resources, callbacks, logger)


def runtimeResources_initialize(
    args: argparse.Namespace,
    callbacks: ClientRunCallbacks,
    logger: LoggerProtocol,
) -> ClientRuntimeResources:
    """Initialize client runtime resources.

    Args:
        args:
            Parsed client CLI namespace.
        callbacks:
            Runtime callback bundle.
        logger:
            Runtime logger.

    Returns:
        Fully initialized client runtime resources.
    """
    config: Config = configWithSettings_load(args)
    loggingWithConfig_setup(args, config, callbacks.logging_setup)
    host: str
    port: int
    host, port = serverAddressWithConfig_parse(config, callbacks.serverAddress_parse)
    startupConfiguration_log(args, config, host, port, logger)

    backendOptions: ClientBackendOptions = backendOptions_resolve(args, config)
    displayManager, eventInjector = clientBackend_create(
        backendName=backendOptions.backendName,
        displayName=config.client.display,
        waylandHelper=backendOptions.waylandHelper,
    )
    screenGeometry: Screen = displayConnection_establish(displayManager)
    injectionReadiness_validate(eventInjector, displayManager, logger)

    softwareCursor: SoftwareCursor | None = softwareCursor_create(
        args=args,
        backendName=backendOptions.backendName,
        displayManager=displayManager,
    )

    network: ClientNetwork = ClientNetwork(
        host=host,
        port=port,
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
        host=host,
        port=port,
        screenGeometry=screenGeometry,
    )


def startupConfiguration_log(
    args: argparse.Namespace,
    config: Config,
    host: str,
    port: int,
    logger: LoggerProtocol,
) -> None:
    """Emit startup configuration telemetry for client process.

    Args:
        args:
            Parsed client CLI namespace.
        config:
            Loaded client config.
        host:
            Target server host.
        port:
            Target server port.
        logger:
            Runtime logger.
    """
    logger.info("tx2tx client v%s", BUILD_LABEL)
    if args.name:
        logger.info("Client name: %s", args.name)
    logger.info("Connecting to %s:%s", host, port)
    logger.info("Display: %s", config.client.display or "$DISPLAY")


def injectionReadiness_validate(
    eventInjector: InputInjector,
    displayManager: DisplayBackend,
    logger: LoggerProtocol,
) -> None:
    """Validate backend injection readiness before network session start.

    Args:
        eventInjector:
            Input injector instance.
        displayManager:
            Display backend instance.
        logger:
            Runtime logger.
    """
    if eventInjector.injectionReady_check():
        logger.info("Input injection ready")
        return

    logger.error("Input injection not available for selected backend")
    displayManager.connection_close()
    sys.exit(1)


def runtimeLoop_run(
    resources: ClientRuntimeResources,
    callbacks: ClientRunCallbacks,
    logger: LoggerProtocol,
) -> None:
    """Execute connection lifecycle and process message loop.

    Args:
        resources:
            Initialized client runtime resources.
        callbacks:
            Runtime callback bundle.
        logger:
            Runtime logger.
    """
    try:
        resources.network.connection_establish(
            screenWidth=resources.screenGeometry.width,
            screenHeight=resources.screenGeometry.height,
            clientName=resources.clientName,
        )
        logger.info("Client running. Press Ctrl+C to stop.")
        messageLoop_run(resources, callbacks, logger)
    except ConnectionError as exc:
        logger.error("Failed to connect: %s", exc)
        sys.exit(1)
    except Exception as exc:
        logger.error("Client error: %s", exc, exc_info=True)
        raise
    finally:
        resources.network.connection_close()
        resources.displayManager.connection_close()


def messageLoop_run(
    resources: ClientRuntimeResources,
    callbacks: ClientRunCallbacks,
    logger: LoggerProtocol,
) -> None:
    """Run client receive/inject loop.

    Args:
        resources:
            Client runtime resources.
        callbacks:
            Runtime callback bundle.
        logger:
            Runtime logger.
    """
    messageLoopWithComponents_run(
        network=resources.network,
        eventInjector=resources.eventInjector,
        displayManager=resources.displayManager,
        softwareCursor=resources.softwareCursor,
        reconnectEnabled=resources.reconnectEnabled,
        callbacks=callbacks,
        logger=logger,
    )


def messageLoopWithComponents_run(
    network: ClientNetwork,
    eventInjector: InputInjector,
    displayManager: DisplayBackend,
    softwareCursor: SoftwareCursor | None,
    reconnectEnabled: bool,
    callbacks: ClientRunCallbacks,
    logger: LoggerProtocol,
) -> None:
    """Run client receive/inject loop from explicit components.

    Args:
        network:
            Client network transport.
        eventInjector:
            Input injector.
        displayManager:
            Display backend.
        softwareCursor:
            Optional software cursor.
        reconnectEnabled:
            Whether automatic reconnect is enabled.
        callbacks:
            Runtime callback bundle.
        logger:
            Runtime logger.
    """
    while network.connectionStatus_check():
        try:
            loopStepWithComponents_process(
                network=network,
                eventInjector=eventInjector,
                displayManager=displayManager,
                softwareCursor=softwareCursor,
                callbacks=callbacks,
            )
            time.sleep(settings.RECONNECT_CHECK_INTERVAL)
        except ConnectionError as exc:
            logger.error("Connection error: %s", exc)
            if not reconnectEnabled:
                break
            if network.reconnection_attempt():
                logger.info("Reconnected successfully")
                continue
            logger.error("Reconnection failed, exiting")
            break


def loopStep_process(resources: ClientRuntimeResources, callbacks: ClientRunCallbacks) -> None:
    """Process one loop step by receiving and dispatching all pending messages.

    Args:
        resources:
            Client runtime resources.
        callbacks:
            Runtime callback bundle.
    """
    loopStepWithComponents_process(
        network=resources.network,
        eventInjector=resources.eventInjector,
        displayManager=resources.displayManager,
        softwareCursor=resources.softwareCursor,
        callbacks=callbacks,
    )


def loopStepWithComponents_process(
    network: ClientNetwork,
    eventInjector: InputInjector,
    displayManager: DisplayBackend,
    softwareCursor: SoftwareCursor | None,
    callbacks: ClientRunCallbacks,
) -> None:
    """Process one loop step from explicit components.

    Args:
        network:
            Client network transport.
        eventInjector:
            Input injector.
        displayManager:
            Display backend.
        softwareCursor:
            Optional software cursor.
        callbacks:
            Runtime callback bundle.
    """
    messages: list[Message] = network.messages_receive()
    message: Message
    for message in messages:
        callbacks.serverMessage_handle(
            message,
            eventInjector,
            displayManager,
            softwareCursor,
        )
