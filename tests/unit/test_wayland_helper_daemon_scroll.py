"""Unit tests for Wayland helper wheel capture and injection behavior."""

from __future__ import annotations

import time
from collections.abc import Callable
from types import SimpleNamespace

import pytest

pytest.importorskip("evdev")

from evdev import ecodes

from tx2tx.common.types import EventType
from tx2tx.wayland.helper_daemon import (
    _POINTER_SOURCE_SWITCH_IDLE_SECONDS,
    _READ_ERROR_DISABLE_THRESHOLD,
    InputDeviceManager,
    UInputManager,
)
from tx2tx.wayland.protocol import InputEventRecord, inputEventRecord_serialize


class _FakeMouseDevice:
    """Fake uinput mouse device that records writes and sync calls.

    ``write`` and ``syn`` carry evdev's own method names, so they are
    attributes bound to recorders rather than methods defined here.
    """

    def __init__(self) -> None:
        """Initialize fake device buffers."""
        self.writes: list[tuple[int, int, int]] = []
        self.synCalls: int = 0
        self.write: Callable[[int, int, int], None] = self._write_record
        self.syn: Callable[[], None] = self._sync_record

    def _write_record(self, eventType: int, code: int, value: int) -> None:
        """Record one write operation.

        Args:
            eventType: evdev event type.
            code: evdev event code.
            value: evdev event value.
        """
        self.writes.append((eventType, code, value))

    def _sync_record(self) -> None:
        """Record one sync operation."""
        self.synCalls += 1


class _FakePointerState:
    """Fake pointer state with fixed current position."""

    def position_get(self) -> tuple[int, int]:
        """Return deterministic pointer position.

        Returns:
            Fixed ``(x, y)``.
        """
        return (321, 654)


class _FakeRegistry:
    """Fake device registry returning deterministic source paths."""

    def pathForFd_get(self, fd: int) -> str:
        """Return deterministic device path by fd.

        Args:
            fd: Device file descriptor.

        Returns:
            Fake device path naming the fd.
        """
        return f"/dev/input/event{fd}"


class _FakeGrabRefCounter:
    """Fake grab-ref counter exposing per-fd grabbed state."""

    def __init__(self, grabbedFds: set[int]) -> None:
        """Initialize fake grabbed fd set.

        Args:
            grabbedFds: File descriptors to report as grabbed.
        """
        self._grabbedFds: set[int] = grabbedFds

    def grabbed_check(self, fd: int) -> bool:
        """Return whether fd is marked as grabbed.

        Args:
            fd: Device file descriptor.

        Returns:
            True when the fd is in the grabbed set.
        """
        return fd in self._grabbedFds


class TestUInputManagerWheelButton:
    """Tests for wheel-button injection translation to REL events.

    Example:
        pytest tests/unit/test_wayland_helper_daemon_scroll.py::TestUInputManagerWheelButton
    """

    def test_scrollButtonsInjectRelativeWheel_onlyOnPress(self) -> None:
        """Wheel buttons should emit REL wheel deltas only on press events."""
        fakeMouse: _FakeMouseDevice = _FakeMouseDevice()
        manager: UInputManager = UInputManager.__new__(UInputManager)
        manager._mouse = fakeMouse

        manager.mouseButton_inject(4, True)
        manager.mouseButton_inject(4, False)
        manager.mouseButton_inject(5, True)
        manager.mouseButton_inject(6, True)
        manager.mouseButton_inject(7, True)

        assert (ecodes.EV_REL, ecodes.REL_WHEEL, 1) in fakeMouse.writes
        assert (ecodes.EV_REL, ecodes.REL_WHEEL, -1) in fakeMouse.writes
        assert (ecodes.EV_REL, ecodes.REL_HWHEEL, -1) in fakeMouse.writes
        assert (ecodes.EV_REL, ecodes.REL_HWHEEL, 1) in fakeMouse.writes
        assert fakeMouse.synCalls == 4


class TestInputDeviceManagerWheelCapture:
    """Tests for conversion from EV_REL wheel to synthetic button events.

    Example:
        pytest tests/unit/test_wayland_helper_daemon_scroll.py::TestInputDeviceManagerWheelCapture
    """

    def test_wheelRelativeEventRecordsPressReleasePairs(self) -> None:
        """Relative wheel motion should produce button press+release record pairs."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._pointerState = _FakePointerState()
        manager._registry = _FakeRegistry()
        manager._wheelVerticalAccum = 0
        manager._wheelHorizontalAccum = 0

        recordedEvents: list[InputEventRecord] = []
        manager._event_record = recordedEvents.append

        fakeDevice = SimpleNamespace(fd=23)
        manager._wheelRelativeEvent_record(
            device=fakeDevice,
            code=ecodes.REL_WHEEL,
            value=1,
        )

        assert len(recordedEvents) == 2
        assert recordedEvents[0].eventType == EventType.MOUSE_BUTTON_PRESS
        assert recordedEvents[1].eventType == EventType.MOUSE_BUTTON_RELEASE
        assert recordedEvents[0].button == 4
        assert recordedEvents[1].button == 4
        assert recordedEvents[0].x == 321
        assert recordedEvents[0].y == 654
        assert recordedEvents[0].sourceDevice == "/dev/input/event23"

    def test_wheelRelativeEventKeepsWireFormat(self) -> None:
        """Recorded wheel events should serialize to the established JSON objects."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._pointerState = _FakePointerState()
        manager._registry = _FakeRegistry()
        manager._wheelVerticalAccum = 0
        manager._wheelHorizontalAccum = 0

        recordedEvents: list[InputEventRecord] = []
        manager._event_record = recordedEvents.append

        manager._wheelRelativeEvent_record(
            device=SimpleNamespace(fd=23),
            code=ecodes.REL_WHEEL,
            value=-1,
        )

        wires = [inputEventRecord_serialize(record) for record in recordedEvents]
        assert wires == [
            {
                "event_type": "mouse_button_press",
                "x": 321,
                "y": 654,
                "button": 5,
                "source_device": "/dev/input/event23",
            },
            {
                "event_type": "mouse_button_release",
                "x": 321,
                "y": 654,
                "button": 5,
                "source_device": "/dev/input/event23",
            },
        ]
        assert [list(wire) for wire in wires] == [
            ["event_type", "x", "y", "button", "source_device"],
            ["event_type", "x", "y", "button", "source_device"],
        ]

    def test_wheelIgnored_whenDeviceNotGrabbed(self) -> None:
        """Wheel rel events should be ignored when source device is not grabbed."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._pointerState = _FakePointerState()
        manager._registry = SimpleNamespace(
            mouseFds_get=lambda: {23},
            keyboardFds_get=lambda: set(),
            pathForFd_get=lambda fd: f"/dev/input/event{fd}",
        )
        manager._grabRefcounter = _FakeGrabRefCounter(grabbedFds=set())
        manager._wheelVerticalAccum = 0
        manager._wheelHorizontalAccum = 0

        recordedEvents: list[InputEventRecord] = []
        manager._event_record = recordedEvents.append

        fakeDevice = SimpleNamespace(fd=23)
        fakeEvent = SimpleNamespace(
            type=ecodes.EV_REL,
            code=ecodes.REL_WHEEL,
            value=1,
        )

        manager._event_handle(fakeDevice, fakeEvent)
        assert recordedEvents == []

    def test_hiResWheelDeltaAccumulates_untilDetentThreshold(self) -> None:
        """Hi-res wheel deltas should accumulate and emit only after threshold."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._wheelVerticalAccum = 0
        manager._wheelHorizontalAccum = 0

        firstDetents: int = manager._wheelDetentsFromRelEvent_resolve(
            code=ecodes.REL_WHEEL_HI_RES, value=60
        )
        secondDetents: int = manager._wheelDetentsFromRelEvent_resolve(
            code=ecodes.REL_WHEEL_HI_RES, value=60
        )
        assert firstDetents == 0
        assert secondDetents == 1

    def test_hiResWheelJitterSuppressed_belowNoiseThreshold(self) -> None:
        """Tiny hi-res wheel deltas should be suppressed as jitter."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._wheelVerticalAccum = 0
        manager._wheelHorizontalAccum = 0

        detents: int = manager._wheelDetentsFromRelEvent_resolve(
            code=ecodes.REL_WHEEL_HI_RES, value=4
        )
        assert detents == 0


class TestInputDeviceManagerReadFailureQuarantine:
    """Tests for flapping-device read-failure handling in helper loop.

    Example:
        pytest tests/unit/test_wayland_helper_daemon_scroll.py -k ReadFailureQuarantine
    """

    def test_readFailureHandle_disablesDevice_afterThreshold(self) -> None:
        """Read failures should disable a device after configured threshold."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._disabledDeviceFds = set()
        manager._readErrorCountByFd = {}
        fakeDevice = SimpleNamespace(fd=23)

        for _ in range(_READ_ERROR_DISABLE_THRESHOLD):
            manager._readFailure_handle(fakeDevice)

        assert 23 in manager._disabledDeviceFds
        assert 23 not in manager._readErrorCountByFd

    def test_activeDevicesGet_filtersDisabledFds(self) -> None:
        """Active-device list should exclude disabled file descriptors."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._disabledDeviceFds = {22}
        manager._readErrorCountByFd = {}
        manager._registry = SimpleNamespace(
            allDevices_get=lambda: [SimpleNamespace(fd=21), SimpleNamespace(fd=22)]
        )

        activeDevices = manager._activeDevices_get()
        activeFds = {device.fd for device in activeDevices}
        assert activeFds == {21}


class TestInputDeviceManagerPointerSourceSelection:
    """Tests for single-source REL pointer tracking in helper.

    Example:
        pytest tests/unit/test_wayland_helper_daemon_scroll.py -k PointerSourceSelection
    """

    def test_pointerTrackingSourceEligible_allowsCurrentFd(self) -> None:
        """Current tracked fd should stay eligible for motion updates."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._pointerTrackingFd = 23
        manager._pointerTrackingLastEventAt = 0.0
        assert manager._pointerTrackingSourceEligible_check(23) is True

    def test_pointerTrackingSourceEligible_blocksCompetingFd_beforeIdle(self) -> None:
        """Competing fd should be ignored while current source is active."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._pointerTrackingFd = 23
        manager._pointerTrackingLastEventAt = time.time()
        assert manager._pointerTrackingSourceEligible_check(24) is False
        assert manager._pointerTrackingFd == 23

    def test_pointerTrackingSourceEligible_switchesAfterIdleGap(self) -> None:
        """Competing fd should take over after idle timeout passes."""
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._pointerTrackingFd = 23
        manager._pointerTrackingLastEventAt = (
            time.time() - _POINTER_SOURCE_SWITCH_IDLE_SECONDS - 0.05
        )
        assert manager._pointerTrackingSourceEligible_check(24) is True
        assert manager._pointerTrackingFd == 24
