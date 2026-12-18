"""Fixtures and pytest configuration shared by every tx2tx test module."""

from __future__ import annotations

import logging
from collections.abc import Generator
from pathlib import Path

import pytest

from tx2tx.common.config import Config, ConfigLoader
from tx2tx.common.settings import settings


@pytest.fixture(name="sampleConfig")
def sampleConfig_load() -> Config:
    """Load the repository's own ``config.yml`` as a realistic configuration.

    The test that asks for it is skipped if the file is absent.

    Returns:
        The parsed configuration.

    Example:
        def test_port_is_set(sampleConfig: Config) -> None:
            assert sampleConfig.server.port > 0
    """
    configPath: Path = Path(__file__).parent.parent / "config.yml"
    if not configPath.exists():
        pytest.skip("config.yml not found - required for this test")
    return ConfigLoader.config_load(configPath)


@pytest.fixture(name="settingsReset")
def settings_reset() -> Generator[None, None, None]:
    """Clear the settings singleton's configuration around a test.

    Yields:
        Nothing; the test runs with no configuration installed, and whatever
        it installs is cleared again afterwards.

    Example:
        def test_config_is_unset(settingsReset: None) -> None:
            with pytest.raises(RuntimeError):
                settings.config
    """
    settings._initialized = False
    settings._config = None
    yield
    settings._initialized = False
    settings._config = None


@pytest.fixture(autouse=True)
def logging_capture(caplog: pytest.LogCaptureFixture) -> None:
    """Capture log records down to DEBUG in every test.

    Args:
        caplog: pytest's log capture fixture.

    Example:
        def test_logs_are_captured(caplog: pytest.LogCaptureFixture) -> None:
            logging.getLogger("tx2tx").debug("seen")
            assert "seen" in caplog.text
    """
    caplog.set_level(logging.DEBUG)


def pytest_configure(config: pytest.Config) -> None:
    """Register the custom markers this suite uses, as ``--strict-markers`` requires.

    Args:
        config: The pytest configuration being built.

    Example:
        @pytest.mark.requires_x11
        def test_needs_a_display() -> None: ...
    """
    config.addinivalue_line("markers", "requires_x11: mark test as requiring X11 display")
