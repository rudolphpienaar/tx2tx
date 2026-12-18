"""Unit tests for Wayland device component primitives."""

from __future__ import annotations

from collections.abc import Callable

import pytest

pytest.importorskip("evdev")

from tx2tx.wayland.device_components import GrabRefCounter


class _FakeRegistry:
    """Fake device registry for GrabRefCounter tests."""

    def pathForFd_get(self, _fd: int) -> str:
        """Return stable fake path.

        Args:
            _fd: Device file descriptor.

        Returns:
            Fake device path.
        """
        return "/dev/input/event-test"


class _FakeDevice:
    """Fake input device with controllable grab/ungrab behavior.

    ``grab`` and ``ungrab`` carry evdev's own method names, so they are
    attributes bound to recorders rather than methods defined here.
    """

    def __init__(self, fd: int) -> None:
        """Initialize fake device.

        Args:
            fd: Fake file descriptor.
        """
        self.fd: int = fd
        self.grabCalls: int = 0
        self.ungrabCalls: int = 0
        self.ungrabShouldFail: bool = False
        self.grab: Callable[[], None] = self._grab_record
        self.ungrab: Callable[[], None] = self._ungrab_record

    def _grab_record(self) -> None:
        """Record grab call."""
        self.grabCalls += 1

    def _ungrab_record(self) -> None:
        """Record ungrab call or raise when configured.

        Raises:
            RuntimeError: When configured to fail.
        """
        self.ungrabCalls += 1
        if self.ungrabShouldFail:
            raise RuntimeError("simulated ungrab failure")


class TestGrabRefCounter:
    """Tests for refcounted grab/ungrab lifecycle handling.

    Example:
        pytest tests/unit/test_wayland_device_components.py
    """

    def test_ungrab_failure_clears_stale_refcount(self) -> None:
        """Ungrab failure should clear local refcount for recovery.

        After a failed ungrab, next grab must attempt a real kernel grab
        instead of returning `alreadyGrabbed` from stale userspace state.
        """
        refCounter = GrabRefCounter(_FakeRegistry())
        device = _FakeDevice(fd=10)

        firstGrabStatus, _ = refCounter.grab_apply(device)
        assert firstGrabStatus == "grabbed"
        assert device.grabCalls == 1

        device.ungrabShouldFail = True
        ungrabStatus, _ = refCounter.ungrab_apply(device)
        assert ungrabStatus == "failed"

        device.ungrabShouldFail = False
        secondGrabStatus, _ = refCounter.grab_apply(device)
        assert secondGrabStatus == "grabbed"
        assert device.grabCalls == 2
