"""Client runtime compatibility API.

This module preserves legacy import symbols while delegating implementation
to focused client modules.
"""

from __future__ import annotations

import argparse
import logging
from typing import TYPE_CHECKING

from tx2tx.client.client_cli import arguments_parse as _argumentsParse
from tx2tx.client.client_cli import serverAddress_parse as _serverAddress_parse
from tx2tx.client.client_dispatch import keyMessage_handle as _keyMessage_handle
from tx2tx.client.client_dispatch import (
    mouseEventForInjection_build as _mouseEventForInjection_build,
)
from tx2tx.client.client_dispatch import mouseMessage_handle as _mouseMessage_handle
from tx2tx.client.client_dispatch import serverMessage_handle as _serverMessage_handle
from tx2tx.client.client_logging import logging_setup as _loggingSetup
from tx2tx.client.client_runtime_coordinator import ClientRunCallbacks
from tx2tx.client.client_runtime_coordinator import client_run as _clientRun
from tx2tx.client.client_runtime_coordinator import (
    messageLoopWithComponents_run as _messageLoopWithComponents_run,
)
from tx2tx.client.network import ClientNetwork
from tx2tx.common.types import MouseEvent
from tx2tx.input.backend import DisplayBackend, InputInjector
from tx2tx.protocol.message import Message

if TYPE_CHECKING:
    from tx2tx.x11.software_cursor import SoftwareCursor

logger = logging.getLogger(__name__)

__all__ = [
    "ClientRunCallbacks",
    "arguments_parse",
    "client_run",
    "keyMessage_handle",
    "logging_setup",
    "messageLoop_run",
    "mouseEventForInjection_build",
    "mouseMessage_handle",
    "serverAddress_parse",
    "serverMessage_handle",
]


def arguments_parse() -> argparse.Namespace:
    """Compatibility wrapper for client CLI argument parsing.

    Returns:
        Parsed client CLI namespace.
    """
    return _argumentsParse()


def serverAddress_parse(server: str) -> tuple[str, int]:
    """Compatibility wrapper for server-address parsing.

    Args:
        server:
            Server endpoint as `host:port`.

    Returns:
        Tuple of `(host, port)`.
    """
    return _serverAddress_parse(server)


def logging_setup(level: str, logFormat: str, logFile: str | None) -> None:
    """Compatibility wrapper for client logging setup.

    Args:
        level:
            Log level name.
        logFormat:
            Base logging format string.
        logFile:
            Optional log-file path.
    """
    _loggingSetup(level, logFormat, logFile)


def serverMessage_handle(
    message: Message,
    injector: InputInjector | None = None,
    displayManager: DisplayBackend | None = None,
    softwareCursor: SoftwareCursor | None = None,
) -> None:
    """Compatibility wrapper for server message dispatch.

    Args:
        message:
            Incoming protocol message.
        injector:
            Optional input injector.
        displayManager:
            Optional display backend.
        softwareCursor:
            Optional software cursor.
    """
    _serverMessage_handle(message, injector, displayManager, softwareCursor)


def mouseMessage_handle(
    message: Message,
    injector: InputInjector | None,
    displayManager: DisplayBackend | None,
    softwareCursor: SoftwareCursor | None,
) -> None:
    """Compatibility wrapper for mouse message handling.

    Args:
        message:
            Incoming protocol message.
        injector:
            Optional input injector.
        displayManager:
            Optional display backend.
        softwareCursor:
            Optional software cursor.
    """
    _mouseMessage_handle(message, injector, displayManager, softwareCursor)


def mouseEventForInjection_build(
    mouseEvent: MouseEvent,
    displayManager: DisplayBackend,
    softwareCursor: SoftwareCursor | None,
) -> MouseEvent | None:
    """Compatibility wrapper for mouse event normalization policy.

    Args:
        mouseEvent:
            Incoming protocol mouse event.
        displayManager:
            Local display backend.
        softwareCursor:
            Optional software cursor.

    Returns:
        Injection-ready mouse event, or `None`.
    """
    return _mouseEventForInjection_build(mouseEvent, displayManager, softwareCursor)


def keyMessage_handle(message: Message, injector: InputInjector | None) -> None:
    """Compatibility wrapper for key message handling.

    Args:
        message:
            Incoming protocol message.
        injector:
            Optional input injector.
    """
    _keyMessage_handle(message, injector)


def client_run(args: argparse.Namespace) -> None:
    """Compatibility wrapper for client runtime execution.

    Args:
        args:
            Parsed client CLI namespace.
    """
    callbacks: ClientRunCallbacks = ClientRunCallbacks(
        serverAddress_parse=serverAddress_parse,
        logging_setup=logging_setup,
        serverMessage_handle=serverMessage_handle,
    )
    _clientRun(args=args, callbacks=callbacks, logger=logger)


def messageLoop_run(
    network: ClientNetwork,
    eventInjector: InputInjector,
    displayManager: DisplayBackend,
    softwareCursor: SoftwareCursor | None,
    reconnectEnabled: bool,
) -> None:
    """Compatibility wrapper for legacy message-loop signature.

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
            Reconnect policy flag.
    """
    callbacks: ClientRunCallbacks = ClientRunCallbacks(
        serverAddress_parse=serverAddress_parse,
        logging_setup=logging_setup,
        serverMessage_handle=serverMessage_handle,
    )
    _messageLoopWithComponents_run(
        network=network,
        eventInjector=eventInjector,
        displayManager=displayManager,
        softwareCursor=softwareCursor,
        reconnectEnabled=reconnectEnabled,
        callbacks=callbacks,
        logger=logger,
    )
