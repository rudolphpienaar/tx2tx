"""X11 event injection using XTest extension"""

from __future__ import annotations

import logging
from typing import Any

from Xlib import X
from Xlib.ext import xtest

from tx2tx.common.types import KeyEvent, MouseEvent, Position
from tx2tx.x11.display import DisplayManager

logger = logging.getLogger(__name__)
_GLOBAL_SHORTCUT_MODIFIER_MASK: int = 0x4 | 0x8 | 0x40


class EventInjector:
    """Injects mouse and keyboard events into X11 using XTest extension"""

    def __init__(self, displayManager: DisplayManager) -> None:
        """Initialize event injector

        Args:
            displayManager: displayManager value.

        Returns:
            Result value.
        """
        self._displayManager: DisplayManager = displayManager

    def xtestExtension_verify(self) -> bool:
        """Verify XTest extension is available

        Args:
            None.

        Returns:
            Result value.
        """
        display = self._displayManager.display_get()
        extInfo = display.query_extension("XTEST")
        return extInfo is not None

    def mousePointer_move(self, position: Position) -> None:
        """Move mouse pointer to absolute position

        Args:
            position: position value.

        Returns:
            Result value.
        """
        display = self._displayManager.display_get()
        xtest.fake_input(display, X.MotionNotify, detail=0, x=position.x, y=position.y)
        # Removed sync() for performance - Xlib buffer will be flushed periodically

    def mouseButton_press(self, button: int) -> None:
        """Press mouse button

        Args:
            button: button value.

        Returns:
            Result value.
        """
        display = self._displayManager.display_get()
        xtest.fake_input(display, X.ButtonPress, detail=button)

    def mouseButton_release(self, button: int) -> None:
        """Release mouse button

        Args:
            button: button value.

        Returns:
            Result value.
        """
        display = self._displayManager.display_get()
        xtest.fake_input(display, X.ButtonRelease, detail=button)

    def mouseEvent_inject(self, event: MouseEvent) -> None:
        """Inject complete mouse event

        Args:
            event: event value.

        Returns:
            Result value.
        """
        from tx2tx.common.types import EventType

        display = self._displayManager.display_get()

        # Always move if position is provided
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
        """Press keyboard key

        Args:
            keycode: keycode value.

        Returns:
            Result value.
        """
        display = self._displayManager.display_get()
        xtest.fake_input(display, X.KeyPress, detail=keycode)

    def key_release(self, keycode: int) -> None:
        """Release keyboard key

        Args:
            keycode: keycode value.

        Returns:
            Result value.
        """
        display = self._displayManager.display_get()
        xtest.fake_input(display, X.KeyRelease, detail=keycode)

    def keyEvent_inject(self, event: KeyEvent) -> None:
        """Inject complete keyboard event

        Args:
            event: event value.

        Returns:
            Result value.
        """
        from tx2tx.common.types import EventType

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
        """Determine whether injection should force app-window focus first.

        Global desktop/window-manager shortcuts commonly rely on existing input
        focus and compositor/window-manager grabs. For events with Ctrl/Alt/Meta
        modifiers active, avoid forced focus reassignment before injection.

        Args:
            event: Key event to be injected.

        Returns:
            True when pointer-window focus should be forced.
        """
        state: int = event.state if event.state is not None else 0
        return (state & _GLOBAL_SHORTCUT_MODIFIER_MASK) == 0

    def pointerWindow_focus(self) -> None:
        """Focus the X11 child window currently under the pointer.

        This helps keep keyboard injection aligned with the user's active remote
        window instead of the terminal window that launched the client process.

        Returns:
            None.
        """
        display = self._displayManager.display_get()
        root = display.screen().root
        try:
            focusWindow = self.pointerLeafWindow_resolve(root)
            if focusWindow is None:
                return
            focusWindow.set_input_focus(X.RevertToParent, X.CurrentTime)
        except Exception as exc:
            logger.debug("Could not focus pointer window before key injection: %r", exc)

    def pointerLeafWindow_resolve(self, rootWindow: Any) -> Any | None:
        """Resolve the deepest pointer child window from root.

        Window managers may reparent client windows. The direct root child can be
        a frame window, while text input belongs to a deeper client child.
        This walk selects the deepest mapped child under the pointer.

        Args:
            rootWindow: X11 root window object.

        Returns:
            Deepest window under pointer, or None when unresolved.
        """
        currentWindow: Any = rootWindow
        deepestWindow: Any | None = None
        maxDepth: int = 16
        for _ in range(maxDepth):
            pointerReply: Any = currentWindow.query_pointer()
            childWindow: Any | None = getattr(pointerReply, "child", None)
            if childWindow is None or childWindow == 0:
                break
            deepestWindow = childWindow
            currentWindow = childWindow
        return deepestWindow
