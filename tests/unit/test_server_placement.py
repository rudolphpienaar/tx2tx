"""Unit tests for the pure geometry of context transitions."""

from __future__ import annotations

import pytest

from tx2tx.common.types import PointerDelta, Position, Screen, ScreenContext
from tx2tx.server.placement import (
    RemotePoint,
    RemoteStep,
    parkingPosition_get,
    remoteEntryPoint_get,
    remotePoint_normalize,
    remotePoint_step,
    revertEntryPosition_get,
)

SERVER: Screen = Screen(width=3840, height=2160)
CLIENT: Screen = Screen(width=1280, height=800)


class TestRemoteEntryPoint:
    """Where the virtual pointer appears on the client.

    Example:
        pytest tests/unit/test_server_placement.py::TestRemoteEntryPoint
    """

    @pytest.mark.parametrize(
        ("context", "position", "expected"),
        [
            (ScreenContext.WEST, Position(x=0, y=1080), RemotePoint(x=1279, y=400)),
            (ScreenContext.EAST, Position(x=3839, y=1080), RemotePoint(x=0, y=400)),
            (ScreenContext.NORTH, Position(x=1920, y=0), RemotePoint(x=640, y=799)),
            (ScreenContext.SOUTH, Position(x=1920, y=2159), RemotePoint(x=640, y=0)),
        ],
    )
    def test_edgeCrossing_entersOnFacingEdge(
        self, context: ScreenContext, position: Position, expected: RemotePoint
    ) -> None:
        """The pointer enters on the client's edge that faces the server."""
        assert remoteEntryPoint_get(context, position, SERVER, CLIENT) == expected

    def test_centerEntry_startsAtClientCentre(self) -> None:
        """A hotkey jump starts at the centre of the client's screen."""
        point: RemotePoint = remoteEntryPoint_get(
            ScreenContext.EAST, Position(x=5, y=5), SERVER, CLIENT, centerEntry=True
        )
        assert point == RemotePoint(x=640, y=400)

    def test_bottomOfServer_staysInsideClient(self) -> None:
        """The last server row maps inside the client's screen."""
        point: RemotePoint = remoteEntryPoint_get(
            ScreenContext.WEST, Position(x=0, y=2159), SERVER, CLIENT
        )
        assert point == RemotePoint(x=1279, y=799)


class TestRemotePointStep:
    """Moving the virtual pointer and measuring the push back out.

    Example:
        pytest tests/unit/test_server_placement.py::TestRemotePointStep
    """

    def test_movementInsideScreen_hasNoOvershoot(self) -> None:
        """Ordinary movement just moves the pointer."""
        step: RemoteStep = remotePoint_step(
            ScreenContext.WEST, RemotePoint(x=600, y=300), PointerDelta(dx=-25, dy=7), CLIENT
        )
        assert step == RemoteStep(point=RemotePoint(x=575, y=307), overshoot=0)

    @pytest.mark.parametrize(
        ("context", "start", "delta"),
        [
            (ScreenContext.WEST, RemotePoint(x=1279, y=300), PointerDelta(dx=9, dy=0)),
            (ScreenContext.EAST, RemotePoint(x=0, y=300), PointerDelta(dx=-9, dy=0)),
            (ScreenContext.NORTH, RemotePoint(x=600, y=799), PointerDelta(dx=0, dy=9)),
            (ScreenContext.SOUTH, RemotePoint(x=600, y=0), PointerDelta(dx=0, dy=-9)),
        ],
    )
    def test_pushPastReturnEdge_isOvershoot(
        self, context: ScreenContext, start: RemotePoint, delta: PointerDelta
    ) -> None:
        """Movement past the edge facing the server is counted, not applied."""
        step: RemoteStep = remotePoint_step(context, start, delta, CLIENT)
        assert step == RemoteStep(point=start, overshoot=9)

    def test_pushPastFarEdge_isClampedWithoutOvershoot(self) -> None:
        """The far edge is a wall, not a way back."""
        step: RemoteStep = remotePoint_step(
            ScreenContext.WEST, RemotePoint(x=3, y=300), PointerDelta(dx=-50, dy=0), CLIENT
        )
        assert step == RemoteStep(point=RemotePoint(x=0, y=300), overshoot=0)


class TestRemotePointNormalize:
    """The wire form of the virtual pointer.

    Example:
        pytest tests/unit/test_server_placement.py::TestRemotePointNormalize
    """

    def test_everyPixel_roundTripsThroughClientDenormalize(self) -> None:
        """Each client pixel comes back as itself, corners included."""
        for x in range(CLIENT.width):
            normalized = remotePoint_normalize(RemotePoint(x=x, y=x % CLIENT.height), CLIENT)
            assert CLIENT.coordinates_denormalize(normalized) == Position(x=x, y=x % CLIENT.height)


class TestLocalPositions:
    """Where the local pointer waits and reappears.

    Example:
        pytest tests/unit/test_server_placement.py::TestLocalPositions
    """

    def test_parking_isScreenCentre(self) -> None:
        """The hidden pointer waits at the centre of the server's screen."""
        assert parkingPosition_get(SERVER) == Position(x=1920, y=1080)

    @pytest.mark.parametrize(
        ("context", "point", "expected"),
        [
            (ScreenContext.WEST, RemotePoint(x=1279, y=400), Position(x=30, y=1080)),
            (ScreenContext.EAST, RemotePoint(x=0, y=400), Position(x=3810, y=1080)),
            (ScreenContext.NORTH, RemotePoint(x=640, y=799), Position(x=1920, y=30)),
            (ScreenContext.SOUTH, RemotePoint(x=640, y=0), Position(x=1920, y=2130)),
        ],
    )
    def test_revertEntry_isInsideTheEdgeLeftThrough(
        self, context: ScreenContext, point: RemotePoint, expected: Position
    ) -> None:
        """The pointer comes back 30 px inside the edge it left through."""
        assert revertEntryPosition_get(context, point, CLIENT, SERVER) == expected
