"""Mutable state of one running server.

The server is always in exactly one screen context: ``CENTER`` (the local
desktop has the keyboard and mouse) or a remote context (a client has them).
This module holds that context together with the timestamps and bookkeeping
the transition rules and the jump hotkey read and write.

Key components:
    - ServerState: the context, switch timestamps, last sent pointer position
      and jump-hotkey progress of one server.

Typical usage:
    state = ServerState()
    state.context = ScreenContext.WEST
    if state.positionChanged_check(position):
        ...

Dependencies:
    Standard library and ``tx2tx.common.types``. Timestamps are seconds from
    ``time.time()``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from tx2tx.common.types import Position, ScreenContext


@dataclass
class ServerState:
    """Context and transition bookkeeping for one server.

    Attributes:
        context: Which screen currently has the keyboard and mouse.
        lastCenterSwitchTime: When the server last returned to ``CENTER``, in
            seconds since the epoch. 0.0 before the first return.
        lastRemoteSwitchTime: When the server last entered a remote context,
            in seconds since the epoch. 0.0 before the first entry.
        lastSentPosition: Pointer position most recently sent to the active
            client, or None when nothing has been sent in this context.
        activeRemoteClientName: Name of the client that receives input in the
            current remote context, or None in ``CENTER``.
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
        >>> state.positionChanged_check(Position(x=1, y=2))
        True
    """

    context: ScreenContext = ScreenContext.CENTER
    lastCenterSwitchTime: float = 0.0
    lastRemoteSwitchTime: float = 0.0
    lastSentPosition: Position | None = None
    activeRemoteClientName: str | None = None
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
        self.lastSentPosition = None
        self.activeRemoteClientName = None
        self.jumpHotkeyArmedUntil = 0.0
        self.jumpHotkeySwallowKeysyms = set()
        self.jumpHotkeyPendingTargetContext = None

    def positionChanged_check(self, currentPosition: Position) -> bool:
        """Report whether the pointer has moved since the last position sent.

        Args:
            currentPosition: Pointer position sampled this tick, in pixels.

        Returns:
            True if nothing has been sent yet in this context or the position
            differs from the last one sent by at least one pixel.

        Example:
            >>> state = ServerState(lastSentPosition=Position(x=5, y=5))
            >>> state.positionChanged_check(Position(x=5, y=5))
            False
            >>> state.positionChanged_check(Position(x=6, y=5))
            True
        """
        if self.lastSentPosition is None:
            return True
        return (
            self.lastSentPosition.x != currentPosition.x
            or self.lastSentPosition.y != currentPosition.y
        )
