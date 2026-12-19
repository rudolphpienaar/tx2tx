"""X11 backend: display control, input capture and input injection.

This package holds everything that talks to an X server. Nothing is imported
here, so that importing ``tx2tx.x11`` does not load python-xlib or the native
X libraries; callers import the submodule they need.

Key components:
    - backend: ``X11DisplayBackend``, ``X11InputCapturer`` and
      ``X11InputInjector``, the implementations of the backend protocols.
    - display: ``DisplayManager``, the connection, grabs and cursor control.
    - injector: ``EventInjector``, XTest injection of mouse and key events.
    - software_cursor: ``SoftwareCursor``, a cursor drawn as a window.

Typical usage:
    from tx2tx.x11.backend import X11DisplayBackend

    backend = X11DisplayBackend()
    backend.connection_establish()

Dependencies:
    python-xlib and a reachable X server; see each submodule.
"""

from __future__ import annotations
