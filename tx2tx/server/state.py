"""Server runtime-state model and singleton binding."""

from __future__ import annotations

from typing import Protocol

from tx2tx.common.types import Position, ScreenContext


class RuntimeStateProtocol(Protocol):
    """Runtime-state contract consumed by server runtime and transition policy.

    This protocol allows runtime policy code to depend on explicit state
    capabilities instead of a concrete singleton implementation.
    """

    context: ScreenContext
    lastCenterSwitchTime: float
    lastRemoteSwitchTime: float
    boundaryCrossed: bool
    targetWarpPosition: Position | None
    lastSentPosition: Position | None
    activeRemoteClientName: str | None
    jumpHotkeyArmedUntil: float
    jumpHotkeySwallowKeysyms: set[int]
    jumpHotkeyPendingTargetContext: ScreenContext | None

    def state_reset(self) -> None:
        """Reset runtime state to initial values."""
        ...

    def boundaryCrossed_clear(self) -> None:
        """Clear boundary-crossed marker."""
        ...

    def positionChanged_check(self, currentPosition: Position) -> bool:
        """Check if position changed relative to last sent sample."""
        ...

    def lastSentPosition_update(self, position: Position) -> None:
        """Store last sent position."""
        ...


class ServerState:
    """Singleton class to manage server state across the event loop.

    This provides a clean way to track state that needs to be accessed
    and modified across different parts of the server logic without
    passing mutable references around.
    """

    _instance: ServerState | None = None

    def __new__(cls) -> ServerState:
        """Ensure only one instance exists (singleton pattern)

        Args:
            None.

        Returns:
            Result value.
        """
        """Ensure only one instance exists (singleton pattern)"""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        """Initialize state variables (only once)

        Args:
            None.

        Returns:
            Result value.
        """
        """Initialize state variables (only once)"""
        if self._initialized:
            return

        # Current screen context (CENTER, WEST, EAST, NORTH, SOUTH)
        self.context: ScreenContext = ScreenContext.CENTER

        # Timestamp of last transition to CENTER context
        self.lastCenterSwitchTime: float = 0.0

        # Timestamp of last transition to REMOTE context (WEST/EAST/etc)
        self.lastRemoteSwitchTime: float = 0.0

        # Boundary crossing state
        self.boundaryCrossed: bool = False
        self.targetWarpPosition: Position | None = None

        # Last sent position to client (to avoid sending duplicates)
        self.lastSentPosition: Position | None = None

        # Active remote target client name for current non-CENTER context.
        self.activeRemoteClientName: str | None = None

        # Jump-hotkey state machine fields.
        self.jumpHotkeyArmedUntil: float = 0.0
        self.jumpHotkeySwallowKeysyms: set[int] = set()
        self.jumpHotkeyPendingTargetContext: ScreenContext | None = None

        self._initialized = True

    def state_reset(self) -> None:
        """Reset state to initial values

        Args:
            None.

        Returns:
            Result value.
        """
        """Reset state to initial values"""
        self.context = ScreenContext.CENTER
        self.lastCenterSwitchTime = 0.0
        self.lastRemoteSwitchTime = 0.0
        self.boundaryCrossed = False
        self.targetWarpPosition = None
        self.lastSentPosition = None
        self.activeRemoteClientName = None
        self.jumpHotkeyArmedUntil = 0.0
        self.jumpHotkeySwallowKeysyms = set()
        self.jumpHotkeyPendingTargetContext = None

    def boundaryCrossed_set(self, targetPosition: Position) -> None:
        """Mark that a boundary has been crossed and cursor needs warping

        Args:
            targetPosition: targetPosition value.

        Returns:
            Result value.
        """
        self.boundaryCrossed = True
        self.targetWarpPosition = targetPosition

    def boundaryCrossed_clear(self) -> None:
        """Clear boundary crossing state after successful warp

        Args:
            None.

        Returns:
            Result value.
        """
        """Clear boundary crossing state after successful warp"""
        self.boundaryCrossed = False
        self.targetWarpPosition = None

    def positionChanged_check(self, currentPosition: Position) -> bool:
        """Check if position has changed since last sent

        Args:
            currentPosition: Current cursor position

        Returns:
            True if position changed, False if same as last sent
        """
        if self.lastSentPosition is None:
            return True  # First position, always send

        # Consider position changed if moved by at least 1 pixel
        return (
            self.lastSentPosition.x != currentPosition.x
            or self.lastSentPosition.y != currentPosition.y
        )

    def lastSentPosition_update(self, position: Position) -> None:
        """Update last sent position after sending coordinates

        Args:
            position: position value.

        Returns:
            Result value.
        """
        self.lastSentPosition = position

    @classmethod
    def instance_get(cls) -> ServerState:
        """Get the singleton instance

        Args:
            None.

        Returns:
            Result value.
        """
        """Get the singleton instance"""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance


# Global singleton instance
serverState = ServerState.instance_get()
