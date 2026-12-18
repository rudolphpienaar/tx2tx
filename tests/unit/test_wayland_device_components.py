"""Unit tests for Wayland device component primitives."""

from __future__ import annotations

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
    """Fake input device with controllable grab/ungrab behavior."""

    def __init__(self, fd: int) -> None:
        """Initialize fake device.

        Args:
            fd: Fake file descriptor.
        """
        self.fd: int = fd
        self.grabCalls: int = 0
        self.ungrabCalls: int = 0
        self.ungrabShouldFail: bool = False

    def grab(self) -> None:
        """Record grab call."""
        self.grabCalls += 1

    def ungrab(self) -> None:
        """Record ungrab call or raise when configured.

        Raises:
            RuntimeError: When configured to fail.
        """
        self.ungrabCalls += 1
        if self.ungrabShouldFail:
            raise RuntimeError("simulated ungrab failure")


class TestGrabRefCounter:
    """Tests for refcounted grab/ungrab lifecycle handling."""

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
