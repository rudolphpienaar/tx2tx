"""macOS backend: display control and input capture for a tx2tx server.

This package holds everything that talks to Quartz. Nothing is imported
here, so that importing ``tx2tx.macos`` does not load pyobjc; callers import
the submodule they need. There is no injector: a Mac can be the server, not
a client.

Key components:
    - backend: ``MacDisplayBackend`` and ``MacInputCapturer``, the
      implementations of the backend protocols.
    - event_tap: ``EventTap``, the Quartz event tap and its thread.
    - events: ``TapEvent`` and ``TapEventTranslator``, Quartz-free
      translation of tap events into tx2tx input events.
    - keymap: Mac virtual key codes and modifier flags as X11 values.

Typical usage:
    from tx2tx.macos.backend import MacDisplayBackend

    backend = MacDisplayBackend()
    backend.connection_establish()

Dependencies:
    pyobjc-framework-Quartz, which is installed with tx2tx on a Mac, and the Accessibility
    permission for the program that runs tx2tx; see ``event_tap``.
"""

from __future__ import annotations
