"""Connect to an X11 display and control its pointer, keyboard and cursor.

This module owns the python-xlib connection that the rest of the X11 backend
shares. It reports screen geometry, warps the pointer, grabs and releases the
pointer and keyboard, and hides or restores the cursor while a remote screen
has control.

python-xlib does not implement the XFixes requests that hide a cursor, so the
native ``libX11`` and ``libXfixes`` libraries are loaded with ``ctypes`` when
this module is imported. They talk to the server over a second connection that
is opened on first use and kept for the life of the process, because XFixes
only restores a cursor on the connection that hid it. If either library is
missing a warning is logged and the python-xlib fallbacks are used instead.

Key components:
    - DisplayManager: the python-xlib connection and everything done over it.
    - x11Native_check: tell a native X11 session from Wayland, Crostini or
      Termux.
    - MOTION_ABSOLUTE: XTest ``detail`` value for an absolute pointer motion.

Typical usage:
    manager = DisplayManager(displayName=":0")
    manager.connection_establish()
    screen = manager.screenGeometry_get()
    manager.cursor_hide()
    manager.pointer_grab()
    ...
    manager.pointer_ungrab()
    manager.cursor_show()
    manager.connection_close()

Dependencies:
    python-xlib, with the XTest extension on the server for pointer motion.
    ``libX11.so.6`` and ``libXfixes.so.3`` are optional. When ``$PREFIX`` is
    set (Termux on Android) the X socket is looked for under
    ``$PREFIX/tmp/.X11-unix`` before ``/tmp/.X11-unix``. Positions are in
    pixels from the top-left corner of the root window.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import socket
from collections.abc import Callable
from typing import Protocol

from Xlib import X
from Xlib.display import Display
from Xlib.ext import xtest

from tx2tx.common.types import Position, Screen

logger = logging.getLogger(__name__)

LIBX11_SONAME: str = "libX11.so.6"
LIBXFIXES_SONAME: str = "libXfixes.so.3"

# XTest reads the detail of a MotionNotify as "relative": 0 means x and y are
# absolute root coordinates.
MOTION_ABSOLUTE: int = 0

# Second argument of XSync: 0 keeps queued events instead of discarding them.
XSYNC_KEEP_EVENTS: int = 0

# Glyph index of the X shape in the standard cursor font (X11/cursorfont.h).
# Each shape's mask is the glyph that follows it.
XC_X_CURSOR: int = 0
CURSOR_FONT_NAME: str = "cursor"

# Glyph cursor colours are 16-bit RGB: mid gray on white reads as "inactive".
REMOTE_CURSOR_FOREGROUND: tuple[int, int, int] = (32768, 32768, 32768)
REMOTE_CURSOR_BACKGROUND: tuple[int, int, int] = (65535, 65535, 65535)

BLANK_CURSOR_SIZE_PIXELS: int = 1
# Colours of the blank cursor; its empty mask keeps them from ever showing.
BLANK_CURSOR_COLOR: tuple[int, int, int] = (0, 0, 0)
BITMAP_DEPTH: int = 1

# With owner_events set, events for our own windows are still reported
# normally while the grab is active.
GRAB_OWNER_EVENTS: bool = True

libX11: ctypes.CDLL | None
libXfixes: ctypes.CDLL | None
try:
    libX11 = ctypes.CDLL(LIBX11_SONAME)
    libXfixes = ctypes.CDLL(LIBXFIXES_SONAME)
except OSError as e:
    logger.warning(f"Failed to load native XFixes library: {e}")
    libX11 = None
    libXfixes = None

# The native connection used for XFixes. XFixesShowCursor only undoes a hide
# made on the same connection, so it is opened once and never closed.
_xfixesDisplayPtr: int | None = None
_xfixesRootWindow: int | None = None


class _RootWindow(Protocol):
    """The part of a python-xlib root ``Window`` passed between cursor helpers.

    Attributes:
        change_attributes: Change window attributes given as keywords, such as
            ``cursor``.
    """

    change_attributes: Callable[..., object]


class _OverlayWindow(Protocol):
    """The part of a python-xlib ``Window`` used for the cursor overlay.

    Attributes:
        map: Make the window visible.
        unmap: Make the window invisible.
        configure: Change geometry or stacking, given as keywords.
    """

    map: Callable[[], object]
    unmap: Callable[[], object]
    configure: Callable[..., object]


def _xfixesCursor_hide(display: Display) -> bool:
    """Hide the cursor with the native XFixes library.

    The native connection is opened on the first call, to the same display
    as ``display``, and reused afterwards.

    Args:
        display: python-xlib connection, read only for the display name.

    Returns:
        True if the request was sent. False if the libraries are not loaded,
        the display could not be opened, or the call failed.
    """
    global _xfixesDisplayPtr, _xfixesRootWindow

    if libX11 is None or libXfixes is None:
        return False

    try:
        if _xfixesDisplayPtr is None:
            displayName = display.get_display_name()
            libX11.XOpenDisplay.restype = ctypes.c_void_p
            _xfixesDisplayPtr = libX11.XOpenDisplay(displayName.encode())

            if not _xfixesDisplayPtr:
                logger.warning("Failed to open display for XFixes")
                return False

            libX11.XDefaultRootWindow.restype = ctypes.c_ulong
            _xfixesRootWindow = libX11.XDefaultRootWindow(ctypes.c_void_p(_xfixesDisplayPtr))

        libXfixes.XFixesHideCursor(
            ctypes.c_void_p(_xfixesDisplayPtr),
            ctypes.c_ulong(_xfixesRootWindow),  # type: ignore[arg-type]  # None raises TypeError, handled below as a failed hide
        )
        libX11.XFlush(ctypes.c_void_p(_xfixesDisplayPtr))

        return True
    except Exception as e:
        logger.debug(f"Native XFixesHideCursor failed: {e}")
        return False


def _xfixesCursor_show() -> bool:
    """Show the cursor again with the native XFixes library.

    Uses the connection that ``_xfixesCursor_hide`` opened.

    Returns:
        True if the request was sent. False if the libraries are not loaded,
        no native connection has been opened, or the call failed.
    """
    if libX11 is None or libXfixes is None or _xfixesDisplayPtr is None:
        return False

    try:
        libXfixes.XFixesShowCursor(
            ctypes.c_void_p(_xfixesDisplayPtr),
            ctypes.c_ulong(_xfixesRootWindow),  # type: ignore[arg-type]  # None raises TypeError, handled below as a failed show
        )
        libX11.XFlush(ctypes.c_void_p(_xfixesDisplayPtr))

        return True
    except Exception as e:
        logger.debug(f"Native XFixesShowCursor failed: {e}")
        return False


def x11Native_check() -> bool:
    """Tell whether this process runs on a native X11 session.

    ``XDG_SESSION_TYPE`` decides when it says ``x11`` or ``wayland``.
    Otherwise a Wayland or sommelier (Crostini) compositor named in
    ``WAYLAND_DISPLAY``, or a Termux ``$PREFIX``, means the X server is not
    native.

    Returns:
        True for a native X11 session. False under Wayland, Crostini or
        Termux, or when ``DISPLAY`` is not set.

    Example:
        >>> x11Native_check()  # doctest: +SKIP
        True
    """
    sessionType = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if sessionType == "x11":
        return True
    elif sessionType == "wayland":
        return False

    waylandDisplay = os.environ.get("WAYLAND_DISPLAY", "")
    if "wayland" in waylandDisplay.lower() or "sommelier" in waylandDisplay.lower():
        return False

    if "PREFIX" in os.environ:
        prefix = os.environ.get("PREFIX", "")
        if "termux" in prefix or "com.termux" in prefix:
            # termux-x11 is an X server, but pointer warps and cursor hiding
            # do not behave as on a desktop server.
            return False

    return "DISPLAY" in os.environ


# Whether python-xlib's socket lookup has been wrapped for Termux already.
_termuxSocketLookupInstalled: bool = False


def _termuxSocketLookup_install() -> None:
    """Make python-xlib look for the X socket under ``$PREFIX/tmp`` first.

    python-xlib hard-codes ``/tmp/.X11-unix``, but Termux keeps its sockets
    under ``$PREFIX/tmp/.X11-unix``. This replaces
    ``Xlib.support.unix_connect.get_socket`` with a wrapper that tries the
    Termux path for unix connections and otherwise defers to the function it
    replaced. Nothing is changed if python-xlib is laid out differently. The
    wrapper is installed once per process, however often a display connects.
    """
    global _termuxSocketLookupInstalled
    if _termuxSocketLookupInstalled:
        return
    with contextlib.suppress(ImportError, AttributeError):
        from Xlib.support import unix_connect

        originalGetSocket: Callable[[str, object, object, int], object] = unix_connect.get_socket

        def _termuxSocket_get(dname: str, protocol: object, host: object, dno: int) -> object:
            """Open the X socket, preferring the Termux location.

            Args:
                dname: Display name as given to python-xlib.
                protocol: Protocol part of the display name, or a false value.
                host: Host part of the display name, or a false value.
                dno: Display number.

            Returns:
                A connected socket: to ``$PREFIX/tmp/.X11-unix/X<dno>`` if
                that path exists and the connection is a unix one, otherwise
                whatever the replaced function returns.
            """
            if protocol == "unix" or (not protocol and (not host or host == "unix")):
                termuxAddress = f"{os.environ['PREFIX']}/tmp/.X11-unix/X{dno}"
                if os.path.exists(termuxAddress):
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.connect(termuxAddress)
                    return s
            return originalGetSocket(dname, protocol, host, dno)

        unix_connect.get_socket = _termuxSocket_get
        _termuxSocketLookupInstalled = True


class DisplayManager:
    """The python-xlib connection to one X11 display, and what is done over it.

    Nothing is connected until ``connection_establish`` is called. The cursor
    is hidden in whichever way the session supports: native XFixes, a blank
    cursor on the root window, a gray X cursor on the root window, or a
    fullscreen overlay window carrying the gray X.

    Example:
        >>> manager = DisplayManager(displayName=":0")  # doctest: +SKIP
        >>> manager.connection_establish()  # doctest: +SKIP
        >>> manager.screenGeometry_get()  # doctest: +SKIP
        Screen(width=1920, height=1080)
        >>> manager.connection_close()  # doctest: +SKIP
    """

    def __init__(
        self,
        displayName: str | None = None,
        overlayEnabled: bool = False,
        x11native: bool = False,
    ) -> None:
        """Record how to connect; do not connect yet.

        Args:
            displayName: X display to open, such as ``":0"``. ``None`` uses
                ``$DISPLAY``.
            overlayEnabled: Hide the cursor by covering the screen with an
                overlay window that carries a gray X cursor, instead of
                hiding it natively.
            x11native: Treat the session as native X11 without asking
                ``x11Native_check``.
        """
        self._display: Display | None = None
        self._displayName: str | None = displayName
        self._overlayEnabled: bool = overlayEnabled
        self._x11native: bool = x11native
        self._cursorHidden: bool = False
        # python-xlib Cursor objects, created on first use and then reused.
        self._blankCursor: object | None = None
        self._remoteCursor: object | None = None
        self._cursorOverlayWindow: _OverlayWindow | None = None

    def connection_establish(self) -> None:
        """Open the connection to the X11 display.

        Under Termux (``$PREFIX`` set) python-xlib's socket lookup is patched
        first so that the socket under ``$PREFIX/tmp/.X11-unix`` is found.

        Example:
            >>> manager = DisplayManager()  # doctest: +SKIP
            >>> manager.connection_establish()  # doctest: +SKIP
        """
        if "PREFIX" in os.environ:
            _termuxSocketLookup_install()

        self._display = Display(self._displayName)

    def connection_close(self) -> None:
        """Close the connection to the X11 display, if one is open.

        Example:
            >>> manager.connection_close()  # doctest: +SKIP
        """
        if self._display is not None:
            self._display.close()
            self._display = None

    def display_get(self) -> Display:
        """Return the open python-xlib display.

        Returns:
            The connection opened by ``connection_establish``.

        Raises:
            RuntimeError: If the display is not connected.

        Example:
            >>> display = manager.display_get()  # doctest: +SKIP
            >>> display.screen().root.query_pointer().root_x  # doctest: +SKIP
            640
        """
        if self._display is None:
            raise RuntimeError("Not connected to X11 display")
        return self._display

    def screenGeometry_get(self) -> Screen:
        """Read the size of the root window.

        Returns:
            Width and height of the screen in pixels.

        Example:
            >>> manager.screenGeometry_get()  # doctest: +SKIP
            Screen(width=1920, height=1080)
        """
        display = self.display_get()
        screen = display.screen()
        root = screen.root
        geom = root.get_geometry()

        return Screen(width=geom.width, height=geom.height)

    def cursorPosition_set(self, position: Position) -> None:
        """Move the pointer to an absolute position, by two methods in turn.

        A pointer warp is honoured by native X servers and an XTest motion by
        Crostini and other Wayland-backed servers, and neither is reliable on
        both. Both are issued, and a failure of either is ignored.

        Args:
            position: Target in root-window pixels.

        Example:
            >>> manager.cursorPosition_set(Position(x=960, y=540))  # doctest: +SKIP
        """
        with contextlib.suppress(Exception):
            self.cursorPosition_setViaWarpPointer(position)
            self.connection_sync()

        with contextlib.suppress(Exception):
            self.cursorPosition_setViaXTest(position)
            self.connection_sync()

    def connection_sync(self) -> None:
        """Wait until the X server has processed everything sent so far.

        Syncs the python-xlib connection if it is open, then the native
        XFixes connection if one has been opened. A failure of the native
        sync is ignored.

        Example:
            >>> manager.cursor_hide()  # doctest: +SKIP
            >>> manager.connection_sync()  # doctest: +SKIP
        """
        if self._display:
            self._display.sync()

        if _xfixesDisplayPtr is not None and libX11 is not None:
            with contextlib.suppress(Exception):
                libX11.XSync(ctypes.c_void_p(_xfixesDisplayPtr), XSYNC_KEEP_EVENTS)

    def cursorPosition_setViaWarpPointer(self, position: Position) -> None:
        """Move the pointer with a WarpPointer request.

        Effective on native X11 only. The resulting position is read back
        and logged at debug level.

        Args:
            position: Target in root-window pixels.

        Example:
            >>> manager.cursorPosition_setViaWarpPointer(Position(x=0, y=0))  # doctest: +SKIP
        """
        display = self.display_get()
        screen = display.screen()
        root = screen.root

        logger.debug(f"[X11] warp_pointer to ({position.x}, {position.y})")
        root.warp_pointer(position.x, position.y)
        display.sync()

        pointerData = root.query_pointer()
        actualX = pointerData.root_x
        actualY = pointerData.root_y
        logger.debug(f"[X11] After warp: actual position = ({actualX}, {actualY})")

    def cursorPosition_setViaXTest(self, position: Position) -> None:
        """Move the pointer with an XTest fake motion event.

        Works where WarpPointer is ignored, such as Crostini and other
        Wayland-backed servers. The resulting position is read back and
        logged at debug level.

        Args:
            position: Target in root-window pixels.

        Example:
            >>> manager.cursorPosition_setViaXTest(Position(x=0, y=0))  # doctest: +SKIP
        """
        display = self.display_get()

        logger.debug(f"[X11] XTest fake_input MotionNotify to ({position.x}, {position.y})")
        xtest.fake_input(
            display, X.MotionNotify, detail=MOTION_ABSOLUTE, x=position.x, y=position.y
        )
        display.sync()

        screen = display.screen()
        root = screen.root
        pointerData = root.query_pointer()
        actualX = pointerData.root_x
        actualY = pointerData.root_y
        logger.debug(f"[X11] After XTest move: actual position = ({actualX}, {actualY})")

    def _blankCursor_create(self) -> object:
        """Return a fully transparent cursor, creating it on first use.

        Returns:
            The python-xlib cursor, or 0 if it could not be created.
        """
        if self._blankCursor is not None:
            return self._blankCursor

        display = self.display_get()
        screen = display.screen()
        root = screen.root

        try:
            pixmap = root.create_pixmap(
                BLANK_CURSOR_SIZE_PIXELS, BLANK_CURSOR_SIZE_PIXELS, BITMAP_DEPTH
            )
            gc = pixmap.create_gc(foreground=0, background=0)
            pixmap.fill_rectangle(gc, 0, 0, BLANK_CURSOR_SIZE_PIXELS, BLANK_CURSOR_SIZE_PIXELS)

            # The all-zero pixmap serves as both source and mask: an empty
            # mask makes every pixel of the cursor transparent, so the
            # colours are never shown.
            cursor: object = pixmap.create_cursor(
                pixmap, BLANK_CURSOR_COLOR, BLANK_CURSOR_COLOR, 0, 0
            )

            pixmap.free()
            gc.free()

            self._blankCursor = cursor
            return cursor
        except Exception as e:
            logger.error(f"Failed to create blank cursor: {e}")
            return 0

    def _remoteCursor_create(self) -> object:
        """Return a gray X cursor that marks remote control, creating it on first use.

        The glyph comes from the standard X11 cursor font, which every server
        provides.

        Returns:
            The python-xlib cursor, or 0 if it could not be created.
        """
        if self._remoteCursor is not None:
            return self._remoteCursor

        display = self.display_get()

        try:
            cursorFont = display.open_font(CURSOR_FONT_NAME)

            # The cursor font holds its own masks, so it is also the mask font.
            cursor: object = cursorFont.create_glyph_cursor(
                cursorFont,
                XC_X_CURSOR,
                XC_X_CURSOR + 1,
                REMOTE_CURSOR_FOREGROUND,
                REMOTE_CURSOR_BACKGROUND,
            )

            cursorFont.close()
            self._remoteCursor = cursor
            logger.debug("Created gray X cursor for remote mode")
            return cursor

        except Exception as e:
            logger.error(f"Failed to create gray X cursor: {e}")
            return 0

    def _cursorOverlay_create(self) -> _OverlayWindow | None:
        """Return the fullscreen overlay window, creating it on first use.

        The window exists only to carry the gray X cursor over the whole
        screen. It is created unmapped.

        Returns:
            The overlay window, or ``None`` if the cursor or the window could
            not be created.
        """
        if self._cursorOverlayWindow is not None:
            return self._cursorOverlayWindow

        display = self.display_get()
        screen = display.screen()
        root = screen.root

        try:
            cursor = self._remoteCursor_create()
            if not cursor:
                logger.error("Failed to create cursor for overlay")
                return None

            # override_redirect keeps the window manager from decorating or
            # placing the window. No events are selected: input is already
            # held by the pointer grab.
            overlayWindow: _OverlayWindow = root.create_window(
                0,
                0,
                screen.width_in_pixels,
                screen.height_in_pixels,
                0,
                screen.root_depth,
                X.InputOutput,
                X.CopyFromParent,
                background_pixel=0,
                override_redirect=True,
                cursor=cursor,
                event_mask=0,
            )
            self._cursorOverlayWindow = overlayWindow

            logger.debug("Created cursor overlay window")
            return overlayWindow

        except Exception as e:
            logger.error(f"Failed to create cursor overlay: {e}")
            self._cursorOverlayWindow = None
            return None

    def _cursorOverlay_show(self) -> bool:
        """Map the cursor overlay window and raise it above everything else.

        Returns:
            True if the overlay is now shown. False if it could not be
            created or mapped.
        """
        overlayWindow = self._cursorOverlay_create()
        if overlayWindow is None:
            return False

        try:
            display = self.display_get()
            overlayWindow.map()
            overlayWindow.configure(stack_mode=X.Above)
            display.sync()
            logger.info("Cursor overlay shown (gray X cursor active)")
            return True
        except Exception as e:
            logger.error(f"Failed to show cursor overlay: {e}")
            return False

    def _cursorOverlay_hide(self) -> None:
        """Unmap the cursor overlay window, if it exists.

        A failure is logged as a warning and otherwise ignored.
        """
        if self._cursorOverlayWindow is None:
            return

        try:
            display = self.display_get()
            self._cursorOverlayWindow.unmap()
            display.sync()
            logger.debug("Cursor overlay hidden")
        except Exception as e:
            logger.warning(f"Failed to hide cursor overlay: {e}")

    def cursor_hide(self) -> None:
        """Hide the cursor, or replace it with the remote-mode indicator.

        Does nothing if the cursor is already hidden. On native X11 without
        the overlay, native XFixes is tried first; otherwise the overlay is
        used if enabled. Both paths fall back to a blank cursor and then a
        gray X cursor on the root window. A warning is logged if every
        method fails.

        Example:
            >>> manager.cursor_hide()  # doctest: +SKIP
            >>> manager.pointer_grab()  # doctest: +SKIP
        """
        if self._cursorHidden:
            return

        display = self.display_get()
        root: _RootWindow = display.screen().root
        nativeX11: bool = self._x11native or x11Native_check()

        if nativeX11 and not self._overlayEnabled:
            hiddenOk: bool = self._cursorHideNative_try(display, root)
        else:
            hiddenOk = self._cursorHideWaylandLike_try(display, root)

        if not hiddenOk:
            logger.warning("All cursor hiding methods failed")

    def _cursorHideNative_try(self, display: Display, root: _RootWindow) -> bool:
        """Hide the cursor the native X11 way, with root-cursor fallbacks.

        Args:
            display: Open python-xlib display.
            root: Root window of the display.

        Returns:
            True if one of the methods hid the cursor.
        """
        logger.debug("Using native X11 cursor hiding methods")
        if _xfixesCursor_hide(display):
            self._cursorHidden = True
            logger.info("Cursor hidden (native XFixes via ctypes)")
            return True
        return self._cursorOnRoot_set(root, display, useBlank=True) or self._cursorOnRoot_set(
            root, display, useBlank=False
        )

    def _cursorHideWaylandLike_try(self, display: Display, root: _RootWindow) -> bool:
        """Hide the cursor in a way Wayland-backed servers and Crostini accept.

        Args:
            display: Open python-xlib display.
            root: Root window of the display.

        Returns:
            True if the overlay or one of the root-cursor fallbacks worked.
        """
        logger.debug("Using Crostini/Wayland cursor hiding methods")
        if self._overlayEnabled:
            if self._cursorOverlay_show():
                self._cursorHidden = True
                return True
        else:
            logger.debug("Overlay disabled, trying fallback methods")
        return self._cursorOnRoot_set(root, display, useBlank=True) or self._cursorOnRoot_set(
            root, display, useBlank=False
        )

    def _cursorOnRoot_set(self, root: _RootWindow, display: Display, useBlank: bool) -> bool:
        """Give the root window a blank cursor or the gray X cursor.

        Args:
            root: Root window of the display.
            display: Open python-xlib display.
            useBlank: True for the blank cursor, False for the gray X.

        Returns:
            True if the cursor was created and set on the root window.
        """
        try:
            cursor = self._blankCursor_create() if useBlank else self._remoteCursor_create()
            if not cursor:
                return False
            root.change_attributes(cursor=cursor)
            display.sync()
            self._cursorHidden = True
            if useBlank:
                logger.info("Cursor hidden (blank pixmap)")
            else:
                logger.info("Cursor set to gray X (remote mode indicator)")
            return True
        except Exception as e:
            if useBlank:
                logger.debug(f"Failed to set blank cursor: {e}")
            else:
                logger.debug(f"Failed to set gray X cursor: {e}")
            return False

    def cursor_show(self) -> None:
        """Restore the normal cursor after ``cursor_hide``.

        Does nothing if the cursor is not hidden. The overlay is unmapped,
        then native XFixes is asked to show the cursor; if that is not
        possible the root window's cursor is reset to the default.

        Example:
            >>> manager.pointer_ungrab()  # doctest: +SKIP
            >>> manager.cursor_show()  # doctest: +SKIP
        """
        if not self._cursorHidden:
            return

        display = self.display_get()
        screen = display.screen()
        root = screen.root

        self._cursorOverlay_hide()

        if _xfixesCursor_show():
            self._cursorHidden = False
            logger.debug("Cursor shown (native XFixes via ctypes)")
            return

        try:
            root.change_attributes(cursor=X.NONE)
            display.sync()
            self._cursorHidden = False
            logger.debug("Cursor shown (restored to default)")
        except Exception as e:
            logger.error(f"Failed to show cursor: {e}")

    def pointer_grab(self) -> None:
        """Grab the pointer so the local desktop stops seeing mouse events.

        Motion and button events are then delivered to this connection. The
        blank cursor is shown during the grab if the cursor is hidden and a
        blank cursor exists.

        Raises:
            RuntimeError: If the server refuses the grab.

        Example:
            >>> manager.pointer_grab()  # doctest: +SKIP
        """
        display = self.display_get()
        screen = display.screen()
        root = screen.root

        cursor = self._blankCursor if (self._cursorHidden and self._blankCursor) else X.NONE

        result = root.grab_pointer(
            GRAB_OWNER_EVENTS,
            X.PointerMotionMask | X.ButtonPressMask | X.ButtonReleaseMask,
            X.GrabModeAsync,
            X.GrabModeAsync,
            # No confine-to window: the pointer stays free to reach the edges.
            X.NONE,
            cursor,
            X.CurrentTime,
        )

        if result == X.GrabSuccess:
            display.sync()
            logger.debug("Pointer grabbed successfully")
        else:
            raise RuntimeError(f"Failed to grab pointer: result {result}")

    def pointer_ungrab(self) -> None:
        """Release the pointer grab, returning mouse events to the desktop.

        Example:
            >>> manager.pointer_ungrab()  # doctest: +SKIP
        """
        display = self.display_get()
        display.ungrab_pointer(X.CurrentTime)
        display.sync()
        logger.debug("Pointer ungrabbed")

    def keyboard_grab(self) -> None:
        """Grab the keyboard so the local desktop stops seeing key events.

        Raises:
            RuntimeError: If the server refuses the grab.

        Example:
            >>> manager.keyboard_grab()  # doctest: +SKIP
        """
        display = self.display_get()
        screen = display.screen()
        root = screen.root

        result = root.grab_keyboard(
            GRAB_OWNER_EVENTS,
            X.GrabModeAsync,
            X.GrabModeAsync,
            X.CurrentTime,
        )

        if result == X.GrabSuccess:
            display.sync()
            logger.debug("Keyboard grabbed successfully")
        else:
            raise RuntimeError(f"Failed to grab keyboard: result {result}")

    def keyboard_ungrab(self) -> None:
        """Release the keyboard grab, returning key events to the desktop.

        Example:
            >>> manager.keyboard_ungrab()  # doctest: +SKIP
        """
        display = self.display_get()
        display.ungrab_keyboard(X.CurrentTime)
        display.sync()
        logger.debug("Keyboard ungrabbed")
