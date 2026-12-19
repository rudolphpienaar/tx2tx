"""Privileged helper that captures and injects input for the Wayland backend.

A Wayland compositor does not let an ordinary client read global input or
inject events. This daemon does both below the compositor: it reads the
kernel's evdev device nodes, optionally grabbing them exclusively so the
local session stops seeing them, and it injects through two uinput virtual
devices. It is driven over stdin and stdout by ``WaylandHelperClient``, one
JSON object per line, as described in ``tx2tx.wayland.protocol``.

The daemon cannot ask the compositor where the pointer is, so it keeps its
own estimate by integrating relative motion, clamped to the screen size.

Key components:
    - ModifierState: which modifier keys are held, as an X11-style bitmask.
    - PointerState: the estimated pointer position.
    - InputDeviceManager: reads the devices on a background thread, grabs
      and releases them, and queues captured button and key events.
    - UInputManager: the virtual keyboard and mouse used for injection.
    - WaylandHelperDaemon: the command loop.
    - HelperArguments, arguments_parse, main: the command line.

Typical usage:
    sudo tx2tx-wayland-helper --screen-width 1920 --screen-height 1080
    sudo tx2tx-wayland-helper --devices /dev/input/event3,/dev/input/event4

Dependencies:
    python-evdev (Linux only), read access to ``/dev/input/event*`` and write
    access to ``/dev/uinput``, which normally means running as root.
    Positions are pixels; wheel motion is carried as X11 buttons 4 to 7.
"""

from __future__ import annotations

import json
import select
import sys
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import NoReturn, Protocol, cast

from evdev import AbsInfo, InputDevice, UInput, ecodes

from tx2tx.common.types import EventType
from tx2tx.wayland.device_components import (
    EVENT_QUEUE_CAPACITY,
    GRAB_STATUS_ALREADY_GRABBED,
    GRAB_STATUS_DEFERRED,
    GRAB_STATUS_GRABBED,
    GRAB_STATUS_RELEASED,
    DeviceRegistry,
    GrabRefCounter,
    InputEventQueue,
)
from tx2tx.wayland.protocol import (
    COMMAND_CURSOR_HIDE,
    COMMAND_CURSOR_POSITION_SET,
    COMMAND_CURSOR_SHOW,
    COMMAND_HELLO,
    COMMAND_INJECT_KEY,
    COMMAND_INJECT_MOUSE,
    COMMAND_INPUT_EVENTS_READ,
    COMMAND_KEYBOARD_GRAB,
    COMMAND_KEYBOARD_UNGRAB,
    COMMAND_POINTER_DELTA_READ,
    COMMAND_POINTER_GRAB,
    COMMAND_POINTER_POSITION_GET,
    COMMAND_POINTER_UNGRAB,
    COMMAND_SCREEN_GEOMETRY_GET,
    COMMAND_SESSION_IS_NATIVE,
    COMMAND_SHUTDOWN,
    COMMAND_SYNC,
    CursorSupportWire,
    DeltaWire,
    GeometryWire,
    GrabSummary,
    GrabWire,
    InputEventRecord,
    InputEventsWire,
    KeyboardGrabSummary,
    KeyboardGrabWire,
    KeyInjectWire,
    KeyRecord,
    MouseButtonRecord,
    MouseInjectWire,
    PositionWire,
    RequestWire,
    ResponseWire,
    SessionWire,
    UngrabSummary,
    UngrabWire,
    grabSummary_serialize,
    inputEventRecord_serialize,
    keyboardGrabSummary_serialize,
    ungrabSummary_serialize,
)

# A high-resolution wheel reports 120 units per detent; movements smaller than
# the jitter threshold are sensor noise and must not accumulate into a detent.
_WHEEL_HI_RES_STEP_UNITS: int = 120
_WHEEL_HI_RES_JITTER_UNITS: int = 8
_READ_ERROR_DISABLE_THRESHOLD: int = 8
_READ_ERROR_BACKOFF_SECONDS: float = 0.002
_POINTER_SOURCE_SWITCH_IDLE_SECONDS: float = 0.8
# Bounds how long the reader thread waits before it notices a disabled device.
_DEVICE_POLL_TIMEOUT_SECONDS: float = 0.1

# Values of an EV_KEY event.
_KEY_VALUE_PRESS: int = 1
_KEY_VALUE_REPEAT: int = 2

# X11 core modifier bits.
_SHIFT_MASK: int = 0x1
_CONTROL_MASK: int = 0x4
_ALT_MASK: int = 0x8
_SUPER_MASK: int = 0x40

# X11 button numbers.
BUTTON_LEFT: int = 1
BUTTON_MIDDLE: int = 2
BUTTON_RIGHT: int = 3
BUTTON_WHEEL_UP: int = 4
BUTTON_WHEEL_DOWN: int = 5
BUTTON_WHEEL_LEFT: int = 6
BUTTON_WHEEL_RIGHT: int = 7
BUTTON_SIDE: int = 8
BUTTON_EXTRA: int = 9
_BUTTON_UNSUPPORTED: int = 0

_WHEEL_AXIS_VERTICAL: str = "vertical"
_WHEEL_AXIS_HORIZONTAL: str = "horizontal"

_HELPER_VERSION: str = "0.1.0"
_CURSOR_UNSUPPORTED_REASON: str = "cursor hide/show is not implemented by this helper"
_FRAMEBUFFER_SIZE_PATH: str = "/sys/class/graphics/fb0/virtual_size"
_KEYBOARD_DEVICE_NAME: str = "tx2tx-virtual-keyboard"
_MOUSE_DEVICE_NAME: str = "tx2tx-virtual-mouse"
_EXIT_CLEAN: int = 0
_EXIT_FAILURE: int = 1

CommandHandler = Callable[[Mapping[str, object]], Mapping[str, object]]


class _KernelEvent(Protocol):
    """The part of an evdev ``InputEvent`` the daemon reads.

    Attributes:
        type: Event type, such as ``ecodes.EV_KEY``.
        code: Event code within the type, such as ``ecodes.KEY_A``.
        value: Event value: a relative delta, an absolute position, or a key
            state (0 released, 1 pressed, 2 auto-repeat).
    """

    type: int
    code: int
    value: int


@dataclass(frozen=True)
class HelperArguments:
    """The helper's command-line settings.

    Attributes:
        width: Screen width in pixels from ``--screen-width``, or None.
        height: Screen height in pixels from ``--screen-height``, or None.
        devices: Device nodes from ``--devices``, or None to open every
            ``/dev/input/event*`` node.

    Example:
        >>> HelperArguments(width=1920, height=1080, devices=None).width
        1920
    """

    width: int | None
    height: int | None
    devices: list[str] | None


def wheelDetents_count(accumulated: int) -> int:
    """Count the whole wheel detents in an accumulated high-resolution delta.

    Args:
        accumulated: Accumulated high-resolution wheel units, 120 per detent,
            negative for the opposite direction.

    Returns:
        The signed number of whole detents, truncated toward zero, so a
        partial detent in either direction counts as none.

    Example:
        >>> [wheelDetents_count(units) for units in (119, 120, 250, -119, -130)]
        [0, 1, 2, 0, -1]
    """
    return int(accumulated / _WHEEL_HI_RES_STEP_UNITS)


class ModifierState:
    """Which modifier keys are held, for reporting as an X11-style bitmask.

    Example:
        >>> state = ModifierState()
        >>> state.keyState_update(ecodes.KEY_LEFTSHIFT, True)
        >>> state.keyState_update(ecodes.KEY_RIGHTCTRL, True)
        >>> state.mask_get()
        5
    """

    def __init__(self) -> None:
        """Start with no key held."""
        self._pressed: set[int] = set()

    def keyState_update(self, keycode: int, pressed: bool) -> None:
        """Record that a key went down or up.

        Every key is tracked, not only modifiers; ``mask_get`` picks out the
        modifiers.

        Args:
            keycode: evdev key code.
            pressed: True for a press, False for a release.

        Example:
            >>> state = ModifierState()
            >>> state.keyState_update(ecodes.KEY_LEFTALT, True)
            >>> state.keyState_update(ecodes.KEY_LEFTALT, False)
            >>> state.mask_get()
            0
        """
        if pressed:
            self._pressed.add(keycode)
        else:
            self._pressed.discard(keycode)

    def mask_get(self) -> int:
        """Return the held modifiers as an X11-style bitmask.

        Returns:
            The OR of 0x1 for either Shift, 0x4 for either Control, 0x8 for
            either Alt and 0x40 for either Super key that is held.

        Example:
            >>> state = ModifierState()
            >>> state.keyState_update(ecodes.KEY_LEFTMETA, True)
            >>> state.mask_get()
            64
        """
        mask: int = 0
        if ecodes.KEY_LEFTSHIFT in self._pressed or ecodes.KEY_RIGHTSHIFT in self._pressed:
            mask |= _SHIFT_MASK
        if ecodes.KEY_LEFTCTRL in self._pressed or ecodes.KEY_RIGHTCTRL in self._pressed:
            mask |= _CONTROL_MASK
        if ecodes.KEY_LEFTALT in self._pressed or ecodes.KEY_RIGHTALT in self._pressed:
            mask |= _ALT_MASK
        if ecodes.KEY_LEFTMETA in self._pressed or ecodes.KEY_RIGHTMETA in self._pressed:
            mask |= _SUPER_MASK
        return mask

    def state_reset(self) -> None:
        """Forget every held key.

        Example:
            >>> state = ModifierState()
            >>> state.keyState_update(ecodes.KEY_LEFTSHIFT, True)
            >>> state.state_reset()
            >>> state.mask_get()
            0
        """
        self._pressed.clear()


class PointerDeltaAccumulator:
    """Pointer-device motion collected since it was last taken.

    The reader thread adds motion as devices report it and the command loop
    takes the total, so both sides go through a lock.

    Example:
        >>> accumulator = PointerDeltaAccumulator()
        >>> accumulator.delta_add(3, 0)
        >>> accumulator.delta_add(2, -1)
        >>> accumulator.delta_take()
        (5, -1)
        >>> accumulator.delta_take()
        (0, 0)
    """

    def __init__(self) -> None:
        """Start with no motion collected."""
        self._lock: threading.Lock = threading.Lock()
        self._dx: int = 0
        self._dy: int = 0

    def delta_add(self, dx: int, dy: int) -> None:
        """Add device motion to the total.

        Args:
            dx: Horizontal motion in device counts, positive to the right.
            dy: Vertical motion in device counts, positive downward.

        Example:
            >>> accumulator = PointerDeltaAccumulator()
            >>> accumulator.delta_add(1, 1)
        """
        with self._lock:
            self._dx += dx
            self._dy += dy

    def delta_take(self) -> tuple[int, int]:
        """Return the collected motion and reset it to zero.

        Returns:
            ``(dx, dy)`` in device counts.

        Example:
            >>> PointerDeltaAccumulator().delta_take()
            (0, 0)
        """
        with self._lock:
            dx: int = self._dx
            dy: int = self._dy
            self._dx = 0
            self._dy = 0
        return dx, dy


class PointerState:
    """The daemon's estimate of the pointer position.

    The estimate starts at the centre of the screen and follows relative
    motion, clamped to the screen when its size is known.

    Example:
        >>> pointer = PointerState(width=100, height=50)
        >>> pointer.position_get()
        (50, 25)
        >>> pointer.delta_apply(80, -5)
        >>> pointer.position_get()
        (99, 20)
    """

    def __init__(self, width: int | None, height: int | None) -> None:
        """Place the pointer at the centre of the screen.

        Args:
            width: Screen width in pixels, or None if unknown, in which case
                x starts at 0 and is not clamped.
            height: Screen height in pixels, or None if unknown, in which
                case y starts at 0 and is not clamped.
        """
        self._width: int | None = width
        self._height: int | None = height
        self._x: int = width // 2 if width else 0
        self._y: int = height // 2 if height else 0

    @property
    def width(self) -> int | None:
        """Screen width in pixels, or None if unknown."""
        return self._width

    @property
    def height(self) -> int | None:
        """Screen height in pixels, or None if unknown."""
        return self._height

    def delta_apply(self, dx: int, dy: int) -> None:
        """Move the pointer by a relative amount.

        Args:
            dx: Horizontal movement in pixels, positive to the right.
            dy: Vertical movement in pixels, positive downward.

        Example:
            >>> pointer = PointerState(width=100, height=50)
            >>> pointer.delta_apply(-500, 3)
            >>> pointer.position_get()
            (0, 28)
        """
        self._x += dx
        self._y += dy
        self._position_clamp()

    def position_get(self) -> tuple[int, int]:
        """Return the current estimate.

        Returns:
            ``(x, y)`` in pixels.

        Example:
            >>> PointerState(width=None, height=None).position_get()
            (0, 0)
        """
        return self._x, self._y

    def position_set(self, x: int, y: int) -> None:
        """Move the pointer to an absolute position.

        Args:
            x: Target x in pixels.
            y: Target y in pixels.

        Example:
            >>> pointer = PointerState(width=100, height=50)
            >>> pointer.position_set(10, 999)
            >>> pointer.position_get()
            (10, 49)
        """
        self._x = x
        self._y = y
        self._position_clamp()

    def _position_clamp(self) -> None:
        """Pull the position back inside the screen, where its size is known."""
        if self._width is not None:
            self._x = max(0, min(self._x, self._width - 1))
        if self._height is not None:
            self._y = max(0, min(self._y, self._height - 1))


class InputDeviceManager:
    """Reads the evdev devices and turns what they report into captured events.

    A daemon thread, started by the constructor, reads every device all the
    time, grabbed or not: motion always updates the pointer estimate, and
    button and key events are always queued. Grabbing a device only stops the
    local session from seeing it too. Wheel motion is queued only from a
    grabbed device.

    Example:
        >>> manager = InputDeviceManager(["/dev/input/event3"], 1920, 1080)  # doctest: +SKIP
        >>> manager.pointer_grab().grabbed  # doctest: +SKIP
        1
    """

    def __init__(
        self, devicePaths: list[str] | None, width: int | None, height: int | None
    ) -> None:
        """Open the devices and start reading them.

        Args:
            devicePaths: Device nodes to open, or None for every
                ``/dev/input/event*`` node.
            width: Screen width in pixels, or None if unknown.
            height: Screen height in pixels, or None if unknown.
        """
        self._pointerState: PointerState = PointerState(width=width, height=height)
        self._pointerDelta: PointerDeltaAccumulator = PointerDeltaAccumulator()
        self._modifierState: ModifierState = ModifierState()
        self._eventQueue: InputEventQueue = InputEventQueue(maxEvents=EVENT_QUEUE_CAPACITY)
        self._registry: DeviceRegistry = DeviceRegistry(devicePaths)
        self._grabRefcounter: GrabRefCounter = GrabRefCounter(self._registry)
        self._wheelVerticalAccum: int = 0
        self._wheelHorizontalAccum: int = 0
        self._disabledDeviceFds: set[int] = set()
        self._readErrorCountByFd: dict[int, int] = {}
        self._pointerTrackingFd: int | None = None
        self._pointerTrackingLastEventAt: float = 0.0
        self._readerStopReason: str | None = None

        self._reader: threading.Thread = threading.Thread(target=self._events_loop, daemon=True)
        self._reader.start()

    def pointerPosition_get(self) -> tuple[int, int]:
        """Return the estimated pointer position.

        Returns:
            ``(x, y)`` in pixels.

        Example:
            >>> manager.pointerPosition_get()  # doctest: +SKIP
            (960, 540)
        """
        return self._pointerState.position_get()

    def pointerDelta_take(self) -> tuple[int, int]:
        """Return device motion collected since the last call, and reset it.

        Returns:
            ``(dx, dy)`` in device counts.

        Raises:
            RuntimeError: If the device reader has stopped.

        Example:
            >>> manager.pointerDelta_take()  # doctest: +SKIP
            (4, -2)
        """
        self._readerRunning_require()
        return self._pointerDelta.delta_take()

    def pointerPosition_set(self, x: int, y: int) -> None:
        """Reset the estimated pointer position.

        Args:
            x: New x in pixels.
            y: New y in pixels.

        Example:
            >>> manager.pointerPosition_set(0, 0)  # doctest: +SKIP
        """
        self._pointerState.position_set(x, y)

    def inputEvents_read(self) -> tuple[list[InputEventRecord], int]:
        """Drain the captured events.

        Returns:
            ``(events, modifierState)``: the queued events oldest first, and
            the modifier bitmask held now.

        Raises:
            RuntimeError: If the device reader has stopped.

        Example:
            >>> manager.inputEvents_read()  # doctest: +SKIP
            ([], 0)
        """
        self._readerRunning_require()
        events: list[InputEventRecord] = self._eventQueue.events_drain()
        return events, self._modifierState.mask_get()

    def pointer_grab(self) -> GrabSummary:
        """Grab every pointer device exclusively.

        Events queued before the grab are discarded and the modifier state is
        reset, so the capture starts clean.

        Returns:
            Which devices were grabbed, were already held, or failed.

        Example:
            >>> manager.pointer_grab().grabbedDevices  # doctest: +SKIP
            ['/dev/input/event3']
        """
        self._eventQueue.events_clear()
        self._modifierState.state_reset()
        grabbed: int = 0
        alreadyGrabbed: int = 0
        failed: int = 0
        grabbedDevices: list[str] = []
        alreadyGrabbedDevices: list[str] = []
        failedDevices: list[str] = []
        for dev in self._registry.mouseDevices_get():
            status: str
            devicePath: str
            status, devicePath = self._grabRefcounter.grab_apply(dev)
            if status == GRAB_STATUS_GRABBED:
                grabbed += 1
                grabbedDevices.append(devicePath)
            elif status == GRAB_STATUS_ALREADY_GRABBED:
                alreadyGrabbed += 1
                alreadyGrabbedDevices.append(devicePath)
            else:
                failed += 1
                failedDevices.append(devicePath)
        return GrabSummary(
            grabbed=grabbed,
            alreadyGrabbed=alreadyGrabbed,
            failed=failed,
            grabbedDevices=grabbedDevices,
            alreadyGrabbedDevices=alreadyGrabbedDevices,
            failedDevices=failedDevices,
        )

    def pointer_ungrab(self) -> UngrabSummary:
        """Release one grab reference on every pointer device.

        Returns:
            Which devices were released, are still held, or failed.

        Example:
            >>> manager.pointer_ungrab().released  # doctest: +SKIP
            1
        """
        return self._devices_ungrab(self._registry.mouseDevices_get())

    def keyboard_grab(self) -> KeyboardGrabSummary:
        """Grab every keyboard device exclusively.

        Events queued before the grab are discarded and the modifier state is
        reset, so the capture starts clean.

        Returns:
            Which devices were grabbed, were already held, or failed, and how
            many typing keyboards are held and how many failed.

        Example:
            >>> manager.keyboard_grab().typingGrabbed  # doctest: +SKIP
            1
        """
        self._eventQueue.events_clear()
        self._modifierState.state_reset()
        grabbed: int = 0
        alreadyGrabbed: int = 0
        failed: int = 0
        typingGrabbed: int = 0
        requiredFailed: int = 0
        grabbedDevices: list[str] = []
        alreadyGrabbedDevices: list[str] = []
        failedDevices: list[str] = []
        requiredFailedDevices: list[str] = []
        typingKeyboardFds: set[int] = self._registry.typingKeyboardFds_get()
        for dev in self._registry.keyboardDevices_get():
            status: str
            devicePath: str
            status, devicePath = self._grabRefcounter.grab_apply(dev)
            if status == GRAB_STATUS_GRABBED:
                grabbed += 1
                grabbedDevices.append(devicePath)
                if dev.fd in typingKeyboardFds:
                    typingGrabbed += 1
            elif status == GRAB_STATUS_ALREADY_GRABBED:
                alreadyGrabbed += 1
                alreadyGrabbedDevices.append(devicePath)
                if dev.fd in typingKeyboardFds:
                    typingGrabbed += 1
            else:
                failed += 1
                failedDevices.append(devicePath)
                if dev.fd in typingKeyboardFds:
                    requiredFailed += 1
                    requiredFailedDevices.append(devicePath)
        return KeyboardGrabSummary(
            grabbed=grabbed,
            alreadyGrabbed=alreadyGrabbed,
            failed=failed,
            grabbedDevices=grabbedDevices,
            alreadyGrabbedDevices=alreadyGrabbedDevices,
            failedDevices=failedDevices,
            typingGrabbed=typingGrabbed,
            requiredFailed=requiredFailed,
            requiredFailedDevices=requiredFailedDevices,
        )

    def keyboard_ungrab(self) -> UngrabSummary:
        """Release one grab reference on every keyboard device.

        Returns:
            Which devices were released, are still held, or failed.

        Example:
            >>> manager.keyboard_ungrab().released  # doctest: +SKIP
            2
        """
        return self._devices_ungrab(self._registry.keyboardDevices_get())

    def _devices_ungrab(self, devices: list[InputDevice]) -> UngrabSummary:
        """Release one grab reference on each of the given devices.

        Args:
            devices: Devices to release, in the order they are reported.

        Returns:
            Which devices were released, are still held by another reference,
            or failed.
        """
        released: int = 0
        deferredRelease: int = 0
        failed: int = 0
        releasedDevices: list[str] = []
        deferredReleaseDevices: list[str] = []
        failedDevices: list[str] = []
        for dev in devices:
            status: str
            devicePath: str
            status, devicePath = self._grabRefcounter.ungrab_apply(dev)
            if status == GRAB_STATUS_RELEASED:
                released += 1
                releasedDevices.append(devicePath)
            elif status == GRAB_STATUS_DEFERRED:
                deferredRelease += 1
                deferredReleaseDevices.append(devicePath)
            else:
                failed += 1
                failedDevices.append(devicePath)
        return UngrabSummary(
            released=released,
            deferredRelease=deferredRelease,
            failed=failed,
            releasedDevices=releasedDevices,
            deferredReleaseDevices=deferredReleaseDevices,
            failedDevices=failedDevices,
        )

    def _readerRunning_require(self) -> None:
        """Refuse to report input once the device reader has stopped.

        A stopped reader captures nothing, so answering as though there were
        simply no input would leave the caller holding grabbed devices that
        no longer produce anything.

        Raises:
            RuntimeError: If the reader thread has ended, with the reason.
        """
        if self._readerStopReason is not None:
            raise RuntimeError(f"Input device reader stopped: {self._readerStopReason}")

    def _events_loop(self) -> None:
        """Run the device reader and record why it ended; body of the reader thread."""
        try:
            self._events_read()
            self._readerStopReason = "no readable input device is left"
        except Exception as error:
            self._readerStopReason = f"{error!r}"
            sys.stderr.write(traceback.format_exc())
        sys.stderr.write(f"Input device reader stopped: {self._readerStopReason}\n")
        sys.stderr.flush()

    def _events_read(self) -> None:
        """Read the devices until none is left."""
        while True:
            devices: list[InputDevice] = self._activeDevices_get()
            if not devices:
                return
            rlist, _, _ = select.select(devices, [], [], _DEVICE_POLL_TIMEOUT_SECONDS)
            for dev in rlist:
                try:
                    for event in dev.read():
                        self._event_handle(dev, event)
                    self._readErrorCountByFd.pop(dev.fd, None)
                except Exception:
                    self._readFailure_handle(dev)
                    continue

    def _activeDevices_get(self) -> list[InputDevice]:
        """Return the devices still being read.

        Returns:
            Every opened device that has not been disabled for failing.
        """
        devices: list[InputDevice] = self._registry.allDevices_get()
        return [device for device in devices if device.fd not in self._disabledDeviceFds]

    def _readFailure_handle(self, device: InputDevice) -> None:
        """Record one device read failure and disable flapping devices.

        A persistently failing file descriptor can become permanently readable
        and trigger a tight retry loop. This guard bounds retry churn and
        removes the device from the polling set after repeated failures.

        Args:
            device: Device whose read failed.
        """
        fd: int = device.fd
        failureCount: int = self._readErrorCountByFd.get(fd, 0) + 1
        self._readErrorCountByFd[fd] = failureCount
        if failureCount < _READ_ERROR_DISABLE_THRESHOLD:
            time.sleep(_READ_ERROR_BACKOFF_SECONDS)
            return
        self._disabledDeviceFds.add(fd)
        self._readErrorCountByFd.pop(fd, None)

    def _event_handle(self, device: InputDevice, event: _KernelEvent) -> None:
        """Act on one evdev event.

        Relative and absolute motion count only from pointer devices; key and
        button events are sorted out by ``_keyEvent_handle``. Every other
        event type is ignored.

        Args:
            device: Device that produced the event.
            event: The event.
        """
        isMouseDevice: bool = device.fd in self._registry.mouseFds_get()
        isKeyboardDevice: bool = device.fd in self._registry.keyboardFds_get()

        if event.type == ecodes.EV_REL:
            if not isMouseDevice:
                return
            self._relEvent_handle(device, event)
            return

        if event.type == ecodes.EV_ABS:
            if not isMouseDevice:
                return
            self._absEvent_handle(device, event)
            return

        if event.type == ecodes.EV_KEY:
            self._keyEvent_handle(device, event, isMouseDevice, isKeyboardDevice)

    def _relEvent_handle(self, device: InputDevice, event: _KernelEvent) -> None:
        """Act on relative motion from a pointer device.

        X and Y motion move the pointer estimate, if this device is the one
        currently trusted for motion. Wheel motion is queued as button
        events, but only while the device is grabbed.

        Args:
            device: Pointer device that produced the event.
            event: An ``EV_REL`` event.
        """
        if event.code == ecodes.REL_X:
            if not self._pointerTrackingSourceEligible_check(device.fd):
                return
            self._pointerState.delta_apply(event.value, 0)
            self._pointerDelta.delta_add(event.value, 0)
        elif event.code == ecodes.REL_Y:
            if not self._pointerTrackingSourceEligible_check(device.fd):
                return
            self._pointerState.delta_apply(0, event.value)
            self._pointerDelta.delta_add(0, event.value)
        elif event.code in (
            ecodes.REL_WHEEL,
            ecodes.REL_HWHEEL,
            ecodes.REL_WHEEL_HI_RES,
            ecodes.REL_HWHEEL_HI_RES,
        ):
            if not self._grabRefcounter.grabbed_check(device.fd):
                return
            self._wheelRelativeEvent_record(device=device, code=event.code, value=event.value)

    def _keyEvent_handle(
        self,
        device: InputDevice,
        event: _KernelEvent,
        isMouseDevice: bool,
        isKeyboardDevice: bool,
    ) -> None:
        """Queue a button or key event.

        Args:
            device: Device that produced the event.
            event: An ``EV_KEY`` event.
            isMouseDevice: True if the device is classified as a pointer.
            isKeyboardDevice: True if the device is classified as a keyboard.
        """
        x: int
        y: int
        x, y = self._pointerState.position_get()
        isMouseButton: bool = event.code in (
            ecodes.BTN_LEFT,
            ecodes.BTN_RIGHT,
            ecodes.BTN_MIDDLE,
            ecodes.BTN_SIDE,
            ecodes.BTN_EXTRA,
        )

        # Mouse buttons: only from pointer-class devices.
        if isMouseButton and isMouseDevice:
            buttonEventType: EventType = (
                EventType.MOUSE_BUTTON_PRESS if event.value else EventType.MOUSE_BUTTON_RELEASE
            )
            buttonDevicePath: str = self._registry.pathForFd_get(device.fd)
            self._event_record(
                MouseButtonRecord(
                    eventType=buttonEventType,
                    x=x,
                    y=y,
                    button=self._button_map(event.code),
                    sourceDevice=buttonDevicePath,
                )
            )
            return

        if not isKeyboardDevice:
            return

        # Treat KEY_* codes (< BTN_MISC) as keyboard events even if device
        # classification is imperfect (common on mixed/virtual devices).
        if event.code >= ecodes.BTN_MISC:
            return

        # Ignore auto-repeat notifications (value=2) to prevent phantom
        # repeat bursts on transition into REMOTE mode.
        if event.value == _KEY_VALUE_REPEAT:
            return

        pressed: bool = event.value == _KEY_VALUE_PRESS
        self._modifierState.keyState_update(event.code, pressed)
        keyEventType: EventType = EventType.KEY_PRESS if pressed else EventType.KEY_RELEASE
        keyDevicePath: str = self._registry.pathForFd_get(device.fd)
        self._event_record(
            KeyRecord(
                eventType=keyEventType,
                keycode=event.code,
                keysym=None,
                state=self._modifierState.mask_get(),
                sourceDevice=keyDevicePath,
            )
        )

    def _absEvent_handle(self, device: InputDevice, event: _KernelEvent) -> None:
        """Move the pointer estimate from an absolute axis (touchpad, tablet).

        The device's axis range is scaled to the screen. Nothing happens for
        axes other than X and Y, when the screen size is unknown, or when the
        device reports no usable range.

        Args:
            device: Pointer device that produced the event.
            event: An ``EV_ABS`` event.
        """
        if event.code not in (ecodes.ABS_X, ecodes.ABS_Y):
            return

        width: int | None = self._pointerState.width
        height: int | None = self._pointerState.height
        if width is None or height is None:
            return

        absinfo: AbsInfo | None = device.absinfo(event.code)
        if absinfo is None or absinfo.max == absinfo.min:
            return

        x: int
        y: int
        if event.code == ecodes.ABS_X:
            x = int((event.value - absinfo.min) * (width - 1) / (absinfo.max - absinfo.min))
            previousX, y = self._pointerState.position_get()
            self._pointerState.position_set(x, y)
            self._pointerDelta.delta_add(x - previousX, 0)
        else:
            y = int((event.value - absinfo.min) * (height - 1) / (absinfo.max - absinfo.min))
            x, previousY = self._pointerState.position_get()
            self._pointerState.position_set(x, y)
            self._pointerDelta.delta_add(0, y - previousY)

    def _event_record(self, record: InputEventRecord) -> None:
        """Queue one captured event for the next ``input_events_read``.

        Args:
            record: The captured event.
        """
        self._eventQueue.event_add(record)

    def _pointerTrackingSourceEligible_check(self, fd: int) -> bool:
        """Check whether one pointer fd should drive helper pointer state.

        Multiple evdev nodes can publish duplicate REL motion for one physical
        pointer path. Tracking every node over-integrates motion and causes
        premature boundary crossings. This selector keeps one active source and
        allows source handover only after an idle gap.

        Args:
            fd: Source file descriptor for current REL motion event.

        Returns:
            True when this fd is allowed to update helper pointer state.
        """
        now: float = time.time()
        currentFd: int | None = self._pointerTrackingFd
        if currentFd is None:
            self._pointerTrackingFd = fd
            self._pointerTrackingLastEventAt = now
            return True
        if currentFd == fd:
            self._pointerTrackingLastEventAt = now
            return True
        if (now - self._pointerTrackingLastEventAt) >= _POINTER_SOURCE_SWITCH_IDLE_SECONDS:
            self._pointerTrackingFd = fd
            self._pointerTrackingLastEventAt = now
            return True
        return False

    def _wheelRelativeEvent_record(self, device: InputDevice, code: int, value: int) -> None:
        """Queue wheel motion as button press and release pairs.

        Each detent becomes one press and one release of the X11 wheel
        button for its direction, at the current pointer position.

        Args:
            device: Device that produced the wheel event.
            code: Relative axis code: vertical or horizontal wheel, ordinary
                or high-resolution.
            value: Wheel delta, in detents or high-resolution units.
        """
        if value == 0:
            return

        detentCount: int = self._wheelDetentsFromRelEvent_resolve(code=code, value=value)
        if detentCount == 0:
            return

        stepCount: int = abs(detentCount)
        detentSign: int = 1 if detentCount > 0 else -1
        button: int = self._wheelButtonFromDetent_resolve(code=code, detentSign=detentSign)
        if button <= _BUTTON_UNSUPPORTED:
            return

        x: int
        y: int
        x, y = self._pointerState.position_get()
        devicePath: str = self._registry.pathForFd_get(device.fd)

        for _ in range(stepCount):
            pressRecord: MouseButtonRecord = MouseButtonRecord(
                eventType=EventType.MOUSE_BUTTON_PRESS,
                x=x,
                y=y,
                button=button,
                sourceDevice=devicePath,
            )
            releaseRecord: MouseButtonRecord = MouseButtonRecord(
                eventType=EventType.MOUSE_BUTTON_RELEASE,
                x=x,
                y=y,
                button=button,
                sourceDevice=devicePath,
            )
            self._event_record(pressRecord)
            self._event_record(releaseRecord)

    def _wheelButtonFromDetent_resolve(self, code: int, detentSign: int) -> int:
        """Choose the X11 wheel button for a wheel axis and direction.

        Args:
            code: Relative axis code.
            detentSign: Direction of the detent, +1 or -1.

        Returns:
            4 or 5 for the vertical wheel (up, down), 7 or 6 for the
            horizontal wheel (right, left), or 0 for any other axis.
        """
        if code in (ecodes.REL_WHEEL, ecodes.REL_WHEEL_HI_RES):
            return BUTTON_WHEEL_UP if detentSign > 0 else BUTTON_WHEEL_DOWN
        if code in (ecodes.REL_HWHEEL, ecodes.REL_HWHEEL_HI_RES):
            return BUTTON_WHEEL_RIGHT if detentSign > 0 else BUTTON_WHEEL_LEFT
        return _BUTTON_UNSUPPORTED

    def _wheelDetentsFromRelEvent_resolve(self, code: int, value: int) -> int:
        """Convert a wheel delta to a signed number of detents.

        Args:
            code: Relative axis code.
            value: Wheel delta as the device reported it.

        Returns:
            The delta itself for an ordinary wheel axis; for a
            high-resolution axis, the whole detents completed so far, which
            is 0 until enough units have accumulated.
        """
        if code in (ecodes.REL_WHEEL_HI_RES, ecodes.REL_HWHEEL_HI_RES):
            return self._wheelHiResDetents_resolve(code=code, value=value)
        return value

    def _wheelHiResDetents_resolve(self, code: int, value: int) -> int:
        """Accumulate high-resolution wheel units and take out whole detents.

        Args:
            code: High-resolution relative axis code.
            value: High-resolution wheel delta.

        Returns:
            The signed number of detents completed, or 0 for a delta below
            the jitter threshold, which is not accumulated at all.
        """
        if abs(value) < _WHEEL_HI_RES_JITTER_UNITS:
            return 0

        if code == ecodes.REL_WHEEL_HI_RES:
            self._wheelVerticalAccum += value
            return self._wheelDetentsFromAccum_consume(axis=_WHEEL_AXIS_VERTICAL)
        if code == ecodes.REL_HWHEEL_HI_RES:
            self._wheelHorizontalAccum += value
            return self._wheelDetentsFromAccum_consume(axis=_WHEEL_AXIS_HORIZONTAL)
        return 0

    def _wheelDetentsFromAccum_consume(self, axis: str) -> int:
        """Take the whole detents out of one axis's accumulator.

        Args:
            axis: ``"vertical"`` or ``"horizontal"``.

        Returns:
            The signed number of whole detents removed; the remainder stays
            in the accumulator.
        """
        accumValue: int = (
            self._wheelVerticalAccum if axis == _WHEEL_AXIS_VERTICAL else self._wheelHorizontalAccum
        )
        detents: int = wheelDetents_count(accumValue)
        if detents == 0:
            return 0

        residualValue: int = accumValue - (detents * _WHEEL_HI_RES_STEP_UNITS)
        if axis == _WHEEL_AXIS_VERTICAL:
            self._wheelVerticalAccum = residualValue
        else:
            self._wheelHorizontalAccum = residualValue
        return detents

    def _button_map(self, code: int) -> int:
        """Map an evdev button code to an X11 button number.

        Args:
            code: evdev button code.

        Returns:
            1 for left, 2 for middle, 3 for right, 8 for side and 9 for
            extra; 1 for any other code.
        """
        mapping: dict[int, int] = {
            ecodes.BTN_LEFT: BUTTON_LEFT,
            ecodes.BTN_MIDDLE: BUTTON_MIDDLE,
            ecodes.BTN_RIGHT: BUTTON_RIGHT,
            ecodes.BTN_SIDE: BUTTON_SIDE,
            ecodes.BTN_EXTRA: BUTTON_EXTRA,
        }
        return mapping.get(code, BUTTON_LEFT)


class UInputManager:
    """The uinput virtual keyboard and mouse the daemon injects through.

    Example:
        >>> uinput = UInputManager(width=1920, height=1080)  # doctest: +SKIP
        >>> uinput.mouseButton_inject(1, True)  # doctest: +SKIP
        >>> uinput.mouseButton_inject(1, False)  # doctest: +SKIP
    """

    def __init__(self, width: int | None, height: int | None) -> None:
        """Create the two virtual devices.

        Args:
            width: Screen width in pixels, or None if unknown.
            height: Screen height in pixels, or None if unknown. The virtual
                mouse gets absolute axes only when both are known.
        """
        self._width: int | None = width
        self._height: int | None = height
        self._keyboard: UInput = self._keyboard_create()
        self._mouse: UInput = self._mouse_create()

    def mouse_move(self, x: int | None, y: int | None, dx: int = 0, dy: int = 0) -> None:
        """Inject mouse movement.

        Moves to ``(x, y)`` when both are given and the virtual mouse has
        absolute axes; otherwise moves by ``(dx, dy)``. A sync is written in
        every case.

        Args:
            x: Absolute x in pixels, or None.
            y: Absolute y in pixels, or None.
            dx: Relative x movement in pixels.
            dy: Relative y movement in pixels.

        Example:
            >>> uinput.mouse_move(x=960, y=540)  # doctest: +SKIP
        """
        if x is not None and y is not None and self._mouseSupportsAbs:
            self._mouse.write(ecodes.EV_ABS, ecodes.ABS_X, x)
            self._mouse.write(ecodes.EV_ABS, ecodes.ABS_Y, y)
        else:
            if dx != 0:
                self._mouse.write(ecodes.EV_REL, ecodes.REL_X, dx)
            if dy != 0:
                self._mouse.write(ecodes.EV_REL, ecodes.REL_Y, dy)
        self._mouse.syn()

    def mouseButton_inject(self, button: int, pressed: bool) -> None:
        """Inject a mouse button press or release, or one wheel step.

        Buttons 4 to 7 are the wheel: a press writes one detent of wheel
        motion and a release writes nothing.

        Args:
            button: X11 button number: 1 left, 2 middle, 3 right, 4 and 5
                wheel up and down, 6 and 7 wheel left and right, 8 side,
                9 extra. Any other number acts as the left button.
            pressed: True for a press, False for a release.

        Example:
            >>> uinput.mouseButton_inject(BUTTON_WHEEL_UP, True)  # doctest: +SKIP
        """
        if button == BUTTON_WHEEL_UP:
            if pressed:
                self._mouse.write(ecodes.EV_REL, ecodes.REL_WHEEL, 1)
                self._mouse.syn()
            return
        if button == BUTTON_WHEEL_DOWN:
            if pressed:
                self._mouse.write(ecodes.EV_REL, ecodes.REL_WHEEL, -1)
                self._mouse.syn()
            return
        if button == BUTTON_WHEEL_LEFT:
            if pressed:
                self._mouse.write(ecodes.EV_REL, ecodes.REL_HWHEEL, -1)
                self._mouse.syn()
            return
        if button == BUTTON_WHEEL_RIGHT:
            if pressed:
                self._mouse.write(ecodes.EV_REL, ecodes.REL_HWHEEL, 1)
                self._mouse.syn()
            return

        code: int = {
            BUTTON_LEFT: ecodes.BTN_LEFT,
            BUTTON_MIDDLE: ecodes.BTN_MIDDLE,
            BUTTON_RIGHT: ecodes.BTN_RIGHT,
            BUTTON_SIDE: ecodes.BTN_SIDE,
            BUTTON_EXTRA: ecodes.BTN_EXTRA,
        }.get(button, ecodes.BTN_LEFT)
        self._mouse.write(ecodes.EV_KEY, code, 1 if pressed else 0)
        self._mouse.syn()

    def key_inject(self, keycode: int, pressed: bool) -> None:
        """Inject a key press or release.

        Args:
            keycode: Key code written to the virtual keyboard as it is.
            pressed: True for a press, False for a release.

        Example:
            >>> uinput.key_inject(ecodes.KEY_A, True)  # doctest: +SKIP
        """
        self._keyboard.write(ecodes.EV_KEY, keycode, 1 if pressed else 0)
        self._keyboard.syn()

    def _keyboard_create(self) -> UInput:
        """Create the virtual keyboard.

        Returns:
            A uinput device named ``tx2tx-virtual-keyboard`` that can emit
            the key codes ``_keycodes_collect`` returns.
        """
        keyCodes: list[int] = sorted(self._keycodes_collect())
        capabilities: dict[int, list[int]] = {ecodes.EV_KEY: keyCodes}
        return UInput(capabilities, name=_KEYBOARD_DEVICE_NAME)

    def _keycodes_collect(self) -> list[int]:
        """Collect the key codes the virtual keyboard can emit.

        ``ecodes.keys`` maps each key and button code to its name and
        already leaves out the codes uinput rejects; ``ecodes.KEY`` holds
        the keyboard keys alone. Buttons are left out so the device is not
        taken for a pointer.

        Returns:
            The key codes present in both mappings, sorted.
        """
        return sorted(code for code in ecodes.keys if code in ecodes.KEY)

    def _mouse_create(self) -> UInput:
        """Create the virtual mouse.

        Also records whether the mouse has absolute axes, which it does only
        when the screen size is known.

        Returns:
            A uinput device named ``tx2tx-virtual-mouse`` with five buttons,
            relative X, Y and both wheels, and absolute X and Y spanning the
            screen when its size is known.
        """
        capabilities: dict[int, list[int] | list[tuple[int, AbsInfo]]] = {
            ecodes.EV_KEY: [
                ecodes.BTN_LEFT,
                ecodes.BTN_MIDDLE,
                ecodes.BTN_RIGHT,
                ecodes.BTN_SIDE,
                ecodes.BTN_EXTRA,
            ],
            ecodes.EV_REL: [ecodes.REL_X, ecodes.REL_Y, ecodes.REL_WHEEL, ecodes.REL_HWHEEL],
        }
        absCaps: list[tuple[int, AbsInfo]] | None = None
        if self._width is not None and self._height is not None:
            absCaps = [
                (
                    ecodes.ABS_X,
                    AbsInfo(value=0, min=0, max=self._width - 1, fuzz=0, flat=0, resolution=0),
                ),
                (
                    ecodes.ABS_Y,
                    AbsInfo(value=0, min=0, max=self._height - 1, fuzz=0, flat=0, resolution=0),
                ),
            ]
            capabilities[ecodes.EV_ABS] = absCaps
        self._mouseSupportsAbs: bool = absCaps is not None
        return UInput(capabilities, name=_MOUSE_DEVICE_NAME)


class WaylandHelperDaemon:
    """The helper's command loop: one JSON request in, one JSON response out.

    Example:
        >>> daemon = WaylandHelperDaemon(width=1920, height=1080, devices=None)  # doctest: +SKIP
        >>> daemon.commandLoop_run()  # doctest: +SKIP
    """

    def __init__(self, width: int | None, height: int | None, devices: list[str] | None) -> None:
        """Open the input devices and create the virtual ones.

        Args:
            width: Screen width in pixels, or None to try the framebuffer.
            height: Screen height in pixels, or None to try the framebuffer.
            devices: Device nodes to read, or None for every
                ``/dev/input/event*`` node.
        """
        resolvedWidth: int | None
        resolvedHeight: int | None
        resolvedWidth, resolvedHeight = self._screenGeometryWithFallback_resolve(width, height)
        self._width: int | None = resolvedWidth
        self._height: int | None = resolvedHeight
        self._deviceManager: InputDeviceManager = InputDeviceManager(
            devicePaths=devices, width=resolvedWidth, height=resolvedHeight
        )
        self._uinput: UInputManager = UInputManager(width=resolvedWidth, height=resolvedHeight)
        self._commandHandlers: dict[str, CommandHandler] = self._commandHandlers_get()

    def _screenGeometryWithFallback_resolve(
        self, width: int | None, height: int | None
    ) -> tuple[int | None, int | None]:
        """Fill in a missing screen dimension from the framebuffer.

        Args:
            width: Screen width given on the command line, or None.
            height: Screen height given on the command line, or None.

        Returns:
            ``(width, height)``, each the given value if there was one, else
            the framebuffer's, else None.
        """
        if width is not None and height is not None:
            return width, height

        fallback: tuple[int, int] | None = self._fb0Geometry_read()
        if fallback is None:
            return width, height

        fallbackWidth: int
        fallbackHeight: int
        fallbackWidth, fallbackHeight = fallback
        resolvedWidth: int = width if width is not None else fallbackWidth
        resolvedHeight: int = height if height is not None else fallbackHeight
        return resolvedWidth, resolvedHeight

    def commandLoop_run(self) -> None:
        """Serve requests from stdin until it closes or ``shutdown`` arrives.

        Each non-blank line is one request. A command that raises is answered
        with an error response carrying the exception's text, and the loop
        carries on.

        Example:
            >>> daemon.commandLoop_run()  # doctest: +SKIP
        """
        for line in sys.stdin:
            requestLine: str = line.strip()
            if not requestLine:
                continue
            try:
                request: RequestWire = json.loads(requestLine)
                cmd: str | None = request.get("cmd")
                payload: Mapping[str, object] = request.get("payload", {})
                result: Mapping[str, object] = self._command_handle(cmd, payload)
                self._result_write(result)
            except Exception as e:
                self._error_write(str(e))

    def _command_handle(
        self, cmd: str | None, payload: Mapping[str, object]
    ) -> Mapping[str, object]:
        """Run one command.

        Args:
            cmd: Command name from the request, or None if it had none.
            payload: The request's payload.

        Returns:
            The command's result object.

        Raises:
            ValueError: If the command is not one the helper knows.
        """
        commandHandler: CommandHandler | None = (
            self._commandHandlers.get(cmd) if cmd is not None else None
        )
        if commandHandler is None:
            raise ValueError(f"Unknown command: {cmd}")
        return commandHandler(payload)

    def _commandHandlers_get(self) -> dict[str, CommandHandler]:
        """Build the table that maps each command name to its handler.

        Returns:
            Handlers by command name.
        """
        return {
            COMMAND_HELLO: self._cmdHello_handle,
            COMMAND_SCREEN_GEOMETRY_GET: self._cmdScreenGeometryGet_handle,
            COMMAND_POINTER_POSITION_GET: self._cmdPointerPositionGet_handle,
            COMMAND_POINTER_DELTA_READ: self._cmdPointerDeltaRead_handle,
            COMMAND_CURSOR_POSITION_SET: self._cmdCursorPositionSet_handle,
            COMMAND_POINTER_GRAB: self._cmdPointerGrab_handle,
            COMMAND_POINTER_UNGRAB: self._cmdPointerUngrab_handle,
            COMMAND_KEYBOARD_GRAB: self._cmdKeyboardGrab_handle,
            COMMAND_KEYBOARD_UNGRAB: self._cmdKeyboardUngrab_handle,
            COMMAND_CURSOR_HIDE: self._cmdCursorHide_handle,
            COMMAND_CURSOR_SHOW: self._cmdCursorShow_handle,
            COMMAND_INPUT_EVENTS_READ: self._cmdInputEventsRead_handle,
            COMMAND_INJECT_MOUSE: self._cmdInjectMouse_handle,
            COMMAND_INJECT_KEY: self._cmdInjectKey_handle,
            COMMAND_SESSION_IS_NATIVE: self._cmdSessionIsNative_handle,
            COMMAND_SYNC: self._cmdSync_handle,
            COMMAND_SHUTDOWN: self._cmdShutdown_handle,
        }

    def _cmdHello_handle(self, payload: Mapping[str, object]) -> dict[str, str]:
        """Answer the handshake.

        Args:
            payload: Request payload. Not used.

        Returns:
            The helper's protocol version, under ``version``.
        """
        return {"version": _HELPER_VERSION}

    def _cmdScreenGeometryGet_handle(self, payload: Mapping[str, object]) -> GeometryWire:
        """Report the screen size.

        Args:
            payload: Request payload. Not used.

        Returns:
            The screen width and height in pixels.
        """
        width: int
        height: int
        width, height = self._screenGeometry_get()
        return {"width": width, "height": height}

    def _cmdPointerPositionGet_handle(self, payload: Mapping[str, object]) -> PositionWire:
        """Report the estimated pointer position.

        Args:
            payload: Request payload. Not used.

        Returns:
            The pointer x and y in pixels.
        """
        x: int
        y: int
        x, y = self._deviceManager.pointerPosition_get()
        return {"x": x, "y": y}

    def _cmdPointerDeltaRead_handle(self, payload: Mapping[str, object]) -> DeltaWire:
        """Report device motion collected since the last read, and reset it.

        Args:
            payload: Request payload. Not used.

        Returns:
            The collected ``dx`` and ``dy`` in device counts.
        """
        dx: int
        dy: int
        dx, dy = self._deviceManager.pointerDelta_take()
        return {"dx": dx, "dy": dy}

    def _cmdCursorPositionSet_handle(self, payload: Mapping[str, object]) -> dict[str, object]:
        """Move the cursor and reset the pointer estimate to match.

        Args:
            payload: Request payload with the target ``x`` and ``y``.

        Returns:
            An empty result.
        """
        position: PositionWire = cast(PositionWire, payload)
        x: int = int(position["x"])
        y: int = int(position["y"])
        self._deviceManager.pointerPosition_set(x, y)
        self._uinput.mouse_move(x=x, y=y)
        return {}

    def _cmdPointerGrab_handle(self, payload: Mapping[str, object]) -> GrabWire:
        """Grab the pointer devices.

        Args:
            payload: Request payload. Not used.

        Returns:
            The grab counts and device paths.
        """
        return grabSummary_serialize(self._deviceManager.pointer_grab())

    def _cmdPointerUngrab_handle(self, payload: Mapping[str, object]) -> UngrabWire:
        """Release the pointer devices.

        Args:
            payload: Request payload. Not used.

        Returns:
            The release counts and device paths.
        """
        return ungrabSummary_serialize(self._deviceManager.pointer_ungrab())

    def _cmdKeyboardGrab_handle(self, payload: Mapping[str, object]) -> KeyboardGrabWire:
        """Grab the keyboard devices.

        Args:
            payload: Request payload. Not used.

        Returns:
            The grab counts and device paths, including the typing keyboards.
        """
        return keyboardGrabSummary_serialize(self._deviceManager.keyboard_grab())

    def _cmdKeyboardUngrab_handle(self, payload: Mapping[str, object]) -> UngrabWire:
        """Release the keyboard devices.

        Args:
            payload: Request payload. Not used.

        Returns:
            The release counts and device paths.
        """
        return ungrabSummary_serialize(self._deviceManager.keyboard_ungrab())

    def _cmdCursorHide_handle(self, payload: Mapping[str, object]) -> CursorSupportWire:
        """Decline to hide the cursor, which this helper cannot do.

        Args:
            payload: Request payload. Not used.

        Returns:
            ``supported`` false, with the reason.
        """
        return {
            "supported": False,
            "reason": _CURSOR_UNSUPPORTED_REASON,
        }

    def _cmdCursorShow_handle(self, payload: Mapping[str, object]) -> CursorSupportWire:
        """Decline to show the cursor, which this helper cannot do.

        Args:
            payload: Request payload. Not used.

        Returns:
            ``supported`` false, with the reason.
        """
        return {
            "supported": False,
            "reason": _CURSOR_UNSUPPORTED_REASON,
        }

    def _cmdInputEventsRead_handle(self, payload: Mapping[str, object]) -> InputEventsWire:
        """Drain the captured events.

        Args:
            payload: Request payload. Not used.

        Returns:
            The captured events, oldest first, and the modifier bitmask.
        """
        events: list[InputEventRecord]
        modifierState: int
        events, modifierState = self._deviceManager.inputEvents_read()
        return {
            "events": [inputEventRecord_serialize(record) for record in events],
            "modifier_state": modifierState,
        }

    def _cmdInjectMouse_handle(self, payload: Mapping[str, object]) -> dict[str, object]:
        """Inject a mouse event.

        Args:
            payload: Request payload describing the mouse event.

        Returns:
            An empty result.
        """
        self._mouseEvent_inject(cast(MouseInjectWire, payload))
        return {}

    def _cmdInjectKey_handle(self, payload: Mapping[str, object]) -> dict[str, object]:
        """Inject a key event.

        Args:
            payload: Request payload describing the key event.

        Returns:
            An empty result.
        """
        self._keyEvent_inject(cast(KeyInjectWire, payload))
        return {}

    def _cmdSessionIsNative_handle(self, payload: Mapping[str, object]) -> SessionWire:
        """Report that the helper does not run on a native session.

        Args:
            payload: Request payload. Not used.

        Returns:
            ``native`` false.
        """
        return {"native": False}

    def _cmdSync_handle(self, payload: Mapping[str, object]) -> dict[str, object]:
        """Answer a no-op, proving every earlier command was handled.

        Args:
            payload: Request payload. Not used.

        Returns:
            An empty result.
        """
        return {}

    def _cmdShutdown_handle(self, payload: Mapping[str, object]) -> NoReturn:
        """Exit the helper process without answering.

        Args:
            payload: Request payload. Not used.
        """
        sys.exit(_EXIT_CLEAN)

    def _screenGeometry_get(self) -> tuple[int, int]:
        """Determine the screen size.

        Returns:
            ``(width, height)`` in pixels: the startup geometry when both
            dimensions are known, else the framebuffer's.

        Raises:
            RuntimeError: If neither source gives a size.
        """
        if self._width is not None and self._height is not None:
            return self._width, self._height

        fallback: tuple[int, int] | None = self._fb0Geometry_read()
        if fallback is not None:
            return fallback
        raise RuntimeError("Screen geometry unavailable; set --screen-width/--screen-height")

    def _fb0Geometry_read(self) -> tuple[int, int] | None:
        """Read the framebuffer size from sysfs.

        Returns:
            ``(width, height)`` from
            ``/sys/class/graphics/fb0/virtual_size``, or None if the file
            cannot be read or parsed.
        """
        try:
            with open(_FRAMEBUFFER_SIZE_PATH) as handle:
                data: str = handle.read().strip()
            widthStr, heightStr = data.split(",")
            return int(widthStr), int(heightStr)
        except Exception:
            return None

    def _mouseEvent_inject(self, payload: MouseInjectWire) -> None:
        """Inject one mouse event through the virtual mouse.

        Args:
            payload: The ``inject_mouse`` payload.

        Raises:
            ValueError: If the event type is not a mouse move or button
                event.
        """
        eventType: str | None = payload.get("event_type")
        if eventType == EventType.MOUSE_MOVE.value:
            x: int | None = payload.get("x")
            y: int | None = payload.get("y")
            self._uinput.mouse_move(x=x, y=y)
            return
        if eventType == EventType.MOUSE_BUTTON_PRESS.value:
            self._uinput.mouseButton_inject(int(payload["button"]), True)
            return
        if eventType == EventType.MOUSE_BUTTON_RELEASE.value:
            self._uinput.mouseButton_inject(int(payload["button"]), False)
            return
        raise ValueError(f"Unsupported mouse event: {eventType}")

    def _keyEvent_inject(self, payload: KeyInjectWire) -> None:
        """Inject one key event through the virtual keyboard.

        Args:
            payload: The ``inject_key`` payload.

        Raises:
            ValueError: If the event type is not a key press or release.
        """
        eventType: str | None = payload.get("event_type")
        keycode: int = int(payload["keycode"])
        if eventType == EventType.KEY_PRESS.value:
            self._uinput.key_inject(keycode, True)
            return
        if eventType == EventType.KEY_RELEASE.value:
            self._uinput.key_inject(keycode, False)
            return
        raise ValueError(f"Unsupported key event: {eventType}")

    def _result_write(self, result: Mapping[str, object]) -> None:
        """Write a success response to stdout.

        Args:
            result: The command's result object.
        """
        response: ResponseWire = {"ok": True, "result": result}
        sys.stdout.write(json.dumps(response) + "\n")
        sys.stdout.flush()

    def _error_write(self, message: str) -> None:
        """Write an error response to stdout.

        Args:
            message: Text of the exception the command raised.
        """
        response: ResponseWire = {"ok": False, "error": message}
        sys.stdout.write(json.dumps(response) + "\n")
        sys.stdout.flush()


def _devices_parse(value: str | None) -> list[str] | None:
    """Split the ``--devices`` value into device paths.

    Args:
        value: Comma-separated device paths, or None.

    Returns:
        The paths with surrounding whitespace removed and empty entries
        dropped; None if the value is None or empty.

    Example:
        >>> _devices_parse("/dev/input/event3, /dev/input/event4,")
        ['/dev/input/event3', '/dev/input/event4']
        >>> _devices_parse("") is None
        True
    """
    if not value:
        return None
    return [item.strip() for item in value.split(",") if item.strip()]


def arguments_parse() -> HelperArguments:
    """Parse the helper's command line from ``sys.argv``.

    Recognises ``--screen-width N``, ``--screen-height N`` and
    ``--devices PATH[,PATH...]``; anything else is skipped.

    Returns:
        The parsed settings, None for each option not given.

    Raises:
        ValueError: If a screen dimension is not an integer.
        IndexError: If an option is the last argument and has no value.

    Example:
        >>> sys.argv = ["tx2tx-wayland-helper", "--screen-width", "1920"]  # doctest: +SKIP
        >>> arguments_parse()  # doctest: +SKIP
        HelperArguments(width=1920, height=None, devices=None)
    """
    args: list[str] = sys.argv[1:]
    width: int | None = None
    height: int | None = None
    devices: list[str] | None = None
    idx: int = 0
    while idx < len(args):
        if args[idx] == "--screen-width":
            idx += 1
            width = int(args[idx])
        elif args[idx] == "--screen-height":
            idx += 1
            height = int(args[idx])
        elif args[idx] == "--devices":
            idx += 1
            devices = _devices_parse(args[idx])
        idx += 1
    return HelperArguments(width=width, height=height, devices=devices)


def main() -> None:
    """Run the helper daemon; the ``tx2tx-wayland-helper`` entry point.

    Any failure, at startup or later, is reported on stderr with its
    traceback and the process exits with status 1.

    Example:
        >>> main()  # doctest: +SKIP
    """
    try:
        parsed: HelperArguments = arguments_parse()
        daemon: WaylandHelperDaemon = WaylandHelperDaemon(
            width=parsed.width,
            height=parsed.height,
            devices=parsed.devices,
        )
        daemon.commandLoop_run()
    except Exception as e:
        sys.stderr.write(f"Helper initialization failed: {e}\n")
        sys.stderr.write(traceback.format_exc())
        sys.stderr.flush()
        sys.exit(_EXIT_FAILURE)


if __name__ == "__main__":
    main()
