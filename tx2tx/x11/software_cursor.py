"""Draw a software cursor as a small always-on-top X11 window.

Some compositors hide the real cursor, or stop updating it, when the pointer
is moved by injected events. This module draws a substitute: a small
override-redirect window, cut to an arrow outline with the SHAPE extension,
that the client moves to follow the injected pointer.

Key components:
    - SoftwareCursor: creates, moves, shows, hides and destroys the window.

Typical usage:
    cursor = SoftwareCursor(displayManager, color="red")
    cursor.position_move(640, 480)
    cursor.cursor_hide()
    cursor.cursor_show()
    cursor.window_destroy()

Dependencies:
    python-xlib and a connected ``DisplayManager``. The SHAPE extension is
    optional: without it the cursor is a plain square. Positions are in
    root-window pixels.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from Xlib import X
from Xlib.ext import shape

if TYPE_CHECKING:
    from tx2tx.x11.display import DisplayManager

logger = logging.getLogger(__name__)

CURSOR_SIZE_PIXELS: int = 20
BITMAP_DEPTH: int = 1

# The window is drawn this far down and right of the pointer, so that a click
# at the pointer position reaches the window underneath, not the cursor.
HOTSPOT_OFFSET_PIXELS: int = 5

# Colormap allocations take 16-bit channels.
CHANNEL_MAX: int = 65535
CURSOR_COLORS: dict[str, tuple[int, int, int]] = {
    "red": (CHANNEL_MAX, 0, 0),
    "green": (0, CHANNEL_MAX, 0),
    "blue": (0, 0, CHANNEL_MAX),
}
CURSOR_COLOR_FALLBACK: tuple[int, int, int] = (CHANNEL_MAX, CHANNEL_MAX, CHANNEL_MAX)

# Arrow outline as (x, y) vertices, tip at the origin: down the left edge,
# in to the notch, around the stem, out to the right wing and back to the tip.
ARROW_OUTLINE: tuple[tuple[int, int], ...] = (
    (0, 0),
    (0, 18),
    (5, 13),
    (9, 20),
    (12, 19),
    (8, 12),
    (14, 12),
    (0, 0),
)


class _GraphicsContext(Protocol):
    """The part of a python-xlib graphics context used to draw the mask.

    Attributes:
        change: Change drawing attributes given as keywords, such as
            ``foreground``.
    """

    change: Callable[..., object]


class _MaskPixmap(Protocol):
    """The part of a python-xlib ``Pixmap`` used to draw the shape mask.

    Attributes:
        create_gc: Create a graphics context from attributes given as
            keywords.
        fill_rectangle: Fill a rectangle given a context, x, y, width and
            height.
        fill_poly: Fill a polygon given a context, a shape hint, a coordinate
            mode and a list of (x, y) points.
        free: Free the pixmap on the server.
    """

    create_gc: Callable[..., _GraphicsContext]
    fill_rectangle: Callable[..., object]
    fill_poly: Callable[..., object]
    free: Callable[[], object]


class _CursorWindow(Protocol):
    """The part of a python-xlib ``Window`` the software cursor uses.

    Attributes:
        create_pixmap: Create a pixmap of a width, height and depth.
        shape_mask: Set a SHAPE mask from an operation, a kind, an x and y
            offset and a bitmap.
        map: Make the window visible.
        unmap: Make the window invisible.
        configure: Change geometry or stacking, given as keywords.
        destroy: Destroy the window on the server.
    """

    create_pixmap: Callable[..., _MaskPixmap]
    shape_mask: Callable[..., object]
    map: Callable[[], object]
    unmap: Callable[[], object]
    configure: Callable[..., object]
    destroy: Callable[[], object]


class SoftwareCursor:
    """A cursor drawn as an override-redirect X11 window.

    Useful when the compositor hides the hardware cursor or fails to update
    it. The window is created on the first ``position_move``.

    Example:
        >>> cursor = SoftwareCursor(displayManager, color="green")  # doctest: +SKIP
        >>> cursor.position_move(640, 480)  # doctest: +SKIP
        >>> cursor.window_destroy()  # doctest: +SKIP
    """

    def __init__(self, displayManager: DisplayManager, color: str = "red") -> None:
        """Record where and how to draw; create nothing yet.

        Args:
            displayManager: Connected manager of the display to draw on.
            color: ``"red"``, ``"green"`` or ``"blue"``. Any other value
                gives a white cursor.
        """
        self._displayManager: DisplayManager = displayManager
        self._window: _CursorWindow | None = None
        self._width: int = CURSOR_SIZE_PIXELS
        self._height: int = CURSOR_SIZE_PIXELS
        self._color: str = color
        self._visible: bool = False

    def _window_ensure(self) -> _CursorWindow:
        """Return the cursor window, creating, shaping and mapping it if needed.

        Returns:
            The cursor window.
        """
        if self._window:
            return self._window

        display = self._displayManager.display_get()
        screen = display.screen()
        root = screen.root

        cmap = screen.default_colormap
        bgColor = cmap.alloc_color(*CURSOR_COLORS.get(self._color, CURSOR_COLOR_FALLBACK))

        # override_redirect tells the window manager (and Sommelier) to leave
        # the window alone: no title bar and no placement of its own.
        window: _CursorWindow = root.create_window(
            0,
            0,
            self._width,
            self._height,
            0,
            screen.root_depth,
            X.InputOutput,
            X.CopyFromParent,
            background_pixel=bgColor.pixel,
            override_redirect=True,
        )
        self._window = window

        if display.has_extension("SHAPE"):
            self._arrowShape_apply(window)
        else:
            logger.info("SHAPE extension not available; falling back to square cursor")

        window.map()
        display.sync()
        self._visible = True
        logger.info("Software cursor created")
        return window

    def _arrowShape_apply(self, window: _CursorWindow) -> None:
        """Cut the window down to an arrow outline with a SHAPE bounding mask.

        Only the visible shape is set. The input shape is left alone, because
        input is handled by grabs and XTest injection, not by this window.
        A failure is logged as a warning and leaves the window square.

        Args:
            window: The cursor window, already created.
        """
        try:
            pm = window.create_pixmap(self._width, self._height, BITMAP_DEPTH)
            gc = pm.create_gc(foreground=0, background=0)

            # In a mask bitmap 0 is transparent and 1 opaque: clear it all,
            # then fill the arrow.
            pm.fill_rectangle(gc, 0, 0, self._width, self._height)
            gc.change(foreground=1)
            pm.fill_poly(gc, X.Complex, X.CoordModeOrigin, list(ARROW_OUTLINE))

            # python-xlib has spelled these constants differently between
            # releases. ShapeSet and ShapeBounding are both 0 in the SHAPE
            # protocol, so 0 is the fallback when neither spelling exists.
            shapeKind = getattr(shape, "SK_Bounding", getattr(shape, "ShapeBounding", 0))
            shapeOperation = getattr(shape, "SO_Set", getattr(shape, "ShapeSet", 0))

            window.shape_mask(shapeOperation, shapeKind, 0, 0, pm)

            pm.free()
            logger.debug("Applied software cursor shape mask")

        except Exception as e:
            logger.warning(f"Failed to apply cursor shape: {e}")

    def position_move(self, x: int, y: int) -> None:
        """Move the cursor so that it points at a position.

        Creates the window on first use and keeps it above other windows.
        The move is not synced here: it is frequent, and the event loop
        syncs periodically.

        Args:
            x: Pointer x in root-window pixels.
            y: Pointer y in root-window pixels.

        Example:
            >>> cursor.position_move(640, 480)  # doctest: +SKIP
        """
        window = self._window_ensure()

        winX = x + HOTSPOT_OFFSET_PIXELS
        winY = y + HOTSPOT_OFFSET_PIXELS

        window.configure(x=winX, y=winY, stack_mode=X.Above)

    def cursor_show(self) -> None:
        """Map the cursor window if it exists and is hidden.

        Example:
            >>> cursor.cursor_show()  # doctest: +SKIP
        """
        if self._window and not self._visible:
            self._window.map()
            self._visible = True

    def cursor_hide(self) -> None:
        """Unmap the cursor window if it exists and is shown.

        Example:
            >>> cursor.cursor_hide()  # doctest: +SKIP
        """
        if self._window and self._visible:
            self._window.unmap()
            self._visible = False

    def window_destroy(self) -> None:
        """Destroy the cursor window, if it exists.

        A later ``position_move`` creates a new one.

        Example:
            >>> cursor.window_destroy()  # doctest: +SKIP
        """
        if self._window:
            self._window.destroy()
            self._window = None
