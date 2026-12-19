"""Pure geometry of context transitions.

Everything here answers a "where" or "whether" question about the pointer
and the server's screen without touching a display, a socket or the clock,
so the transition rules can be tested with plain values.

Key components:
    - contextFromDirection_get: which context lies beyond a screen edge.
    - parkingPosition_get: where the local pointer waits while a client has
      control.
    - revertEntryPosition_get: where the local pointer reappears on return.
    - returnBoundary_check: whether the pointer is at the edge that leads back.
    - returnTriggered_check: whether a return to the local desktop is due.
    - pointerNearEdge_check: whether the pointer is close to any edge.

Typical usage:
    target = contextFromDirection_get(transition.direction)
    parking = parkingPosition_get(target, position, screen, centerParking=False)

Dependencies:
    ``tx2tx.common.types`` only. Positions are pixels with the origin at the
    top-left of the server's screen; velocities are pixels per second.
"""

from __future__ import annotations

from tx2tx.common.types import Direction, Position, Screen, ScreenContext

PARKING_OFFSET_PX: int = 30
REVERT_ENTRY_OFFSET_PX: int = 30
REMOTE_RETURN_GUARD_SECONDS: float = 0.6
RETURN_VELOCITY_FACTOR: float = 0.5
NEAR_EDGE_PX: int = 5

_CONTEXT_BY_DIRECTION: dict[Direction, ScreenContext] = {
    Direction.LEFT: ScreenContext.WEST,
    Direction.RIGHT: ScreenContext.EAST,
    Direction.TOP: ScreenContext.NORTH,
    Direction.BOTTOM: ScreenContext.SOUTH,
}


def contextFromDirection_get(direction: Direction) -> ScreenContext | None:
    """Name the context that lies beyond one edge of the server's screen.

    Args:
        direction: Edge the pointer crossed.

    Returns:
        The remote context on that side, or None for a direction with no
        context.

    Example:
        >>> contextFromDirection_get(Direction.LEFT)
        <ScreenContext.WEST: 'west'>
    """
    return _CONTEXT_BY_DIRECTION.get(direction)


def parkingPosition_get(
    targetContext: ScreenContext,
    position: Position,
    screenGeometry: Screen,
    centerParking: bool = False,
) -> Position:
    """Choose where the local pointer is parked on entering a remote context.

    After an edge crossing the pointer is parked just inside the opposite
    edge, so that moving back the way it came reaches the return boundary
    last. A hotkey jump has no crossing to mirror and parks at the centre.

    Args:
        targetContext: Remote context being entered.
        position: Pointer position at the moment of the transition.
        screenGeometry: Size of the server's screen.
        centerParking: Park at the centre of the screen regardless of context.

    Returns:
        The parking position, in pixels.

    Example:
        >>> screen = Screen(width=1920, height=1080)
        >>> parkingPosition_get(ScreenContext.WEST, Position(x=0, y=400), screen)
        Position(x=1890, y=400)
        >>> parkingPosition_get(ScreenContext.EAST, Position(x=9, y=9), screen, centerParking=True)
        Position(x=960, y=540)
    """
    if centerParking:
        return Position(x=screenGeometry.width // 2, y=screenGeometry.height // 2)
    if targetContext == ScreenContext.WEST:
        return Position(x=screenGeometry.width - PARKING_OFFSET_PX, y=position.y)
    if targetContext == ScreenContext.EAST:
        return Position(x=PARKING_OFFSET_PX, y=position.y)
    if targetContext == ScreenContext.NORTH:
        return Position(x=position.x, y=screenGeometry.height - PARKING_OFFSET_PX)
    return Position(x=position.x, y=PARKING_OFFSET_PX)


def revertEntryPosition_get(
    previousContext: ScreenContext,
    currentPosition: Position,
    screenGeometry: Screen,
) -> Position:
    """Choose where the local pointer reappears on returning to ``CENTER``.

    The pointer comes back just inside the edge it originally left through.

    Args:
        previousContext: Remote context being left.
        currentPosition: Pointer position at the moment of the return.
        screenGeometry: Size of the server's screen.

    Returns:
        The re-entry position, in pixels.

    Example:
        >>> screen = Screen(width=3840, height=2160)
        >>> revertEntryPosition_get(ScreenContext.EAST, Position(x=100, y=777), screen)
        Position(x=3810, y=777)
    """
    if previousContext == ScreenContext.WEST:
        return Position(x=REVERT_ENTRY_OFFSET_PX, y=currentPosition.y)
    if previousContext == ScreenContext.EAST:
        return Position(x=screenGeometry.width - REVERT_ENTRY_OFFSET_PX, y=currentPosition.y)
    if previousContext == ScreenContext.NORTH:
        return Position(x=currentPosition.x, y=REVERT_ENTRY_OFFSET_PX)
    return Position(x=currentPosition.x, y=screenGeometry.height - REVERT_ENTRY_OFFSET_PX)


def returnBoundary_check(
    context: ScreenContext,
    position: Position,
    screenGeometry: Screen,
) -> bool:
    """Report whether the pointer is at the edge that leads back to ``CENTER``.

    Args:
        context: Current remote context.
        position: Pointer position, in pixels.
        screenGeometry: Size of the server's screen.

    Returns:
        True if the pointer touches the edge opposite the one the context was
        entered through. Always False in ``CENTER``.

    Example:
        >>> screen = Screen(width=1920, height=1080)
        >>> returnBoundary_check(ScreenContext.WEST, Position(x=1919, y=5), screen)
        True
        >>> returnBoundary_check(ScreenContext.WEST, Position(x=0, y=5), screen)
        False
    """
    if context == ScreenContext.WEST:
        return position.x >= screenGeometry.width - 1
    if context == ScreenContext.EAST:
        return position.x <= 0
    if context == ScreenContext.NORTH:
        return position.y >= screenGeometry.height - 1
    if context == ScreenContext.SOUTH:
        return position.y <= 0
    return False


def returnTriggered_check(
    context: ScreenContext,
    position: Position,
    screenGeometry: Screen,
    velocity: float,
    velocityThreshold: float,
    remoteSwitchAgeSeconds: float,
) -> bool:
    """Decide whether the server should return from a remote context now.

    A return needs three things: the context has been active long enough that
    this is not the tail of the entering motion, the pointer is at the return
    boundary, and it is moving at no less than half the entry threshold.

    Args:
        context: Current remote context.
        position: Pointer position, in pixels.
        screenGeometry: Size of the server's screen.
        velocity: Pointer speed, in pixels per second.
        velocityThreshold: Configured speed needed to cross an edge, in pixels
            per second.
        remoteSwitchAgeSeconds: Time since the remote context was entered.

    Returns:
        True if all three conditions hold.

    Example:
        >>> screen = Screen(width=3840, height=2160)
        >>> edge = Position(x=0, y=1000)
        >>> returnTriggered_check(ScreenContext.EAST, edge, screen, 2000.0, 50.0, 2.0)
        True
        >>> returnTriggered_check(ScreenContext.EAST, edge, screen, 2000.0, 50.0, 0.1)
        False
    """
    if remoteSwitchAgeSeconds < REMOTE_RETURN_GUARD_SECONDS:
        return False
    if not returnBoundary_check(context, position, screenGeometry):
        return False
    return velocity >= (velocityThreshold * RETURN_VELOCITY_FACTOR)


def pointerNearEdge_check(position: Position, screenGeometry: Screen) -> bool:
    """Report whether the pointer is within a few pixels of any screen edge.

    Args:
        position: Pointer position, in pixels.
        screenGeometry: Size of the server's screen.

    Returns:
        True if the pointer is within ``NEAR_EDGE_PX`` pixels of an edge.

    Example:
        >>> screen = Screen(width=1920, height=1080)
        >>> pointerNearEdge_check(Position(x=3, y=500), screen)
        True
        >>> pointerNearEdge_check(Position(x=900, y=500), screen)
        False
    """
    nearHorizontalEdge: bool = (
        position.x >= screenGeometry.width - NEAR_EDGE_PX or position.x <= NEAR_EDGE_PX - 1
    )
    nearVerticalEdge: bool = (
        position.y >= screenGeometry.height - NEAR_EDGE_PX or position.y <= NEAR_EDGE_PX - 1
    )
    return nearHorizontalEdge or nearVerticalEdge
