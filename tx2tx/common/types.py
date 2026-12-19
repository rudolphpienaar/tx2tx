"""Value types shared by the tx2tx server, client, protocol and backends.

Everything that crosses a package boundary in tx2tx is expressed in these
types: where the pointer is (in pixels or as a resolution-independent
fraction of a screen), what kind of input event occurred, which edge of a
screen was crossed, and which screen currently owns the pointer and keyboard.

Key components:
    - EventType: kinds of input event carried between server and client.
    - Direction: the four screen edges.
    - ScreenContext: which screen currently has control of input.
    - Position: an absolute pixel position.
    - PointerDelta: relative pointer movement between two readings.
    - NormalizedPoint: a position as fractions of a screen's width and height.
    - Screen: screen dimensions, converting between the two position forms.
    - MouseEvent: one pointer motion or button event.
    - KeyEvent: one key press or release.
    - ScreenTransition: a boundary crossing, with its edge and position.

Typical usage:
    screen = Screen(width=1920, height=1080)
    point = screen.coordinates_normalize(Position(x=960, y=540))
    event = MouseEvent(eventType=EventType.MOUSE_MOVE, normalizedPoint=point)

Dependencies:
    Standard library only. Pixel coordinates have their origin at the top-left
    corner of a screen, x growing rightwards and y growing downwards.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

NORMALIZED_MINIMUM: float = -1.0
NORMALIZED_MAXIMUM: float = 1.0


class EventType(Enum):
    """Kinds of input event carried between server and client.

    The values are the strings used on the wire.

    Attributes:
        MOUSE_MOVE: The pointer moved.
        MOUSE_BUTTON_PRESS: A mouse button went down.
        MOUSE_BUTTON_RELEASE: A mouse button came up.
        KEY_PRESS: A key went down.
        KEY_RELEASE: A key came up.
        SCREEN_ENTER: The pointer entered a screen.
        SCREEN_LEAVE: The pointer left a screen.

    Example:
        >>> EventType("key_press")
        <EventType.KEY_PRESS: 'key_press'>
    """

    MOUSE_MOVE = "mouse_move"
    MOUSE_BUTTON_PRESS = "mouse_button_press"
    MOUSE_BUTTON_RELEASE = "mouse_button_release"
    KEY_PRESS = "key_press"
    KEY_RELEASE = "key_release"
    SCREEN_ENTER = "screen_enter"
    SCREEN_LEAVE = "screen_leave"


class Direction(Enum):
    """The edge of a screen that the pointer reached or crossed.

    Attributes:
        LEFT: The edge at x = 0.
        RIGHT: The edge at the last pixel column.
        TOP: The edge at y = 0.
        BOTTOM: The edge at the last pixel row.

    Example:
        >>> Direction("left")
        <Direction.LEFT: 'left'>
    """

    LEFT = "left"
    RIGHT = "right"
    TOP = "top"
    BOTTOM = "bottom"


class ScreenContext(Enum):
    """Which screen currently has control of the pointer and keyboard.

    Attributes:
        CENTER: The server has control and its cursor is shown.
        WEST: The client to the west has control; the server cursor is hidden.
        EAST: The client to the east has control; the server cursor is hidden.
        NORTH: The client to the north has control; the server cursor is hidden.
        SOUTH: The client to the south has control; the server cursor is hidden.

    Example:
        >>> ScreenContext("west")
        <ScreenContext.WEST: 'west'>
    """

    CENTER = "center"
    WEST = "west"
    EAST = "east"
    NORTH = "north"
    SOUTH = "south"


@dataclass(frozen=True)
class Position:
    """An absolute pixel position on a screen.

    Attributes:
        x: Pixels from the left edge.
        y: Pixels from the top edge.

    Example:
        >>> Position(x=100, y=200)
        Position(x=100, y=200)
    """

    x: int
    y: int

    def bounds_check(self, width: int, height: int) -> bool:
        """Report whether the position lies inside a width-by-height area.

        Args:
            width: Width of the area in pixels; valid x is ``0`` to ``width - 1``.
            height: Height of the area in pixels; valid y is ``0`` to
                ``height - 1``.

        Returns:
            True if both coordinates are inside the area.

        Example:
            >>> Position(x=100, y=200).bounds_check(1920, 1080)
            True
            >>> Position(x=1920, y=200).bounds_check(1920, 1080)
            False
        """
        return 0 <= self.x < width and 0 <= self.y < height


@dataclass(frozen=True)
class PointerDelta:
    """How far the pointer moved since it was last asked.

    Attributes:
        dx: Horizontal movement in pixels, positive to the right.
        dy: Vertical movement in pixels, positive downward.

    Example:
        >>> PointerDelta(dx=3, dy=-1).dx
        3
    """

    dx: int
    dy: int


@dataclass(frozen=True)
class NormalizedPoint:
    """A position as fractions of a screen's width and height.

    Normalized coordinates let two screens of different resolutions agree on
    where the pointer is: 0.0 is the left or top edge and 1.0 is the right or
    bottom edge. Negative values down to -1.0 are accepted because (-1.0, -1.0)
    is the signal that tells a client to hide its cursor.

    Attributes:
        x: Fraction of the screen width, 0.0 at the left edge to 1.0 at the
            right edge.
        y: Fraction of the screen height, 0.0 at the top edge to 1.0 at the
            bottom edge.

    Example:
        >>> NormalizedPoint(x=0.5, y=0.75)
        NormalizedPoint(x=0.5, y=0.75)
    """

    x: float
    y: float

    def __post_init__(self) -> None:
        """Reject coordinates outside the accepted range.

        Raises:
            ValueError: If either coordinate is outside -1.0 to 1.0.
        """
        if not (NORMALIZED_MINIMUM <= self.x <= NORMALIZED_MAXIMUM) or not (
            NORMALIZED_MINIMUM <= self.y <= NORMALIZED_MAXIMUM
        ):
            raise ValueError(
                "NormalizedPoint coordinates must be in range [-1.0, 1.0], "
                f"got ({self.x}, {self.y})"
            )


@dataclass(frozen=True)
class Screen:
    """The pixel dimensions of a display, and conversions to and from fractions.

    Attributes:
        width: Width in pixels.
        height: Height in pixels.

    Example:
        >>> screen = Screen(width=1920, height=1080)
        >>> screen.coordinates_normalize(Position(x=960, y=540))
        NormalizedPoint(x=0.5, y=0.5)
    """

    width: int
    height: int

    def position_contains(self, pos: Position) -> bool:
        """Report whether a pixel position lies on this screen.

        Args:
            pos: Pixel position to test.

        Returns:
            True if ``pos`` is inside the screen's bounds.

        Example:
            >>> Screen(width=1920, height=1080).position_contains(Position(x=2000, y=540))
            False
        """
        return pos.bounds_check(self.width, self.height)

    def coordinates_normalize(self, pos: Position) -> NormalizedPoint:
        """Convert a pixel position to fractions of this screen.

        Coordinates outside the screen are clamped to it first, so the result
        is always within 0.0 to 1.0.

        Args:
            pos: Pixel position, on or off the screen.

        Returns:
            The position as fractions of the screen's width and height.

        Example:
            >>> screen = Screen(width=1920, height=1080)
            >>> screen.coordinates_normalize(Position(x=960, y=540))
            NormalizedPoint(x=0.5, y=0.5)
            >>> screen.coordinates_normalize(Position(x=-10, y=2000))
            NormalizedPoint(x=0.0, y=1.0)
        """
        xClamped: int = max(0, min(pos.x, self.width))
        yClamped: int = max(0, min(pos.y, self.height))
        return NormalizedPoint(x=xClamped / self.width, y=yClamped / self.height)

    def coordinates_denormalize(self, npt: NormalizedPoint) -> Position:
        """Convert fractions of this screen to a pixel position.

        Args:
            npt: Position as fractions of the screen's width and height.

        Returns:
            The pixel position, with fractional pixels truncated toward zero.

        Example:
            >>> screen = Screen(width=1920, height=1080)
            >>> screen.coordinates_denormalize(NormalizedPoint(x=0.5, y=0.5))
            Position(x=960, y=540)
        """
        return Position(x=int(npt.x * self.width), y=int(npt.y * self.height))


@dataclass(frozen=True)
class MouseEvent:
    """One pointer motion or button event.

    An event carries its location as pixels, as fractions of a screen, or
    both. Motion sent over the protocol uses ``normalizedPoint`` so that it is
    independent of resolution; button events and local injection use
    ``position``.

    Attributes:
        eventType: What happened: motion, button press or button release.
        position: Location in pixels on the local screen, if known.
        normalizedPoint: Location as fractions of a screen, if known.
        button: Button number for button events: 1 is left, 2 is middle and
            3 is right. None for motion.

    Example:
        >>> event = MouseEvent(eventType=EventType.MOUSE_BUTTON_PRESS,
        ...                    position=Position(x=10, y=20), button=1)
        >>> event.buttonEvent_check()
        True
    """

    eventType: EventType
    position: Position | None = None
    normalizedPoint: NormalizedPoint | None = None
    button: int | None = None

    def __post_init__(self) -> None:
        """Reject an event that has no location at all.

        Raises:
            ValueError: If both ``position`` and ``normalizedPoint`` are None.
        """
        if self.position is None and self.normalizedPoint is None:
            raise ValueError("MouseEvent must have either position or normalized_point")

    def buttonEvent_check(self) -> bool:
        """Report whether this is a button press or release, not motion.

        Returns:
            True for ``MOUSE_BUTTON_PRESS`` and ``MOUSE_BUTTON_RELEASE``.

        Example:
            >>> move = MouseEvent(eventType=EventType.MOUSE_MOVE, position=Position(x=1, y=2))
            >>> move.buttonEvent_check()
            False
        """
        return self.eventType in (EventType.MOUSE_BUTTON_PRESS, EventType.MOUSE_BUTTON_RELEASE)


@dataclass(frozen=True)
class KeyEvent:
    """One key press or release.

    Attributes:
        eventType: ``KEY_PRESS`` or ``KEY_RELEASE``.
        keycode: Hardware keycode as reported by the capturing backend.
        keysym: X11 keysym for the key, if the backend resolved one.
        state: X11 modifier mask at the time of the event. Used on the server
            only; it is not sent over the protocol.

    Example:
        >>> KeyEvent(eventType=EventType.KEY_PRESS, keycode=38).pressEvent_check()
        True
    """

    eventType: EventType
    keycode: int
    keysym: int | None = None
    state: int | None = None

    def pressEvent_check(self) -> bool:
        """Report whether this is a key press rather than a release.

        Returns:
            True for ``KEY_PRESS``.

        Example:
            >>> KeyEvent(eventType=EventType.KEY_RELEASE, keycode=38).pressEvent_check()
            False
        """
        return self.eventType == EventType.KEY_PRESS


@dataclass(frozen=True)
class ScreenTransition:
    """The pointer reaching the edge of a screen.

    Attributes:
        direction: The edge that was reached.
        position: Pixel position of the pointer when it reached the edge.

    Example:
        >>> ScreenTransition(direction=Direction.LEFT, position=Position(x=0, y=500))
        ScreenTransition(direction=<Direction.LEFT: 'left'>, position=Position(x=0, y=500))
    """

    direction: Direction
    position: Position
