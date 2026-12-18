"""Unit tests for server runtime remote target routing behavior."""

from __future__ import annotations

import logging

from tx2tx.common.types import ScreenContext
from tx2tx.server import transition_state
from tx2tx.server.state import serverState


class TestRemoteTargetRouting:
    """Tests for REMOTE target resolution when switching contexts."""

    def teardown_method(self) -> None:
        """Reset global server state after each test.

        Returns:
            None.
        """
        serverState.state_reset()

    def test_context_target_overrides_stale_active_target(self) -> None:
        """Context mapping must override stale cached target name.

        Returns:
            None.
        """
        contextToClient: dict[ScreenContext, str] = {
            ScreenContext.WEST: "tabmux",
            ScreenContext.EAST: "penguin",
        }
        serverState.context = ScreenContext.WEST
        serverState.activeRemoteClientName = "penguin"

        resolvedTargetClientName: str | None = transition_state.remoteTargetClientName_get(
            contextToClient=contextToClient,
            serverState=serverState,
            logger=logging.getLogger(__name__),
        )

        assert resolvedTargetClientName == "tabmux"
        assert serverState.activeRemoteClientName == "tabmux"

    def test_context_target_populates_empty_active_target(self) -> None:
        """Context mapping should seed cached active target when unset.

        Returns:
            None.
        """
        contextToClient: dict[ScreenContext, str] = {
            ScreenContext.WEST: "tabmux",
            ScreenContext.EAST: "penguin",
        }
        serverState.context = ScreenContext.EAST
        serverState.activeRemoteClientName = None

        resolvedTargetClientName: str | None = transition_state.remoteTargetClientName_get(
            contextToClient=contextToClient,
            serverState=serverState,
            logger=logging.getLogger(__name__),
        )

        assert resolvedTargetClientName == "penguin"
        assert serverState.activeRemoteClientName == "penguin"

    def test_fallback_to_active_target_when_context_unmapped(self) -> None:
        """Cached target should be used if current context has no configured client.

        Returns:
            None.
        """
        contextToClient: dict[ScreenContext, str] = {
            ScreenContext.WEST: "tabmux",
            ScreenContext.EAST: "penguin",
        }
        serverState.context = ScreenContext.NORTH
        serverState.activeRemoteClientName = "penguin"

        resolvedTargetClientName: str | None = transition_state.remoteTargetClientName_get(
            contextToClient=contextToClient,
            serverState=serverState,
            logger=logging.getLogger(__name__),
        )

        assert resolvedTargetClientName == "penguin"
