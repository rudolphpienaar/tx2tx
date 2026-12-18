"""Unit tests for Wayland helper wheel capture and injection behavior."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, cast

from evdev import ecodes

from tx2tx.common.types import EventType
from tx2tx.wayland.helper_daemon import (
    _POINTER_SOURCE_SWITCH_IDLE_SECONDS,
    _READ_ERROR_DISABLE_THRESHOLD,
    InputDeviceManager,
    UInputManager,
)


class _FakeMouseDevice:
    """Fake uinput mouse device that records writes and sync calls."""

    def __init__(self) -> None:
        """Initialize fake device buffers."""
        self.writes: list[tuple[int, int, int]] = []
        self.synCalls: int = 0

    def write(self, eventType: int, code: int, value: int) -> None:
        """Record one write operation."""
        self.writes.append((eventType, code, value))

    def syn(self) -> None:
        """Record one sync operation."""
        self.synCalls += 1


class _FakePointerState:
    """Fake pointer state with fixed current position."""

    def position_get(self) -> tuple[int, int]:
        """Return deterministic pointer position."""
        return (321, 654)


class _FakeRegistry:
    """Fake device registry returning deterministic source paths."""

    def pathForFd_get(self, fd: int) -> str:
        """Return deterministic device path by fd."""
        return f"/dev/input/event{fd}"


class _FakeGrabRefCounter:
    """Fake grab-ref counter exposing per-fd grabbed state."""

    def __init__(self, grabbedFds: set[int]) -> None:
        """Initialize fake grabbed fd set."""
        self._grabbedFds: set[int] = grabbedFds

    def grabbed_check(self, fd: int) -> bool:
        """Return whether fd is marked as grabbed."""
        return fd in self._grabbedFds


class TestUInputManagerWheelButton:
    """Tests for wheel-button injection translation to REL events."""

    def test_scrollButtonsInjectRelativeWheel_onlyOnPress(self) -> None:
        """Wheel buttons should emit REL wheel deltas only on press events.

        Returns:
            None.
        """
        fakeMouse: _FakeMouseDevice = _FakeMouseDevice()
        manager: UInputManager = UInputManager.__new__(UInputManager)
        manager._mouse = fakeMouse

        manager.mouse_button(4, True)
        manager.mouse_button(4, False)
        manager.mouse_button(5, True)
        manager.mouse_button(6, True)
        manager.mouse_button(7, True)

        assert (ecodes.EV_REL, ecodes.REL_WHEEL, 1) in fakeMouse.writes
        assert (ecodes.EV_REL, ecodes.REL_WHEEL, -1) in fakeMouse.writes
        assert (ecodes.EV_REL, ecodes.REL_HWHEEL, -1) in fakeMouse.writes
        assert (ecodes.EV_REL, ecodes.REL_HWHEEL, 1) in fakeMouse.writes
        assert fakeMouse.synCalls == 4


class TestInputDeviceManagerWheelCapture:
    """Tests for conversion from EV_REL wheel to synthetic button events."""

    def test_wheelRelativeEventRecordsPressReleasePairs(self) -> None:
        """Relative wheel motion should produce button press+release payload pairs.

        Returns:
            None.
        """
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        managerAny: Any = cast(Any, manager)
        managerAny._pointerState = _FakePointerState()
        managerAny._registry = _FakeRegistry()
        managerAny._wheelVerticalAccum = 0
        managerAny._wheelHorizontalAccum = 0

        recordedEvents: list[dict[str, object]] = []

        def event_record(payload: dict[str, object]) -> None:
            """Append payload to local capture list."""
            recordedEvents.append(payload)

        managerAny._event_record = event_record

        fakeDevice = SimpleNamespace(fd=23)
        manager._wheelRelativeEvent_record(
            device=fakeDevice,
            code=ecodes.REL_WHEEL,
            value=1,
        )

        assert len(recordedEvents) == 2
        assert recordedEvents[0]["event_type"] == EventType.MOUSE_BUTTON_PRESS.value
        assert recordedEvents[1]["event_type"] == EventType.MOUSE_BUTTON_RELEASE.value
        assert recordedEvents[0]["button"] == 4
        assert recordedEvents[1]["button"] == 4
        assert recordedEvents[0]["x"] == 321
        assert recordedEvents[0]["y"] == 654
        assert recordedEvents[0]["source_device"] == "/dev/input/event23"

    def test_wheelIgnored_whenDeviceNotGrabbed(self) -> None:
        """Wheel rel events should be ignored when source device is not grabbed.

        Returns:
            None.
        """
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        managerAny: Any = cast(Any, manager)
        managerAny._pointerState = _FakePointerState()
        managerAny._registry = SimpleNamespace(
            mouseFds_get=lambda: {23},
            keyboardFds_get=lambda: set(),
            pathForFd_get=lambda fd: f"/dev/input/event{fd}",
        )
        managerAny._grabRefcounter = _FakeGrabRefCounter(grabbedFds=set())
        managerAny._wheelVerticalAccum = 0
        managerAny._wheelHorizontalAccum = 0

        recordedEvents: list[dict[str, object]] = []
        managerAny._event_record = recordedEvents.append

        fakeDevice = SimpleNamespace(fd=23)
        fakeEvent = SimpleNamespace(
            type=ecodes.EV_REL,
            code=ecodes.REL_WHEEL,
            value=1,
        )

        manager._event_handle(fakeDevice, fakeEvent)
        assert recordedEvents == []

    def test_hiResWheelDeltaAccumulates_untilDetentThreshold(self) -> None:
        """Hi-res wheel deltas should accumulate and emit only after threshold.

        Returns:
            None.
        """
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
        """Tiny hi-res wheel deltas should be suppressed as jitter.

        Returns:
            None.
        """
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._wheelVerticalAccum = 0
        manager._wheelHorizontalAccum = 0

        detents: int = manager._wheelDetentsFromRelEvent_resolve(
            code=ecodes.REL_WHEEL_HI_RES, value=4
        )
        assert detents == 0


class TestInputDeviceManagerReadFailureQuarantine:
    """Tests for flapping-device read-failure handling in helper loop."""

    def test_readFailureHandle_disablesDevice_afterThreshold(self) -> None:
        """Read failures should disable a device after configured threshold.

        Returns:
            None.
        """
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        managerAny: Any = cast(Any, manager)
        managerAny._disabledDeviceFds = set()
        managerAny._readErrorCountByFd = {}
        fakeDevice = SimpleNamespace(fd=23)

        for _ in range(_READ_ERROR_DISABLE_THRESHOLD):
            manager._readFailure_handle(fakeDevice)

        assert 23 in managerAny._disabledDeviceFds
        assert 23 not in managerAny._readErrorCountByFd

    def test_activeDevicesGet_filtersDisabledFds(self) -> None:
        """Active-device list should exclude disabled file descriptors.

        Returns:
            None.
        """
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        managerAny: Any = cast(Any, manager)
        managerAny._disabledDeviceFds = {22}
        managerAny._readErrorCountByFd = {}
        managerAny._registry = SimpleNamespace(
            devices_all=lambda: [SimpleNamespace(fd=21), SimpleNamespace(fd=22)]
        )

        activeDevices = manager._activeDevices_get()
        activeFds = {device.fd for device in activeDevices}
        assert activeFds == {21}


class TestInputDeviceManagerPointerSourceSelection:
    """Tests for single-source REL pointer tracking in helper."""

    def test_pointerTrackingSourceEligible_allowsCurrentFd(self) -> None:
        """Current tracked fd should stay eligible for motion updates.

        Returns:
            None.
        """
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        managerAny: Any = cast(Any, manager)
        managerAny._pointerTrackingFd = 23
        managerAny._pointerTrackingLastEventAt = 0.0
        assert manager._pointerTrackingSourceEligible_check(23) is True

    def test_pointerTrackingSourceEligible_blocksCompetingFd_beforeIdle(self) -> None:
        """Competing fd should be ignored while current source is active.

        Returns:
            None.
        """
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        managerAny: Any = cast(Any, manager)
        managerAny._pointerTrackingFd = 23
        managerAny._pointerTrackingLastEventAt = time.time()
        assert manager._pointerTrackingSourceEligible_check(24) is False
        assert managerAny._pointerTrackingFd == 23

    def test_pointerTrackingSourceEligible_switchesAfterIdleGap(self) -> None:
        """Competing fd should take over after idle timeout passes.

        Returns:
            None.
        """
        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        managerAny: Any = cast(Any, manager)
        managerAny._pointerTrackingFd = 23
        managerAny._pointerTrackingLastEventAt = (
            time.time() - _POINTER_SOURCE_SWITCH_IDLE_SECONDS - 0.05
        )
        assert manager._pointerTrackingSourceEligible_check(24) is True
        assert managerAny._pointerTrackingFd == 24
