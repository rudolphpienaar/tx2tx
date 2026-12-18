"""Server runtime coordinator.

This module orchestrates end-to-end server startup and main-loop execution.
It composes configuration loading, backend wiring, pointer/network
initialization, and polling-loop dispatch through injected callbacks.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from tx2tx import BUILD_LABEL
from tx2tx.common.config import Config
from tx2tx.common.layout import ClientPosition
from tx2tx.common.runtime_models import ServerBackendOptions
from tx2tx.common.types import Position, Screen, ScreenContext
from tx2tx.input.backend import DisplayBackend, InputCapturer
from tx2tx.input.pointer import PointerTracker
from tx2tx.server.bootstrap import (
    backendOptions_resolve,
    configWithSettings_load,
    contextToClientMap_build,
    loggingWithConfig_setup,
    serverBackendComponents_create,
)
from tx2tx.server.network import ServerNetwork
from tx2tx.server.runtime_loop import JumpHotkeyConfigProtocol
from tx2tx.server.state import RuntimeStateProtocol

__all__ = [
    "RuntimeResources",
    "ServerRunCallbacks",
    "server_run",
]


class LoggerProtocol(Protocol):
    """Minimal logger contract for runtime coordinator."""

    def info(self, msg: str, *args: object) -> None:
        """Emit info-level message."""
        ...

    def warning(self, msg: str, *args: object) -> None:
        """Emit warning-level message."""
        ...

    def error(self, msg: str, *args: object, exc_info: bool = False) -> None:
        """Emit error-level message."""
        ...


class PanicKeyConfigParseProtocol(Protocol):
    """Callback contract for panic-key parse logic."""

    def __call__(self, config: Config) -> tuple[set[int], int]:
        """Parse panic-key configuration."""
        ...


class JumpHotkeyConfigParseProtocol(Protocol):
    """Callback contract for jump-hotkey parse logic."""

    def __call__(self, config: Config) -> JumpHotkeyConfigProtocol:
        """Parse jump-hotkey configuration."""
        ...


class PollingLoopProcessProtocol(Protocol):
    """Callback contract for one polling-loop iteration."""

    def __call__(
        self,
        network: ServerNetwork,
        displayManager: DisplayBackend,
        pointerTracker: PointerTracker,
        screenGeometry: Screen,
        config: Config,
        contextToClient: dict[ScreenContext, str],
        panicKeysyms: set[int],
        panicModifiers: int,
        x11native: bool,
        inputCapturer: InputCapturer,
        jumpHotkey: JumpHotkeyConfigProtocol,
        dieOnDisconnect: bool,
        runtimeState: RuntimeStateProtocol,
    ) -> None:
        """Process one polling-loop step."""
        ...


LoggingSetupProtocol = Callable[[str, str, str | None], None]


@dataclass
class ServerRunCallbacks:
    """Callback bundle used by server runtime coordinator.

    Attributes:
        panicKeyConfig_parse:
            Panic-key config parser.
        jumpHotkeyConfig_parse:
            Jump-hotkey config parser.
        pollingLoop_process:
            One-step polling-loop dispatcher.
        logging_setup:
            Runtime logging setup routine.
    """

    panicKeyConfig_parse: PanicKeyConfigParseProtocol
    jumpHotkeyConfig_parse: JumpHotkeyConfigParseProtocol
    pollingLoop_process: PollingLoopProcessProtocol
    logging_setup: LoggingSetupProtocol


@dataclass
class RuntimeResources:
    """Runtime resources required by polling loop.

    Attributes:
        config:
            Loaded server config.
        displayManager:
            Display backend.
        inputCapturer:
            Input-capture backend.
        pointerTracker:
            Pointer tracker instance.
        screenGeometry:
            Local screen geometry.
        network:
            Server network manager.
        contextToClient:
            Context-to-client map.
        panicKeysyms:
            Panic-key keysyms.
        panicModifiers:
            Panic-key modifier mask.
        jumpHotkey:
            Parsed jump-hotkey runtime config.
        x11native:
            Native X11 mode flag.
        dieOnDisconnect:
            Whether to stop after client disconnect.
    """

    config: Config
    displayManager: DisplayBackend
    inputCapturer: InputCapturer
    pointerTracker: PointerTracker
    screenGeometry: Screen
    network: ServerNetwork
    contextToClient: dict[ScreenContext, str]
    panicKeysyms: set[int]
    panicModifiers: int
    jumpHotkey: JumpHotkeyConfigProtocol
    x11native: bool
    dieOnDisconnect: bool


def server_run(
    args: argparse.Namespace,
    callbacks: ServerRunCallbacks,
    runtimeState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Execute server startup and polling-loop lifecycle.

    Args:
        args:
            Parsed CLI namespace.
        callbacks:
            Runtime callback bundle.
        runtimeState:
            Mutable runtime state instance.
        logger:
            Runtime logger.
    """
    resources: RuntimeResources = runtimeResources_initialize(args, callbacks, logger)
    runtimeState.state_reset()
    runtimeLoop_run(resources, callbacks, runtimeState, logger)


def runtimeResources_initialize(
    args: argparse.Namespace,
    callbacks: ServerRunCallbacks,
    logger: LoggerProtocol,
) -> RuntimeResources:
    """Initialize all runtime resources required for server loop.

    Args:
        args:
            Parsed CLI namespace.
        callbacks:
            Runtime callback bundle.
        logger:
            Runtime logger.

    Returns:
        Fully initialized runtime resources.
    """
    config: Config = configWithSettings_load(args)
    loggingWithConfig_setup(args, config, callbacks.logging_setup)
    startupConfiguration_log(config, logger)

    panicKeysyms, panicModifiers = callbacks.panicKeyConfig_parse(config)
    jumpHotkey = callbacks.jumpHotkeyConfig_parse(config)

    displayManager, inputCapturer, screenGeometry, x11native = backendDisplay_initialize(
        args=args,
        config=config,
        logger=logger,
    )
    pointerTracker: PointerTracker = pointerTracker_initialize(
        displayManager=displayManager,
        config=config,
        logger=logger,
    )
    clientPosition_validate(config, logger)

    network: ServerNetwork = ServerNetwork(
        host=config.server.host,
        port=config.server.port,
        maxClients=config.server.maxClients,
    )
    contextToClient: dict[ScreenContext, str] = contextToClientMap_build(config)
    dieOnDisconnect: bool = bool(getattr(args, "die_on_disconnect", False))

    return RuntimeResources(
        config=config,
        displayManager=displayManager,
        inputCapturer=inputCapturer,
        pointerTracker=pointerTracker,
        screenGeometry=screenGeometry,
        network=network,
        contextToClient=contextToClient,
        panicKeysyms=panicKeysyms,
        panicModifiers=panicModifiers,
        jumpHotkey=jumpHotkey,
        x11native=x11native,
        dieOnDisconnect=dieOnDisconnect,
    )


def startupConfiguration_log(config: Config, logger: LoggerProtocol) -> None:
    """Emit startup configuration telemetry.

    Args:
        config:
            Loaded server config.
        logger:
            Runtime logger.
    """
    logger.info("tx2tx server v%s", BUILD_LABEL)
    logger.info("Server name: %s", config.server.name)
    logger.info("Listening on %s:%s", config.server.host, config.server.port)
    logger.info("Edge threshold: %s pixels", config.server.edgeThreshold)
    logger.info(
        "Velocity threshold: %s px/s (edge resistance)",
        config.server.velocityThreshold,
    )
    logger.info("Display: %s", config.server.display or "$DISPLAY")
    logger.info("Max clients: %s", config.server.maxClients)

    if config.clients:
        logger.info("Configured clients: %s", len(config.clients))
        for client in config.clients:
            logger.info("  - %s (position: %s)", client.name, client.position)
    else:
        logger.warning("No clients configured in config.yml")


def backendDisplay_initialize(
    args: argparse.Namespace,
    config: Config,
    logger: LoggerProtocol,
) -> tuple[DisplayBackend, InputCapturer, Screen, bool]:
    """Initialize backend components and display connection.

    Args:
        args:
            Parsed CLI namespace.
        config:
            Loaded server config.
        logger:
            Runtime logger.

    Returns:
        Tuple of `(displayManager, inputCapturer, screenGeometry, x11native)`.
    """
    backendOptions: ServerBackendOptions = backendOptions_resolve(args, config)
    displayManager, inputCapturer = serverBackendComponents_create(
        config=config,
        backendOptions=backendOptions,
    )
    try:
        displayManager.connection_establish()
        screenGeometry: Screen = displayManager.screenGeometry_get()
        logger.info("Screen geometry: %sx%s", screenGeometry.width, screenGeometry.height)
        waylandCalibration_apply(
            displayManager=displayManager,
            screenGeometry=screenGeometry,
            backendName=backendOptions.backendName,
            waylandCalibrate=backendOptions.waylandCalibrate,
            logger=logger,
        )
    except Exception as exc:
        logger.error("Failed to connect to display backend: %s", exc)
        sys.exit(1)

    return (
        displayManager,
        inputCapturer,
        screenGeometry,
        backendOptions.x11native,
    )


def waylandCalibration_apply(
    displayManager: DisplayBackend,
    screenGeometry: Screen,
    backendName: str,
    waylandCalibrate: bool,
    logger: LoggerProtocol,
) -> None:
    """Apply optional Wayland helper calibration warp at startup.

    Args:
        displayManager:
            Display backend.
        screenGeometry:
            Local screen geometry.
        backendName:
            Selected backend token.
        waylandCalibrate:
            Whether calibration was requested.
        logger:
            Runtime logger.
    """
    if backendName.lower() != "wayland":
        return
    if not waylandCalibrate:
        return
    centerPosition: Position = Position(
        x=screenGeometry.width // 2,
        y=screenGeometry.height // 2,
    )
    logger.info(
        "[CALIBRATE] Warping cursor to (%s, %s) to sync helper state",
        centerPosition.x,
        centerPosition.y,
    )
    displayManager.cursorPosition_set(centerPosition)


def pointerTracker_initialize(
    displayManager: DisplayBackend,
    config: Config,
    logger: LoggerProtocol,
) -> PointerTracker:
    """Create pointer tracker with configured thresholds.

    Args:
        displayManager:
            Display backend.
        config:
            Loaded server config.
        logger:
            Runtime logger.

    Returns:
        Initialized pointer tracker.
    """
    pointerTracker: PointerTracker = PointerTracker(
        displayManager=displayManager,
        edgeThreshold=config.server.edgeThreshold,
        velocityThreshold=config.server.velocityThreshold,
    )
    logger.info(
        "Pointer tracker initialized (velocity_threshold=%s)",
        config.server.velocityThreshold,
    )
    return pointerTracker


def clientPosition_validate(config: Config, logger: LoggerProtocol) -> None:
    """Validate configured client-position token.

    Args:
        config:
            Loaded server config.
        logger:
            Runtime logger.
    """
    try:
        client_position: ClientPosition = ClientPosition(config.server.clientPosition)
        logger.info("Client position: %s", client_position.value)
    except ValueError:
        logger.error("Invalid client_position in config: %s", config.server.clientPosition)
        sys.exit(1)


def runtimeLoop_run(
    resources: RuntimeResources,
    callbacks: ServerRunCallbacks,
    runtimeState: RuntimeStateProtocol,
    logger: LoggerProtocol,
) -> None:
    """Run server network lifecycle and polling loop.

    Args:
        resources:
            Initialized runtime resources.
        callbacks:
            Runtime callback bundle.
        runtimeState:
            Mutable runtime-state instance.
        logger:
            Runtime logger.
    """
    try:
        resources.network.server_start()
        logger.info("Server running. Press Ctrl+C to stop.")
        while resources.network.isRunning:
            callbacks.pollingLoop_process(
                network=resources.network,
                displayManager=resources.displayManager,
                pointerTracker=resources.pointerTracker,
                screenGeometry=resources.screenGeometry,
                config=resources.config,
                contextToClient=resources.contextToClient,
                panicKeysyms=resources.panicKeysyms,
                panicModifiers=resources.panicModifiers,
                x11native=resources.x11native,
                inputCapturer=resources.inputCapturer,
                jumpHotkey=resources.jumpHotkey,
                dieOnDisconnect=resources.dieOnDisconnect,
                runtimeState=runtimeState,
            )
    except Exception as exc:
        logger.error("Server error: %s", exc, exc_info=True)
        raise
    finally:
        resources.network.server_stop()
        resources.displayManager.connection_close()
