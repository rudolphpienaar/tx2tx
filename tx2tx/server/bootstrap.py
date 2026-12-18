"""Server bootstrap helpers for config, logging, and backend wiring."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from tx2tx.common.config import Config, ConfigLoader
from tx2tx.common.runtime_models import ServerBackendOptions
from tx2tx.common.settings import settings
from tx2tx.common.types import ScreenContext
from tx2tx.input.backend import DisplayBackend, InputCapturer
from tx2tx.input.factory import serverBackend_create

logger = logging.getLogger(__name__)


def configWithSettings_load(args: argparse.Namespace) -> Config:
    """Load configuration and initialize settings singleton.

    Args:
        args: Parsed server CLI args.

    Returns:
        Loaded config.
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
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        print("Create a config.yml file or specify path with --config", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error loading config: {e}", file=sys.stderr)
        sys.exit(1)
    settings.initialize(config)
    return config


def loggingWithConfig_setup(args: argparse.Namespace, config: Config, loggingSetupFunc) -> None:
    """Setup logging from config and CLI override.

    Args:
        args: Parsed server args.
        config: Loaded config.
        loggingSetupFunc: Logging setup callback.
    """
    logLevel: str = getattr(args, "log_level", None) or config.logging.level
    loggingSetupFunc(logLevel, config.logging.format, config.logging.file)


def backendOptions_resolve(args: argparse.Namespace, config: Config) -> ServerBackendOptions:
    """Resolve backend policy/options from CLI and config.

    Args:
        args: Parsed server args.
        config: Loaded config.

    Returns:
        Typed backend options.
    """
    x11native: bool = bool(getattr(args, "x11native", False))
    overlayEnabled: bool
    if x11native:
        overlayEnabled = False
        logger.info("Native X11 mode enabled (--x11native)")
    else:
        overlayArg: bool | None = getattr(args, "overlay_enabled", None)
        overlayEnabled = config.server.overlayEnabled if overlayArg is None else bool(overlayArg)
        if overlayEnabled:
            logger.info("Overlay window enabled (Crostini mode)")

    backendName: str = getattr(args, "backend", None) or config.backend.name or "x11"
    if backendName.lower() not in {"x11", "wayland"}:
        logger.error(f"Unsupported backend '{backendName}'. Supported: x11, wayland.")
        sys.exit(1)
    logger.info(f"Backend: {backendName}")

    waylandHelper: str | None = (
        getattr(args, "wayland_helper", None) or config.backend.wayland.helperCommand
    )
    if backendName.lower() == "wayland" and not waylandHelper:
        logger.error(
            "Wayland backend requires a helper command. "
            "Provide --wayland-helper or set backend.wayland.helper_command in config."
        )
        sys.exit(1)
    waylandScreenWidth: int | None = (
        getattr(args, "wayland_screen_width", None) or config.backend.wayland.screenWidth
    )
    waylandScreenHeight: int | None = (
        getattr(args, "wayland_screen_height", None) or config.backend.wayland.screenHeight
    )
    waylandCalibrate: bool = bool(
        getattr(args, "wayland_calibrate", False) or config.backend.wayland.calibrate
    )
    waylandPointerProvider: str = (
        getattr(args, "wayland_pointer_provider", None)
        or config.backend.wayland.pointerProvider
        or "helper"
    ).lower()
    waylandGnomeBridgeSocket: str | None = (
        getattr(args, "wayland_gnome_bridge_socket", None)
        or config.backend.wayland.gnomeBridgeSocket
    )
    if waylandPointerProvider not in {"helper", "gnome", "gnome_bridge"}:
        logger.error(
            "Unsupported Wayland pointer provider '%s'. Supported: helper, gnome, gnome_bridge.",
            waylandPointerProvider,
        )
        sys.exit(1)
    if waylandPointerProvider == "gnome_bridge" and not waylandGnomeBridgeSocket:
        logger.error(
            "Wayland gnome_bridge pointer provider requires --wayland-gnome-bridge-socket "
            "or backend.wayland.gnome_bridge_socket in config."
        )
        sys.exit(1)
    if backendName.lower() == "wayland":
        logger.info("Wayland pointer provider: %s", waylandPointerProvider)
        if waylandPointerProvider == "gnome_bridge":
            logger.info("Wayland GNOME bridge socket: %s", waylandGnomeBridgeSocket)

    return ServerBackendOptions(
        backendName=backendName,
        overlayEnabled=overlayEnabled,
        x11native=x11native,
        waylandHelper=waylandHelper,
        waylandScreenWidth=waylandScreenWidth,
        waylandScreenHeight=waylandScreenHeight,
        waylandCalibrate=waylandCalibrate,
        waylandPointerProvider=waylandPointerProvider,
        waylandGnomeBridgeSocket=waylandGnomeBridgeSocket,
    )


def serverBackendComponents_create(
    config: Config, backendOptions: ServerBackendOptions
) -> tuple[DisplayBackend, InputCapturer]:
    """Create server backend display and input components.

    Args:
        config: Loaded config.
        backendOptions: Resolved backend options.

    Returns:
        Display backend and input capturer.
    """
    return serverBackend_create(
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


def contextToClientMap_build(config: Config) -> dict[ScreenContext, str]:
    """Build context-to-client map from configured clients.

    Args:
        config: Loaded config.

    Returns:
        Context-to-client name map.
    """
    contextToClient: dict[ScreenContext, str] = {}
    if config.clients:
        for clientCfg in config.clients:
            try:
                context: ScreenContext = ScreenContext(clientCfg.position.lower())
                contextToClient[context] = clientCfg.name.lower()
            except ValueError:
                logger.warning(
                    f"Invalid position '{clientCfg.position}' for client {clientCfg.name}"
                )
    return contextToClient
