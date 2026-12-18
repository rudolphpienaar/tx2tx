"""Unit tests for server recovery-state revert behavior."""

from __future__ import annotations

from dataclasses import dataclass, field
from unittest.mock import Mock

from tx2tx.common.types import Position, Screen, ScreenContext
from tx2tx.server import recovery_state


@dataclass
class DummyRuntimeState:
    """Minimal runtime-state test double."""

    context: ScreenContext = ScreenContext.CENTER
    lastCenterSwitchTime: float = 0.0
    lastRemoteSwitchTime: float = 0.0
    boundaryCrossed: bool = False
    targetWarpPosition: Position | None = None
    lastSentPosition: Position | None = None
    activeRemoteClientName: str | None = None
    jumpHotkeyArmedUntil: float = 0.0
    jumpHotkeySwallowKeysyms: set[int] = field(default_factory=set)
    jumpHotkeyPendingTargetContext: ScreenContext | None = None

    def state_reset(self) -> None:
        """Reset runtime-state fields."""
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

    def boundaryCrossed_clear(self) -> None:
        """Clear boundary-crossing marker."""
        self.boundaryCrossed = False
        self.targetWarpPosition = None

    def positionChanged_check(self, currentPosition: Position) -> bool:
        """Check position update against last sent value."""
        if self.lastSentPosition is None:
            return True
        return (
            self.lastSentPosition.x != currentPosition.x
            or self.lastSentPosition.y != currentPosition.y
        )

    def lastSentPosition_update(self, position: Position) -> None:
        """Update last-sent position."""
        self.lastSentPosition = position


class TestRecoveryState:
    """Tests for recovery-state policy module."""

    def test_entryPositionMapping_resolves_expected_edges(self) -> None:
        """Entry-position mapping must invert previous REMOTE context."""
        screenGeometry: Screen = Screen(width=3840, height=2160)
        currentPosition: Position = Position(x=1000, y=1200)

        westPosition: Position = recovery_state.centerRevertEntryPosition_get(
            previousContext=ScreenContext.WEST,
            currentPosition=currentPosition,
            screenGeometry=screenGeometry,
        )
        eastPosition: Position = recovery_state.centerRevertEntryPosition_get(
            previousContext=ScreenContext.EAST,
            currentPosition=currentPosition,
            screenGeometry=screenGeometry,
        )
        northPosition: Position = recovery_state.centerRevertEntryPosition_get(
            previousContext=ScreenContext.NORTH,
            currentPosition=currentPosition,
            screenGeometry=screenGeometry,
        )
        southPosition: Position = recovery_state.centerRevertEntryPosition_get(
            previousContext=ScreenContext.SOUTH,
            currentPosition=currentPosition,
            screenGeometry=screenGeometry,
        )

        assert westPosition == Position(x=30, y=1200)
        assert eastPosition == Position(x=3810, y=1200)
        assert northPosition == Position(x=1000, y=30)
        assert southPosition == Position(x=1000, y=2130)

    def test_revertFromRemote_updatesStateAndWarps(self, monkeypatch) -> None:
        """Remote revert should reset state, unlock input, and warp to entry edge."""
        monkeypatch.setattr(recovery_state.time, "sleep", lambda _: None)

        runtimeState: DummyRuntimeState = DummyRuntimeState(context=ScreenContext.EAST)
        runtimeState.boundaryCrossed = True
        runtimeState.lastSentPosition = Position(x=99, y=88)
        runtimeState.activeRemoteClientName = "penguin"

        displayManager = Mock()
        pointerTracker = Mock()
        logger = Mock()

        recovery_state.state_revertToCenter(
            displayManager=displayManager,
            screenGeometry=Screen(width=3840, height=2160),
            position=Position(x=100, y=777),
            pointerTracker=pointerTracker,
            runtimeState=runtimeState,
            logger=logger,
        )

        assert runtimeState.context == ScreenContext.CENTER
        assert runtimeState.boundaryCrossed is False
        assert runtimeState.lastSentPosition is None
        assert runtimeState.activeRemoteClientName is None

        displayManager.keyboard_ungrab.assert_called_once()
        displayManager.pointer_ungrab.assert_called_once()
        displayManager.cursor_show.assert_called_once()
        displayManager.cursorPosition_set.assert_called_once_with(Position(x=3810, y=777))
        pointerTracker.tracking_reset.assert_called_once()

    def test_revertNoop_whenAlreadyCenter(self) -> None:
        """CENTER context should bypass revert side effects."""
        runtimeState: DummyRuntimeState = DummyRuntimeState(context=ScreenContext.CENTER)
        displayManager = Mock()
        pointerTracker = Mock()
        logger = Mock()

        recovery_state.state_revertToCenter(
            displayManager=displayManager,
            screenGeometry=Screen(width=3840, height=2160),
            position=Position(x=10, y=20),
            pointerTracker=pointerTracker,
            runtimeState=runtimeState,
            logger=logger,
        )

        displayManager.keyboard_ungrab.assert_not_called()
        displayManager.pointer_ungrab.assert_not_called()
        displayManager.cursorPosition_set.assert_not_called()
        pointerTracker.tracking_reset.assert_not_called()
