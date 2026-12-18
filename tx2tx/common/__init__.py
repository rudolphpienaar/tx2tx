"""Types, configuration and settings shared by every tx2tx package.

Key components:
    - types: positions, screens, input events and screen transitions.
    - config: the ``config.yml`` models and their loader.
    - settings: the process-wide ``settings`` singleton.
    - layout: where a client screen sits relative to the server.
    - runtime_models: backend choices resolved at startup.

Typical usage:
    from tx2tx.common.config import ConfigLoader
    from tx2tx.common.settings import settings

    settings.config_set(ConfigLoader.config_load())

Dependencies:
    PyYAML, through ``config``. Nothing is imported at package level, so
    importing ``tx2tx.common`` has no side effects.
"""

from __future__ import annotations
