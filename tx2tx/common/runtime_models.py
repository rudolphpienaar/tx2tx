"""Backend choices resolved once at startup from command line and config.

The server and the client each combine command-line options with the
configuration file to decide which input backend to run and how. The result is
captured in one of these immutable models and handed to the code that builds
the backend.

Key components:
    - ServerBackendOptions: the server's resolved backend choices.
    - ClientBackendOptions: the client's resolved backend choices.

Typical usage:
    options = ClientBackendOptions(backendName="x11", waylandHelper=None)
    backend, injector = clientBackend_create(
        options.backendName, displayName=None, waylandHelper=options.waylandHelper
    )

Dependencies:
    Standard library only. Backend names are ``"x11"`` or ``"wayland"``; screen
    sizes are in pixels.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ServerBackendOptions:
    """The server's backend choices after command line and config are merged.

    Attributes:
        backendName: Backend to run: ``"x11"``, ``"wayland"`` or ``"macos"``.
        overlayEnabled: Whether an overlay window hides the cursor (X11 only).
        x11native: Whether the server runs on a native X11 session, where no
            overlay is needed.
        waylandHelper: Command that starts the Wayland helper, or None.
        waylandScreenWidth: Screen width override in pixels, or None.
        waylandScreenHeight: Screen height override in pixels, or None.
        waylandCalibrate: Whether to calibrate Wayland pointer coordinates at
            startup.
        waylandPointerProvider: Source of Wayland pointer coordinates:
            ``"helper"``, ``"gnome"`` or ``"gnome_bridge"``.
        waylandGnomeBridgeSocket: Socket path of the GNOME bridge, or None.

    Example:
        >>> options = ServerBackendOptions(
        ...     backendName="x11",
        ...     overlayEnabled=False,
        ...     x11native=True,
        ...     waylandHelper=None,
        ...     waylandScreenWidth=None,
        ...     waylandScreenHeight=None,
        ...     waylandCalibrate=False,
        ...     waylandPointerProvider="helper",
        ...     waylandGnomeBridgeSocket=None,
        ... )
        >>> options.backendName
        'x11'
    """

    backendName: str
    overlayEnabled: bool
    x11native: bool
    waylandHelper: str | None
    waylandScreenWidth: int | None
    waylandScreenHeight: int | None
    waylandCalibrate: bool
    waylandPointerProvider: str
    waylandGnomeBridgeSocket: str | None


@dataclass(frozen=True)
class ClientBackendOptions:
    """The client's backend choices after command line and config are merged.

    Attributes:
        backendName: Backend to run: ``"x11"`` or ``"wayland"``.
        waylandHelper: Command that starts the Wayland helper, or None.

    Example:
        >>> ClientBackendOptions(backendName="wayland", waylandHelper="tx2tx-wayland-helper")
        ClientBackendOptions(backendName='wayland', waylandHelper='tx2tx-wayland-helper')
    """

    backendName: str
    waylandHelper: str | None
