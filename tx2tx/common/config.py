"""Load the tx2tx YAML configuration file into typed models.

A single ``config.yml`` describes both roles: the server's listening address,
edge and hotkey behaviour and its named clients, the client's connection
settings, the protocol parameters, logging, and the input backend. This module
finds that file, reads it, and turns it into a tree of dataclasses. Command-line
options that override individual values are applied on top.

Key components:
    - Config: the whole configuration; its fields are the models below.
    - ServerConfig, NamedClientConfig, PanicKeyConfig, JumpHotkeyConfig:
      server-side settings.
    - ClientConnectionConfig, ClientReconnectConfig: client-side settings.
    - ProtocolConfig, LoggingConfig, BackendConfig, WaylandConfig: settings
      shared by both roles.
    - ConfigLoader: finds, reads and parses the file, and applies overrides.

Typical usage:
    config = ConfigLoader.configWithOverrides_load(Path("config.yml"), port=25000)
    print(config.server.port)

Dependencies:
    PyYAML. The file is a YAML mapping with ``server``, ``client``,
    ``protocol`` and ``logging`` sections and optional ``clients`` and
    ``backend`` sections; keys are snake_case. Thresholds are in pixels and
    pixels per second, intervals in milliseconds or seconds as their names say.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ClassVar, NotRequired, TypedDict, cast

import yaml

KEY_COMBINATION_SEPARATOR: str = "+"
DEFAULT_SERVER_NAME: str = "TX2TX"
DEFAULT_VELOCITY_THRESHOLD: float = 100.0
DEFAULT_CLIENT_POSITION: str = "west"
DEFAULT_PANIC_KEY: str = "Scroll_Lock"
DEFAULT_JUMP_PREFIX: str = "Ctrl+/"
DEFAULT_JUMP_PREFIX_KEY: str = "/"
DEFAULT_JUMP_PREFIX_MODIFIERS: tuple[str, ...] = ("Ctrl",)
DEFAULT_JUMP_TIMEOUT_MS: int = 800
DEFAULT_JUMP_WEST_KEY: str = "1"
DEFAULT_JUMP_EAST_KEY: str = "2"
DEFAULT_JUMP_CENTER_KEY: str = "0"
DEFAULT_BACKEND_NAME: str = "x11"
DEFAULT_POINTER_PROVIDER: str = "helper"


@dataclass
class NamedClientConfig:
    """One entry of the server's ``clients`` list.

    Attributes:
        name: Name the client announces in its handshake.
        position: Where the client's screen sits relative to the server's:
            ``"west"``, ``"east"``, ``"north"`` or ``"south"``.

    Example:
        >>> NamedClientConfig(name="laptop", position="west")
        NamedClientConfig(name='laptop', position='west')
    """

    name: str
    position: str


@dataclass
class PanicKeyConfig:
    """The key combination that forces control back to the server screen.

    Attributes:
        key: Key name, such as ``"Scroll_Lock"``, ``"F12"`` or ``"Escape"``.
        modifiers: Modifier names that must be held, such as
            ``["Ctrl", "Shift"]``. Empty for a bare key.

    Example:
        >>> PanicKeyConfig(key="Escape", modifiers=["Ctrl", "Shift"])
        PanicKeyConfig(key='Escape', modifiers=['Ctrl', 'Shift'])
    """

    key: str
    modifiers: list[str]


@dataclass
class JumpHotkeyConfig:
    """A prefix key followed by a target key that jumps straight to a screen.

    Attributes:
        enabled: Whether the jump hotkey is active.
        prefixKey: Key that starts the sequence, such as ``"/"``.
        prefixModifiers: Modifier names held with the prefix key.
        timeoutMs: How long after the prefix the target key is still accepted,
            in milliseconds.
        westKey: Target key that jumps to the west client.
        eastKey: Target key that jumps to the east client.
        centerKey: Target key that returns to the server screen.

    Example:
        >>> hotkey = JumpHotkeyConfig(
        ...     enabled=True, prefixKey="/", prefixModifiers=["Ctrl"], timeoutMs=800,
        ...     westKey="1", eastKey="2", centerKey="0",
        ... )
        >>> hotkey.westKey
        '1'
    """

    enabled: bool
    prefixKey: str
    prefixModifiers: list[str]
    timeoutMs: int
    westKey: str
    eastKey: str
    centerKey: str


@dataclass
class ServerConfig:
    """Settings for the server role, from the ``server`` section.

    Attributes:
        name: Server name used in logs and identification.
        host: Address to listen on.
        port: TCP port to listen on.
        display: X11 display name, or None for ``$DISPLAY``.
        edgeThreshold: Distance from a screen edge, in pixels, that counts as
            reaching it.
        velocityThreshold: Pointer speed, in pixels per second, required to
            cross a boundary.
        pollIntervalMs: Pointer polling interval, in milliseconds.
        maxClients: Most clients that may be connected at once.
        clientPosition: Deprecated single-client position; superseded by the
            ``clients`` list.
        panicKey: Key combination that forces control back to the server.
        jumpHotkey: Prefix hotkey for switching screens from the keyboard.
        overlayEnabled: Whether an overlay window is used to hide the cursor.

    Example:
        >>> server = ServerConfig(
        ...     name="TX2TX", host="0.0.0.0", port=24800, display=None, edgeThreshold=1,
        ...     velocityThreshold=100.0, pollIntervalMs=20, maxClients=2,
        ...     clientPosition="west", panicKey=PanicKeyConfig(key="F12", modifiers=[]),
        ...     jumpHotkey=JumpHotkeyConfig(
        ...         enabled=False, prefixKey="/", prefixModifiers=["Ctrl"], timeoutMs=800,
        ...         westKey="1", eastKey="2", centerKey="0",
        ...     ),
        ...     overlayEnabled=False,
        ... )
        >>> server.port
        24800
    """

    name: str
    host: str
    port: int
    display: str | None
    edgeThreshold: int
    velocityThreshold: float
    pollIntervalMs: int
    maxClients: int
    clientPosition: str
    panicKey: PanicKeyConfig
    jumpHotkey: JumpHotkeyConfig
    overlayEnabled: bool


@dataclass
class ClientReconnectConfig:
    """How a client retries after losing its server.

    Attributes:
        enabled: Whether the client reconnects at all.
        maxAttempts: Most reconnection attempts before giving up.
        delaySeconds: Pause between attempts, in seconds.

    Example:
        >>> ClientReconnectConfig(enabled=True, maxAttempts=5, delaySeconds=2.0)
        ClientReconnectConfig(enabled=True, maxAttempts=5, delaySeconds=2.0)
    """

    enabled: bool
    maxAttempts: int
    delaySeconds: float


@dataclass
class ClientConnectionConfig:
    """Settings for the client role, from the ``client`` section.

    Attributes:
        serverAddress: Server to connect to, as ``host:port``.
        display: X11 display name, or None for ``$DISPLAY``.
        reconnect: Reconnection behaviour.

    Example:
        >>> client = ClientConnectionConfig(
        ...     serverAddress="localhost:24800", display=None,
        ...     reconnect=ClientReconnectConfig(enabled=True, maxAttempts=5, delaySeconds=2.0),
        ... )
        >>> client.serverAddress
        'localhost:24800'
    """

    serverAddress: str
    display: str | None
    reconnect: ClientReconnectConfig


@dataclass
class ProtocolConfig:
    """Wire protocol parameters, from the ``protocol`` section.

    Attributes:
        version: Protocol version string exchanged in the handshake.
        bufferSize: Socket read size, in bytes.
        keepaliveInterval: Time between keepalive messages, in seconds.

    Example:
        >>> ProtocolConfig(version="2.0.0", bufferSize=4096, keepaliveInterval=30)
        ProtocolConfig(version='2.0.0', bufferSize=4096, keepaliveInterval=30)
    """

    version: str
    bufferSize: int
    keepaliveInterval: int


@dataclass
class LoggingConfig:
    """Logging settings, from the ``logging`` section.

    Attributes:
        level: Log level name, such as ``"INFO"``.
        file: Path of a log file, or None to log to the console only.
        format: ``logging`` format string.

    Example:
        >>> LoggingConfig(level="INFO", file=None, format="%(message)s")
        LoggingConfig(level='INFO', file=None, format='%(message)s')
    """

    level: str
    file: str | None
    format: str


@dataclass
class WaylandConfig:
    """Settings for the Wayland backend, from ``backend.wayland``.

    Attributes:
        helperCommand: Command that starts the privileged helper, or None.
        screenWidth: Screen width override in pixels, or None to detect it.
        screenHeight: Screen height override in pixels, or None to detect it.
        calibrate: Whether to calibrate pointer coordinates at startup.
        pointerProvider: Source of pointer coordinates: ``"helper"``,
            ``"gnome"`` or ``"gnome_bridge"``.
        gnomeBridgeSocket: Socket path of the GNOME bridge, or None.

    Example:
        >>> wayland = WaylandConfig(
        ...     helperCommand=None, screenWidth=None, screenHeight=None,
        ...     calibrate=False, pointerProvider="helper", gnomeBridgeSocket=None,
        ... )
        >>> wayland.pointerProvider
        'helper'
    """

    helperCommand: str | None
    screenWidth: int | None
    screenHeight: int | None
    calibrate: bool
    pointerProvider: str
    gnomeBridgeSocket: str | None


@dataclass
class BackendConfig:
    """Which input backend to use, and its settings, from ``backend``.

    Attributes:
        name: Backend name: ``"x11"``, ``"wayland"`` or, for a server,
            ``"macos"``.
        wayland: Settings used when the backend is Wayland.

    Example:
        >>> backend = BackendConfig(
        ...     name="x11",
        ...     wayland=WaylandConfig(
        ...         helperCommand=None, screenWidth=None, screenHeight=None,
        ...         calibrate=False, pointerProvider="helper", gnomeBridgeSocket=None,
        ...     ),
        ... )
        >>> backend.name
        'x11'
    """

    name: str
    wayland: WaylandConfig


@dataclass
class Config:
    """The complete configuration for either role.

    Attributes:
        server: Server role settings.
        clients: Clients the server knows by name, with their positions.
        client: Client role settings.
        protocol: Wire protocol parameters.
        logging: Logging settings.
        backend: Input backend selection and settings.

    Example:
        >>> config = ConfigLoader.config_load(Path("config.yml"))  # doctest: +SKIP
        >>> config.server.port  # doctest: +SKIP
        24800
    """

    server: ServerConfig
    clients: list[NamedClientConfig]
    client: ClientConnectionConfig
    protocol: ProtocolConfig
    logging: LoggingConfig
    backend: BackendConfig


class _PanicKeyData(TypedDict):
    """The mapping form of ``server.panic_key`` as written in YAML.

    Attributes:
        key: Key name.
        modifiers: Modifier names.
    """

    key: NotRequired[str]
    modifiers: NotRequired[list[str]]


class _JumpHotkeyData(TypedDict):
    """The ``server.jump_hotkey`` mapping as written in YAML.

    Attributes:
        enabled: Whether the hotkey is active.
        prefix: Prefix combination, ``"Modifier+Key"``.
        timeout_ms: Time allowed for the target key, in milliseconds.
        west: Target key for the west client.
        east: Target key for the east client.
        center: Target key for the server screen.
    """

    enabled: NotRequired[bool]
    prefix: NotRequired[str]
    timeout_ms: NotRequired[int]
    west: NotRequired[str]
    east: NotRequired[str]
    center: NotRequired[str]


class _ServerData(TypedDict):
    """The ``server`` section as written in YAML.

    Attributes:
        name: Server name.
        host: Listening address.
        port: Listening port.
        display: X11 display name.
        edge_threshold: Edge distance in pixels.
        velocity_threshold: Crossing speed in pixels per second.
        poll_interval_ms: Polling interval in milliseconds.
        max_clients: Client limit.
        client_position: Deprecated single-client position.
        panic_key: Either ``"Mod+Mod+Key"`` or a key/modifiers mapping.
        jump_hotkey: Jump hotkey mapping; anything else leaves it disabled.
        overlay_enabled: Whether the cursor-hiding overlay is used.
    """

    name: NotRequired[str]
    host: str
    port: int
    display: NotRequired[str | None]
    edge_threshold: int
    velocity_threshold: NotRequired[float]
    poll_interval_ms: int
    max_clients: int
    client_position: NotRequired[str]
    panic_key: NotRequired[str | _PanicKeyData]
    jump_hotkey: NotRequired[object]
    overlay_enabled: NotRequired[bool]


class _NamedClientData(TypedDict):
    """One entry of the ``clients`` list as written in YAML.

    Attributes:
        name: Client name.
        position: Client position.
    """

    name: str
    position: str


class _ReconnectData(TypedDict):
    """The ``client.reconnect`` section as written in YAML.

    Attributes:
        enabled: Whether to reconnect.
        max_attempts: Attempt limit.
        delay_seconds: Pause between attempts in seconds.
    """

    enabled: bool
    max_attempts: int
    delay_seconds: float


class _ClientData(TypedDict):
    """The ``client`` section as written in YAML.

    Attributes:
        server_address: Server ``host:port``.
        display: X11 display name.
        reconnect: Reconnection settings.
    """

    server_address: str
    display: NotRequired[str | None]
    reconnect: _ReconnectData


class _ProtocolData(TypedDict):
    """The ``protocol`` section as written in YAML.

    Attributes:
        version: Protocol version string.
        buffer_size: Socket read size in bytes.
        keepalive_interval: Keepalive period in seconds.
    """

    version: str
    buffer_size: int
    keepalive_interval: int


class _LoggingData(TypedDict):
    """The ``logging`` section as written in YAML.

    Attributes:
        level: Log level name.
        file: Log file path.
        format: Log format string.
    """

    level: str
    file: NotRequired[str | None]
    format: str


class _WaylandData(TypedDict):
    """The ``backend.wayland`` section as written in YAML.

    Attributes:
        helper_command: Helper start command.
        screen_width: Width override in pixels.
        screen_height: Height override in pixels.
        calibrate: Whether to calibrate at startup.
        pointer_provider: Pointer coordinate source.
        gnome_bridge_socket: GNOME bridge socket path.
    """

    helper_command: NotRequired[str | None]
    screen_width: NotRequired[int | None]
    screen_height: NotRequired[int | None]
    calibrate: NotRequired[bool]
    pointer_provider: NotRequired[str]
    gnome_bridge_socket: NotRequired[str | None]


class _BackendData(TypedDict):
    """The ``backend`` section as written in YAML.

    Attributes:
        name: Backend name.
        wayland: Wayland backend settings.
    """

    name: NotRequired[str]
    wayland: NotRequired[_WaylandData]


class _ConfigData(TypedDict):
    """The whole configuration file as written in YAML.

    Attributes:
        server: Server section.
        clients: Named clients list.
        client: Client section.
        protocol: Protocol section.
        logging: Logging section.
        backend: Backend section.
    """

    server: _ServerData
    clients: NotRequired[list[_NamedClientData]]
    client: _ClientData
    protocol: _ProtocolData
    logging: _LoggingData
    backend: NotRequired[_BackendData]


class _Absent(Enum):
    """Marks an override that the caller did not pass at all.

    ``display`` needs this because None is itself a meaningful override: it
    selects the default display.
    """

    ABSENT = "absent"


def _panicKey_parse(panicKeyData: str | _PanicKeyData) -> PanicKeyConfig:
    """Build the panic key from either spelling the file allows.

    Args:
        panicKeyData: ``"Key"`` or ``"Modifier+Modifier+Key"``, or a mapping
            with optional ``key`` and ``modifiers``.

    Returns:
        The panic key. An empty mapping gives ``Scroll_Lock`` with no
        modifiers.
    """
    if isinstance(panicKeyData, str):
        parts: list[str] = panicKeyData.split(KEY_COMBINATION_SEPARATOR)
        return PanicKeyConfig(key=parts[-1], modifiers=parts[:-1])
    return PanicKeyConfig(
        key=panicKeyData.get("key", DEFAULT_PANIC_KEY),
        modifiers=panicKeyData.get("modifiers", []),
    )


def _jumpHotkey_parse(jumpHotkeyData: object) -> JumpHotkeyConfig:
    """Build the jump hotkey from the ``jump_hotkey`` entry.

    Args:
        jumpHotkeyData: Mapping with optional ``enabled``, ``prefix``
            (``"Modifier+Key"``), ``timeout_ms``, ``west``, ``east`` and
            ``center``. Any value that is not a mapping is treated as an
            empty one.

    Returns:
        The jump hotkey, with every missing entry defaulted; disabled unless
        ``enabled`` is set. A prefix with no modifiers is given ``Ctrl``.
    """
    entries: _JumpHotkeyData = (
        cast(_JumpHotkeyData, jumpHotkeyData) if isinstance(jumpHotkeyData, dict) else {}
    )
    prefix: str = str(entries.get("prefix", DEFAULT_JUMP_PREFIX))
    prefixParts: list[str] = [part for part in prefix.split(KEY_COMBINATION_SEPARATOR) if part]
    hasModifiers: bool = len(prefixParts) > 1
    return JumpHotkeyConfig(
        enabled=bool(entries.get("enabled", False)),
        prefixKey=prefixParts[-1] if prefixParts else DEFAULT_JUMP_PREFIX_KEY,
        prefixModifiers=prefixParts[:-1] if hasModifiers else list(DEFAULT_JUMP_PREFIX_MODIFIERS),
        timeoutMs=int(entries.get("timeout_ms", DEFAULT_JUMP_TIMEOUT_MS)),
        westKey=str(entries.get("west", DEFAULT_JUMP_WEST_KEY)),
        eastKey=str(entries.get("east", DEFAULT_JUMP_EAST_KEY)),
        centerKey=str(entries.get("center", DEFAULT_JUMP_CENTER_KEY)),
    )


def _server_parse(serverData: _ServerData) -> ServerConfig:
    """Build the server settings from the ``server`` section.

    Args:
        serverData: The section as read from YAML.

    Returns:
        Server settings with optional entries defaulted.

    Raises:
        KeyError: If ``host``, ``port``, ``edge_threshold``,
            ``poll_interval_ms`` or ``max_clients`` is missing.
    """
    panicKey: PanicKeyConfig = _panicKey_parse(serverData.get("panic_key", _PanicKeyData()))
    jumpHotkey: JumpHotkeyConfig = _jumpHotkey_parse(serverData.get("jump_hotkey", {}))
    return ServerConfig(
        name=serverData.get("name", DEFAULT_SERVER_NAME),
        host=serverData["host"],
        port=serverData["port"],
        display=serverData.get("display"),
        edgeThreshold=serverData["edge_threshold"],
        velocityThreshold=serverData.get("velocity_threshold", DEFAULT_VELOCITY_THRESHOLD),
        pollIntervalMs=serverData["poll_interval_ms"],
        maxClients=serverData["max_clients"],
        clientPosition=serverData.get("client_position", DEFAULT_CLIENT_POSITION),
        panicKey=panicKey,
        jumpHotkey=jumpHotkey,
        overlayEnabled=serverData.get("overlay_enabled", False),
    )


def _client_parse(clientData: _ClientData) -> ClientConnectionConfig:
    """Build the client settings from the ``client`` section.

    Args:
        clientData: The section as read from YAML.

    Returns:
        Client connection settings.

    Raises:
        KeyError: If ``server_address``, ``reconnect`` or one of the
            reconnect entries is missing.
    """
    reconnectData: _ReconnectData = clientData["reconnect"]
    reconnect: ClientReconnectConfig = ClientReconnectConfig(
        enabled=reconnectData["enabled"],
        maxAttempts=reconnectData["max_attempts"],
        delaySeconds=reconnectData["delay_seconds"],
    )
    return ClientConnectionConfig(
        serverAddress=clientData["server_address"],
        display=clientData.get("display"),
        reconnect=reconnect,
    )


def _backend_parse(backendData: _BackendData) -> BackendConfig:
    """Build the backend settings from the optional ``backend`` section.

    Args:
        backendData: The section as read from YAML; empty if it was absent.

    Returns:
        Backend settings: X11 unless named otherwise, with the Wayland
        pointer provider defaulting to the helper.
    """
    backendName: str = backendData.get("name", DEFAULT_BACKEND_NAME)
    waylandData: _WaylandData = backendData.get("wayland", {})
    wayland: WaylandConfig = WaylandConfig(
        helperCommand=waylandData.get("helper_command"),
        screenWidth=waylandData.get("screen_width"),
        screenHeight=waylandData.get("screen_height"),
        calibrate=bool(waylandData.get("calibrate", False)),
        pointerProvider=str(waylandData.get("pointer_provider", DEFAULT_POINTER_PROVIDER)),
        gnomeBridgeSocket=waylandData.get("gnome_bridge_socket"),
    )
    return BackendConfig(name=backendName, wayland=wayland)


class ConfigLoader:
    """Finds, reads and parses the configuration file.

    All methods are static; the class is a namespace.

    Attributes:
        DEFAULT_CONFIG_PATHS: Locations searched, in order, when no path is
            given: the working directory, the user's config directory, then
            the system one.

    Example:
        >>> ConfigLoader.DEFAULT_CONFIG_PATHS[0]
        'config.yml'
    """

    DEFAULT_CONFIG_PATHS: ClassVar[list[str]] = [
        "config.yml",
        "~/.config/tx2tx/config.yml",
        "/etc/tx2tx/config.yml",
    ]

    @staticmethod
    def configFile_find() -> Path | None:
        """Find the first configuration file among the standard locations.

        Returns:
            Absolute path of the first of ``DEFAULT_CONFIG_PATHS`` that is an
            existing file, or None if none is.

        Example:
            >>> ConfigLoader.configFile_find()  # doctest: +SKIP
            PosixPath('/home/user/.config/tx2tx/config.yml')
        """
        for configPath in ConfigLoader.DEFAULT_CONFIG_PATHS:
            path: Path = Path(configPath).expanduser().resolve()
            if path.exists() and path.is_file():
                return path
        return None

    @staticmethod
    def yaml_load(filePath: Path) -> dict[str, object]:
        """Read a YAML file whose top level is a mapping.

        Args:
            filePath: YAML file to read.

        Returns:
            The file's top-level mapping, unvalidated.

        Raises:
            FileNotFoundError: If ``filePath`` does not exist.
            yaml.YAMLError: If the file is not valid YAML.
            ValueError: If the top level of the file is not a mapping.

        Example:
            >>> data = ConfigLoader.yaml_load(Path("config.yml"))  # doctest: +SKIP
            >>> sorted(data)  # doctest: +SKIP
            ['backend', 'client', 'clients', 'logging', 'protocol', 'server']
        """
        with open(filePath) as configFile:
            data: object = yaml.safe_load(configFile)

        if not isinstance(data, dict):
            raise ValueError(f"Config file {filePath} must contain a YAML dictionary")

        return data

    @staticmethod
    def config_parse(data: dict[str, object]) -> Config:
        """Turn the raw configuration mapping into a ``Config``.

        Sections are read in the order server, clients, client, protocol,
        logging, backend; the first missing required key stops the parse.

        Args:
            data: Top-level mapping as ``yaml_load`` returns it.

        Returns:
            The configuration, with optional entries defaulted.

        Raises:
            KeyError: If a required section or key is missing.

        Example:
            >>> config = ConfigLoader.config_parse({
            ...     "server": {"host": "0.0.0.0", "port": 24800, "edge_threshold": 1,
            ...                "poll_interval_ms": 20, "max_clients": 2},
            ...     "client": {"server_address": "localhost:24800",
            ...                "reconnect": {"enabled": True, "max_attempts": 5,
            ...                              "delay_seconds": 2.0}},
            ...     "protocol": {"version": "2.0.0", "buffer_size": 4096,
            ...                  "keepalive_interval": 30},
            ...     "logging": {"level": "INFO", "format": "%(message)s"},
            ... })
            >>> config.server.name, config.server.panicKey.key, config.backend.name
            ('TX2TX', 'Scroll_Lock', 'x11')
        """
        # The file's shape is taken on trust rather than validated, so a missing
        # key or a wrongly typed value surfaces from the access that needs it.
        document: _ConfigData = cast(_ConfigData, data)

        server: ServerConfig = _server_parse(document["server"])
        clients: list[NamedClientConfig] = [
            NamedClientConfig(name=clientEntry["name"], position=clientEntry["position"])
            for clientEntry in document.get("clients", [])
        ]
        client: ClientConnectionConfig = _client_parse(document["client"])

        protocolData: _ProtocolData = document["protocol"]
        protocol: ProtocolConfig = ProtocolConfig(
            version=protocolData["version"],
            bufferSize=protocolData["buffer_size"],
            keepaliveInterval=protocolData["keepalive_interval"],
        )

        loggingData: _LoggingData = document["logging"]
        logging: LoggingConfig = LoggingConfig(
            level=loggingData["level"],
            file=loggingData.get("file"),
            format=loggingData["format"],
        )

        backend: BackendConfig = _backend_parse(document.get("backend", {}))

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
        """Load the configuration from a file.

        Args:
            filePath: Configuration file to read. If None, the standard
                locations are searched.

        Returns:
            The parsed configuration.

        Raises:
            FileNotFoundError: If ``filePath`` is None and no file exists in
                the standard locations, or if ``filePath`` does not exist.

        Example:
            >>> config = ConfigLoader.config_load(Path("config.yml"))  # doctest: +SKIP
            >>> config.client.serverAddress  # doctest: +SKIP
            'localhost:24800'
        """
        if filePath is None:
            filePath = ConfigLoader.configFile_find()
            if filePath is None:
                raise FileNotFoundError(
                    f"Config file not found in standard locations: "
                    f"{ConfigLoader.DEFAULT_CONFIG_PATHS}"
                )

        data: dict[str, object] = ConfigLoader.yaml_load(filePath)
        return ConfigLoader.config_parse(data)

    # The override names are snake_case because callers pass them by keyword,
    # spelled as the configuration keys and command-line options they mirror.
    @staticmethod
    def configWithOverrides_load(
        filePath: Path | None = None,
        *,
        name: str | None = None,
        host: str | None = None,
        port: int | None = None,
        display: str | _Absent | None = _Absent.ABSENT,
        edge_threshold: int | None = None,
        overlay_enabled: bool | None = None,
        server_address: str | None = None,
    ) -> Config:
        """Load the configuration, then apply command-line overrides.

        An override that is None leaves the file's value alone, except
        ``display``: passing it at all, even as None, replaces the server's
        display.

        Args:
            filePath: Configuration file to read. If None, the standard
                locations are searched.
            name: Replacement for ``server.name``.
            host: Replacement for ``server.host``.
            port: Replacement for ``server.port``.
            display: Replacement for ``server.display``; None selects the
                default display.
            edge_threshold: Replacement for ``server.edge_threshold``, in
                pixels.
            overlay_enabled: Replacement for ``server.overlay_enabled``.
            server_address: Replacement for ``client.server_address``, as
                ``host:port``.

        Returns:
            The configuration with the overrides applied.

        Example:
            >>> config = ConfigLoader.configWithOverrides_load(  # doctest: +SKIP
            ...     Path("config.yml"), host="127.0.0.1", port=25000
            ... )
            >>> config.server.port  # doctest: +SKIP
            25000
        """
        config: Config = ConfigLoader.config_load(filePath)

        if name is not None:
            config.server.name = name
        if host is not None:
            config.server.host = host
        if port is not None:
            config.server.port = port
        if display is not _Absent.ABSENT:
            config.server.display = display
        if edge_threshold is not None:
            config.server.edgeThreshold = edge_threshold
        if overlay_enabled is not None:
            config.server.overlayEnabled = overlay_enabled
        if server_address is not None:
            config.client.serverAddress = server_address

        return config
