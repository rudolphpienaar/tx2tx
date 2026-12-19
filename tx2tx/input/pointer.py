"""Track the pointer and decide when it has deliberately reached a screen edge.

The server polls the pointer through its display backend. This module keeps a
short history of those samples for a velocity estimate, and turns sustained
contact with an edge into a screen transition. Contact must be confirmed by
consecutive samples and held for a dwell time, so a single jumped coordinate or
a brush against the edge does not switch screens.

Key components:
    - PositionSample: one pointer position with the time it was read.
    - PointerTracker: polls the pointer, estimates velocity, detects boundaries.

Typical usage:
    tracker = PointerTracker(displayManager=backend)
    position = tracker.position_query()
    transition = tracker.boundary_detect(position, backend.screenGeometry_get())
    if transition is not None:
        ...  # hand control to the screen beyond transition.direction

Dependencies:
    tx2tx.common.settings for the history size, confirmation count and dwell
    time; the edge depth comes from ``server.edge_threshold`` in the config;
    tx2tx.input.backend for the display protocol. Positions are in pixels,
    times in seconds since the epoch, velocities in pixels per second.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass

from tx2tx.common.settings import settings
from tx2tx.common.types import Direction, Position, Screen, ScreenTransition
from tx2tx.input.backend import DisplayBackend

logger = logging.getLogger(__name__)

# The shallowest edge: the outermost row or column of pixels.
MIN_EDGE_THRESHOLD_PIXELS: int = 1


@dataclass(frozen=True)
class PositionSample:
    """One pointer position with the time it was read.

    Attributes:
        position: Where the pointer was, in pixels.
        timestamp: When it was read, in seconds since the epoch.

    Example:
        >>> PositionSample(position=Position(x=10, y=20), timestamp=100.0)
        PositionSample(position=Position(x=10, y=20), timestamp=100.0)
    """

    position: Position
    timestamp: float


class PointerTracker:
    """Polls the pointer and detects deliberate contact with a screen edge.

    Example:
        >>> from unittest.mock import Mock
        >>> display = Mock()
        >>> display.pointerPosition_get.return_value = Position(x=0, y=500)
        >>> tracker = PointerTracker(displayManager=display)
        >>> tracker.position_query()
        Position(x=0, y=500)
        >>> tracker.positionLast_get()
        Position(x=0, y=500)
    """

    def __init__(
        self,
        displayManager: DisplayBackend,
        edgeThreshold: int = MIN_EDGE_THRESHOLD_PIXELS,
    ) -> None:
        """Start tracking with an empty history and no edge contact.

        Args:
            displayManager: Backend the pointer position is read from.
            edgeThreshold: How many pixels in from each side of the screen
                count as its edge. One, the least, means only the outermost
                row or column; a smaller value is taken as one.
        """
        self._displayManager: DisplayBackend = displayManager
        self._edgeThreshold: int = max(edgeThreshold, MIN_EDGE_THRESHOLD_PIXELS)
        self._lastPosition: Position | None = None
        self._positionHistory: deque[PositionSample] = deque(maxlen=settings.POSITION_HISTORY_SIZE)
        self._edgeContactDirection: Direction | None = None
        self._edgeContactStartedAt: float = 0.0
        self._edgeContactSamples: int = 0

    def position_query(self) -> Position:
        """Read the pointer position from the backend and record it.

        Returns:
            The current pointer position in pixels.

        Example:
            >>> from unittest.mock import Mock
            >>> display = Mock()
            >>> display.pointerPosition_get.return_value = Position(x=30, y=40)
            >>> PointerTracker(displayManager=display).position_query()
            Position(x=30, y=40)
        """
        position: Position = self._displayManager.pointerPosition_get()
        self._lastPosition = position
        self._positionHistory.append(PositionSample(position=position, timestamp=time.time()))
        return position

    def velocity_calculate(self) -> float:
        """Estimate pointer speed from the oldest and newest recorded samples.

        Distance is measured as the sum of the horizontal and vertical
        displacements, not along the diagonal.

        Returns:
            Speed in pixels per second. Zero if fewer than
            ``settings.MIN_SAMPLES_FOR_VELOCITY`` samples are recorded or no
            time separates the oldest and newest.

        Example:
            >>> from unittest.mock import Mock
            >>> PointerTracker(displayManager=Mock()).velocity_calculate()
            0.0
        """
        if len(self._positionHistory) < settings.MIN_SAMPLES_FOR_VELOCITY:
            return 0.0

        oldest: PositionSample = self._positionHistory[0]
        newest: PositionSample = self._positionHistory[-1]
        timeDelta: float = newest.timestamp - oldest.timestamp
        if timeDelta <= 0:
            return 0.0

        distance: int = abs(newest.position.x - oldest.position.x) + abs(
            newest.position.y - oldest.position.y
        )
        return distance / timeDelta

    def boundary_detect(self, position: Position, geometry: Screen) -> ScreenTransition | None:
        """Decide whether the pointer has deliberately reached a screen edge.

        Call this once per poll. A transition is reported only after the
        pointer has been at the same edge for
        ``settings.EDGE_CONFIRMATION_SAMPLES`` consecutive calls and for
        ``settings.EDGE_DWELL_SECONDS``. Leaving the edge, or moving to another
        one, starts the count again.

        Args:
            position: Current pointer position in pixels.
            geometry: Size of the screen the pointer is on.

        Returns:
            The transition once contact is confirmed and has dwelt long enough,
            otherwise None. Reporting a transition clears the contact, so the
            next one must be earned afresh.

        Example:
            >>> from unittest.mock import Mock
            >>> tracker = PointerTracker(displayManager=Mock())
            >>> screen = Screen(width=1920, height=1080)
            >>> tracker.boundary_detect(Position(x=960, y=540), screen) is None
            True
            >>> tracker.boundary_detect(Position(x=0, y=540), screen) is None
            True
        """
        direction: Direction | None = self.boundaryDirectionFromPosition_get(
            position, geometry, self._edgeThreshold
        )
        if direction is None:
            self._edgeContact_reset()
            return None

        self._edgeContact_update(direction)
        if not self._edgeContactConfirmed_check():
            logger.debug(
                "Boundary %s seen but awaiting confirmation (%s/%s)",
                direction.value,
                self._edgeContactSamples,
                settings.EDGE_CONFIRMATION_SAMPLES,
            )
            return None
        if not self._edgeContactDwellElapsed_check():
            logger.debug(
                "Boundary %s confirmed but awaiting dwell %.3fs/%.3fs",
                direction.value,
                self._edgeContactElapsed_measure(),
                settings.EDGE_DWELL_SECONDS,
            )
            return None
        transition: ScreenTransition = ScreenTransition(direction=direction, position=position)
        self._edgeContact_reset()
        return transition

    def _edgeContact_update(self, direction: Direction) -> None:
        """Count one more sample at an edge, restarting if the edge changed.

        Args:
            direction: Edge the pointer is at now.
        """
        now: float = time.time()
        if self._edgeContactDirection != direction:
            self._edgeContactDirection = direction
            self._edgeContactStartedAt = now
            self._edgeContactSamples = 1
            return
        self._edgeContactSamples += 1

    def _edgeContactConfirmed_check(self) -> bool:
        """Report whether enough consecutive samples have been at the edge.

        Returns:
            True once ``settings.EDGE_CONFIRMATION_SAMPLES`` is reached.
        """
        return self._edgeContactSamples >= settings.EDGE_CONFIRMATION_SAMPLES

    def _edgeContactElapsed_measure(self) -> float:
        """Measure how long the current edge contact has lasted.

        Returns:
            Seconds since contact began, or zero if there is no contact.
        """
        if self._edgeContactStartedAt <= 0.0:
            return 0.0
        return time.time() - self._edgeContactStartedAt

    def _edgeContactDwellElapsed_check(self) -> bool:
        """Report whether the edge contact has lasted the required dwell time.

        Returns:
            True once contact has lasted ``settings.EDGE_DWELL_SECONDS``.
        """
        return self._edgeContactElapsed_measure() >= settings.EDGE_DWELL_SECONDS

    def _edgeContact_reset(self) -> None:
        """Forget the current edge contact."""
        self._edgeContactDirection = None
        self._edgeContactStartedAt = 0.0
        self._edgeContactSamples = 0

    @staticmethod
    def boundaryDirectionFromPosition_get(
        position: Position, geometry: Screen, edgeThreshold: int = MIN_EDGE_THRESHOLD_PIXELS
    ) -> Direction | None:
        """Name the screen edge a position lies on, if any.

        The outermost ``edgeThreshold`` rows or columns of pixels count as an
        edge. Left and right are tested before top and bottom, so a corner
        reports its horizontal edge.

        Args:
            position: Pointer position in pixels.
            geometry: Size of the screen the pointer is on.
            edgeThreshold: Depth of the edge in pixels, at least one.

        Returns:
            The edge the position is on or beyond, or None if it is inside
            the screen.

        Example:
            >>> screen = Screen(width=1920, height=1080)
            >>> PointerTracker.boundaryDirectionFromPosition_get(Position(x=1919, y=0), screen)
            <Direction.RIGHT: 'right'>
            >>> PointerTracker.boundaryDirectionFromPosition_get(Position(x=5, y=5), screen) is None
            True
            >>> PointerTracker.boundaryDirectionFromPosition_get(Position(x=5, y=5), screen, 6)
            <Direction.LEFT: 'left'>
        """
        if position.x < edgeThreshold:
            return Direction.LEFT
        if position.x >= geometry.width - edgeThreshold:
            return Direction.RIGHT
        if position.y < edgeThreshold:
            return Direction.TOP
        if position.y >= geometry.height - edgeThreshold:
            return Direction.BOTTOM
        return None

    def tracking_reset(self) -> None:
        """Discard the position history, last position and any edge contact.

        Example:
            >>> from unittest.mock import Mock
            >>> display = Mock()
            >>> display.pointerPosition_get.return_value = Position(x=30, y=40)
            >>> tracker = PointerTracker(displayManager=display)
            >>> _ = tracker.position_query()
            >>> tracker.tracking_reset()
            >>> tracker.positionLast_get() is None
            True
        """
        self._positionHistory.clear()
        self._lastPosition = None
        self._edgeContact_reset()

    def positionLast_get(self) -> Position | None:
        """Return the position most recently read by ``position_query``.

        Returns:
            The last position, or None if none has been read since
            construction or the last reset.

        Example:
            >>> from unittest.mock import Mock
            >>> PointerTracker(displayManager=Mock()).positionLast_get() is None
            True
        """
        return self._lastPosition
