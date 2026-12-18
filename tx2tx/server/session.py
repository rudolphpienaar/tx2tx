"""Everything one running server holds, in one place.

A server needs a display backend, an input capturer, a pointer tracker, a
network listener, its configuration and its mutable state. The loop and the
transition rules all work on the same set, so it travels as one object.

Key components:
    - ServerSession: the resources and state of one running server.

Typical usage:
    session = session_build(args)        # tx2tx.server.bootstrap
    while session.network.isRunning:
        loopTick_process(session)        # tx2tx.server.loop

Dependencies:
    ``tx2tx.common``, ``tx2tx.input`` and the server's own ``keys``,
    ``network`` and ``state`` modules.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from tx2tx.common.config import Config
from tx2tx.common.types import Screen, ScreenContext
from tx2tx.input.backend import DisplayBackend, InputCapturer
from tx2tx.input.pointer import PointerTracker
from tx2tx.server.keys import JumpHotkeyRuntimeConfig, PanicKeyBinding
from tx2tx.server.network import ServerNetwork
from tx2tx.server.state import ServerState


@dataclass
class ServerSession:
    """Resources and state of one running server.

    Attributes:
        config: Loaded configuration.
        displayManager: Display backend: pointer queries and warps, grabs,
            cursor visibility.
        inputCapturer: Source of captured keyboard and mouse-button events.
        pointerTracker: Pointer sampling, velocity and edge detection.
        screenGeometry: Size of the server's screen, in pixels.
        network: TCP listener and connected clients.
        contextToClient: Remote context to the lower-case name of the client
            configured on that side.
        panicKey: Keys that force a return to the local desktop.
        jumpHotkey: Resolved jump-hotkey binding.
        dieOnDisconnect: Stop the server as soon as any client disconnects.
        state: Current context and transition bookkeeping.
        clientCountPrevious: Number of clients connected at the previous tick,
            or None before the first tick.
        lastPositionLogTime: When the pointer position was last written to the
            debug log, in seconds since the epoch.

    Example:
        >>> from unittest.mock import Mock
        >>> session = ServerSession(
        ...     config=Mock(), displayManager=Mock(), inputCapturer=Mock(),
        ...     pointerTracker=Mock(), screenGeometry=Screen(width=1920, height=1080),
        ...     network=Mock(), contextToClient={ScreenContext.WEST: "tablet"},
        ...     panicKey=PanicKeyBinding(keysyms=frozenset({0xFF14}), modifierMask=0),
        ...     jumpHotkey=JumpHotkeyRuntimeConfig(enabled=False),
        ... )
        >>> session.state.context
        <ScreenContext.CENTER: 'center'>
    """

    config: Config
    displayManager: DisplayBackend
    inputCapturer: InputCapturer
    pointerTracker: PointerTracker
    screenGeometry: Screen
    network: ServerNetwork
    contextToClient: dict[ScreenContext, str]
    panicKey: PanicKeyBinding
    jumpHotkey: JumpHotkeyRuntimeConfig
    dieOnDisconnect: bool = False
    state: ServerState = field(default_factory=ServerState)
    clientCountPrevious: int | None = None
    lastPositionLogTime: float = 0.0
