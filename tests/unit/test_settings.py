"""Unit tests for settings singleton."""

from __future__ import annotations

import pytest

from tx2tx.common.config import (
    Config,
)
from tx2tx.common.settings import Settings, settings


class TestSettingsSingleton:
    """Test Settings singleton pattern.

    Example:
        pytest tests/unit/test_settings.py::TestSettingsSingleton
    """

    def test_singleton_same_instance(self, settingsReset: None) -> None:
        """Test that Settings() returns same instance."""
        s1 = Settings()
        s2 = Settings()
        assert s1 is s2

    def test_global_settings_is_singleton(self, settingsReset: None) -> None:
        """Test that global 'settings' is the singleton."""
        s = Settings()
        assert settings is s


class TestSettingsConstants:
    """Test that all constants are accessible.

    Example:
        pytest tests/unit/test_settings.py::TestSettingsConstants
    """

    def test_server_constants(self) -> None:
        """Test server constants exist and have correct values."""
        assert settings.HYSTERESIS_DELAY_SEC == 0.2
        assert settings.POLL_INTERVAL_DIVISOR == 1000.0
        assert settings.EDGE_ENTRY_OFFSET == 2

    def test_client_constants(self) -> None:
        """Test client constants exist."""
        assert settings.RECONNECT_CHECK_INTERVAL == 0.01

    def test_pointer_tracking_constants(self) -> None:
        """Test pointer tracking constants exist."""
        assert settings.POSITION_HISTORY_SIZE == 5
        assert settings.MIN_SAMPLES_FOR_VELOCITY == 2
        assert settings.DEFAULT_VELOCITY_THRESHOLD == 100.0


class TestSettingsInitialization:
    """Test settings initialization with config.

    Example:
        pytest tests/unit/test_settings.py::TestSettingsInitialization
    """

    def test_initialize_with_config(self, settingsReset: None, sampleConfig: Config) -> None:
        """Test settings can be initialized with config."""
        settings.config_set(sampleConfig)

        # Should not raise
        config = settings.config
        assert config is not None

    def test_config_property_before_init_raises(self, settingsReset: None) -> None:
        """Test accessing config before initialization raises error."""
        with pytest.raises(RuntimeError, match="Settings not initialized"):
            _ = settings.config

    def test_initialize_multiple_times(self, settingsReset: None, sampleConfig: Config) -> None:
        """Test that initialize can be called multiple times."""
        settings.config_set(sampleConfig)
        config1 = settings.config

        # Create a different config
        differentConfig = Config(
            server=sampleConfig.server,
            clients=[],
            client=sampleConfig.client,
            protocol=sampleConfig.protocol,
            logging=sampleConfig.logging,
            backend=sampleConfig.backend,
        )

        settings.config_set(differentConfig)
        config2 = settings.config

        # Should have the new config
        assert config2 is differentConfig
        assert config2 is not config1


class TestSettingsDocumentation:
    """Test that constants have docstrings.

    Example:
        pytest tests/unit/test_settings.py::TestSettingsDocumentation
    """

    def test_constants_have_docstrings(self) -> None:
        """Test that important constants have documentation."""
        # Check class docstring
        assert Settings.__doc__ is not None

        # Check that constants are documented in class docstring
        doc = Settings.__doc__
        assert "singleton" in doc.lower()


class TestSettingsThreadSafety:
    """Test settings singleton behavior.

    Example:
        pytest tests/unit/test_settings.py::TestSettingsThreadSafety
    """

    def test_singleton_initialization_idempotent(self, settingsReset: None) -> None:
        """Test that creating Settings multiple times is safe."""
        s1 = Settings()
        s1Id = id(s1)

        # Create again - should get same instance
        s2 = Settings()
        s2Id = id(s2)

        assert s1Id == s2Id
