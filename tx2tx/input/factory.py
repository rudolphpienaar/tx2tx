"""Backend factory functions."""

from __future__ import annotations

from tx2tx.input.backend import DisplayBackend, InputCapturer, InputInjector


def serverBackend_create(
    backendName: str,
    displayName: str | None,
    overlayEnabled: bool,
    x11native: bool,
    waylandHelper: str | None,
    waylandScreenWidth: int | None,
    waylandScreenHeight: int | None,
    waylandPointerProvider: str = "helper",
    waylandGnomeBridgeSocket: str | None = None,
) -> tuple[DisplayBackend, InputCapturer]:
    """Create server-side backend components.

    Args:
        backendName: Backend identifier (e.g., "x11", "wayland")
        displayName: Display name (backend-specific)
        overlayEnabled: Overlay window toggle (X11 only)
        x11native: Native X11 flag (X11 only)
        waylandHelper: Helper command for Wayland backend
        waylandScreenWidth: Optional screen width override (Wayland)
        waylandScreenHeight: Optional screen height override (Wayland)
        waylandPointerProvider: Wayland pointer coordinate provider
        waylandGnomeBridgeSocket: GNOME truth-bridge socket path (Wayland)

    Returns:
        Tuple of (DisplayBackend, InputCapturer)
    """
    backend = backendName.lower()

    if backend == "x11":
        from tx2tx.x11.backend import X11DisplayBackend, X11InputCapturer

        displayBackend = X11DisplayBackend(
            displayName=displayName, overlayEnabled=overlayEnabled, x11native=x11native
        )
        capturer = X11InputCapturer(displayBackend=displayBackend)
        return displayBackend, capturer

    if backend == "wayland":
        from tx2tx.wayland.backend import WaylandDisplayBackend, WaylandInputCapturer

        displayBackend = WaylandDisplayBackend(
            helperCommand=waylandHelper,
            screenWidth=waylandScreenWidth,
            screenHeight=waylandScreenHeight,
            pointerProvider=waylandPointerProvider,
            gnomeBridgeSocket=waylandGnomeBridgeSocket,
        )
        capturer = WaylandInputCapturer(displayBackend=displayBackend)
        return displayBackend, capturer

    raise ValueError(f"Unsupported backend '{backendName}'. Supported: x11, wayland.")


def clientBackend_create(
    backendName: str,
    displayName: str | None,
    waylandHelper: str | None,
) -> tuple[DisplayBackend, InputInjector]:
    """Create client-side backend components.

    Args:
        backendName: Backend identifier (e.g., "x11", "wayland")
        displayName: Display name (backend-specific)
        waylandHelper: Helper command for Wayland backend

    Returns:
        Tuple of (DisplayBackend, InputInjector)
    """
    backend = backendName.lower()

    if backend == "x11":
        from tx2tx.x11.backend import X11DisplayBackend, X11InputInjector

        displayBackend = X11DisplayBackend(displayName=displayName)
        injector = X11InputInjector(displayBackend=displayBackend)
        return displayBackend, injector

    if backend == "wayland":
        from tx2tx.wayland.backend import WaylandDisplayBackend, WaylandInputInjector

        displayBackend = WaylandDisplayBackend(
            helperCommand=waylandHelper,
            screenWidth=None,
            screenHeight=None,
            pointerProvider="helper",
        )
        injector = WaylandInputInjector(displayBackend=displayBackend)
        return displayBackend, injector

    raise ValueError(f"Unsupported backend '{backendName}'. Supported: x11, wayland.")
