"""Startup steps that prepare the client before it connects.

Each function performs one step of client startup: load the config, set up
logging, resolve the server address and the input backend, connect to the
display, and create the optional software cursor. A step that cannot succeed
reports the reason and exits the process, because the client cannot run
without it.

Key components:
    - configWithSettings_load: load the config and publish it to settings.
    - loggingWithConfig_setup: configure logging from config and command line.
    - serverAddressWithConfig_parse: read the server address from the config.
    - backendOptions_resolve: choose the input backend and its helper.
    - displayConnection_establish: connect to the display and get its size.
    - softwareCursor_create: create the software cursor when asked for.

Typical usage:
    config = configWithSettings_load(args)
    loggingWithConfig_setup(args, config)
    address = serverAddressWithConfig_parse(config)
    options = backendOptions_resolve(args, config)

Dependencies:
    tx2tx.common (config, settings, runtime models, types), the backend
    protocols in tx2tx.input.backend and, for the software cursor only,
    tx2tx.x11. ``args`` is the namespace of the tx2tx or stand-alone client
    command line.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tx2tx.client.cli import ServerAddress, serverAddress_parse
from tx2tx.common.config import Config, ConfigLoader
from tx2tx.common.logging_setup import logging_setup
from tx2tx.common.runtime_models import ClientBackendOptions
from tx2tx.common.settings import settings
from tx2tx.common.types import Screen
from tx2tx.input.backend import DisplayBackend

if TYPE_CHECKING:
    from tx2tx.x11.backend import X11DisplayBackend
    from tx2tx.x11.software_cursor import SoftwareCursor

logger = logging.getLogger(__name__)

EXIT_FAILURE: int = 1
BACKEND_X11: str = "x11"
BACKEND_WAYLAND: str = "wayland"
SUPPORTED_BACKENDS: frozenset[str] = frozenset({BACKEND_X11, BACKEND_WAYLAND})


def configWithSettings_load(args: argparse.Namespace) -> Config:
    """Load the client config and publish it to the settings singleton.

    The ``--server`` and ``--display`` flags override the file. Errors are
    printed, not logged, because logging is configured from the config this
    function is still loading.

    Args:
        args: Parsed command line, read for ``config``, ``server`` and
            ``display``.

    Returns:
        The loaded config, with command-line overrides applied.

    Raises:
        SystemExit: With status 1 if the config file is missing or invalid.

    Example:
        >>> config = configWithSettings_load(args)  # doctest: +SKIP
        >>> config.client.serverAddress  # doctest: +SKIP
        'localhost:24800'
    """
    configPath: Path | None = Path(args.config) if args.config else None
    try:
        config: Config = ConfigLoader.configWithOverrides_load(
            filePath=configPath, server_address=args.server, client_display=args.display
        )
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        print("Create a config.yml file or specify path with --config", file=sys.stderr)
        sys.exit(EXIT_FAILURE)
    except Exception as e:
        print(f"Error loading config: {e}", file=sys.stderr)
        sys.exit(EXIT_FAILURE)
    settings.config_set(config)
    return config


def loggingWithConfig_setup(args: argparse.Namespace, config: Config) -> None:
    """Configure logging from the config, with the command line's level on top.

    Args:
        args: Parsed command line. Its ``log_level``, set by the tx2tx
            command when a level flag was given, wins over the config; the
            stand-alone client command line has no such attribute.
        config: Loaded config, read for the logging level, format and file.

    Example:
        >>> loggingWithConfig_setup(args, config)  # doctest: +SKIP
    """
    logLevel: str = getattr(args, "log_level", None) or config.logging.level
    logging_setup(logLevel, config.logging.format, config.logging.file)


def serverAddressWithConfig_parse(config: Config) -> ServerAddress:
    """Read and validate the server address held in the config.

    Args:
        config: Loaded config, read for ``client.serverAddress``.

    Returns:
        Host and port of the server to connect to.

    Raises:
        SystemExit: With status 1 if the address is not ``host:port``.

    Example:
        >>> from types import SimpleNamespace
        >>> config = SimpleNamespace(client=SimpleNamespace(serverAddress="desk:24800"))
        >>> serverAddressWithConfig_parse(config)
        ServerAddress(host='desk', port=24800)
    """
    try:
        return serverAddress_parse(config.client.serverAddress)
    except ValueError as e:
        logger.error(f"Invalid server address: {e}")
        sys.exit(EXIT_FAILURE)


def backendOptions_resolve(args: argparse.Namespace, config: Config) -> ClientBackendOptions:
    """Choose the input backend and its helper from command line and config.

    The command line wins over the config, and X11 is used when neither
    names a backend.

    Args:
        args: Parsed command line, read for ``backend`` and
            ``wayland_helper`` where present.
        config: Loaded config, read for the backend name and the Wayland
            helper command.

    Returns:
        The backend name as given, and the Wayland helper command or ``None``.

    Raises:
        SystemExit: With status 1 if the backend is neither x11 nor wayland.

    Example:
        >>> from types import SimpleNamespace
        >>> wayland = SimpleNamespace(helperCommand="tx2tx-wayland-helper")
        >>> config = SimpleNamespace(backend=SimpleNamespace(name="x11", wayland=wayland))
        >>> args = argparse.Namespace(backend="wayland", wayland_helper=None)
        >>> backendOptions_resolve(args, config)
        ClientBackendOptions(backendName='wayland', waylandHelper='tx2tx-wayland-helper')
    """
    backendName: str = getattr(args, "backend", None) or config.backend.name or BACKEND_X11
    if backendName.lower() not in SUPPORTED_BACKENDS:
        logger.error(f"Unsupported backend '{backendName}'. Supported: x11, wayland.")
        sys.exit(EXIT_FAILURE)
    waylandHelper: str | None = (
        getattr(args, "wayland_helper", None) or config.backend.wayland.helperCommand
    )
    return ClientBackendOptions(
        backendName=backendName,
        waylandHelper=waylandHelper,
    )


def displayConnection_establish(displayManager: DisplayBackend) -> Screen:
    """Connect to the display backend and read its screen geometry.

    Args:
        displayManager: Display backend, not yet connected.

    Returns:
        Width and height of the local screen, in pixels.

    Raises:
        SystemExit: With status 1 if the display cannot be reached.

    Example:
        >>> from unittest.mock import Mock
        >>> display = Mock()
        >>> display.screenGeometry_get.return_value = Screen(width=1920, height=1080)
        >>> displayConnection_establish(display)
        Screen(width=1920, height=1080)
    """
    try:
        displayManager.connection_establish()
        screenGeometry: Screen = displayManager.screenGeometry_get()
        logger.info(f"Screen geometry: {screenGeometry.width}x{screenGeometry.height}")
        return screenGeometry
    except Exception as e:
        logger.error(f"Failed to connect to display backend: {e}")
        sys.exit(EXIT_FAILURE)


def softwareCursor_create(
    args: argparse.Namespace, backendName: str, displayManager: DisplayBackend
) -> SoftwareCursor | None:
    """Create the software cursor when it is asked for and supported.

    Args:
        args: Parsed command line, read for ``software_cursor``.
        backendName: Name of the selected backend; case is ignored.
        displayManager: Connected display backend. Must be the X11 backend
            when ``backendName`` is x11.

    Returns:
        The software cursor, or ``None`` when ``--software-cursor`` was not
        given or the backend is not X11.

    Example:
        >>> from unittest.mock import Mock
        >>> args = argparse.Namespace(software_cursor=False)
        >>> softwareCursor_create(args, "x11", Mock()) is None
        True
    """
    if not args.software_cursor:
        return None
    if backendName.lower() != BACKEND_X11:
        logger.warning("Software cursor is only supported on X11 backends")
        return None
    # Imported here so that a Wayland-only client never needs python-xlib.
    from tx2tx.x11.backend import X11DisplayBackend
    from tx2tx.x11.software_cursor import SoftwareCursor

    x11Display: X11DisplayBackend = cast(X11DisplayBackend, displayManager)
    softwareCursor: SoftwareCursor = SoftwareCursor(x11Display.displayManager_get())
    logger.info("Software cursor enabled")
    return softwareCursor
