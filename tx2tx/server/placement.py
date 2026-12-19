"""Pure geometry of context transitions.

While a client has control the server keeps a virtual pointer in that
client's own pixel space and moves it by the motion of the local mouse.
Everything here answers a "where" or "whether" question about that pointer
and the two screens without touching a display, a socket or the clock, so
the transition rules can be tested with plain values.

Key components:
    - RemotePoint: the virtual pointer, in the client's pixels.
    - RemoteStep: where one movement leaves the virtual pointer, and how far
      it pushed past the edge that leads back.
    - contextFromDirection_get: which context lies beyond a screen edge.
    - remoteEntryPoint_get: where the virtual pointer appears on the client.
    - remotePoint_step: apply one movement to the virtual pointer.
    - remotePoint_normalize: the virtual pointer as fractions of the client's
      screen, for the wire.
    - revertEntryPosition_get: where the local pointer reappears on return.
    - parkingPosition_get: where the hidden local pointer waits.
    - pointerNearEdge_check: whether the pointer is close to any edge.

Typical usage:
    point = remoteEntryPoint_get(context, position, serverScreen, clientScreen)
    step = remotePoint_step(context, point, delta, clientScreen)
    if step.overshoot > 0:
        ...

Dependencies:
    ``tx2tx.common.types`` only. Positions are pixels with the origin at the
    top-left of the screen they belong to.
"""

from __future__ import annotations

from dataclasses import dataclass

from tx2tx.common.types import (
    Direction,
    NormalizedPoint,
    PointerDelta,
    Position,
    Screen,
    ScreenContext,
)

REVERT_ENTRY_OFFSET_PX: int = 30
REMOTE_RETURN_GUARD_SECONDS: float = 0.6
RETURN_PUSH_PX: int = 24
NEAR_EDGE_PX: int = 5
# Half a pixel keeps a normalized coordinate inside its pixel when the client
# multiplies it back by its screen size and truncates.
PIXEL_CENTER: float = 0.5

_CONTEXT_BY_DIRECTION: dict[Direction, ScreenContext] = {
    Direction.LEFT: ScreenContext.WEST,
    Direction.RIGHT: ScreenContext.EAST,
    Direction.TOP: ScreenContext.NORTH,
    Direction.BOTTOM: ScreenContext.SOUTH,
}


@dataclass(frozen=True)
class RemotePoint:
    """The virtual pointer on a client's screen.

    Attributes:
        x: Pixels from the left edge of the client's screen.
        y: Pixels from the top edge of the client's screen.

    Example:
        >>> RemotePoint(x=1279, y=400).x
        1279
    """

    x: int
    y: int


@dataclass(frozen=True)
class RemoteStep:
    """Result of applying one movement to the virtual pointer.

    Attributes:
        point: Where the virtual pointer is afterwards, inside the client's
            screen.
        overshoot: How many pixels of the movement went past the edge that
            leads back to the server's screen; 0 if none did.

    Example:
        >>> RemoteStep(point=RemotePoint(x=0, y=5), overshoot=3).overshoot
        3
    """

    point: RemotePoint
    overshoot: int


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


def _coordinate_scale(value: int, fromSize: int, toSize: int) -> int:
    """Map a coordinate from one screen dimension onto another.

    Args:
        value: Coordinate in pixels along the source dimension.
        fromSize: Size of the source dimension in pixels.
        toSize: Size of the target dimension in pixels.

    Returns:
        The proportional coordinate, clamped to ``0`` .. ``toSize - 1``.
    """
    scaled: int = value * toSize // max(fromSize, 1)
    return max(0, min(scaled, toSize - 1))


def remoteEntryPoint_get(
    targetContext: ScreenContext,
    position: Position,
    serverScreen: Screen,
    clientScreen: Screen,
    centerEntry: bool = False,
) -> RemotePoint:
    """Choose where the virtual pointer appears on the client's screen.

    After an edge crossing it appears on the client's edge that faces the
    server, at the proportional height (or width) of the crossing. A hotkey
    jump has no crossing and starts at the centre.

    Args:
        targetContext: Remote context being entered.
        position: Local pointer position at the moment of the transition.
        serverScreen: Size of the server's screen.
        clientScreen: Size of the client's screen.
        centerEntry: Start at the centre of the client's screen regardless
            of context.

    Returns:
        The starting point, in the client's pixels.

    Example:
        >>> server = Screen(width=1920, height=1080)
        >>> client = Screen(width=1280, height=800)
        >>> remoteEntryPoint_get(ScreenContext.WEST, Position(x=0, y=540), server, client)
        RemotePoint(x=1279, y=400)
        >>> remoteEntryPoint_get(ScreenContext.EAST, Position(x=9, y=9), server, client, True)
        RemotePoint(x=640, y=400)
    """
    if centerEntry:
        return RemotePoint(x=clientScreen.width // 2, y=clientScreen.height // 2)
    scaledX: int = _coordinate_scale(position.x, serverScreen.width, clientScreen.width)
    scaledY: int = _coordinate_scale(position.y, serverScreen.height, clientScreen.height)
    if targetContext == ScreenContext.WEST:
        return RemotePoint(x=clientScreen.width - 1, y=scaledY)
    if targetContext == ScreenContext.EAST:
        return RemotePoint(x=0, y=scaledY)
    if targetContext == ScreenContext.NORTH:
        return RemotePoint(x=scaledX, y=clientScreen.height - 1)
    return RemotePoint(x=scaledX, y=0)


def remotePoint_step(
    context: ScreenContext,
    point: RemotePoint,
    delta: PointerDelta,
    clientScreen: Screen,
) -> RemoteStep:
    """Move the virtual pointer and measure any push toward the way back.

    The pointer is kept inside the client's screen. Movement that would have
    carried it past the edge facing the server is reported as overshoot; the
    caller decides when enough of it means "return".

    Args:
        context: Current remote context, which fixes the edge that leads back.
        point: Virtual pointer before the movement.
        delta: Movement of the local mouse.
        clientScreen: Size of the client's screen.

    Returns:
        The clamped point and the overshoot past the return edge.

    Example:
        >>> client = Screen(width=1280, height=800)
        >>> remotePoint_step(
        ...     ScreenContext.WEST, RemotePoint(x=1275, y=10), PointerDelta(dx=10, dy=0), client
        ... )
        RemoteStep(point=RemotePoint(x=1279, y=10), overshoot=6)
        >>> remotePoint_step(
        ...     ScreenContext.WEST, RemotePoint(x=5, y=10), PointerDelta(dx=-10, dy=0), client
        ... ).overshoot
        0
    """
    rawX: int = point.x + delta.dx
    rawY: int = point.y + delta.dy
    maxX: int = clientScreen.width - 1
    maxY: int = clientScreen.height - 1

    overshoot: int = 0
    if context == ScreenContext.WEST:
        overshoot = rawX - maxX
    elif context == ScreenContext.EAST:
        overshoot = -rawX
    elif context == ScreenContext.NORTH:
        overshoot = rawY - maxY
    elif context == ScreenContext.SOUTH:
        overshoot = -rawY

    return RemoteStep(
        point=RemotePoint(x=max(0, min(rawX, maxX)), y=max(0, min(rawY, maxY))),
        overshoot=max(0, overshoot),
    )


def remotePoint_normalize(point: RemotePoint, clientScreen: Screen) -> NormalizedPoint:
    """Express the virtual pointer as fractions of the client's screen.

    This is what travels on the wire. The client multiplies by its own
    screen size and truncates, so the fraction is taken at the centre of the
    pixel to come back as exactly the same pixel.

    Args:
        point: Virtual pointer, in the client's pixels.
        clientScreen: Size of the client's screen.

    Returns:
        The point as fractions in the range 0.0 to 1.0.

    Example:
        >>> client = Screen(width=1280, height=800)
        >>> normalized = remotePoint_normalize(RemotePoint(x=1279, y=0), client)
        >>> client.coordinates_denormalize(normalized)
        Position(x=1279, y=0)
    """
    return NormalizedPoint(
        x=(point.x + PIXEL_CENTER) / clientScreen.width,
        y=(point.y + PIXEL_CENTER) / clientScreen.height,
    )


def parkingPosition_get(serverScreen: Screen) -> Position:
    """Choose where the hidden local pointer waits while a client has control.

    The centre of the screen is as far from every edge as it can be, which
    matters to backends that measure movement as distance from this point.

    Args:
        serverScreen: Size of the server's screen.

    Returns:
        The parking position, in the server's pixels.

    Example:
        >>> parkingPosition_get(Screen(width=1920, height=1080))
        Position(x=960, y=540)
    """
    return Position(x=serverScreen.width // 2, y=serverScreen.height // 2)


def revertEntryPosition_get(
    previousContext: ScreenContext,
    point: RemotePoint,
    clientScreen: Screen,
    serverScreen: Screen,
) -> Position:
    """Choose where the local pointer reappears on returning to ``CENTER``.

    It comes back just inside the edge it originally left through, at the
    height (or width) proportional to where the virtual pointer left the
    client's screen.

    Args:
        previousContext: Remote context being left.
        point: Virtual pointer at the moment of the return.
        clientScreen: Size of the client's screen.
        serverScreen: Size of the server's screen.

    Returns:
        The re-entry position, in the server's pixels.

    Example:
        >>> server = Screen(width=1920, height=1080)
        >>> client = Screen(width=1280, height=800)
        >>> revertEntryPosition_get(ScreenContext.WEST, RemotePoint(x=1279, y=400), client, server)
        Position(x=30, y=540)
    """
    scaledX: int = _coordinate_scale(point.x, clientScreen.width, serverScreen.width)
    scaledY: int = _coordinate_scale(point.y, clientScreen.height, serverScreen.height)
    if previousContext == ScreenContext.WEST:
        return Position(x=REVERT_ENTRY_OFFSET_PX, y=scaledY)
    if previousContext == ScreenContext.EAST:
        return Position(x=serverScreen.width - REVERT_ENTRY_OFFSET_PX, y=scaledY)
    if previousContext == ScreenContext.NORTH:
        return Position(x=scaledX, y=REVERT_ENTRY_OFFSET_PX)
    return Position(x=scaledX, y=serverScreen.height - REVERT_ENTRY_OFFSET_PX)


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
