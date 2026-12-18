"""Backend-neutral pointer tracking and boundary detection."""

from __future__ import annotations

import logging
import time
from collections import deque

from tx2tx.common.settings import settings
from tx2tx.common.types import Direction, Position, Screen, ScreenTransition
from tx2tx.input.backend import DisplayBackend

logger = logging.getLogger(__name__)


class PointerTracker:
    """Tracks pointer position and detects screen boundary crossings."""

    def __init__(
        self,
        displayManager: DisplayBackend,
        edgeThreshold: int = 0,
        velocityThreshold: float | None = None,
    ) -> None:
        self._displayManager: DisplayBackend = displayManager
        self._edgeThreshold: int = edgeThreshold
        self._velocityThreshold: float = (
            velocityThreshold
            if velocityThreshold is not None
            else settings.DEFAULT_VELOCITY_THRESHOLD
        )
        self._lastPosition: Position | None = None
        self._positionHistory: deque[tuple[Position, float]] = deque(
            maxlen=settings.POSITION_HISTORY_SIZE
        )
        self._edgeContactDirection: Direction | None = None
        self._edgeContactStartedAt: float = 0.0
        self._edgeContactSamples: int = 0

    def position_query(self) -> Position:
        position = self._displayManager.pointerPosition_get()
        self._lastPosition = position
        self._positionHistory.append((position, time.time()))
        return position

    def velocity_calculate(self) -> float:
        if len(self._positionHistory) < settings.MIN_SAMPLES_FOR_VELOCITY:
            return 0.0

        oldestPos, oldestTime = self._positionHistory[0]
        newestPos, newestTime = self._positionHistory[-1]
        timeDelta = newestTime - oldestTime
        if timeDelta <= 0:
            return 0.0

        distance = abs(newestPos.x - oldestPos.x) + abs(newestPos.y - oldestPos.y)
        return distance / timeDelta

    def boundary_detect(self, position: Position, geometry: Screen) -> ScreenTransition | None:
        direction: Direction | None = self.boundaryDirectionFromPosition_get(position, geometry)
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
                self._edgeContactElapsed_seconds(),
                settings.EDGE_DWELL_SECONDS,
            )
            return None
        transition: ScreenTransition = ScreenTransition(direction=direction, position=position)
        self._edgeContact_reset()
        return transition

    def _edgeContact_update(self, direction: Direction) -> None:
        now: float = time.time()
        if self._edgeContactDirection != direction:
            self._edgeContactDirection = direction
            self._edgeContactStartedAt = now
            self._edgeContactSamples = 1
            return
        self._edgeContactSamples += 1

    def _edgeContactConfirmed_check(self) -> bool:
        return self._edgeContactSamples >= settings.EDGE_CONFIRMATION_SAMPLES

    def _edgeContactElapsed_seconds(self) -> float:
        if self._edgeContactStartedAt <= 0.0:
            return 0.0
        return time.time() - self._edgeContactStartedAt

    def _edgeContactDwellElapsed_check(self) -> bool:
        return self._edgeContactElapsed_seconds() >= settings.EDGE_DWELL_SECONDS

    def _edgeContact_reset(self) -> None:
        self._edgeContactDirection = None
        self._edgeContactStartedAt = 0.0
        self._edgeContactSamples = 0

    @staticmethod
    def boundaryDirectionFromPosition_get(position: Position, geometry: Screen) -> Direction | None:
        if position.x <= 0:
            return Direction.LEFT
        if position.x >= geometry.width - 1:
            return Direction.RIGHT
        if position.y <= 0:
            return Direction.TOP
        if position.y >= geometry.height - 1:
            return Direction.BOTTOM
        return None

    def tracking_reset(self) -> None:
        self._positionHistory.clear()
        self._lastPosition = None
        self._edgeContact_reset()

    def positionLast_get(self) -> Position | None:
        return self._lastPosition
