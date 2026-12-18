"""Configuration file loading and management"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass
class NamedClientConfig:
    """Named client configuration (for server's clients list)"""

    name: str
    position: str  # "west", "east", "north", "south"


@dataclass
class PanicKeyConfig:
    """Panic key configuration for emergency return to CENTER"""

    key: str  # Key name (e.g., "Scroll_Lock", "F12", "Escape")
    modifiers: list[str]  # Modifier keys (e.g., ["Ctrl", "Shift"])


@dataclass
class JumpHotkeyConfig:
    """Hotkey sequence config for screen jumps."""

    enabled: bool
    prefixKey: str
    prefixModifiers: list[str]
    timeoutMs: int
    westKey: str
    eastKey: str
    centerKey: str


@dataclass
class ServerConfig:
    """Server configuration settings"""

    name: str
    host: str
    port: int
    display: str | None
    edgeThreshold: int
    velocityThreshold: float  # Minimum velocity (px/s) to cross boundary
    pollIntervalMs: int
    maxClients: int
    clientPosition: str  # DEPRECATED: Position of client relative to server
    panicKey: PanicKeyConfig  # Panic key to force return to CENTER
    jumpHotkey: JumpHotkeyConfig  # Prefix jump hotkey for screen switching
    overlayEnabled: bool  # Whether to use overlay window for cursor hiding


@dataclass
class ClientReconnectConfig:
    """Client reconnection settings"""

    enabled: bool
    maxAttempts: int
    delaySeconds: float


@dataclass
class ClientConnectionConfig:
    """Client connection configuration settings"""

    serverAddress: str
    display: str | None
    reconnect: ClientReconnectConfig


@dataclass
class ProtocolConfig:
    """Protocol configuration settings"""

    version: str
    bufferSize: int
    keepaliveInterval: int


@dataclass
class LoggingConfig:
    """Logging configuration settings"""

    level: str
    file: str | None
    format: str


@dataclass
class WaylandConfig:
    """Wayland backend settings"""

    helperCommand: str | None
    screenWidth: int | None
    screenHeight: int | None
    calibrate: bool
    pointerProvider: str
    gnomeBridgeSocket: str | None


@dataclass
class BackendConfig:
    """Backend selection and settings"""

    name: str
    wayland: WaylandConfig


@dataclass
class Config:
    """Complete application configuration"""

    server: ServerConfig
    clients: list[NamedClientConfig]
    client: ClientConnectionConfig
    protocol: ProtocolConfig
    logging: LoggingConfig
    backend: BackendConfig


class ConfigLoader:
    """Loads and parses configuration from YAML files"""

    DEFAULT_CONFIG_PATHS = [
        "config.yml",
        "~/.config/tx2tx/config.yml",
        "/etc/tx2tx/config.yml",
    ]

    @staticmethod
    def configFile_find() -> Path | None:
        """Find configuration file in standard locations

        Args:
            None.

        Returns:
            Path to config file or None.
        """
        for configPath in ConfigLoader.DEFAULT_CONFIG_PATHS:
            path = Path(configPath).expanduser().resolve()
            if path.exists() and path.is_file():
                return path
        return None

    @staticmethod
    def yaml_load(filePath: Path) -> dict[str, Any]:
        """Load YAML configuration file

        Args:
            filePath: Path to YAML file

        Returns:
            Parsed configuration dictionary

        Raises:
            FileNotFoundError: If file does not exist
            yaml.YAMLError: If file is not valid YAML
        """
        with open(filePath) as f:
            data = yaml.safe_load(f)

        if not isinstance(data, dict):
            raise ValueError(f"Config file {filePath} must contain a YAML dictionary")

        return data

    @staticmethod
    def config_parse(data: dict[str, Any]) -> Config:
        """Parse configuration dictionary into Config object

        Args:
            data: Raw configuration dictionary

        Returns:
            Parsed Config object

        Raises:
            KeyError: If required configuration keys are missing
        """
        # Parse server config
        serverData = data["server"]

        # Parse panic key config (default: Scroll_Lock with no modifiers)
        panicKeyData = serverData.get("panic_key", {})
        if isinstance(panicKeyData, str):
            # Simple format: just a key name like "Scroll_Lock" or "Ctrl+Shift+Escape"
            if "+" in panicKeyData:
                parts = panicKeyData.split("+")
                panicKey = PanicKeyConfig(key=parts[-1], modifiers=parts[:-1])
            else:
                panicKey = PanicKeyConfig(key=panicKeyData, modifiers=[])
        else:
            # Dict format: {key: "Escape", modifiers: ["Ctrl", "Shift"]}
            panicKey = PanicKeyConfig(
                key=panicKeyData.get("key", "Scroll_Lock"),
                modifiers=panicKeyData.get("modifiers", []),
            )

        jumpHotkeyData = serverData.get("jump_hotkey", {})
        if isinstance(jumpHotkeyData, dict):
            jumpPrefixData: str = str(jumpHotkeyData.get("prefix", "Ctrl+/"))
            jumpPrefixParts: list[str] = [part for part in jumpPrefixData.split("+") if part]
            jumpPrefixKey: str = jumpPrefixParts[-1] if jumpPrefixParts else "/"
            jumpPrefixModifiers: list[str] = (
                jumpPrefixParts[:-1] if len(jumpPrefixParts) > 1 else ["Ctrl"]
            )
            jumpHotkey = JumpHotkeyConfig(
                enabled=bool(jumpHotkeyData.get("enabled", False)),
                prefixKey=jumpPrefixKey,
                prefixModifiers=jumpPrefixModifiers,
                timeoutMs=int(jumpHotkeyData.get("timeout_ms", 800)),
                westKey=str(jumpHotkeyData.get("west", "1")),
                eastKey=str(jumpHotkeyData.get("east", "2")),
                centerKey=str(jumpHotkeyData.get("center", "0")),
            )
        else:
            jumpHotkey = JumpHotkeyConfig(
                enabled=False,
                prefixKey="/",
                prefixModifiers=["Ctrl"],
                timeoutMs=800,
                westKey="1",
                eastKey="2",
                centerKey="0",
            )

        server = ServerConfig(
            name=serverData.get("name", "TX2TX"),  # Default to TX2TX
            host=serverData["host"],
            port=serverData["port"],
            display=serverData.get("display"),
            edgeThreshold=serverData["edge_threshold"],
            velocityThreshold=serverData.get("velocity_threshold", 100.0),  # Default 100 px/s
            pollIntervalMs=serverData["poll_interval_ms"],
            maxClients=serverData["max_clients"],
            clientPosition=serverData.get("client_position", "west"),  # DEPRECATED: Default to west
            panicKey=panicKey,
            jumpHotkey=jumpHotkey,
            overlayEnabled=serverData.get("overlay_enabled", False),
        )

        # Parse named clients list
        clientsData = data.get("clients", [])
        clients = [
            NamedClientConfig(name=clientEntry["name"], position=clientEntry["position"])
            for clientEntry in clientsData
        ]

        # Parse client connection config
        clientData = data["client"]
        reconnectData = clientData["reconnect"]
        reconnect = ClientReconnectConfig(
            enabled=reconnectData["enabled"],
            maxAttempts=reconnectData["max_attempts"],
            delaySeconds=reconnectData["delay_seconds"],
        )
        client = ClientConnectionConfig(
            serverAddress=clientData["server_address"],
            display=clientData.get("display"),
            reconnect=reconnect,
        )

        # Parse protocol config
        protocolData = data["protocol"]
        protocol = ProtocolConfig(
            version=protocolData["version"],
            bufferSize=protocolData["buffer_size"],
            keepaliveInterval=protocolData["keepalive_interval"],
        )

        # Parse logging config
        loggingData = data["logging"]
        logging = LoggingConfig(
            level=loggingData["level"],
            file=loggingData.get("file"),
            format=loggingData["format"],
        )

        # Parse backend config (optional)
        backendData = data.get("backend", {})
        backendName = backendData.get("name", "x11")
        waylandData = backendData.get("wayland", {})
        wayland = WaylandConfig(
            helperCommand=waylandData.get("helper_command"),
            screenWidth=waylandData.get("screen_width"),
            screenHeight=waylandData.get("screen_height"),
            calibrate=bool(waylandData.get("calibrate", False)),
            pointerProvider=str(waylandData.get("pointer_provider", "helper")),
            gnomeBridgeSocket=waylandData.get("gnome_bridge_socket"),
        )
        backend = BackendConfig(name=backendName, wayland=wayland)

        return Config(
            server=server,
            clients=clients,
            client=client,
            protocol=protocol,
            logging=logging,
            backend=backend,
        )

    @staticmethod
    def config_load(filePath: Path | None = None) -> Config:
        """Load configuration from file

        Args:
            filePath: Optional path to config file. If None, searches standard locations.

        Returns:
            Parsed Config object

        Raises:
            FileNotFoundError: If config file not found
            ValueError: If config file is invalid
        """
        if filePath is None:
            filePath = ConfigLoader.configFile_find()
            if filePath is None:
                raise FileNotFoundError(
                    f"Config file not found in standard locations: "
                    f"{ConfigLoader.DEFAULT_CONFIG_PATHS}"
                )

        data = ConfigLoader.yaml_load(filePath)
        return ConfigLoader.config_parse(data)

    @staticmethod
    def configWithOverrides_load(filePath: Path | None = None, **overrides: Any) -> Config:
        """Load configuration and apply command-line overrides

        Args:
            filePath: Optional path to config file
            overrides: overrides value.

        Returns:
            Config object with overrides applied

        Example:
            config = ConfigLoader.configWithOverrides_load(
            host="127.0.0.1",
            port=25000
            )
        """
        config = ConfigLoader.config_load(filePath)

        # Apply overrides to server config
        if "name" in overrides and overrides["name"] is not None:
            config.server.name = overrides["name"]
        if "host" in overrides and overrides["host"] is not None:
            config.server.host = overrides["host"]
        if "port" in overrides and overrides["port"] is not None:
            config.server.port = overrides["port"]
        if "display" in overrides:
            config.server.display = overrides["display"]
        if "edge_threshold" in overrides and overrides["edge_threshold"] is not None:
            config.server.edgeThreshold = overrides["edge_threshold"]
        if "overlay_enabled" in overrides and overrides["overlay_enabled"] is not None:
            config.server.overlayEnabled = overrides["overlay_enabled"]

        # Apply overrides to client config
        if "server_address" in overrides and overrides["server_address"] is not None:
            config.client.serverAddress = overrides["server_address"]

        return config
