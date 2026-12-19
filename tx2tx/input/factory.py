"""Build the display backend for a role from the backend's name.

The concrete backends are imported inside the factories, so a machine that
runs one backend never has to import the other's dependencies.

Key components:
    - serverBackend_create: a display backend with an input capturer.
    - clientBackend_create: a display backend with an input injector.

Typical usage:
    display, injector = clientBackend_create("x11", displayName=None, waylandHelper=None)
    display.connection_establish()

Dependencies:
    tx2tx.input.backend for the protocols; tx2tx.x11, tx2tx.wayland or
    tx2tx.macos for whichever backend is requested. macOS is a server
    backend only. Backend names are matched without regard
    to case.
"""

from __future__ import annotations

from tx2tx.input.backend import DisplayBackend, InputCapturer, InputInjector

BACKEND_X11: str = "x11"
BACKEND_WAYLAND: str = "wayland"
BACKEND_MACOS: str = "macos"
POINTER_PROVIDER_HELPER: str = "helper"


def serverBackend_create(
    backendName: str,
    displayName: str | None,
    overlayEnabled: bool,
    x11native: bool,
    waylandHelper: str | None,
    waylandScreenWidth: int | None,
    waylandScreenHeight: int | None,
    waylandPointerProvider: str = POINTER_PROVIDER_HELPER,
    waylandGnomeBridgeSocket: str | None = None,
) -> tuple[DisplayBackend, InputCapturer]:
    """Create the display backend and input capturer the server runs on.

    Args:
        backendName: ``"x11"``, ``"wayland"`` or ``"macos"``, in any case.
        displayName: X11 display name, or None for ``$DISPLAY``. X11 only.
        overlayEnabled: Whether an overlay window hides the cursor. X11 only.
        x11native: Whether the session is native X11. X11 only.
        waylandHelper: Command that starts the Wayland helper. Wayland only.
        waylandScreenWidth: Screen width override in pixels, or None. Wayland
            only.
        waylandScreenHeight: Screen height override in pixels, or None.
            Wayland only.
        waylandPointerProvider: Source of pointer coordinates: ``"helper"``,
            ``"gnome"`` or ``"gnome_bridge"``. Wayland only.
        waylandGnomeBridgeSocket: Socket path of the GNOME bridge, or None.
            Wayland only.

    Returns:
        The display backend, not yet connected, and a capturer bound to it.

    Raises:
        ValueError: If ``backendName`` is not X11, Wayland or macOS.

    Example:
        >>> display, capturer = serverBackend_create(  # doctest: +SKIP
        ...     "x11",
        ...     displayName=None,
        ...     overlayEnabled=False,
        ...     x11native=True,
        ...     waylandHelper=None,
        ...     waylandScreenWidth=None,
        ...     waylandScreenHeight=None,
        ... )
    """
    backend: str = backendName.lower()

    if backend == BACKEND_X11:
        from tx2tx.x11.backend import X11DisplayBackend, X11InputCapturer

        x11Display: X11DisplayBackend = X11DisplayBackend(
            displayName=displayName, overlayEnabled=overlayEnabled, x11native=x11native
        )
        return x11Display, X11InputCapturer(displayBackend=x11Display)

    if backend == BACKEND_WAYLAND:
        from tx2tx.wayland.backend import WaylandDisplayBackend, WaylandInputCapturer

        waylandDisplay: WaylandDisplayBackend = WaylandDisplayBackend(
            helperCommand=waylandHelper,
            screenWidth=waylandScreenWidth,
            screenHeight=waylandScreenHeight,
            pointerProvider=waylandPointerProvider,
            gnomeBridgeSocket=waylandGnomeBridgeSocket,
        )
        return waylandDisplay, WaylandInputCapturer(displayBackend=waylandDisplay)

    if backend == BACKEND_MACOS:
        from tx2tx.macos.backend import MacDisplayBackend, MacInputCapturer

        macDisplay: MacDisplayBackend = MacDisplayBackend()
        return macDisplay, MacInputCapturer(displayBackend=macDisplay)

    raise ValueError(f"Unsupported backend '{backendName}'. Supported: x11, wayland, macos.")


def clientBackend_create(
    backendName: str,
    displayName: str | None,
    waylandHelper: str | None,
) -> tuple[DisplayBackend, InputInjector]:
    """Create the display backend and input injector the client runs on.

    Args:
        backendName: ``"x11"`` or ``"wayland"``, in any case.
        displayName: X11 display name, or None for ``$DISPLAY``. X11 only.
        waylandHelper: Command that starts the Wayland helper. Wayland only.

    Returns:
        The display backend, not yet connected, and an injector bound to it.

    Raises:
        ValueError: If ``backendName`` is neither X11 nor Wayland. macOS has
            no injector, so it cannot be a client.

    Example:
        >>> display, injector = clientBackend_create(  # doctest: +SKIP
        ...     "x11", displayName=None, waylandHelper=None
        ... )
    """
    backend: str = backendName.lower()

    if backend == BACKEND_X11:
        from tx2tx.x11.backend import X11DisplayBackend, X11InputInjector

        x11Display: X11DisplayBackend = X11DisplayBackend(displayName=displayName)
        return x11Display, X11InputInjector(displayBackend=x11Display)

    if backend == BACKEND_WAYLAND:
        from tx2tx.wayland.backend import WaylandDisplayBackend, WaylandInputInjector

        waylandDisplay: WaylandDisplayBackend = WaylandDisplayBackend(
            helperCommand=waylandHelper,
            screenWidth=None,
            screenHeight=None,
            pointerProvider=POINTER_PROVIDER_HELPER,
        )
        return waylandDisplay, WaylandInputInjector(displayBackend=waylandDisplay)

    raise ValueError(f"Unsupported backend '{backendName}'. Supported: x11, wayland.")
