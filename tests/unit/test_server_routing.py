"""Unit tests for server runtime remote target routing behavior."""

from __future__ import annotations

from tx2tx.common.types import ScreenContext
from tx2tx.server import transitions
from tx2tx.server.state import ServerState


class TestRemoteTargetRouting:
    """Tests for REMOTE target resolution when switching contexts.

    Example:
        pytest tests/unit/test_server_routing.py::TestRemoteTargetRouting
    """

    def setup_method(self) -> None:
        """Give each test a fresh server state.

        Example:
            Called by pytest before every test in the class.
        """
        self.state: ServerState = ServerState()

    def test_context_target_overrides_stale_active_target(self) -> None:
        """Context mapping must override stale cached target name."""
        contextToClient: dict[ScreenContext, str] = {
            ScreenContext.WEST: "tabmux",
            ScreenContext.EAST: "penguin",
        }
        self.state.context = ScreenContext.WEST
        self.state.activeRemoteClientName = "penguin"

        resolvedTargetClientName: str | None = transitions.remoteTargetClientName_get(
            contextToClient=contextToClient,
            state=self.state,
        )

        assert resolvedTargetClientName == "tabmux"
        assert self.state.activeRemoteClientName == "tabmux"

    def test_context_target_populates_empty_active_target(self) -> None:
        """Context mapping should seed cached active target when unset."""
        contextToClient: dict[ScreenContext, str] = {
            ScreenContext.WEST: "tabmux",
            ScreenContext.EAST: "penguin",
        }
        self.state.context = ScreenContext.EAST
        self.state.activeRemoteClientName = None

        resolvedTargetClientName: str | None = transitions.remoteTargetClientName_get(
            contextToClient=contextToClient,
            state=self.state,
        )

        assert resolvedTargetClientName == "penguin"
        assert self.state.activeRemoteClientName == "penguin"

    def test_fallback_to_active_target_when_context_unmapped(self) -> None:
        """Cached target should be used if current context has no configured client."""
        contextToClient: dict[ScreenContext, str] = {
            ScreenContext.WEST: "tabmux",
            ScreenContext.EAST: "penguin",
        }
        self.state.context = ScreenContext.NORTH
        self.state.activeRemoteClientName = "penguin"

        resolvedTargetClientName: str | None = transitions.remoteTargetClientName_get(
            contextToClient=contextToClient,
            state=self.state,
        )

        assert resolvedTargetClientName == "penguin"
