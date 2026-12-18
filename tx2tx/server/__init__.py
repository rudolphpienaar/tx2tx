"""tx2tx server: owns the physical keyboard and mouse and shares them.

The server watches the local pointer. When it crosses a screen edge that has
a client configured, the server grabs local input and forwards it to that
client over TCP until the pointer comes back.

Key components:
    - main: entry points (``server_run``, stand-alone ``main``).
    - cli: stand-alone server command line.
    - bootstrap: config, backend selection and session construction.
    - session: the resources and state of one running server.
    - loop: one tick of the polling loop.
    - transitions: entering, working in and leaving a remote context.
    - placement: pure geometry of transitions.
    - hotkey: the jump-hotkey sequence.
    - keys: key-name tables, panic-key and jump-hotkey bindings.
    - handshake: messages received from clients.
    - network: TCP listener and client connections.
    - state: mutable context and transition bookkeeping.

Typical usage:
    from tx2tx.server.main import server_run

    server_run(args)

Dependencies:
    ``tx2tx.common``, ``tx2tx.protocol`` and ``tx2tx.input``. Nothing is
    imported at package level, so importing ``tx2tx.server`` has no side
    effects.
"""
