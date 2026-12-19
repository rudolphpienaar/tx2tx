"""Unit tests for configuration loading and parsing."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tx2tx.common.config import (
    ClientReconnectConfig,
    Config,
    ConfigLoader,
    JumpHotkeyConfig,
    NamedClientConfig,
    PanicKeyConfig,
    ServerConfig,
)


class TestConfigLoaderYAMLLoading:
    """Test YAML file loading.

    Example:
        pytest tests/unit/test_config.py::TestConfigLoaderYAMLLoading
    """

    def test_yaml_load_valid_file(self, tmp_path: Path) -> None:
        """Test loading valid YAML file."""
        configFile = tmp_path / "test.yml"
        configFile.write_text(
            """
server:
  host: "0.0.0.0"
  port: 25000
"""
        )

        data = ConfigLoader.yaml_load(configFile)
        assert isinstance(data, dict)
        assert "server" in data
        assert data["server"]["host"] == "0.0.0.0"

    def test_yaml_load_missing_file_raises(self) -> None:
        """Test loading non-existent file raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            ConfigLoader.yaml_load(Path("/nonexistent/config.yml"))

    def test_yaml_load_invalid_yaml_raises(self, tmp_path: Path) -> None:
        """Test loading invalid YAML raises error."""
        configFile = tmp_path / "invalid.yml"
        configFile.write_text("invalid: yaml: content: [unclosed")

        with pytest.raises(yaml.YAMLError):
            ConfigLoader.yaml_load(configFile)

    def test_yaml_load_non_dict_raises(self, tmp_path: Path) -> None:
        """Test loading YAML that isn't a dict raises ValueError."""
        configFile = tmp_path / "list.yml"
        configFile.write_text("- item1\n- item2")

        with pytest.raises(ValueError, match="must contain a YAML dictionary"):
            ConfigLoader.yaml_load(configFile)


class TestConfigLoaderParsing:
    """Test configuration dictionary parsing.

    Example:
        pytest tests/unit/test_config.py::TestConfigLoaderParsing
    """

    def test_config_parse_minimal(self) -> None:
        """Test parsing minimal valid config."""
        data = {
            "server": {
                "host": "0.0.0.0",
                "port": 25000,
                "edge_threshold": 5,
                "poll_interval_ms": 10,
                "max_clients": 4,
            },
            "client": {
                "server_address": "server:25000",
                "reconnect": {
                    "enabled": True,
                    "max_attempts": 5,
                    "delay_seconds": 1.0,
                },
            },
            "protocol": {
                "version": "2.0.0",
                "buffer_size": 4096,
                "keepalive_interval": 30,
            },
            "logging": {
                "level": "INFO",
                "format": "%(message)s",
            },
        }

        config = ConfigLoader.config_parse(data)

        assert isinstance(config, Config)
        assert config.server.host == "0.0.0.0"
        assert config.server.port == 25000
        assert config.client.serverAddress == "server:25000"
        assert config.protocol.version == "2.0.0"
        assert config.logging.level == "INFO"

    def test_config_parse_with_defaults(self) -> None:
        """Test parsing config with default values applied."""
        data = {
            "server": {
                "host": "0.0.0.0",
                "port": 25000,
                "edge_threshold": 5,
                "poll_interval_ms": 10,
                "max_clients": 4,
                # name, display, velocity_threshold, client_position omitted
            },
            "client": {
                "server_address": "server:25000",
                "reconnect": {
                    "enabled": True,
                    "max_attempts": 5,
                    "delay_seconds": 1.0,
                },
                # display omitted
            },
            "protocol": {
                "version": "2.0.0",
                "buffer_size": 4096,
                "keepalive_interval": 30,
            },
            "logging": {
                "level": "INFO",
                "format": "%(message)s",
                # file omitted
            },
        }

        config = ConfigLoader.config_parse(data)

        # Check defaults
        assert config.server.name == "TX2TX"
        assert config.server.display is None
        assert config.server.velocityThreshold == 100.0
        assert config.server.clientPosition == "west"
        assert config.client.display is None
        assert config.logging.file is None
        assert config.server.jumpHotkey.enabled is False
        assert config.server.jumpHotkey.prefixKey == "/"
        assert config.server.jumpHotkey.prefixModifiers == ["Ctrl"]
        assert config.server.jumpHotkey.westKey == "1"
        assert config.server.jumpHotkey.eastKey == "2"
        assert config.server.jumpHotkey.centerKey == "0"
        assert config.backend.wayland.gnomeBridgeSocket is None

    def test_config_parse_with_wayland_gnome_bridge_socket(self) -> None:
        """Test parsing Wayland GNOME bridge socket setting."""
        data = {
            "server": {
                "host": "0.0.0.0",
                "port": 25000,
                "edge_threshold": 5,
                "poll_interval_ms": 10,
                "max_clients": 4,
            },
            "client": {
                "server_address": "server:25000",
                "reconnect": {
                    "enabled": True,
                    "max_attempts": 5,
                    "delay_seconds": 1.0,
                },
            },
            "protocol": {
                "version": "2.0.0",
                "buffer_size": 4096,
                "keepalive_interval": 30,
            },
            "logging": {
                "level": "INFO",
                "format": "%(message)s",
            },
            "backend": {
                "name": "wayland",
                "wayland": {
                    "pointer_provider": "gnome_bridge",
                    "gnome_bridge_socket": "/tmp/tx2tx-gnome-truth.sock",
                },
            },
        }

        config = ConfigLoader.config_parse(data)
        assert config.backend.name == "wayland"
        assert config.backend.wayland.pointerProvider == "gnome_bridge"
        assert config.backend.wayland.gnomeBridgeSocket == "/tmp/tx2tx-gnome-truth.sock"

    def test_config_parse_with_jump_hotkey(self) -> None:
        """Test parsing jump hotkey config."""
        data = {
            "server": {
                "host": "0.0.0.0",
                "port": 25000,
                "edge_threshold": 5,
                "poll_interval_ms": 10,
                "max_clients": 4,
                "jump_hotkey": {
                    "enabled": True,
                    "prefix": "Ctrl+/",
                    "timeout_ms": 900,
                    "west": "1",
                    "east": "2",
                    "center": "0",
                },
            },
            "client": {
                "server_address": "server:25000",
                "reconnect": {
                    "enabled": True,
                    "max_attempts": 5,
                    "delay_seconds": 1.0,
                },
            },
            "protocol": {
                "version": "2.0.0",
                "buffer_size": 4096,
                "keepalive_interval": 30,
            },
            "logging": {
                "level": "INFO",
                "format": "%(message)s",
            },
        }

        config = ConfigLoader.config_parse(data)
        assert config.server.jumpHotkey.enabled is True
        assert config.server.jumpHotkey.prefixKey == "/"
        assert config.server.jumpHotkey.prefixModifiers == ["Ctrl"]
        assert config.server.jumpHotkey.timeoutMs == 900
        assert config.server.jumpHotkey.westKey == "1"
        assert config.server.jumpHotkey.eastKey == "2"
        assert config.server.jumpHotkey.centerKey == "0"

    def test_config_parse_with_named_clients(self) -> None:
        """Test parsing config with named clients list."""
        data = {
            "server": {
                "host": "0.0.0.0",
                "port": 25000,
                "edge_threshold": 5,
                "poll_interval_ms": 10,
                "max_clients": 4,
            },
            "clients": [
                {"name": "laptop", "position": "west"},
                {"name": "desktop", "position": "east"},
            ],
            "client": {
                "server_address": "server:25000",
                "reconnect": {
                    "enabled": True,
                    "max_attempts": 5,
                    "delay_seconds": 1.0,
                },
            },
            "protocol": {
                "version": "2.0.0",
                "buffer_size": 4096,
                "keepalive_interval": 30,
            },
            "logging": {
                "level": "INFO",
                "format": "%(message)s",
            },
        }

        config = ConfigLoader.config_parse(data)

        assert len(config.clients) == 2
        assert config.clients[0].name == "laptop"
        assert config.clients[0].position == "west"
        assert config.clients[1].name == "desktop"
        assert config.clients[1].position == "east"

    def test_config_parse_missing_required_field_raises(self) -> None:
        """Test parsing config with missing required field raises KeyError."""
        data = {
            "server": {
                "host": "0.0.0.0",
                # port missing
                "edge_threshold": 5,
                "poll_interval_ms": 10,
                "max_clients": 4,
            },
            "client": {
                "server_address": "server:25000",
                "reconnect": {
                    "enabled": True,
                    "max_attempts": 5,
                    "delay_seconds": 1.0,
                },
            },
            "protocol": {
                "version": "2.0.0",
                "buffer_size": 4096,
                "keepalive_interval": 30,
            },
            "logging": {
                "level": "INFO",
                "format": "%(message)s",
            },
        }

        with pytest.raises(KeyError):
            ConfigLoader.config_parse(data)


class TestConfigLoaderFileFinding:
    """Test config file discovery.

    Example:
        pytest tests/unit/test_config.py::TestConfigLoaderFileFinding
    """

    def test_configFile_find_current_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test finding config.yml in current directory."""
        monkeypatch.chdir(tmp_path)
        configFile = tmp_path / "config.yml"
        configFile.write_text("test: data")

        found = ConfigLoader.configFile_find()
        assert found == configFile.resolve()

    def test_configFile_find_returns_none_when_not_found(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test returns None when no config file found."""
        monkeypatch.chdir(tmp_path)
        found = ConfigLoader.configFile_find()
        assert found is None


class TestConfigLoaderFullLoad:
    """Test complete config loading.

    Example:
        pytest tests/unit/test_config.py::TestConfigLoaderFullLoad
    """

    def test_config_load_explicit_path(self, tmp_path: Path) -> None:
        """Test loading config from explicit path."""
        configFile = tmp_path / "myconfig.yml"
        configFile.write_text(
            """
server:
  host: "0.0.0.0"
  port: 25000
  edge_threshold: 5
  poll_interval_ms: 10
  max_clients: 4

client:
  server_address: "server:25000"
  reconnect:
    enabled: true
    max_attempts: 5
    delay_seconds: 1.0

protocol:
  version: "2.0.0"
  buffer_size: 4096
  keepalive_interval: 30

logging:
  level: "INFO"
  format: "%(message)s"
"""
        )

        config = ConfigLoader.config_load(configFile)
        assert config.server.host == "0.0.0.0"
        assert config.server.port == 25000

    def test_config_load_auto_discover_raises_when_not_found(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test auto-discovery raises FileNotFoundError when no config found."""
        monkeypatch.chdir(tmp_path)

        with pytest.raises(FileNotFoundError, match="Config file not found"):
            ConfigLoader.config_load()


class TestConfigLoaderOverrides:
    """Test config loading with overrides.

    Example:
        pytest tests/unit/test_config.py::TestConfigLoaderOverrides
    """

    def test_configWithOverrides_load_server_overrides(self, tmp_path: Path) -> None:
        """Test applying server config overrides."""
        configFile = tmp_path / "config.yml"
        configFile.write_text(
            """
server:
  name: "OriginalName"
  host: "0.0.0.0"
  port: 25000
  edge_threshold: 5
  poll_interval_ms: 10
  max_clients: 4

client:
  server_address: "server:25000"
  reconnect:
    enabled: true
    max_attempts: 5
    delay_seconds: 1.0

protocol:
  version: "2.0.0"
  buffer_size: 4096
  keepalive_interval: 30

logging:
  level: "INFO"
  format: "%(message)s"
"""
        )

        config = ConfigLoader.configWithOverrides_load(
            configFile,
            name="OverriddenName",
            host="127.0.0.1",
            port=30000,
            edge_threshold=10,
        )

        assert config.server.name == "OverriddenName"
        assert config.server.host == "127.0.0.1"
        assert config.server.port == 30000
        assert config.server.edgeThreshold == 10

    def test_configWithOverrides_load_client_overrides(self, tmp_path: Path) -> None:
        """Test applying client config overrides."""
        configFile = tmp_path / "config.yml"
        configFile.write_text(
            """
server:
  host: "0.0.0.0"
  port: 25000
  edge_threshold: 5
  poll_interval_ms: 10
  max_clients: 4

client:
  server_address: "original:25000"
  reconnect:
    enabled: true
    max_attempts: 5
    delay_seconds: 1.0

protocol:
  version: "2.0.0"
  buffer_size: 4096
  keepalive_interval: 30

logging:
  level: "INFO"
  format: "%(message)s"
"""
        )

        config = ConfigLoader.configWithOverrides_load(
            configFile,
            server_address="overridden:30000",
        )

        assert config.client.serverAddress == "overridden:30000"

    def test_configWithOverrides_load_none_values_ignored(self, tmp_path: Path) -> None:
        """Test that None override values don't override config."""
        configFile = tmp_path / "config.yml"
        configFile.write_text(
            """
server:
  name: "OriginalName"
  host: "0.0.0.0"
  port: 25000
  edge_threshold: 5
  poll_interval_ms: 10
  max_clients: 4

client:
  server_address: "server:25000"
  reconnect:
    enabled: true
    max_attempts: 5
    delay_seconds: 1.0

protocol:
  version: "2.0.0"
  buffer_size: 4096
  keepalive_interval: 30

logging:
  level: "INFO"
  format: "%(message)s"
"""
        )

        config = ConfigLoader.configWithOverrides_load(
            configFile,
            name=None,  # Should not override
            port=30000,  # Should override
        )

        assert config.server.name == "OriginalName"  # Not overridden
        assert config.server.port == 30000  # Overridden


class TestConfigDataclasses:
    """Test config dataclass creation.

    Example:
        pytest tests/unit/test_config.py::TestConfigDataclasses
    """

    def test_server_config_creation(self) -> None:
        """Test ServerConfig dataclass creation."""
        server = ServerConfig(
            name="TestServer",
            host="0.0.0.0",
            port=25000,
            display=":0",
            edgeThreshold=5,
            velocityThreshold=100.0,
            pollIntervalMs=10,
            maxClients=4,
            clientPosition="west",
            panicKey=PanicKeyConfig(key="F12", modifiers=[]),
            jumpHotkey=JumpHotkeyConfig(
                enabled=False,
                prefixKey="/",
                prefixModifiers=["Ctrl"],
                timeoutMs=800,
                westKey="1",
                eastKey="2",
                centerKey="0",
            ),
            overlayEnabled=True,
        )

        assert server.name == "TestServer"
        assert server.host == "0.0.0.0"
        assert server.port == 25000
        assert server.display == ":0"
        assert server.overlayEnabled is True

    def test_named_client_config_creation(self) -> None:
        """Test NamedClientConfig dataclass creation."""
        client = NamedClientConfig(name="laptop", position="west")

        assert client.name == "laptop"
        assert client.position == "west"

    def test_client_reconnect_config_creation(self) -> None:
        """Test ClientReconnectConfig dataclass creation."""
        reconnect = ClientReconnectConfig(
            enabled=True,
            maxAttempts=5,
            delaySeconds=1.5,
        )

        assert reconnect.enabled is True
        assert reconnect.maxAttempts == 5
        assert reconnect.delaySeconds == 1.5
