"""Unit tests for REMOTE return-boundary trigger policy."""

from __future__ import annotations

from tx2tx.common.types import Position, Screen, ScreenContext
from tx2tx.server.placement import parkingPosition_get, returnTriggered_check


class TestRemoteReturnTriggeredCheck:
    """Tests for REMOTE->CENTER return trigger guard and thresholds.

    Example:
        pytest tests/unit/test_server_placement.py::TestRemoteReturnTriggeredCheck
    """

    def test_returnSuppressed_withinPostSwitchGuardWindow(self) -> None:
        """Return must be suppressed immediately after entering REMOTE context."""
        shouldReturn: bool = returnTriggered_check(
            context=ScreenContext.EAST,
            position=Position(x=0, y=1000),
            screenGeometry=Screen(width=3840, height=2160),
            velocity=2000.0,
            velocityThreshold=50.0,
            remoteSwitchAgeSeconds=0.10,
        )
        assert not shouldReturn


class TestParkingPositionFromContext:
    """Tests for REMOTE entry parking-position policy selection.

    Example:
        pytest tests/unit/test_server_placement.py::TestParkingPositionFromContext
    """

    def test_centerParkingEnabled_returnsScreenCenter(self) -> None:
        """Center parking mode should place pointer at local screen midpoint."""
        parkingPosition: Position = parkingPosition_get(
            targetContext=ScreenContext.EAST,
            position=Position(x=100, y=200),
            screenGeometry=Screen(width=3840, height=2160),
            centerParking=True,
        )
        assert parkingPosition == Position(x=1920, y=1080)

    def test_returnAllowed_afterGuard_whenBoundaryAndVelocitySatisfied(self) -> None:
        """Return should trigger after guard window when boundary and velocity match."""
        shouldReturn: bool = returnTriggered_check(
            context=ScreenContext.EAST,
            position=Position(x=0, y=1000),
            screenGeometry=Screen(width=3840, height=2160),
            velocity=2000.0,
            velocityThreshold=50.0,
            remoteSwitchAgeSeconds=2.0,
        )
        assert shouldReturn

    def test_returnSuppressed_afterGuard_whenVelocityTooLow(self) -> None:
        """Return must stay suppressed when velocity threshold is not met."""
        shouldReturn: bool = returnTriggered_check(
            context=ScreenContext.EAST,
            position=Position(x=0, y=1000),
            screenGeometry=Screen(width=3840, height=2160),
            velocity=10.0,
            velocityThreshold=50.0,
            remoteSwitchAgeSeconds=2.0,
        )
        assert not shouldReturn
