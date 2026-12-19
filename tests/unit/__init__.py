"""Unit tests for tx2tx, one module per source module.

Key components:
    - test_config, test_settings, test_types: the ``tx2tx.common`` package.
    - test_protocol: message building, parsing and serialization.
    - test_pointer: pointer tracking and boundary detection.

Typical usage:
    pytest tests/unit/test_protocol.py

Dependencies:
    pytest. No display, input device or network is needed; backends are mocked.
"""

from __future__ import annotations
