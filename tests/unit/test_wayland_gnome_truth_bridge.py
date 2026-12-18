"""Unit tests for GNOME truth-bridge pointer provider."""

from __future__ import annotations

import time

import pytest

from tx2tx.wayland.gnome_truth_bridge import GnomeTruthBridgePointerProvider


def test_pointerPositionWithAge_get_returnsFreshSample() -> None:
    """Provider should return latest non-stale sample coordinates.

    Returns:
        None.
    """
    provider: GnomeTruthBridgePointerProvider = GnomeTruthBridgePointerProvider(
        socketPath="/tmp/tx2tx-test.sock",
        staleAfterSeconds=1.0,
    )
    provider._connectionEnsure_establish = lambda: None  # type: ignore[method-assign]

    def _sample_set() -> None:
        provider._latestSample = provider._frameSample_parse(  # type: ignore[attr-defined]
            f'{{"x": 101, "y": 202, "ts": {time.time()}}}'
        )

    provider._framesAvailable_consume = _sample_set  # type: ignore[method-assign]

    xValue, yValue, sampleAgeSeconds = provider.pointerPositionWithAge_get()
    assert xValue == 101
    assert yValue == 202
    assert 0.0 <= sampleAgeSeconds < 1.0


def test_pointerPosition_get_raisesOnStaleSample() -> None:
    """Provider should reject stale sample when threshold is exceeded.

    Returns:
        None.
    """
    provider: GnomeTruthBridgePointerProvider = GnomeTruthBridgePointerProvider(
        socketPath="/tmp/tx2tx-test.sock",
        staleAfterSeconds=0.01,
    )
    provider._connectionEnsure_establish = lambda: None  # type: ignore[method-assign]

    def _sample_set() -> None:
        provider._latestSample = provider._frameSample_parse('{"x": 1, "y": 2, "ts": 0.0}')  # type: ignore[attr-defined]

    provider._framesAvailable_consume = _sample_set  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="stale"):
        _ = provider.pointerPosition_get()


def test_frameSample_parse_rejectsMissingCoordinates() -> None:
    """Frame parser should reject payloads missing x/y keys.

    Returns:
        None.
    """
    with pytest.raises(RuntimeError, match="missing coordinates"):
        _ = GnomeTruthBridgePointerProvider._frameSample_parse('{"x": 1}')
