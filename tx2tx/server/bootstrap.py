"""Start-up of a server: config, backend selection, and the session.

Turns the parsed command line into a ready ``ServerSession``: the config is
loaded and made available process-wide, logging is configured, the display
backend is chosen and connected, and the panic key, jump hotkey and
context-to-client map are resolved. A configuration the server cannot run
with ends the process with an error message.

Key components:
    - session_build: do all of the above and return the session.
    - backendOptions_resolve: merge command line and config into backend
      options.
    - contextToClientMap_build: map each configured side to its client name.

Typical usage:
    session = session_build(args)
    session.network.server_start()

Dependencies:
    ``tx2tx.common``, ``tx2tx.input.factory`` and the server's ``keys``,
    ``network`` and ``session`` modules. Command-line values win over config
    values wherever both exist.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from tx2tx import BUILD_LABEL
from tx2tx.common.config import Config, ConfigLoader
from tx2tx.common.layout import ClientPosition
from tx2tx.common.logging_setup import logging_setup
from tx2tx.common.runtime_models import ServerBackendOptions
from tx2tx.common.settings import settings
from tx2tx.common.types import Position, Screen, ScreenContext
from tx2tx.input.backend import DisplayBackend
from tx2tx.input.factory import serverBackend_create
from tx2tx.input.pointer import PointerTracker
from tx2tx.server.keys import jumpHotkeyConfig_parse, panicKeyConfig_parse
from tx2tx.server.network import ServerNetwork
from tx2tx.server.session import ServerSession

logger: logging.Logger = logging.getLogger(__name__)

EXIT_FAILURE: int = 1
BACKEND_X11: str = "x11"
BACKEND_WAYLAND: str = "wayland"
BACKEND_MACOS: str = "macos"
SUPPORTED_BACKENDS: frozenset[str] = frozenset({BACKEND_X11, BACKEND_WAYLAND, BACKEND_MACOS})
POINTER_PROVIDER_HELPER: str = "helper"
POINTER_PROVIDER_GNOME_BRIDGE: str = "gnome_bridge"
SUPPORTED_POINTER_PROVIDERS: frozenset[str] = frozenset(
    {POINTER_PROVIDER_HELPER, "gnome", POINTER_PROVIDER_GNOME_BRIDGE}
)


def session_build(args: argparse.Namespace) -> ServerSession:
    """Build a ready-to-run server session from the parsed command line.

    Args:
        args: Parsed command line of the ``tx2tx`` command or of the
            stand-alone server command.

    Returns:
        The session, with its display backend connected and its network
        listener created but not yet started.

    Raises:
        SystemExit: If the config cannot be loaded, names an unsupported
            backend or client position, or the display backend cannot be
            reached.

    Example:
        >>> session = session_build(args)  # doctest: +SKIP
    """
    config: Config = _config_load(args)
    logging_setup(
        getattr(args, "log_level", None) or config.logging.level,
        config.logging.format,
        config.logging.file,
    )
    _startupConfiguration_log(config)

    backendOptions: ServerBackendOptions = backendOptions_resolve(args, config)
    displayManager, inputCapturer = serverBackend_create(
        backendName=backendOptions.backendName,
        displayName=config.server.display,
        overlayEnabled=backendOptions.overlayEnabled,
        x11native=backendOptions.x11native,
        waylandHelper=backendOptions.waylandHelper,
        waylandScreenWidth=backendOptions.waylandScreenWidth,
        waylandScreenHeight=backendOptions.waylandScreenHeight,
        waylandPointerProvider=backendOptions.waylandPointerProvider,
        waylandGnomeBridgeSocket=backendOptions.waylandGnomeBridgeSocket,
    )
    screenGeometry: Screen = _display_connect(displayManager, backendOptions)

    pointerTracker: PointerTracker = PointerTracker(
        displayManager=displayManager,
        edgeThreshold=config.server.edgeThreshold,
        velocityThreshold=config.server.velocityThreshold,
    )
    logger.info(
        "Pointer tracker initialized (velocity_threshold=%s)", config.server.velocityThreshold
    )
    _clientPosition_validate(config)

    return ServerSession(
        config=config,
        displayManager=displayManager,
        inputCapturer=inputCapturer,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        network=ServerNetwork(
            host=config.server.host,
            port=config.server.port,
            maxClients=config.server.maxClients,
        ),
        contextToClient=contextToClientMap_build(config),
        panicKey=panicKeyConfig_parse(config),
        jumpHotkey=jumpHotkeyConfig_parse(config),
        dieOnDisconnect=bool(getattr(args, "die_on_disconnect", False)),
    )


def _startupConfiguration_log(config: Config) -> None:
    """Log the configuration the server is starting with.

    Args:
        config: Loaded configuration.
    """
    logger.info("tx2tx server v%s", BUILD_LABEL)
    logger.info("Server name: %s", config.server.name)
    logger.info("Listening on %s:%s", config.server.host, config.server.port)
    logger.info("Edge threshold: %s pixels", config.server.edgeThreshold)
    logger.info("Velocity threshold: %s px/s (edge resistance)", config.server.velocityThreshold)
    logger.info("Display: %s", config.server.display or "$DISPLAY")
    logger.info("Max clients: %s", config.server.maxClients)

    if not config.clients:
        logger.warning("No clients configured in config.yml")
        return
    logger.info("Configured clients: %s", len(config.clients))
    for client in config.clients:
        logger.info("  - %s (position: %s)", client.name, client.position)


def _display_connect(
    displayManager: DisplayBackend, backendOptions: ServerBackendOptions
) -> Screen:
    """Connect the display backend and read the screen size.

    Args:
        displayManager: Backend to connect.
        backendOptions: Resolved options; on Wayland with calibration asked
            for, the pointer is warped to the centre of the screen so the
            helper's idea of its position matches the compositor's.

    Returns:
        Size of the server's screen, in pixels.

    Raises:
        SystemExit: If the backend cannot be reached.
    """
    try:
        displayManager.connection_establish()
        screenGeometry: Screen = displayManager.screenGeometry_get()
        logger.info("Screen geometry: %sx%s", screenGeometry.width, screenGeometry.height)
        if (
            backendOptions.backendName.lower() == BACKEND_WAYLAND
            and backendOptions.waylandCalibrate
        ):
            centerPosition: Position = Position(
                x=screenGeometry.width // 2, y=screenGeometry.height // 2
            )
            logger.info(
                "[CALIBRATE] Warping cursor to (%s, %s) to sync helper state",
                centerPosition.x,
                centerPosition.y,
            )
            displayManager.cursorPosition_set(centerPosition)
    except Exception as error:
        logger.error("Failed to connect to display backend: %s", error)
        sys.exit(EXIT_FAILURE)
    return screenGeometry


def _clientPosition_validate(config: Config) -> None:
    """Check that the configured client position is one the server knows.

    Args:
        config: Loaded configuration; ``config.server.clientPosition`` is
            checked.

    Raises:
        SystemExit: If the position is not a ``ClientPosition`` value.
    """
    try:
        clientPosition: ClientPosition = ClientPosition(config.server.clientPosition)
    except ValueError:
        logger.error("Invalid client_position in config: %s", config.server.clientPosition)
        sys.exit(EXIT_FAILURE)
    logger.info("Client position: %s", clientPosition.value)


def _config_load(args: argparse.Namespace) -> Config:
    """Load the config file, apply command-line overrides, and publish it.

    Args:
        args: Parsed command line; ``config``, ``name``, ``host``, ``port``,
            ``edge_threshold``, ``display`` and ``overlay_enabled`` are read.

    Returns:
        The loaded config, which has also been set on the process-wide
        ``settings`` object.

    Raises:
        SystemExit: If no config file is found or it cannot be read.
    """
    configPath: Path | None = Path(args.config) if args.config else None
    try:
        config: Config = ConfigLoader.configWithOverrides_load(
            filePath=configPath,
            name=args.name,
            host=args.host,
            port=args.port,
            edge_threshold=args.edge_threshold,
            display=args.display,
            overlay_enabled=getattr(args, "overlay_enabled", None),
        )
    except FileNotFoundError as error:
        print(f"Error: {error}", file=sys.stderr)
        print("Create a config.yml file or specify path with --config", file=sys.stderr)
        sys.exit(EXIT_FAILURE)
    except Exception as error:
        print(f"Error loading config: {error}", file=sys.stderr)
        sys.exit(EXIT_FAILURE)
    settings.config_set(config)
    return config


def backendOptions_resolve(args: argparse.Namespace, config: Config) -> ServerBackendOptions:
    """Merge command line and config into the options a backend is built from.

    Args:
        args: Parsed command line. Any of ``x11native``, ``overlay_enabled``,
            ``backend`` and the ``wayland_*`` options may be absent.
        config: Loaded configuration, used wherever the command line is
            silent.

    Returns:
        The resolved options.

    Raises:
        SystemExit: If the backend or Wayland pointer provider is not
            supported, the Wayland backend has no helper command, or the
            ``gnome_bridge`` provider has no socket path.

    Example:
        >>> options = backendOptions_resolve(args, config)  # doctest: +SKIP
    """
    x11native: bool = bool(getattr(args, "x11native", False))
    overlayEnabled: bool = False
    if x11native:
        logger.info("Native X11 mode enabled (--x11native)")
    else:
        overlayArg: bool | None = getattr(args, "overlay_enabled", None)
        overlayEnabled = config.server.overlayEnabled if overlayArg is None else bool(overlayArg)
        if overlayEnabled:
            logger.info("Overlay window enabled (Crostini mode)")

    backendName: str = getattr(args, "backend", None) or config.backend.name or BACKEND_X11
    waylandSelected: bool = backendName.lower() == BACKEND_WAYLAND
    if backendName.lower() not in SUPPORTED_BACKENDS:
        logger.error("Unsupported backend '%s'. Supported: x11, wayland, macos.", backendName)
        sys.exit(EXIT_FAILURE)
    logger.info("Backend: %s", backendName)

    waylandHelper: str | None = (
        getattr(args, "wayland_helper", None) or config.backend.wayland.helperCommand
    )
    if waylandSelected and not waylandHelper:
        logger.error(
            "Wayland backend requires a helper command. "
            "Provide --wayland-helper or set backend.wayland.helper_command in config."
        )
        sys.exit(EXIT_FAILURE)

    waylandPointerProvider: str = (
        getattr(args, "wayland_pointer_provider", None)
        or config.backend.wayland.pointerProvider
        or POINTER_PROVIDER_HELPER
    ).lower()
    waylandGnomeBridgeSocket: str | None = (
        getattr(args, "wayland_gnome_bridge_socket", None)
        or config.backend.wayland.gnomeBridgeSocket
    )
    if waylandPointerProvider not in SUPPORTED_POINTER_PROVIDERS:
        logger.error(
            "Unsupported Wayland pointer provider '%s'. Supported: helper, gnome, gnome_bridge.",
            waylandPointerProvider,
        )
        sys.exit(EXIT_FAILURE)
    bridgeSelected: bool = waylandPointerProvider == POINTER_PROVIDER_GNOME_BRIDGE
    if bridgeSelected and not waylandGnomeBridgeSocket:
        logger.error(
            "Wayland gnome_bridge pointer provider requires --wayland-gnome-bridge-socket "
            "or backend.wayland.gnome_bridge_socket in config."
        )
        sys.exit(EXIT_FAILURE)
    if waylandSelected:
        logger.info("Wayland pointer provider: %s", waylandPointerProvider)
        if bridgeSelected:
            logger.info("Wayland GNOME bridge socket: %s", waylandGnomeBridgeSocket)

    return ServerBackendOptions(
        backendName=backendName,
        overlayEnabled=overlayEnabled,
        x11native=x11native,
        waylandHelper=waylandHelper,
        waylandScreenWidth=(
            getattr(args, "wayland_screen_width", None) or config.backend.wayland.screenWidth
        ),
        waylandScreenHeight=(
            getattr(args, "wayland_screen_height", None) or config.backend.wayland.screenHeight
        ),
        waylandCalibrate=bool(
            getattr(args, "wayland_calibrate", False) or config.backend.wayland.calibrate
        ),
        waylandPointerProvider=waylandPointerProvider,
        waylandGnomeBridgeSocket=waylandGnomeBridgeSocket,
    )


def contextToClientMap_build(config: Config) -> dict[ScreenContext, str]:
    """Map each configured side of the server's screen to its client's name.

    Args:
        config: Loaded configuration; ``config.clients`` is read. A client
            whose position is not a screen context is logged and skipped.

    Returns:
        Screen context to lower-cased client name.

    Example:
        >>> from types import SimpleNamespace
        >>> clients = [SimpleNamespace(name="Tablet", position="West")]
        >>> contextToClientMap_build(SimpleNamespace(clients=clients))
        {<ScreenContext.WEST: 'west'>: 'tablet'}
    """
    contextToClient: dict[ScreenContext, str] = {}
    for clientConfig in config.clients or []:
        try:
            context: ScreenContext = ScreenContext(clientConfig.position.lower())
        except ValueError:
            logger.warning(
                "Invalid position '%s' for client %s", clientConfig.position, clientConfig.name
            )
            continue
        contextToClient[context] = clientConfig.name.lower()
    return contextToClient
