"""Unit tests for raw pointer-delta reporting in the Wayland helper."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest

pytest.importorskip("evdev")

from evdev import InputDevice, ecodes

from tx2tx.wayland.helper_daemon import (
    InputDeviceManager,
    PointerDeltaAccumulator,
    PointerState,
    WaylandHelperDaemon,
)
from tx2tx.wayland.protocol import COMMAND_POINTER_DELTA_READ

MOUSE_FD: int = 23


def _manager_create() -> InputDeviceManager:
    """Build a device manager with pointer state but no real devices.

    Returns:
        A manager on a 100x50 screen whose pointer source is ``MOUSE_FD``.
    """
    manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
    manager._pointerState = PointerState(width=100, height=50)
    manager._pointerDelta = PointerDeltaAccumulator()
    manager._pointerTrackingFd = MOUSE_FD
    manager._pointerTrackingLastEventAt = 0.0
    manager._readerStopReason = None
    return manager


def _motion_feed(manager: InputDeviceManager, code: int, value: int) -> None:
    """Deliver one relative-motion event to the manager.

    Args:
        manager: Manager under test.
        code: ``REL_X`` or ``REL_Y``.
        value: Motion in device counts.
    """
    device = cast(InputDevice, SimpleNamespace(fd=MOUSE_FD))
    event = SimpleNamespace(type=ecodes.EV_REL, code=code, value=value)
    manager._relEvent_handle(device, event)


class TestPointerDelta:
    """Device motion is reported raw, unclamped, and exactly once.

    Example:
        pytest tests/unit/test_wayland_pointer_delta.py::TestPointerDelta
    """

    def test_motionAccumulates_andIsTakenOnce(self) -> None:
        """Several motion events add up and a second read starts from zero."""
        manager: InputDeviceManager = _manager_create()
        _motion_feed(manager, ecodes.REL_X, 4)
        _motion_feed(manager, ecodes.REL_X, 3)
        _motion_feed(manager, ecodes.REL_Y, -2)

        assert manager.pointerDelta_take() == (7, -2)
        assert manager.pointerDelta_take() == (0, 0)

    def test_motionPastScreenEdge_isStillReported(self) -> None:
        """The position estimate clamps at the edge; the delta does not."""
        manager: InputDeviceManager = _manager_create()
        _motion_feed(manager, ecodes.REL_X, 5000)

        assert manager.pointerPosition_get() == (99, 25)
        assert manager.pointerDelta_take() == (5000, 0)

    def test_command_returnsAndResetsDelta(self) -> None:
        """The ``pointer_delta_read`` command reports the delta and clears it."""
        manager: InputDeviceManager = _manager_create()
        _motion_feed(manager, ecodes.REL_Y, 9)
        daemon: WaylandHelperDaemon = WaylandHelperDaemon.__new__(WaylandHelperDaemon)
        daemon._deviceManager = manager
        handler = daemon._commandHandlers_get()[COMMAND_POINTER_DELTA_READ]

        assert handler({}) == {"dx": 0, "dy": 9}
        assert handler({}) == {"dx": 0, "dy": 0}
