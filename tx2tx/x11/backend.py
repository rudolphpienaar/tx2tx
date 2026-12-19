"""X11 implementations of the display, capture and injection backends.

The server and client are written against the backend protocols in
``tx2tx.input.backend``. This module implements those protocols for X11 by
delegating to ``DisplayManager`` for the connection, pointer, keyboard and
cursor, and to ``EventInjector`` for XTest injection.

Key components:
    - X11DisplayBackend: display backend over one ``DisplayManager``.
    - X11InputCapturer: reads pending button and key events from the display.
    - X11InputInjector: replays mouse and key events with XTest.

Typical usage:
    backend = X11DisplayBackend(displayName=":0")
    backend.connection_establish()
    capturer = X11InputCapturer(displayBackend=backend)
    backend.pointer_grab()
    backend.keyboard_grab()
    events, modifierState = capturer.inputEvents_read()

Dependencies:
    python-xlib and a reachable X server. Capture sees only the events that
    an active pointer or keyboard grab delivers to this connection. Positions
    are in root-window pixels.
"""

from __future__ import annotations

from Xlib import X

from tx2tx.common.types import (
    EventType,
    KeyEvent,
    MouseEvent,
    PointerDelta,
    Position,
    Screen,
)
from tx2tx.input.backend import DisplayBackend, InputCapturer, InputEvent, InputInjector
from tx2tx.x11.display import DisplayManager, x11Native_check
from tx2tx.x11.injector import EventInjector

# Column of the keyboard mapping to read: 0 is the unshifted keysym.
KEYSYM_INDEX_UNSHIFTED: int = 0


class X11DisplayBackend(DisplayBackend):
    """Display backend that talks to an X11 server through a ``DisplayManager``.

    Example:
        >>> backend = X11DisplayBackend(displayName=":0")  # doctest: +SKIP
        >>> backend.connection_establish()  # doctest: +SKIP
        >>> backend.screenGeometry_get()  # doctest: +SKIP
        Screen(width=1920, height=1080)
    """

    def __init__(
        self,
        displayName: str | None = None,
        overlayEnabled: bool = False,
        x11native: bool = False,
    ) -> None:
        """Create the display manager; do not connect yet.

        Args:
            displayName: X display to open, such as ``":0"``. ``None`` uses
                ``$DISPLAY``.
            overlayEnabled: Hide the cursor with a fullscreen overlay window
                instead of natively.
            x11native: Treat the session as native X11 without detecting it.
        """
        self._displayManager: DisplayManager = DisplayManager(
            displayName=displayName,
            overlayEnabled=overlayEnabled,
            x11native=x11native,
        )

    def connection_establish(self) -> None:
        """Open the connection to the X11 display.

        Example:
            >>> backend.connection_establish()  # doctest: +SKIP
        """
        self._displayManager.connection_establish()

    def connection_close(self) -> None:
        """Close the connection to the X11 display.

        Example:
            >>> backend.connection_close()  # doctest: +SKIP
        """
        self._displayManager.connection_close()

    def connection_sync(self) -> None:
        """Wait until the X server has processed everything sent so far.

        Example:
            >>> backend.connection_sync()  # doctest: +SKIP
        """
        self._displayManager.connection_sync()

    def screenGeometry_get(self) -> Screen:
        """Read the size of the X11 screen.

        Returns:
            Width and height of the root window in pixels.

        Example:
            >>> backend.screenGeometry_get()  # doctest: +SKIP
            Screen(width=1920, height=1080)
        """
        return self._displayManager.screenGeometry_get()

    def pointerPosition_get(self) -> Position:
        """Ask the X server where the pointer is.

        Returns:
            Pointer position in root-window pixels.

        Example:
            >>> backend.pointerPosition_get()  # doctest: +SKIP
            Position(x=640, y=480)
        """
        display = self._displayManager.display_get()
        screen = display.screen()
        root = screen.root
        pointerData = root.query_pointer()
        return Position(x=pointerData.root_x, y=pointerData.root_y)

    def pointerDelta_read(self, anchor: Position) -> PointerDelta:
        """Read pointer movement away from an anchor and warp back to it.

        X11 reports only where the pointer is, so movement is measured as
        the distance from ``anchor``; the pointer is then returned there so
        the next reading starts from the same place and no screen edge is
        ever reached.

        Args:
            anchor: Where the hidden pointer is parked, in root-window pixels.

        Returns:
            Distance of the pointer from ``anchor``, in pixels.

        Example:
            >>> backend.pointerDelta_read(Position(x=960, y=540))  # doctest: +SKIP
            PointerDelta(dx=4, dy=-2)
        """
        position: Position = self.pointerPosition_get()
        delta: PointerDelta = PointerDelta(dx=position.x - anchor.x, dy=position.y - anchor.y)
        if delta.dx != 0 or delta.dy != 0:
            self._displayManager.cursorPosition_setViaWarpPointer(anchor)
        return delta

    def cursorPosition_set(self, position: Position) -> None:
        """Move the pointer to an absolute position.

        Args:
            position: Target in root-window pixels.

        Example:
            >>> backend.cursorPosition_set(Position(x=960, y=540))  # doctest: +SKIP
        """
        self._displayManager.cursorPosition_set(position)

    def pointer_grab(self) -> None:
        """Grab the pointer so the local desktop stops seeing mouse events.

        Example:
            >>> backend.pointer_grab()  # doctest: +SKIP
        """
        self._displayManager.pointer_grab()

    def pointer_ungrab(self) -> None:
        """Release the pointer grab.

        Example:
            >>> backend.pointer_ungrab()  # doctest: +SKIP
        """
        self._displayManager.pointer_ungrab()

    def keyboard_grab(self) -> None:
        """Grab the keyboard so the local desktop stops seeing key events.

        Example:
            >>> backend.keyboard_grab()  # doctest: +SKIP
        """
        self._displayManager.keyboard_grab()

    def keyboard_ungrab(self) -> None:
        """Release the keyboard grab.

        Example:
            >>> backend.keyboard_ungrab()  # doctest: +SKIP
        """
        self._displayManager.keyboard_ungrab()

    def cursor_hide(self) -> None:
        """Hide the cursor, or replace it with the remote-mode indicator.

        Example:
            >>> backend.cursor_hide()  # doctest: +SKIP
        """
        self._displayManager.cursor_hide()

    def cursor_show(self) -> None:
        """Restore the normal cursor.

        Example:
            >>> backend.cursor_show()  # doctest: +SKIP
        """
        self._displayManager.cursor_show()

    def sessionNative_check(self) -> bool:
        """Tell whether this process runs on a native X11 session.

        Returns:
            True for native X11. False under Wayland, Crostini or Termux.

        Example:
            >>> backend.sessionNative_check()  # doctest: +SKIP
            True
        """
        return x11Native_check()

    def displayManager_get(self) -> DisplayManager:
        """Return the underlying display manager, for X11-specific callers.

        Returns:
            The manager this backend delegates to.

        Example:
            >>> manager = backend.displayManager_get()  # doctest: +SKIP
            >>> manager.display_get().get_display_name()  # doctest: +SKIP
            ':0'
        """
        return self._displayManager


class X11InputCapturer(InputCapturer):
    """Reads button and key events from an X11 display.

    Example:
        >>> capturer = X11InputCapturer(displayBackend=backend)  # doctest: +SKIP
        >>> events, modifierState = capturer.inputEvents_read()  # doctest: +SKIP
    """

    def __init__(self, displayBackend: X11DisplayBackend) -> None:
        """Bind the capturer to a display backend.

        Args:
            displayBackend: Connected backend whose display is read.
        """
        self._displayBackend: X11DisplayBackend = displayBackend

    def inputEvents_read(self) -> tuple[list[InputEvent], int]:
        """Drain the pending X11 events into mouse and key events.

        Does not block: only events already queued are read. Button and key
        events are converted; every other event type is discarded. Pointer
        motion is not reported here.

        Returns:
            The converted events in arrival order, and the modifier mask of
            the last of them, or 0 if there were none.

        Example:
            >>> events, modifierState = capturer.inputEvents_read()  # doctest: +SKIP
            >>> events[0].eventType  # doctest: +SKIP
            <EventType.KEY_PRESS: 'key_press'>
        """
        display = self._displayBackend.displayManager_get().display_get()
        events: list[InputEvent] = []
        modifierState: int = 0

        while display.pending_events() > 0:
            event = display.next_event()

            if event.type == X.ButtonPress:
                events.append(
                    MouseEvent(
                        eventType=EventType.MOUSE_BUTTON_PRESS,
                        position=Position(x=event.root_x, y=event.root_y),
                        button=event.detail,
                    )
                )
                modifierState = event.state
            elif event.type == X.ButtonRelease:
                events.append(
                    MouseEvent(
                        eventType=EventType.MOUSE_BUTTON_RELEASE,
                        position=Position(x=event.root_x, y=event.root_y),
                        button=event.detail,
                    )
                )
                modifierState = event.state
            elif event.type == X.KeyPress:
                events.append(
                    KeyEvent(
                        eventType=EventType.KEY_PRESS,
                        keycode=event.detail,
                        keysym=display.keycode_to_keysym(event.detail, KEYSYM_INDEX_UNSHIFTED),
                        state=event.state,
                    )
                )
                modifierState = event.state
            elif event.type == X.KeyRelease:
                events.append(
                    KeyEvent(
                        eventType=EventType.KEY_RELEASE,
                        keycode=event.detail,
                        keysym=display.keycode_to_keysym(event.detail, KEYSYM_INDEX_UNSHIFTED),
                        state=event.state,
                    )
                )
                modifierState = event.state

        return events, modifierState


class X11InputInjector(InputInjector):
    """Replays mouse and key events on an X11 display with XTest.

    Example:
        >>> injector = X11InputInjector(displayBackend=backend)  # doctest: +SKIP
        >>> injector.injectionReady_check()  # doctest: +SKIP
        True
    """

    def __init__(self, displayBackend: X11DisplayBackend) -> None:
        """Bind the injector to a display backend.

        Args:
            displayBackend: Backend whose display receives the events.
        """
        self._injector: EventInjector = EventInjector(
            displayManager=displayBackend.displayManager_get()
        )

    def injectionReady_check(self) -> bool:
        """Ask the X server whether XTest injection is available.

        Returns:
            True if the XTEST extension is present.

        Example:
            >>> injector.injectionReady_check()  # doctest: +SKIP
            True
        """
        return self._injector.xtestExtension_verify()

    def mouseEvent_inject(self, event: MouseEvent) -> None:
        """Replay one mouse event with XTest.

        Args:
            event: Event to replay, with its position in root-window pixels.

        Example:
            >>> injector.mouseEvent_inject(  # doctest: +SKIP
            ...     MouseEvent(eventType=EventType.MOUSE_MOVE, position=Position(x=10, y=20))
            ... )
        """
        self._injector.mouseEvent_inject(event)

    def keyEvent_inject(self, event: KeyEvent) -> None:
        """Replay one key event with XTest.

        Args:
            event: Key press or release to replay.

        Example:
            >>> injector.keyEvent_inject(  # doctest: +SKIP
            ...     KeyEvent(eventType=EventType.KEY_PRESS, keycode=38)
            ... )
        """
        self._injector.keyEvent_inject(event)
