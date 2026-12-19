"""Mutable state of one running server.

The server is always in exactly one screen context: ``CENTER`` (the local
desktop has the keyboard and mouse) or a remote context (a client has them).
This module holds that context together with the timestamps and bookkeeping
the transition rules and the jump hotkey read and write.

Key components:
    - ServerState: the context, switch timestamps, the virtual pointer on the
      active client's screen and jump-hotkey progress of one server.

Typical usage:
    state = ServerState()
    state.context = ScreenContext.WEST
    state.remotePoint = RemotePoint(x=0, y=400)

Dependencies:
    Standard library, ``tx2tx.common.types`` and
    ``tx2tx.server.placement``. Timestamps are seconds from
    ``time.time()``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from tx2tx.common.types import Screen, ScreenContext
from tx2tx.server.placement import RemotePoint


@dataclass
class ServerState:
    """Context and transition bookkeeping for one server.

    Attributes:
        context: Which screen currently has the keyboard and mouse.
        lastCenterSwitchTime: When the server last returned to ``CENTER``, in
            seconds since the epoch. 0.0 before the first return.
        lastRemoteSwitchTime: When the server last entered a remote context,
            in seconds since the epoch. 0.0 before the first entry.
        activeRemoteClientName: Name of the client that receives input in the
            current remote context, or None in ``CENTER``.
        remoteScreen: Size of the active client's screen, or None in
            ``CENTER``.
        remotePoint: Virtual pointer on the active client's screen, or None
            in ``CENTER``.
        returnPush: Pixels of consecutive movement pushed past the edge that
            leads back to the server's screen.
        jumpHotkeyArmedUntil: Time until which a pressed jump-hotkey prefix
            stays armed, in seconds since the epoch. 0.0 when not armed.
        jumpHotkeySwallowKeysyms: Keysyms whose release must be swallowed
            because their press was consumed by the jump hotkey.
        jumpHotkeyPendingTargetContext: Context selected by an action key that
            has been pressed but not yet released, or None.

    Example:
        >>> state = ServerState()
        >>> state.context
        <ScreenContext.CENTER: 'center'>
        >>> state.remotePoint is None
        True
    """

    context: ScreenContext = ScreenContext.CENTER
    lastCenterSwitchTime: float = 0.0
    lastRemoteSwitchTime: float = 0.0
    activeRemoteClientName: str | None = None
    remoteScreen: Screen | None = None
    remotePoint: RemotePoint | None = None
    returnPush: int = 0
    jumpHotkeyArmedUntil: float = 0.0
    jumpHotkeySwallowKeysyms: set[int] = field(default_factory=set)
    jumpHotkeyPendingTargetContext: ScreenContext | None = None

    def state_reset(self) -> None:
        """Return every field to its start-up value.

        Example:
            >>> state = ServerState(context=ScreenContext.EAST, activeRemoteClientName="tab")
            >>> state.state_reset()
            >>> (state.context, state.activeRemoteClientName)
            (<ScreenContext.CENTER: 'center'>, None)
        """
        self.context = ScreenContext.CENTER
        self.lastCenterSwitchTime = 0.0
        self.lastRemoteSwitchTime = 0.0
        self.remote_clear()
        self.jumpHotkeyArmedUntil = 0.0
        self.jumpHotkeySwallowKeysyms = set()
        self.jumpHotkeyPendingTargetContext = None

    def remote_clear(self) -> None:
        """Forget the active client and its virtual pointer.

        Example:
            >>> state = ServerState(activeRemoteClientName="tab", returnPush=9)
            >>> state.remote_clear()
            >>> (state.activeRemoteClientName, state.returnPush)
            (None, 0)
        """
        self.activeRemoteClientName = None
        self.remoteScreen = None
        self.remotePoint = None
        self.returnPush = 0
