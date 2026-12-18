"""Client bootstrap helpers for config, backend, and session wiring."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tx2tx.client.network import ClientNetwork
from tx2tx.common.config import Config, ConfigLoader
from tx2tx.common.runtime_models import ClientBackendOptions
from tx2tx.common.settings import settings
from tx2tx.common.types import Screen
from tx2tx.input.backend import DisplayBackend, InputInjector

if TYPE_CHECKING:
    from tx2tx.x11.backend import X11DisplayBackend
    from tx2tx.x11.software_cursor import SoftwareCursor

logger = logging.getLogger(__name__)


def configWithSettings_load(args: argparse.Namespace) -> Config:
    """Load client config and initialize settings.

    Args:
        args: Parsed CLI args.

    Returns:
        Loaded config.
    """
    configPath: Path | None = Path(args.config) if args.config else None
    try:
        config: Config = ConfigLoader.configWithOverrides_load(
            filePath=configPath, server_address=args.server, display=args.display
        )
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        print("Create a config.yml file or specify path with --config", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error loading config: {e}", file=sys.stderr)
        sys.exit(1)
    settings.config_set(config)
    return config


def loggingWithConfig_setup(args: argparse.Namespace, config: Config, loggingSetupFunc) -> None:
    """Setup client logging from config and optional CLI override.

    Args:
        args: Parsed CLI args.
        config: Loaded config.
        loggingSetupFunc: Logging setup callback.
    """
    logLevel: str = getattr(args, "log_level", None) or config.logging.level
    loggingSetupFunc(logLevel, config.logging.format, config.logging.file)


def serverAddressWithConfig_parse(config: Config, serverAddressParseFunc) -> tuple[str, int]:
    """Parse and validate server address from config.

    Args:
        config: Loaded config.
        serverAddressParseFunc: Address parsing callback.

    Returns:
        Host and port tuple.
    """
    try:
        host: str
        port: int
        host, port = serverAddressParseFunc(config.client.serverAddress)
        return host, port
    except ValueError as e:
        logger.error(f"Invalid server address: {e}")
        sys.exit(1)


def backendOptions_resolve(args: argparse.Namespace, config: Config) -> ClientBackendOptions:
    """Resolve client backend options from args/config.

    Args:
        args: Parsed CLI args.
        config: Loaded config.

    Returns:
        Typed backend options.
    """
    backendName: str = getattr(args, "backend", None) or config.backend.name or "x11"
    if backendName.lower() not in {"x11", "wayland"}:
        logger.error(f"Unsupported backend '{backendName}'. Supported: x11, wayland.")
        sys.exit(1)
    waylandHelper: str | None = (
        getattr(args, "wayland_helper", None) or config.backend.wayland.helperCommand
    )
    return ClientBackendOptions(
        backendName=backendName,
        waylandHelper=waylandHelper,
    )


def displayConnection_establish(displayManager: DisplayBackend) -> Screen:
    """Establish display backend connection.

    Args:
        displayManager: Display backend.

    Returns:
        Screen geometry.
    """
    try:
        displayManager.connection_establish()
        screenGeometry: Screen = displayManager.screenGeometry_get()
        logger.info(f"Screen geometry: {screenGeometry.width}x{screenGeometry.height}")
        return screenGeometry
    except Exception as e:
        logger.error(f"Failed to connect to display backend: {e}")
        sys.exit(1)


def softwareCursor_create(
    args: argparse.Namespace, backendName: str, displayManager: DisplayBackend
) -> SoftwareCursor | None:
    """Create software cursor when requested and supported.

    Args:
        args: Parsed CLI args.
        backendName: Selected backend.
        displayManager: Display backend.

    Returns:
        Software cursor or None.
    """
    if not args.software_cursor:
        return None
    if backendName.lower() != "x11":
        logger.warning("Software cursor is only supported on X11 backends")
        return None
    from tx2tx.x11.backend import X11DisplayBackend
    from tx2tx.x11.software_cursor import SoftwareCursor

    x11Display: X11DisplayBackend = cast(X11DisplayBackend, displayManager)
    softwareCursor: SoftwareCursor = SoftwareCursor(x11Display.displayManager_get())
    logger.info("Software cursor enabled")
    return softwareCursor


def clientSession_run(
    network: ClientNetwork,
    screenGeometry: Screen,
    clientName: str | None,
    messageLoopRunFunc,
    eventInjector: InputInjector,
    displayManager: DisplayBackend,
    softwareCursor: SoftwareCursor | None,
    reconnectEnabled: bool,
) -> None:
    """Establish session and run message loop.

    Args:
        network: Client network transport.
        screenGeometry: Screen geometry.
        clientName: Optional client name.
        messageLoopRunFunc: Message loop callback.
        eventInjector: Input injector.
        displayManager: Display backend.
        softwareCursor: Optional software cursor.
        reconnectEnabled: Reconnect policy.
    """
    network.connection_establish(
        screenWidth=screenGeometry.width,
        screenHeight=screenGeometry.height,
        clientName=clientName,
    )
    logger.info("Client running. Press Ctrl+C to stop.")
    messageLoopRunFunc(
        network=network,
        eventInjector=eventInjector,
        displayManager=displayManager,
        softwareCursor=softwareCursor,
        reconnectEnabled=reconnectEnabled,
    )
