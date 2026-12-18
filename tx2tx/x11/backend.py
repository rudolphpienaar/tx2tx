"""X11 backend implementations for display, capture, and injection."""

from __future__ import annotations

from Xlib import X

from tx2tx.common.types import EventType, KeyEvent, MouseEvent, Position, Screen
from tx2tx.input.backend import DisplayBackend, InputCapturer, InputEvent, InputInjector
from tx2tx.x11.display import DisplayManager, x11Native_check
from tx2tx.x11.injector import EventInjector


class X11DisplayBackend(DisplayBackend):
    """Display backend backed by X11."""

    def __init__(
        self,
        displayName: str | None = None,
        overlayEnabled: bool = False,
        x11native: bool = False,
    ) -> None:
        """Initialize X11 display backend.

        Args:
            displayName: displayName value.
            overlayEnabled: overlayEnabled value.
            x11native: x11native value.

        Returns:
            Result value.
        """
        self._displayManager: DisplayManager = DisplayManager(
            displayName=displayName,
            overlayEnabled=overlayEnabled,
            x11native=x11native,
        )

    def connection_establish(self) -> None:
        """Establish connection to the X11 display.

        Args:
            None.

        Returns:
            Result value.
        """
        """Establish connection to the X11 display."""
        self._displayManager.connection_establish()

    def connection_close(self) -> None:
        """Close connection to the X11 display.

        Args:
            None.

        Returns:
            Result value.
        """
        """Close connection to the X11 display."""
        self._displayManager.connection_close()

    def connection_sync(self) -> None:
        """Flush and synchronize the X11 connection.

        Args:
            None.

        Returns:
            Result value.
        """
        """Flush and synchronize the X11 connection."""
        self._displayManager.connection_sync()

    def screenGeometry_get(self) -> Screen:
        """Return screen geometry for the X11 display.

        Args:
            None.

        Returns:
            Screen geometry.
        """
        """Return screen geometry for the X11 display."""
        return self._displayManager.screenGeometry_get()

    def pointerPosition_get(self) -> Position:
        """Return current pointer position from X11.

        Args:
            None.

        Returns:
            Pointer position.
        """
        """Return current pointer position from X11."""
        display = self._displayManager.display_get()
        screen = display.screen()
        root = screen.root
        pointerData = root.query_pointer()
        return Position(x=pointerData.root_x, y=pointerData.root_y)

    def cursorPosition_set(self, position: Position) -> None:
        """Set cursor position in X11.

        Args:
            position: position value.

        Returns:
            Result value.
        """
        """Set cursor position in X11."""
        self._displayManager.cursorPosition_set(position)

    def pointer_grab(self) -> None:
        """Grab the pointer at the X11 level.

        Args:
            None.

        Returns:
            Result value.
        """
        """Grab the pointer at the X11 level."""
        self._displayManager.pointer_grab()

    def pointer_ungrab(self) -> None:
        """Release the pointer grab in X11.

        Args:
            None.

        Returns:
            Result value.
        """
        """Release the pointer grab in X11."""
        self._displayManager.pointer_ungrab()

    def keyboard_grab(self) -> None:
        """Grab the keyboard at the X11 level.

        Args:
            None.

        Returns:
            Result value.
        """
        """Grab the keyboard at the X11 level."""
        self._displayManager.keyboard_grab()

    def keyboard_ungrab(self) -> None:
        """Release the keyboard grab in X11.

        Args:
            None.

        Returns:
            Result value.
        """
        """Release the keyboard grab in X11."""
        self._displayManager.keyboard_ungrab()

    def cursor_hide(self) -> None:
        """Hide the cursor in X11.

        Args:
            None.

        Returns:
            Result value.
        """
        """Hide the cursor in X11."""
        self._displayManager.cursor_hide()

    def cursor_show(self) -> None:
        """Show the cursor in X11.

        Args:
            None.

        Returns:
            Result value.
        """
        """Show the cursor in X11."""
        self._displayManager.cursor_show()

    def sessionNative_check(self) -> bool:
        """Return True if the session is native X11.

        Args:
            None.

        Returns:
            True if session is native.
        """
        """Return True if the session is native X11."""
        return x11Native_check()

    def displayManager_get(self) -> DisplayManager:
        """Access underlying DisplayManager (X11-specific).

        Args:
            None.

        Returns:
            Result value.
        """
        """Access underlying DisplayManager (X11-specific)."""
        return self._displayManager


class X11InputCapturer(InputCapturer):
    """Input capturer using X11 events."""

    def __init__(self, displayBackend: X11DisplayBackend) -> None:
        """Initialize X11 input capturer.

        Args:
            displayBackend: displayBackend value.

        Returns:
            Result value.
        """
        self._displayBackend: X11DisplayBackend = displayBackend

    def inputEvents_read(self) -> tuple[list[InputEvent], int]:
        """Read pending X11 input events.

        Args:
            None.

        Returns:
            Tuple of input events and modifier state.
        """
        display = self._displayBackend.displayManager_get().display_get()
        events: list[InputEvent] = []
        modifierState = 0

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
                        keysym=display.keycode_to_keysym(event.detail, 0),
                        state=event.state,
                    )
                )
                modifierState = event.state
            elif event.type == X.KeyRelease:
                events.append(
                    KeyEvent(
                        eventType=EventType.KEY_RELEASE,
                        keycode=event.detail,
                        keysym=display.keycode_to_keysym(event.detail, 0),
                        state=event.state,
                    )
                )
                modifierState = event.state

        return events, modifierState


class X11InputInjector(InputInjector):
    """Input injector using X11 XTest."""

    def __init__(self, displayBackend: X11DisplayBackend) -> None:
        """Initialize X11 input injector.

        Args:
            displayBackend: displayBackend value.

        Returns:
            Result value.
        """
        self._displayBackend: X11DisplayBackend = displayBackend
        self._injector: EventInjector = EventInjector(
            displayManager=displayBackend.displayManager_get()
        )

    def injectionReady_check(self) -> bool:
        """Return True if XTest injection is available.

        Args:
            None.

        Returns:
            True if input injection is supported.
        """
        """Return True if XTest injection is available."""
        return self._injector.xtestExtension_verify()

    def mouseEvent_inject(self, event: MouseEvent) -> None:
        """Inject a mouse event via X11 XTest.

        Args:
            event: event value.

        Returns:
            Result value.
        """
        """Inject a mouse event via X11 XTest."""
        self._injector.mouseEvent_inject(event)

    def keyEvent_inject(self, event: KeyEvent) -> None:
        """Inject a key event via X11 XTest.

        Args:
            event: event value.

        Returns:
            Result value.
        """
        """Inject a key event via X11 XTest."""
        self._injector.keyEvent_inject(event)
