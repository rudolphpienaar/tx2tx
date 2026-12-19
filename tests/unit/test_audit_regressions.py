"""Unit tests for the display override and the X11 blank cursor."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

from tx2tx.common.config import ConfigLoader
from tx2tx.x11.display import BLANK_CURSOR_COLOR, DisplayManager

CONFIG_TEXT: str = """
server:
  name: "Desk"
  host: "0.0.0.0"
  port: 24800
  display: ":1"
  edge_threshold: 1
  poll_interval_ms: 20
  max_clients: 2

client:
  server_address: "desk:24800"
  display: ":2"
  reconnect:
    enabled: true
    max_attempts: 5
    delay_seconds: 2

protocol:
  version: "2.0.0"
  buffer_size: 4096
  keepalive_interval: 30

logging:
  level: "INFO"
  format: "%(message)s"
"""


def _configFile_write(directory: Path) -> Path:
    """Write the test configuration to a file.

    Args:
        directory: Directory to write into.

    Returns:
        Path of the file.
    """
    configFile: Path = directory / "config.yml"
    configFile.write_text(CONFIG_TEXT)
    return configFile


class TestDisplayOverride:
    """Command-line display overrides for each role.

    Example:
        pytest tests/unit/test_audit_regressions.py::TestDisplayOverride
    """

    def test_absentOverridesKeepTheFile(self, tmp_path: Path) -> None:
        """With no override, both roles keep the display the file names."""
        config = ConfigLoader.configWithOverrides_load(_configFile_write(tmp_path))
        assert (config.server.display, config.client.display) == (":1", ":2")

    def test_serverOverride(self, tmp_path: Path) -> None:
        """The server's override changes the server's display only."""
        config = ConfigLoader.configWithOverrides_load(_configFile_write(tmp_path), display=":7")
        assert (config.server.display, config.client.display) == (":7", ":2")

    def test_clientOverride(self, tmp_path: Path) -> None:
        """The client's override changes the client's display only."""
        config = ConfigLoader.configWithOverrides_load(
            _configFile_write(tmp_path), client_display=":9"
        )
        assert (config.server.display, config.client.display) == (":1", ":9")


class TestBlankCursor:
    """Creation of the transparent X11 cursor.

    Example:
        pytest tests/unit/test_audit_regressions.py::TestBlankCursor
    """

    def test_cursorIsCreatedFromThePixmap(self) -> None:
        """The cursor comes from the pixmap's own request, and is cached."""
        manager = DisplayManager(displayName=None)
        display = Mock(spec=["screen"])
        pixmap = display.screen.return_value.root.create_pixmap.return_value
        manager.display_get = lambda: display  # type: ignore[method-assign]

        cursor = manager._blankCursor_create()

        pixmap.create_cursor.assert_called_once_with(
            pixmap, BLANK_CURSOR_COLOR, BLANK_CURSOR_COLOR, 0, 0
        )
        assert cursor is pixmap.create_cursor.return_value
        assert manager._blankCursor_create() is cursor
        assert pixmap.create_cursor.call_count == 1
