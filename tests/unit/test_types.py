"""Unit tests for common types (Position, NormalizedPoint, Screen)."""

from __future__ import annotations

import pytest

from tx2tx.common.types import NormalizedPoint, Position, Screen


class TestPosition:
    """Test Position dataclass.

    Example:
        pytest tests/unit/test_types.py::TestPosition
    """

    def test_creation(self) -> None:
        """Test Position creation."""
        pos = Position(x=100, y=200)
        assert pos.x == 100
        assert pos.y == 200

    def test_immutable(self) -> None:
        """Test Position is immutable."""
        pos = Position(x=100, y=200)
        with pytest.raises(AttributeError):
            pos.x = 300

    def test_isWithinBounds(self) -> None:
        """Test boundary checking."""
        pos = Position(x=100, y=200)
        assert pos.bounds_check(1920, 1080) is True
        assert pos.bounds_check(50, 50) is False


class TestNormalizedPoint:
    """Test NormalizedPoint dataclass.

    Example:
        pytest tests/unit/test_types.py::TestNormalizedPoint
    """

    def test_creation_valid(self) -> None:
        """Test NormalizedPoint creation with valid coords."""
        npt = NormalizedPoint(x=0.5, y=0.75)
        assert npt.x == 0.5
        assert npt.y == 0.75

    def test_creation_invalid(self) -> None:
        """Test NormalizedPoint rejects out-of-bounds coords."""
        with pytest.raises(ValueError):
            NormalizedPoint(x=1.5, y=0.5)  # x too large
        with pytest.raises(ValueError):
            NormalizedPoint(x=0.5, y=-2.0)  # y too small

    def test_negative_coords_allowed(self) -> None:
        """Test that negative coords are allowed (for hide signal)."""
        npt = NormalizedPoint(x=-1.0, y=-1.0)
        assert npt.x == -1.0
        assert npt.y == -1.0

    def test_immutable(self) -> None:
        """Test NormalizedPoint is immutable."""
        npt = NormalizedPoint(x=0.5, y=0.5)
        with pytest.raises(AttributeError):
            npt.x = 0.7


class TestScreen:
    """Test Screen class.

    Example:
        pytest tests/unit/test_types.py::TestScreen
    """

    def test_creation(self) -> None:
        """Test Screen creation."""
        screen = Screen(width=1920, height=1080)
        assert screen.width == 1920
        assert screen.height == 1080

    def test_contains(self) -> None:
        """Test Screen.position_contains() method."""
        screen = Screen(width=1920, height=1080)
        assert screen.position_contains(Position(x=960, y=540)) is True
        assert screen.position_contains(Position(x=2000, y=540)) is False

    def test_normalize(self) -> None:
        """Test pixel to normalized coordinate conversion."""
        screen = Screen(width=1920, height=1080)

        # Center of screen
        pos = Position(x=960, y=540)
        npt = screen.coordinates_normalize(pos)
        assert npt.x == 0.5
        assert npt.y == 0.5

        # Top-left corner
        pos = Position(x=0, y=0)
        npt = screen.coordinates_normalize(pos)
        assert npt.x == 0.0
        assert npt.y == 0.0

        # Bottom-right corner
        pos = Position(x=1920, y=1080)
        npt = screen.coordinates_normalize(pos)
        assert npt.x == 1.0
        assert npt.y == 1.0

    def test_normalize_clamps_out_of_bounds(self) -> None:
        """Test normalize clamps coordinates to valid bounds before conversion."""
        screen = Screen(width=1920, height=1080)

        belowZero = Position(x=-10, y=-5)
        belowZeroNpt = screen.coordinates_normalize(belowZero)
        assert belowZeroNpt.x == 0.0
        assert belowZeroNpt.y == 0.0

        aboveBounds = Position(x=2500, y=1200)
        aboveBoundsNpt = screen.coordinates_normalize(aboveBounds)
        assert aboveBoundsNpt.x == 1.0
        assert aboveBoundsNpt.y == 1.0

    def test_denormalize(self) -> None:
        """Test normalized to pixel coordinate conversion."""
        screen = Screen(width=1920, height=1080)

        # Center
        npt = NormalizedPoint(x=0.5, y=0.5)
        pos = screen.coordinates_denormalize(npt)
        assert pos.x == 960
        assert pos.y == 540

        # Top-left
        npt = NormalizedPoint(x=0.0, y=0.0)
        pos = screen.coordinates_denormalize(npt)
        assert pos.x == 0
        assert pos.y == 0

        # Bottom-right
        npt = NormalizedPoint(x=1.0, y=1.0)
        pos = screen.coordinates_denormalize(npt)
        assert pos.x == 1920
        assert pos.y == 1080

    def test_round_trip(self) -> None:
        """Test normalize → denormalize round trip."""
        screen = Screen(width=1920, height=1080)

        original = Position(x=640, y=480)
        normalized = screen.coordinates_normalize(original)
        result = screen.coordinates_denormalize(normalized)

        assert result.x == original.x
        assert result.y == original.y

    def test_different_resolutions(self) -> None:
        """Test coordinate transformation between different screen sizes."""
        serverScreen = Screen(width=2560, height=1440)
        clientScreen = Screen(width=1920, height=1080)

        # Server center position
        serverPos = Position(x=1280, y=720)

        # Normalize on server
        normalized = serverScreen.coordinates_normalize(serverPos)
        assert normalized.x == 0.5
        assert normalized.y == 0.5

        # Denormalize on client
        clientPos = clientScreen.coordinates_denormalize(normalized)
        assert clientPos.x == 960  # Center of 1920
        assert clientPos.y == 540  # Center of 1080
