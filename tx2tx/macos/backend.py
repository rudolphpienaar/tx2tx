"""macOS implementations of the display and capture backends.

The server is written against the backend protocols in
``tx2tx.input.backend``. This module implements the two a server needs on a
Mac: the display, through Quartz Display Services, and input capture,
through the event tap in ``tx2tx.macos.event_tap``.

Key components:
    - MacDisplayBackend: geometry, pointer, grabs and cursor on the main
      display.
    - MacInputCapturer: reads the events the tap has captured.

Typical usage:
    backend = MacDisplayBackend()
    backend.connection_establish()
    capturer = MacInputCapturer(displayBackend=backend)
    backend.pointer_grab()
    backend.keyboard_grab()
    events, modifierState = capturer.inputEvents_read()

Dependencies:
    pyobjc-framework-Quartz and the Accessibility permission; see
    ``tx2tx.macos.event_tap``. Positions are in points of the main display,
    origin at its top-left corner. Other displays are not part of the screen
    tx2tx reports: a pointer on one of them has coordinates outside it.
"""

from __future__ import annotations

import logging

import objc
import Quartz

from tx2tx.common.types import PointerDelta, Position, Screen
from tx2tx.input.backend import DisplayBackend, InputCapturer, InputEvent
from tx2tx.macos.event_tap import EventTap

logger: logging.Logger = logging.getLogger(__name__)

_CORE_GRAPHICS_PATH: str = "/System/Library/Frameworks/CoreGraphics.framework"
# Connection property that lets a process without a foreground window hide
# the cursor. Display Services ignores CGDisplayHideCursor from background
# processes unless it is set.
_BACKGROUND_CURSOR_PROPERTY: str = "SetsCursorInBackground"
_CG_SUCCESS: int = 0


def backgroundCursorControl_enable() -> bool:
    """Allow this process to hide the cursor without being frontmost.

    tx2tx has no window, so it is never the foreground application, and
    ``CGDisplayHideCursor`` only works for the foreground application unless
    the window-server connection carries the ``SetsCursorInBackground``
    property. Setting it needs two CoreGraphics functions that have no public
    header.

    Returns:
        True if the property was set; False if this macOS no longer offers
        the functions or refused the call, in which case the cursor stays
        visible, parked, while a client has control.

    Example:
        >>> backgroundCursorControl_enable()  # doctest: +SKIP
        True
    """
    functions: dict[str, object] = {}
    try:
        bundle = objc.loadBundle(
            "CoreGraphics", {}, bundle_path=_CORE_GRAPHICS_PATH, scan_classes=False
        )
        objc.loadBundleFunctions(
            bundle,
            functions,
            [("_CGSDefaultConnection", b"i"), ("CGSSetConnectionProperty", b"iii@@")],
        )
        connection = functions["_CGSDefaultConnection"]()  # type: ignore[operator]
        status = functions["CGSSetConnectionProperty"](  # type: ignore[operator]
            connection, connection, _BACKGROUND_CURSOR_PROPERTY, True
        )
    except (KeyError, ImportError, objc.error) as error:
        logger.warning("Cannot enable background cursor control: %s", error)
        return False
    return bool(status == _CG_SUCCESS)


class MacDisplayBackend(DisplayBackend):
    """Display backend for the main display of a Mac.

    Example:
        >>> backend = MacDisplayBackend()  # doctest: +SKIP
        >>> backend.connection_establish()  # doctest: +SKIP
        >>> backend.screenGeometry_get()  # doctest: +SKIP
        Screen(width=1728, height=1117)
    """

    def __init__(self) -> None:
        """Create the event tap object; do not start it yet."""
        self._eventTap: EventTap = EventTap()
        self._cursorHidden: bool = False
        self._backgroundCursorControl: bool = False

    def connection_establish(self) -> None:
        """Start the event tap and prepare cursor control.

        Raises:
            RuntimeError: If the event tap cannot be created, which means the
                Accessibility permission is missing.

        Example:
            >>> backend.connection_establish()  # doctest: +SKIP
        """
        self._eventTap.tap_start()
        self._backgroundCursorControl = backgroundCursorControl_enable()
        if not self._backgroundCursorControl:
            logger.warning("The local cursor will stay visible while a client has control")

    def connection_close(self) -> None:
        """Show the cursor again and stop the event tap.

        Example:
            >>> backend.connection_close()  # doctest: +SKIP
        """
        self.cursor_show()
        self._eventTap.tap_stop()

    def connection_sync(self) -> None:
        """Do nothing: Quartz calls take effect before they return.

        Example:
            >>> backend.connection_sync()  # doctest: +SKIP
        """

    def screenGeometry_get(self) -> Screen:
        """Read the size of the main display.

        Returns:
            Width and height of the main display in points.

        Example:
            >>> backend.screenGeometry_get()  # doctest: +SKIP
            Screen(width=1728, height=1117)
        """
        bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        return Screen(width=int(bounds.size.width), height=int(bounds.size.height))

    def pointerPosition_get(self) -> Position:
        """Ask the window server where the pointer is.

        Returns:
            Pointer position in points of the main display.

        Example:
            >>> backend.pointerPosition_get()  # doctest: +SKIP
            Position(x=640, y=480)
        """
        location = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return Position(x=int(location.x), y=int(location.y))

    def pointerDelta_read(self, anchor: Position) -> PointerDelta:
        """Read pointer movement away from an anchor and warp back to it.

        Withholding motion events in the tap keeps them from applications
        but does not stop the window server moving the pointer, so movement
        is measured as the distance from ``anchor``, as on X11, and the
        pointer is then returned there.

        Args:
            anchor: Where the hidden pointer is parked, in points.

        Returns:
            Distance of the pointer from ``anchor``, in points.

        Example:
            >>> backend.pointerDelta_read(Position(x=864, y=558))  # doctest: +SKIP
            PointerDelta(dx=4, dy=-2)
        """
        position: Position = self.pointerPosition_get()
        delta: PointerDelta = PointerDelta(dx=position.x - anchor.x, dy=position.y - anchor.y)
        if delta.dx != 0 or delta.dy != 0:
            self.cursorPosition_set(anchor)
        return delta

    def cursorPosition_set(self, position: Position) -> None:
        """Move the pointer to an absolute position.

        After a warp the window server ignores the mouse for a quarter of a
        second. Re-associating the mouse with the cursor ends that pause at
        once, so the next movement is not lost.

        Args:
            position: Target in points of the main display.

        Example:
            >>> backend.cursorPosition_set(Position(x=864, y=558))  # doctest: +SKIP
        """
        Quartz.CGWarpMouseCursorPosition(Quartz.CGPoint(position.x, position.y))
        Quartz.CGAssociateMouseAndMouseCursorPosition(True)

    def pointer_grab(self) -> None:
        """Withhold pointer events from the local desktop.

        Example:
            >>> backend.pointer_grab()  # doctest: +SKIP
        """
        self._eventTap.pointerGrab_set(True)

    def pointer_ungrab(self) -> None:
        """Let pointer events reach the local desktop again.

        Example:
            >>> backend.pointer_ungrab()  # doctest: +SKIP
        """
        self._eventTap.pointerGrab_set(False)

    def keyboard_grab(self) -> None:
        """Withhold keyboard events from the local desktop.

        Example:
            >>> backend.keyboard_grab()  # doctest: +SKIP
        """
        self._eventTap.keyboardGrab_set(True)

    def keyboard_ungrab(self) -> None:
        """Let keyboard events reach the local desktop again.

        Example:
            >>> backend.keyboard_ungrab()  # doctest: +SKIP
        """
        self._eventTap.keyboardGrab_set(False)

    def cursor_hide(self) -> None:
        """Hide the cursor, if this process is allowed to.

        Display Services counts hides and shows, so a second hide without a
        show in between is not issued.

        Example:
            >>> backend.cursor_hide()  # doctest: +SKIP
        """
        if self._cursorHidden or not self._backgroundCursorControl:
            return
        Quartz.CGDisplayHideCursor(Quartz.CGMainDisplayID())
        self._cursorHidden = True

    def cursor_show(self) -> None:
        """Show the cursor again if this backend hid it.

        Example:
            >>> backend.cursor_show()  # doctest: +SKIP
        """
        if not self._cursorHidden:
            return
        Quartz.CGDisplayShowCursor(Quartz.CGMainDisplayID())
        self._cursorHidden = False

    def sessionNative_check(self) -> bool:
        """Report a native session: Quartz is never nested or emulated.

        Returns:
            Always True.

        Example:
            >>> backend.sessionNative_check()  # doctest: +SKIP
            True
        """
        return True

    def eventTap_get(self) -> EventTap:
        """Return the event tap, for the capturer.

        Returns:
            The tap this backend starts and stops.

        Example:
            >>> tap = backend.eventTap_get()  # doctest: +SKIP
        """
        return self._eventTap


class MacInputCapturer(InputCapturer):
    """Reads the key, button and wheel events the event tap has captured.

    Example:
        >>> capturer = MacInputCapturer(displayBackend=backend)  # doctest: +SKIP
        >>> events, modifierState = capturer.inputEvents_read()  # doctest: +SKIP
    """

    def __init__(self, displayBackend: MacDisplayBackend) -> None:
        """Bind the capturer to a display backend.

        Args:
            displayBackend: Backend whose event tap is read.
        """
        self._eventTap: EventTap = displayBackend.eventTap_get()

    def inputEvents_read(self) -> tuple[list[InputEvent], int]:
        """Take the events captured since the last call.

        Does not block. The tap sees input whether or not it is withheld
        from the desktop, so events arrive here in both contexts. Pointer
        motion is not reported here.

        Returns:
            The events in arrival order, and the X11 modifier mask of the
            latest event the tap has seen.

        Example:
            >>> events, modifierState = capturer.inputEvents_read()  # doctest: +SKIP
        """
        return self._eventTap.events_drain()
