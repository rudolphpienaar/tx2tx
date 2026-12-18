"""Process-wide settings: tuning constants plus the loaded configuration.

Timing and threshold constants that are not user-configurable live here beside
the configuration read from ``config.yml``, so every part of the application
reads both from one place. The module exposes a single shared ``settings``
object.

Key components:
    - Settings: the singleton class holding the constants and the config.
    - settings: the shared instance; import this, not the class.

Typical usage:
    from tx2tx.common.settings import settings

    settings.config_set(ConfigLoader.config_load())
    time.sleep(settings.config.server.pollIntervalMs / settings.POLL_INTERVAL_DIVISOR)

Dependencies:
    tx2tx.common.config for the ``Config`` model. ``settings.config_set`` must
    be called once at startup before ``settings.config`` is read.
"""

from __future__ import annotations

from tx2tx.common.config import Config


class Settings:
    """Singleton holding application constants and the loaded configuration.

    Every construction returns the same object, so state set through one
    reference is seen through all of them.

    Attributes:
        HYSTERESIS_DELAY_SEC: Seconds to wait after control returns to the
            server before boundaries are detected again, so the cursor does not
            immediately cross back.
        POLL_INTERVAL_DIVISOR: Milliseconds per second, for converting the
            configured poll interval to the seconds ``time.sleep`` takes.
        EDGE_ENTRY_OFFSET: Pixels from the edge at which the cursor is placed
            when control returns to the server, so it does not sit on the
            boundary it just crossed.
        RECONNECT_CHECK_INTERVAL: Seconds the client event loop sleeps between
            checks for messages and connection status.
        POSITION_HISTORY_SIZE: Number of recent pointer samples kept for the
            velocity calculation.
        MIN_SAMPLES_FOR_VELOCITY: Fewest samples from which a velocity can be
            computed: an oldest and a newest.
        DEFAULT_VELOCITY_THRESHOLD: Velocity threshold, in pixels per second,
            used by ``PointerTracker`` when none is given. In practice the
            value comes from ``server.velocity_threshold`` in the config.
        EDGE_CONFIRMATION_SAMPLES: Consecutive samples at an edge required
            before a transition, which suppresses a crossing caused by one
            noisy or jumped coordinate.
        EDGE_DWELL_SECONDS: Seconds of continuous edge contact required before
            a transition away from the server. Gating on sustained contact
            rather than velocity avoids premature transitions in
            helper-integrated Wayland sessions, where coordinates can jump.
        REMOTE_WARP_ENFORCEMENT_ENABLED: Whether the cursor is re-warped after
            entering a remote screen. It works around compositor drift but can
            visibly yank the cursor, so it is off except for diagnostics.

    Example:
        >>> Settings() is settings
        True
        >>> settings.EDGE_CONFIRMATION_SAMPLES
        2
    """

    _instance: Settings | None = None

    HYSTERESIS_DELAY_SEC: float = 0.2
    POLL_INTERVAL_DIVISOR: float = 1000.0
    EDGE_ENTRY_OFFSET: int = 2
    RECONNECT_CHECK_INTERVAL: float = 0.01
    POSITION_HISTORY_SIZE: int = 5
    MIN_SAMPLES_FOR_VELOCITY: int = 2
    DEFAULT_VELOCITY_THRESHOLD: float = 100.0
    EDGE_CONFIRMATION_SAMPLES: int = 2
    EDGE_DWELL_SECONDS: float = 0.08
    REMOTE_WARP_ENFORCEMENT_ENABLED: bool = False

    def __new__(cls) -> Settings:
        """Return the one shared instance, creating it on first use.

        Returns:
            The singleton instance.
        """
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        """Start with no configuration, the first time only.

        Python calls ``__init__`` on every ``Settings()``; later calls leave
        the already-loaded configuration in place.
        """
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._config: Config | None = None

    def config_set(self, config: Config) -> None:
        """Install the loaded configuration, replacing any earlier one.

        Args:
            config: Configuration to serve from the ``config`` property.

        Example:
            >>> settings.config_set(ConfigLoader.config_load())  # doctest: +SKIP
            >>> settings.config.server.port  # doctest: +SKIP
            24800
        """
        self._config = config

    @property
    def config(self) -> Config:
        """The configuration installed by ``config_set``.

        Raises:
            RuntimeError: If ``config_set`` has not been called yet.
        """
        if self._config is None:
            raise RuntimeError("Settings not initialized. Call settings.config_set(config) first.")
        return self._config


settings = Settings()
