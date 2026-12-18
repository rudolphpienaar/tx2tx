"""Inject mouse and keyboard events into an X11 display with XTest.

A client receives input events from the server and replays them on its own
display. This module turns those events into XTest fake input requests, and
before a plain key event moves the input focus to the window under the
pointer, so that typing lands where the remote pointer is.

Key components:
    - EventInjector: replays ``MouseEvent`` and ``KeyEvent`` values over a
      ``DisplayManager`` connection.
    - XPointerWindow: the part of a python-xlib window the focus logic uses.

Typical usage:
    manager = DisplayManager()
    manager.connection_establish()
    injector = EventInjector(displayManager=manager)
    if injector.xtestExtension_verify():
        injector.keyEvent_inject(KeyEvent(eventType=EventType.KEY_PRESS, keycode=38))

Dependencies:
    python-xlib and an X server with the XTEST extension. Positions are
    absolute root-window pixels; keycodes and keysyms are X11 values.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Protocol

from Xlib import X
from Xlib.ext import xtest

from tx2tx.common.types import EventType, KeyEvent, MouseEvent, Position
from tx2tx.x11.display import MOTION_ABSOLUTE, DisplayManager

logger = logging.getLogger(__name__)

# Ctrl, Alt and Super chords are usually desktop or window-manager shortcuts.
_GLOBAL_SHORTCUT_MODIFIER_MASK: int = X.ControlMask | X.Mod1Mask | X.Mod4Mask

# Reparenting window managers nest a client a few frames deep; the bound only
# stops a walk that never reaches a leaf.
POINTER_WALK_DEPTH_MAX: int = 16


class XPointerWindow(Protocol):
    """The part of a python-xlib ``Window`` used to find and focus a window.

    Attributes:
        query_pointer: Ask where the pointer is; the reply's ``child`` is the
            child window under the pointer, or 0.
        set_input_focus: Give the window the input focus, with a revert-to
            mode and a timestamp.

    Example:
        >>> root: XPointerWindow = display.screen().root  # doctest: +SKIP
        >>> root.query_pointer().child  # doctest: +SKIP
        <Window 0x00400007>
    """

    query_pointer: Callable[[], object]
    set_input_focus: Callable[[int, int], object]


class EventInjector:
    """Replays mouse and keyboard events on an X11 display with XTest.

    Example:
        >>> injector = EventInjector(displayManager=manager)  # doctest: +SKIP
        >>> injector.mouseEvent_inject(  # doctest: +SKIP
        ...     MouseEvent(eventType=EventType.MOUSE_MOVE, position=Position(x=10, y=20))
        ... )
    """

    def __init__(self, displayManager: DisplayManager) -> None:
        """Bind the injector to a display connection.

        Args:
            displayManager: Manager whose display receives the events. It
                must be connected before anything is injected.
        """
        self._displayManager: DisplayManager = displayManager

    def xtestExtension_verify(self) -> bool:
        """Ask the X server whether it has the XTEST extension.

        Returns:
            True if the extension is present, so injection can work.

        Example:
            >>> injector.xtestExtension_verify()  # doctest: +SKIP
            True
        """
        display = self._displayManager.display_get()
        extInfo = display.query_extension("XTEST")
        return extInfo is not None

    def mousePointer_move(self, position: Position) -> None:
        """Queue a pointer motion to an absolute position.

        The request is not synced here: motion is frequent, and the caller
        syncs once per event.

        Args:
            position: Target in root-window pixels.

        Example:
            >>> injector.mousePointer_move(Position(x=100, y=200))  # doctest: +SKIP
        """
        display = self._displayManager.display_get()
        xtest.fake_input(
            display, X.MotionNotify, detail=MOTION_ABSOLUTE, x=position.x, y=position.y
        )

    def mouseButton_press(self, button: int) -> None:
        """Queue a mouse button press.

        Args:
            button: X11 button number, 1 for the left button.

        Example:
            >>> injector.mouseButton_press(1)  # doctest: +SKIP
        """
        display = self._displayManager.display_get()
        xtest.fake_input(display, X.ButtonPress, detail=button)

    def mouseButton_release(self, button: int) -> None:
        """Queue a mouse button release.

        Args:
            button: X11 button number, 1 for the left button.

        Example:
            >>> injector.mouseButton_release(1)  # doctest: +SKIP
        """
        display = self._displayManager.display_get()
        xtest.fake_input(display, X.ButtonRelease, detail=button)

    def mouseEvent_inject(self, event: MouseEvent) -> None:
        """Replay one mouse event and sync the display.

        The pointer is moved first whenever the event carries a position,
        then a button event presses or releases its button. A failed sync is
        logged as a warning and otherwise ignored.

        Args:
            event: Event to replay. A button event without a button only
                moves the pointer.

        Raises:
            ValueError: If a ``MOUSE_MOVE`` event has no position.

        Example:
            >>> injector.mouseEvent_inject(  # doctest: +SKIP
            ...     MouseEvent(
            ...         eventType=EventType.MOUSE_BUTTON_PRESS,
            ...         position=Position(x=100, y=200),
            ...         button=1,
            ...     )
            ... )
        """
        display = self._displayManager.display_get()

        if event.position:
            self.mousePointer_move(event.position)

        if event.eventType == EventType.MOUSE_MOVE:
            if not event.position:
                raise ValueError("MOUSE_MOVE event requires position field for injection")
        elif event.eventType == EventType.MOUSE_BUTTON_PRESS and event.button:
            self.mouseButton_press(event.button)
        elif event.eventType == EventType.MOUSE_BUTTON_RELEASE and event.button:
            self.mouseButton_release(event.button)

        try:
            display.sync()
        except Exception as exc:
            logger.warning("X11 sync failed after key injection: %r", exc)

    def key_press(self, keycode: int) -> None:
        """Queue a key press.

        Args:
            keycode: X11 keycode on this display.

        Example:
            >>> injector.key_press(38)  # doctest: +SKIP
        """
        display = self._displayManager.display_get()
        xtest.fake_input(display, X.KeyPress, detail=keycode)

    def key_release(self, keycode: int) -> None:
        """Queue a key release.

        Args:
            keycode: X11 keycode on this display.

        Example:
            >>> injector.key_release(38)  # doctest: +SKIP
        """
        display = self._displayManager.display_get()
        xtest.fake_input(display, X.KeyRelease, detail=keycode)

    def keyEvent_inject(self, event: KeyEvent) -> None:
        """Replay one key event and sync the display.

        If the event carries a keysym that this display maps to a keycode,
        that keycode is used, because keycodes differ between keyboards;
        otherwise the event's own keycode is used. Unless a shortcut modifier
        is held, the window under the pointer is focused first.

        Args:
            event: Key press or release to replay.

        Example:
            >>> injector.keyEvent_inject(  # doctest: +SKIP
            ...     KeyEvent(eventType=EventType.KEY_PRESS, keycode=38, keysym=0x0061)
            ... )
        """
        display = self._displayManager.display_get()

        keycode = event.keycode
        if event.keysym is not None:
            mapped = display.keysym_to_keycode(event.keysym)
            if mapped:
                keycode = mapped

        if self.forceFocusForKeyEvent_check(event):
            self.pointerWindow_focus()

        if event.eventType == EventType.KEY_PRESS:
            self.key_press(keycode)
        elif event.eventType == EventType.KEY_RELEASE:
            self.key_release(keycode)

        display.sync()

    def forceFocusForKeyEvent_check(self, event: KeyEvent) -> bool:
        """Decide whether to focus the window under the pointer before a key.

        Desktop and window-manager shortcuts rely on the existing focus and
        on the window manager's own grabs, so focus is left alone while
        Ctrl, Alt or Super is held.

        Args:
            event: Key event about to be injected.

        Returns:
            True if the pointer window should be focused first.

        Example:
            >>> altTab = KeyEvent(  # doctest: +SKIP
            ...     eventType=EventType.KEY_PRESS, keycode=23, state=0x8
            ... )
            >>> injector.forceFocusForKeyEvent_check(altTab)  # doctest: +SKIP
            False
        """
        state: int = event.state if event.state is not None else 0
        return (state & _GLOBAL_SHORTCUT_MODIFIER_MASK) == 0

    def pointerWindow_focus(self) -> None:
        """Give the input focus to the window under the pointer.

        This keeps injected typing in the window the remote pointer is over,
        instead of the terminal that launched the client. If there is no
        window under the pointer nothing happens; a failure is logged at
        debug level and otherwise ignored.

        Example:
            >>> injector.pointerWindow_focus()  # doctest: +SKIP
        """
        display = self._displayManager.display_get()
        root: XPointerWindow = display.screen().root
        try:
            focusWindow = self.pointerLeafWindow_resolve(root)
            if focusWindow is None:
                return
            focusWindow.set_input_focus(X.RevertToParent, X.CurrentTime)
        except Exception as exc:
            logger.debug("Could not focus pointer window before key injection: %r", exc)

    def pointerLeafWindow_resolve(self, rootWindow: XPointerWindow) -> XPointerWindow | None:
        """Find the deepest window under the pointer.

        A window manager may reparent a client into a frame, so the root's
        direct child can be the frame while text input belongs to a window
        further down. The walk follows the pointer's child window from the
        root, at most ``POINTER_WALK_DEPTH_MAX`` levels.

        Args:
            rootWindow: Root window of the display.

        Returns:
            The deepest window found under the pointer, or ``None`` if the
            pointer is over the bare root.

        Example:
            >>> root = display.screen().root  # doctest: +SKIP
            >>> injector.pointerLeafWindow_resolve(root)  # doctest: +SKIP
            <Window 0x00400007>
        """
        currentWindow: XPointerWindow = rootWindow
        deepestWindow: XPointerWindow | None = None
        for _ in range(POINTER_WALK_DEPTH_MAX):
            pointerReply: object = currentWindow.query_pointer()
            childWindow: XPointerWindow | None = getattr(pointerReply, "child", None)
            if childWindow is None or childWindow == 0:
                break
            deepestWindow = childWindow
            currentWindow = childWindow
        return deepestWindow
