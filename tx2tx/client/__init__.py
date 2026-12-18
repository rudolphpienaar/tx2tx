"""tx2tx client: receives events and injects into X11.

The client connects to a tx2tx server over TCP, announces its screen geometry,
and replays the mouse and keyboard events the server sends on the local
display backend.

Key components:
    - cli: client command line and ``host:port`` address parsing.
    - bootstrap: config loading and backend preparation at startup.
    - network: TCP transport with reconnect and message framing.
    - dispatch: turns protocol messages into injected input events.
    - runtime: startup sequence and the receive/inject loop.
    - main: stand-alone client entry point.

Typical usage:
    from tx2tx.client.runtime import client_run

    client_run(args)

Dependencies:
    tx2tx.common, tx2tx.protocol and tx2tx.input. Nothing is imported at
    package level, so importing ``tx2tx.client`` has no side effects.
"""

from __future__ import annotations
