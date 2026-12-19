"""Unit tests for pointer tracking and boundary detection."""

from __future__ import annotations

import time
from unittest.mock import Mock

import pytest

from tx2tx.common.settings import settings
from tx2tx.common.types import Direction, Position, Screen
from tx2tx.input.pointer import PointerTracker, PositionSample

EDGE_THRESHOLD_PIXELS: int = 5
SCREEN_WIDTH: int = 1920
SCREEN_HEIGHT: int = 1080


@pytest.fixture(name="displayManager")
def displayManager_mock() -> Mock:
    """Stand in for a display backend, so no display is needed.

    Returns:
        A mock that accepts any backend call.

    Example:
        def test_tracker_starts_empty(displayManager: Mock) -> None:
            assert PointerTracker(displayManager=displayManager).positionLast_get() is None
    """
    return Mock()


@pytest.fixture(name="tracker")
def tracker_create(displayManager: Mock) -> PointerTracker:
    """Build a tracker on the mocked display with the usual test thresholds.

    Args:
        displayManager: The mocked display backend.

    Returns:
        A tracker with an empty history and no edge contact.

    Example:
        def test_velocity_is_zero_without_samples(tracker: PointerTracker) -> None:
            assert tracker.velocity_calculate() == 0.0
    """
    return PointerTracker(
        displayManager=displayManager,
        edgeThreshold=EDGE_THRESHOLD_PIXELS,
    )


@pytest.fixture(name="screen")
def screen_create() -> Screen:
    """Provide the screen geometry the boundary tests run against.

    Returns:
        A 1920 by 1080 screen.

    Example:
        def test_centre_is_no_boundary(tracker: PointerTracker, screen: Screen) -> None:
            assert tracker.boundary_detect(Position(x=960, y=540), screen) is None
    """
    return Screen(width=SCREEN_WIDTH, height=SCREEN_HEIGHT)


class TestPointerTrackerVelocityCalculation:
    """Test velocity calculation logic.

    Example:
        pytest tests/unit/test_pointer.py::TestPointerTrackerVelocityCalculation
    """

    def test_velocity_calculate_insufficient_samples(self, tracker: PointerTracker) -> None:
        """Test velocity calculation with insufficient samples returns 0."""
        # Empty history
        velocity = tracker.velocity_calculate()
        assert velocity == 0.0

        # Add one position (still insufficient, needs 2+)
        tracker._positionHistory.append(PositionSample(Position(x=100, y=100), time.time()))
        velocity = tracker.velocity_calculate()
        assert velocity == 0.0

    def test_velocity_calculate_zero_time_delta(self, tracker: PointerTracker) -> None:
        """Test velocity calculation with zero time delta returns 0."""
        sameTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=100, y=100), sameTime))
        tracker._positionHistory.append(PositionSample(Position(x=200, y=200), sameTime))

        velocity = tracker.velocity_calculate()
        assert velocity == 0.0

    def test_velocity_calculate_manhattan_distance(self, tracker: PointerTracker) -> None:
        """Test velocity calculation uses Manhattan distance."""
        startTime = time.time()
        endTime = startTime + 1.0  # 1 second elapsed

        # Move 100 pixels right, 50 pixels down in 1 second
        tracker._positionHistory.append(PositionSample(Position(x=0, y=0), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=100, y=50), endTime))

        velocity = tracker.velocity_calculate()

        # Manhattan distance = |100-0| + |50-0| = 150
        # Velocity = 150 / 1.0 = 150 px/s
        assert velocity == 150.0

    def test_velocity_calculate_fast_movement(self, tracker: PointerTracker) -> None:
        """Test velocity calculation for fast pointer movement."""
        startTime = time.time()

        # Simulate fast horizontal movement: 500 pixels in 0.5 seconds
        tracker._positionHistory.append(PositionSample(Position(x=0, y=100), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=500, y=100), startTime + 0.5))

        velocity = tracker.velocity_calculate()

        # Manhattan distance = 500, time = 0.5s
        # Velocity = 500 / 0.5 = 1000 px/s
        assert velocity == 1000.0

    def test_velocity_calculate_slow_movement(self, tracker: PointerTracker) -> None:
        """Test velocity calculation for slow pointer movement."""
        startTime = time.time()

        # Simulate slow movement: 50 pixels in 1 second
        tracker._positionHistory.append(PositionSample(Position(x=100, y=100), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=125, y=125), startTime + 1.0))

        velocity = tracker.velocity_calculate()

        # Manhattan distance = |25| + |25| = 50
        # Velocity = 50 / 1.0 = 50 px/s
        assert velocity == 50.0

    def test_velocity_calculate_multi_sample_history(self, tracker: PointerTracker) -> None:
        """Test velocity calculation uses oldest and newest samples."""
        startTime = time.time()

        # Add multiple samples - velocity should be based on oldest to newest
        tracker._positionHistory.append(PositionSample(Position(x=0, y=0), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=50, y=0), startTime + 0.25))
        tracker._positionHistory.append(PositionSample(Position(x=100, y=0), startTime + 0.5))
        tracker._positionHistory.append(PositionSample(Position(x=150, y=0), startTime + 0.75))
        tracker._positionHistory.append(PositionSample(Position(x=200, y=0), startTime + 1.0))

        velocity = tracker.velocity_calculate()

        # Should compare first (0,0) to last (200,0) over 1.0 second
        # Manhattan distance = 200, time = 1.0s
        # Velocity = 200 px/s
        assert velocity == 200.0


class TestPointerTrackerBoundaryDetection:
    """Test boundary detection logic.

    Example:
        pytest tests/unit/test_pointer.py::TestPointerTrackerBoundaryDetection
    """

    def test_boundary_detect_left_edge_with_velocity(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test detection at left edge after edge confirmation+dwell."""
        # Setup velocity history (fast leftward movement)
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=200, y=500), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=0, y=500), startTime + 0.09))
        tracker._positionHistory.append(PositionSample(Position(x=0, y=500), startTime + 0.1))

        # Current position at strict left edge
        position = Position(x=0, y=500)
        firstTransition = tracker.boundary_detect(position, screen)
        assert firstTransition is None
        tracker._edgeContactStartedAt = time.time() - settings.EDGE_DWELL_SECONDS - 0.01
        transition = tracker.boundary_detect(position, screen)

        assert transition is not None
        assert transition.direction == Direction.LEFT
        assert transition.position == position

    def test_boundary_detect_right_edge_with_velocity(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test detection at right edge after edge confirmation+dwell."""
        # Setup velocity history (fast rightward movement)
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=1700, y=500), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=1919, y=500), startTime + 0.09))
        tracker._positionHistory.append(PositionSample(Position(x=1919, y=500), startTime + 0.1))

        # Current position at strict right edge (width - 1)
        position = Position(x=1919, y=500)
        firstTransition = tracker.boundary_detect(position, screen)
        assert firstTransition is None
        tracker._edgeContactStartedAt = time.time() - settings.EDGE_DWELL_SECONDS - 0.01
        transition = tracker.boundary_detect(position, screen)

        assert transition is not None
        assert transition.direction == Direction.RIGHT
        assert transition.position == position

    def test_boundary_detect_top_edge_with_velocity(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test detection at top edge after edge confirmation+dwell."""
        # Setup velocity history (fast upward movement)
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=960, y=200), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=960, y=0), startTime + 0.09))
        tracker._positionHistory.append(PositionSample(Position(x=960, y=0), startTime + 0.1))

        position = Position(x=960, y=0)
        firstTransition = tracker.boundary_detect(position, screen)
        assert firstTransition is None
        tracker._edgeContactStartedAt = time.time() - settings.EDGE_DWELL_SECONDS - 0.01
        transition = tracker.boundary_detect(position, screen)

        assert transition is not None
        assert transition.direction == Direction.TOP
        assert transition.position == position

    def test_boundary_detect_bottom_edge_with_velocity(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test detection at bottom edge after edge confirmation+dwell."""
        # Setup velocity history (fast downward movement)
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=960, y=900), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=960, y=1079), startTime + 0.09))
        tracker._positionHistory.append(PositionSample(Position(x=960, y=1079), startTime + 0.1))

        # Bottom edge: y == height - 1
        position = Position(x=960, y=1079)
        firstTransition = tracker.boundary_detect(position, screen)
        assert firstTransition is None
        tracker._edgeContactStartedAt = time.time() - settings.EDGE_DWELL_SECONDS - 0.01
        transition = tracker.boundary_detect(position, screen)

        assert transition is not None
        assert transition.direction == Direction.BOTTOM
        assert transition.position == position

    def test_boundary_detect_at_edge_insufficient_velocity(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test edge transition does not depend on velocity anymore."""
        # Setup slow movement (velocity < 100 px/s)
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=50, y=500), startTime))
        tracker._positionHistory.append(
            PositionSample(Position(x=0, y=500), startTime + 1.0)
        )  # Only 50 px/s

        # At left edge with slow movement still transitions after dwell.
        position = Position(x=0, y=500)
        firstTransition = tracker.boundary_detect(position, screen)
        assert firstTransition is None
        tracker._edgeContactStartedAt = time.time() - settings.EDGE_DWELL_SECONDS - 0.01
        transition = tracker.boundary_detect(position, screen)
        assert transition is not None
        assert transition.direction == Direction.LEFT

    def test_boundary_detect_center_screen_with_velocity(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test no transition in center of screen even with velocity."""
        # Setup fast movement
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=800, y=500), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=960, y=500), startTime + 0.1))

        # Fast movement but not at boundary
        position = Position(x=960, y=500)
        transition = tracker.boundary_detect(position, screen)

        assert transition is None

    def test_boundary_detect_exactly_at_threshold(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test no detection at threshold distance when not at strict edge."""
        # Setup velocity history
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=200, y=500), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=5, y=500), startTime + 0.1))

        # x=5 is not strict edge in strict-edge mode
        position = Position(x=5, y=500)
        transition = tracker.boundary_detect(position, screen)

        assert transition is None

    def test_boundary_detect_just_inside_threshold(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test no detection just inside boundary threshold."""
        # Setup velocity history
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=200, y=500), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=6, y=500), startTime + 0.1))

        # x=6 is just outside the left edge threshold (> 5)
        position = Position(x=6, y=500)
        transition = tracker.boundary_detect(position, screen)

        assert transition is None

    def test_boundary_detect_requires_two_consecutive_edge_samples(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test edge transition requires confirmation sample."""
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=200, y=500), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=0, y=500), startTime + 0.1))

        firstTransition = tracker.boundary_detect(Position(x=0, y=500), screen)
        assert firstTransition is None

        tracker._positionHistory.append(PositionSample(Position(x=0, y=500), startTime + 0.12))
        tracker._edgeContactStartedAt = time.time() - settings.EDGE_DWELL_SECONDS - 0.01
        secondTransition = tracker.boundary_detect(Position(x=0, y=500), screen)
        assert secondTransition is not None
        assert secondTransition.direction == Direction.LEFT

    def test_boundary_detect_requires_edge_dwell_time(
        self, tracker: PointerTracker, screen: Screen
    ) -> None:
        """Test edge transition requires configured continuous dwell duration."""
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=200, y=500), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=0, y=500), startTime + 0.1))

        firstTransition = tracker.boundary_detect(Position(x=0, y=500), screen)
        assert firstTransition is None

        # confirmation samples satisfied but dwell not elapsed yet
        secondTransition = tracker.boundary_detect(Position(x=0, y=500), screen)
        assert secondTransition is None


class TestPointerTrackerEdgeCases:
    """Test edge cases and special scenarios.

    Example:
        pytest tests/unit/test_pointer.py::TestPointerTrackerEdgeCases
    """

    def test_edgeThresholdWidensTheEdge(self, displayManager: Mock) -> None:
        """A threshold of N makes the outermost N pixels on each side the edge."""
        screen = Screen(width=1920, height=1080)
        depth: int = 10
        direction_get = PointerTracker.boundaryDirectionFromPosition_get

        assert direction_get(Position(x=depth - 1, y=500), screen, depth) == Direction.LEFT
        assert direction_get(Position(x=depth, y=500), screen, depth) is None
        assert direction_get(Position(x=1920 - depth, y=500), screen, depth) == Direction.RIGHT
        assert direction_get(Position(x=1919 - depth, y=500), screen, depth) is None
        assert direction_get(Position(x=500, y=depth - 1), screen, depth) == Direction.TOP
        assert direction_get(Position(x=500, y=1080 - depth), screen, depth) == Direction.BOTTOM

    def test_trackerUsesItsEdgeThreshold(self, displayManager: Mock) -> None:
        """The tracker detects contact anywhere inside its configured edge."""
        tracker = PointerTracker(displayManager=displayManager, edgeThreshold=10)
        screen = Screen(width=1920, height=1080)
        position = Position(x=7, y=500)

        assert tracker.boundary_detect(position, screen) is None
        tracker._edgeContactStartedAt = time.time() - settings.EDGE_DWELL_SECONDS - 0.01
        transition = tracker.boundary_detect(position, screen)

        assert transition is not None
        assert transition.direction == Direction.LEFT

    def test_zero_edge_threshold(self, displayManager: Mock) -> None:
        """Test boundary detection with zero edge threshold."""
        tracker = PointerTracker(displayManager=displayManager, edgeThreshold=0)

        screen = Screen(width=1920, height=1080)

        # Setup velocity
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=200, y=500), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=0, y=500), startTime + 0.09))
        tracker._positionHistory.append(PositionSample(Position(x=0, y=500), startTime + 0.1))

        # Should detect at x=0 after confirmation+dwell
        position = Position(x=0, y=500)
        firstTransition = tracker.boundary_detect(position, screen)
        assert firstTransition is None
        tracker._edgeContactStartedAt = time.time() - settings.EDGE_DWELL_SECONDS - 0.01
        transition = tracker.boundary_detect(position, screen)

        assert transition is not None
        assert transition.direction == Direction.LEFT

    def test_positionLast_get_initially_none(self, displayManager: Mock) -> None:
        """Test last position is None initially."""
        tracker = PointerTracker(displayManager=displayManager, edgeThreshold=5)

        assert tracker.positionLast_get() is None

    def test_corner_positions_prioritize_horizontal(self, displayManager: Mock) -> None:
        """Test that corner positions are detected correctly (left/right checked first)."""
        tracker = PointerTracker(displayManager=displayManager, edgeThreshold=5)

        screen = Screen(width=1920, height=1080)

        # Setup velocity
        startTime = time.time()
        tracker._positionHistory.append(PositionSample(Position(x=200, y=200), startTime))
        tracker._positionHistory.append(PositionSample(Position(x=0, y=0), startTime + 0.09))
        tracker._positionHistory.append(PositionSample(Position(x=0, y=0), startTime + 0.1))

        # Top-left corner - should detect LEFT (checked before TOP) after dwell.
        position = Position(x=0, y=0)
        firstTransition = tracker.boundary_detect(position, screen)
        assert firstTransition is None
        tracker._edgeContactStartedAt = time.time() - settings.EDGE_DWELL_SECONDS - 0.01
        transition = tracker.boundary_detect(position, screen)

        assert transition is not None
        assert transition.direction == Direction.LEFT  # Not TOP
