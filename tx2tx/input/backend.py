"""What tx2tx requires of a display backend, stated as protocols.

The server and client runtimes never name X11 or Wayland. They are written
against the three protocols here, and each backend package supplies classes
that satisfy them structurally.

Key components:
    - InputEvent: a mouse or key event.
    - DisplayBackend: connection, geometry, pointer, grabs and cursor control.
    - InputCapturer: reads pending input events; used by the server.
    - InputInjector: replays input events; used by the client.

Typical usage:
    def pointer_center(backend: DisplayBackend) -> None:
        screen = backend.screenGeometry_get()
        backend.cursorPosition_set(Position(x=screen.width // 2, y=screen.height // 2))

Dependencies:
    tx2tx.common.types. Positions are in pixels on the backend's own screen,
    origin at the top-left corner.
"""

from __future__ import annotations

from typing import Protocol

from tx2tx.common.types import KeyEvent, MouseEvent, PointerDelta, Position, Screen

InputEvent = MouseEvent | KeyEvent


class DisplayBackend(Protocol):
    """A connection to a display: its geometry, pointer, grabs and cursor.

    Example:
        >>> backend, capturer = serverBackend_create(...)  # doctest: +SKIP
        >>> backend.connection_establish()  # doctest: +SKIP
        >>> backend.screenGeometry_get()  # doctest: +SKIP
        Screen(width=1920, height=1080)
    """

    def connection_establish(self) -> None:
        """Connect to the display; every other method requires this first.

        Example:
            >>> backend.connection_establish()  # doctest: +SKIP
        """

    def connection_close(self) -> None:
        """Disconnect from the display and release what the backend holds.

        Example:
            >>> backend.connection_close()  # doctest: +SKIP
        """

    def connection_sync(self) -> None:
        """Flush pending requests and wait until the display has processed them.

        Example:
            >>> backend.connection_sync()  # doctest: +SKIP
        """

    def screenGeometry_get(self) -> Screen:
        """Read the size of the screen.

        Returns:
            Width and height of the screen in pixels.

        Example:
            >>> backend.screenGeometry_get()  # doctest: +SKIP
            Screen(width=1920, height=1080)
        """

    def pointerPosition_get(self) -> Position:
        """Read where the pointer is now.

        Returns:
            Pointer position in pixels.

        Example:
            >>> backend.pointerPosition_get()  # doctest: +SKIP
            Position(x=960, y=540)
        """

    def pointerDelta_read(self, anchor: Position) -> PointerDelta:
        """Read how far the pointer moved since the last reading.

        Used while a client has control: the local pointer is grabbed and
        hidden, and only its movement matters. A backend that can only see
        absolute positions measures from ``anchor`` and puts the pointer
        back there, so it never runs out of screen; a backend that receives
        raw device motion reports that and ignores ``anchor``.

        Args:
            anchor: Where the hidden pointer is parked, in pixels.

        Returns:
            Movement since the previous call, in pixels.

        Example:
            >>> backend.pointerDelta_read(Position(x=960, y=540))  # doctest: +SKIP
            PointerDelta(dx=4, dy=-2)
        """

    def cursorPosition_set(self, position: Position) -> None:
        """Move the pointer.

        Args:
            position: Destination in pixels.

        Example:
            >>> backend.cursorPosition_set(Position(x=960, y=540))  # doctest: +SKIP
        """

    def pointer_grab(self) -> None:
        """Take pointer input away from the local desktop.

        Example:
            >>> backend.pointer_grab()  # doctest: +SKIP
        """

    def pointer_ungrab(self) -> None:
        """Give pointer input back to the local desktop.

        Example:
            >>> backend.pointer_ungrab()  # doctest: +SKIP
        """

    def keyboard_grab(self) -> None:
        """Take keyboard input away from the local desktop.

        Example:
            >>> backend.keyboard_grab()  # doctest: +SKIP
        """

    def keyboard_ungrab(self) -> None:
        """Give keyboard input back to the local desktop.

        Example:
            >>> backend.keyboard_ungrab()  # doctest: +SKIP
        """

    def cursor_hide(self) -> None:
        """Hide the cursor while another screen has control.

        Example:
            >>> backend.cursor_hide()  # doctest: +SKIP
        """

    def cursor_show(self) -> None:
        """Show the cursor again.

        Example:
            >>> backend.cursor_show()  # doctest: +SKIP
        """

    def sessionNative_check(self) -> bool:
        """Report whether the backend runs on a native session of its kind.

        Returns:
            True on a native session; False when the display is nested or
            emulated, as under Crostini.

        Example:
            >>> backend.sessionNative_check()  # doctest: +SKIP
            True
        """


class InputCapturer(Protocol):
    """A source of the input events that occur on the server's display.

    Example:
        >>> backend, capturer = serverBackend_create(...)  # doctest: +SKIP
        >>> events, modifierState = capturer.inputEvents_read()  # doctest: +SKIP
    """

    def inputEvents_read(self) -> tuple[list[InputEvent], int]:
        """Read the input events that arrived since the last call.

        Returns:
            The pending events in arrival order, empty if there are none, and
            the current modifier mask.

        Example:
            >>> events, modifierState = capturer.inputEvents_read()  # doctest: +SKIP
        """


class InputInjector(Protocol):
    """A sink that replays input events on the client's display.

    Example:
        >>> backend, injector = clientBackend_create(...)  # doctest: +SKIP
        >>> injector.keyEvent_inject(KeyEvent(EventType.KEY_PRESS, keycode=38))  # doctest: +SKIP
    """

    def injectionReady_check(self) -> bool:
        """Report whether events can be injected on this display.

        Returns:
            True if injection is supported and available.

        Example:
            >>> injector.injectionReady_check()  # doctest: +SKIP
            True
        """

    def mouseEvent_inject(self, event: MouseEvent) -> None:
        """Replay a pointer motion or button event.

        Args:
            event: Event to replay, located in this display's pixels.

        Example:
            >>> injector.mouseEvent_inject(  # doctest: +SKIP
            ...     MouseEvent(EventType.MOUSE_MOVE, position=Position(x=10, y=20))
            ... )
        """

    def keyEvent_inject(self, event: KeyEvent) -> None:
        """Replay a key press or release.

        Args:
            event: Event to replay.

        Example:
            >>> press = KeyEvent(EventType.KEY_PRESS, keycode=38)  # doctest: +SKIP
            >>> injector.keyEvent_inject(press)  # doctest: +SKIP
        """
