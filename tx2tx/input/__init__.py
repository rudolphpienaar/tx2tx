"""Backend-neutral input: what a display backend must provide, and how to get one.

The server and client are written against the protocols here, so the same
runtime drives X11 and Wayland. The factories pick the concrete backend by
name.

Key components:
    - DisplayBackend: connection, geometry, pointer, grabs and cursor control.
    - InputCapturer: reads pending input events on the server.
    - InputInjector: replays input events on the client.
    - InputEvent: a mouse or key event.
    - serverBackend_create: build a display backend and capturer by name.
    - clientBackend_create: build a display backend and injector by name.

Typical usage:
    from tx2tx.input import clientBackend_create

    display, injector = clientBackend_create("x11", displayName=None, waylandHelper=None)
    display.connection_establish()

Dependencies:
    tx2tx.common.types. The concrete backends, tx2tx.x11 and tx2tx.wayland,
    are imported only when a factory is asked for them.
"""

from __future__ import annotations

from tx2tx.input.backend import DisplayBackend, InputCapturer, InputEvent, InputInjector
from tx2tx.input.factory import clientBackend_create, serverBackend_create

__all__ = [
    "DisplayBackend",
    "InputCapturer",
    "InputEvent",
    "InputInjector",
    "clientBackend_create",
    "serverBackend_create",
]
