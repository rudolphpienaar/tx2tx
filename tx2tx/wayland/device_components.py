"""Building blocks of the Wayland helper daemon's input capture.

The helper daemon reads raw input from evdev device nodes. This module holds
the three pieces of that which have no protocol knowledge: finding and
classifying the devices, counting exclusive grabs so that nested grab requests
release the kernel grab only once, and queueing captured events between the
reader thread and the command loop.

Key components:
    - DeviceRegistry: opens evdev devices and classifies them as pointers,
      keyboards and typing keyboards.
    - GrabRefCounter: reference-counted exclusive grab per device.
    - InputEventQueue: bounded, thread-safe queue of captured events.
    - GRAB_STATUS_*: the outcomes ``GrabRefCounter`` reports.

Typical usage:
    registry = DeviceRegistry(devicePaths=None)
    counter = GrabRefCounter(registry)
    for device in registry.keyboardDevices_get():
        status, path = counter.grab_apply(device)

Dependencies:
    python-evdev, which builds only on Linux, and read access to the
    ``/dev/input/event*`` nodes, which normally means running as root or in
    the ``input`` group.
"""

from __future__ import annotations

import os
import threading
from collections import deque

from evdev import InputDevice, ecodes

from tx2tx.wayland.protocol import InputEventRecord

GRAB_STATUS_GRABBED: str = "grabbed"
GRAB_STATUS_ALREADY_GRABBED: str = "already_grabbed"
GRAB_STATUS_FAILED: str = "failed"
GRAB_STATUS_DEFERRED: str = "deferred"
GRAB_STATUS_RELEASED: str = "released"

EVENT_QUEUE_CAPACITY: int = 8192

_INPUT_DEVICE_DIRECTORY: str = "/dev/input"
_EVENT_NODE_PREFIX: str = "event"
_DEVICE_PATH_UNKNOWN: str = "unknown"


class DeviceRegistry:
    """The evdev devices the helper reads, classified by what they can do.

    Devices are opened once, at construction, and never re-scanned: a device
    plugged in later is not seen. A device is a pointer if it reports relative
    X or Y motion or has a left or right button; a keyboard if it reports any
    key or button at all (so most pointers are also keyboards); and a typing
    keyboard if it has both the A and Enter keys.

    Example:
        >>> registry = DeviceRegistry(["/dev/input/event3"])  # doctest: +SKIP
        >>> [device.path for device in registry.mouseDevices_get()]  # doctest: +SKIP
        ['/dev/input/event3']
    """

    def __init__(self, devicePaths: list[str] | None) -> None:
        """Open and classify the input devices.

        Args:
            devicePaths: Device nodes to open, or None to open every
                ``/dev/input/event*`` node. Paths that cannot be opened are
                skipped silently.
        """
        self._devices: list[InputDevice] = self._devices_open(devicePaths)
        self._mouseDevices: list[InputDevice] = [
            device for device in self._devices if self._deviceIsMouse_check(device)
        ]
        self._keyboardDevices: list[InputDevice] = [
            device for device in self._devices if ecodes.EV_KEY in device.capabilities()
        ]
        self._typingKeyboardDevices: list[InputDevice] = [
            device for device in self._keyboardDevices if self._deviceIsTypingKeyboard_check(device)
        ]
        self._mouseFds: set[int] = {device.fd for device in self._mouseDevices}
        self._keyboardFds: set[int] = {device.fd for device in self._keyboardDevices}
        self._typingKeyboardFds: set[int] = {device.fd for device in self._typingKeyboardDevices}
        self._pathByFd: dict[int, str] = {device.fd: device.path for device in self._devices}

    def allDevices_get(self) -> list[InputDevice]:
        """Return every device that could be opened.

        Returns:
            The registry's own list, in the order the devices were opened.

        Example:
            >>> len(registry.allDevices_get())  # doctest: +SKIP
            7
        """
        return self._devices

    def mouseDevices_get(self) -> list[InputDevice]:
        """Return the pointer devices.

        Returns:
            The registry's own list of devices with relative X or Y motion or
            a left or right button.

        Example:
            >>> [device.path for device in registry.mouseDevices_get()]  # doctest: +SKIP
            ['/dev/input/event3']
        """
        return self._mouseDevices

    def keyboardDevices_get(self) -> list[InputDevice]:
        """Return the keyboard devices.

        Returns:
            The registry's own list of devices that report any key or button.

        Example:
            >>> [device.path for device in registry.keyboardDevices_get()]  # doctest: +SKIP
            ['/dev/input/event3', '/dev/input/event4']
        """
        return self._keyboardDevices

    def mouseFds_get(self) -> set[int]:
        """Return the file descriptors of the pointer devices.

        Returns:
            The registry's own set.

        Example:
            >>> registry.mouseFds_get()  # doctest: +SKIP
            {5}
        """
        return self._mouseFds

    def keyboardFds_get(self) -> set[int]:
        """Return the file descriptors of the keyboard devices.

        Returns:
            The registry's own set.

        Example:
            >>> registry.keyboardFds_get()  # doctest: +SKIP
            {5, 6}
        """
        return self._keyboardFds

    def typingKeyboardFds_get(self) -> set[int]:
        """Return the file descriptors of the typing keyboards.

        Returns:
            The registry's own set: keyboards with both the A and Enter keys.

        Example:
            >>> registry.typingKeyboardFds_get()  # doctest: +SKIP
            {6}
        """
        return self._typingKeyboardFds

    def pathForFd_get(self, fd: int) -> str:
        """Look up the device node path behind a file descriptor.

        Args:
            fd: File descriptor of an opened device.

        Returns:
            The device path, or ``"unknown"`` if the registry did not open
            that descriptor.

        Example:
            >>> registry.pathForFd_get(5)  # doctest: +SKIP
            '/dev/input/event3'
        """
        return self._pathByFd.get(fd, _DEVICE_PATH_UNKNOWN)

    def _devices_open(self, devicePaths: list[str] | None) -> list[InputDevice]:
        """Open the evdev device nodes.

        Args:
            devicePaths: Device nodes to open, or None for every
                ``/dev/input/event*`` node.

        Returns:
            The devices that opened, in path-list order. A path that fails to
            open, for any reason, is left out.
        """
        paths: list[str]
        if devicePaths is None:
            paths = [
                os.path.join(_INPUT_DEVICE_DIRECTORY, entry)
                for entry in os.listdir(_INPUT_DEVICE_DIRECTORY)
                if entry.startswith(_EVENT_NODE_PREFIX)
            ]
        else:
            paths = devicePaths

        devices: list[InputDevice] = []
        for path in paths:
            try:
                devices.append(InputDevice(path))
            except Exception:
                continue
        return devices

    def _deviceIsMouse_check(self, device: InputDevice) -> bool:
        """Decide whether a device is a pointer.

        Args:
            device: An opened device.

        Returns:
            True if the device reports relative X or Y motion, or has a left
            or right button.
        """
        capabilities: dict[int, list[object]] = device.capabilities()
        relCaps: list[object] = capabilities.get(ecodes.EV_REL, [])
        if ecodes.REL_X in relCaps or ecodes.REL_Y in relCaps:
            return True
        keyCaps: list[object] = capabilities.get(ecodes.EV_KEY, [])
        return ecodes.BTN_LEFT in keyCaps or ecodes.BTN_RIGHT in keyCaps

    def _deviceIsTypingKeyboard_check(self, device: InputDevice) -> bool:
        """Decide whether a device is a keyboard a person types on.

        Args:
            device: An opened device.

        Returns:
            True if the device has both the A key and the Enter key, which
            separates real keyboards from power buttons, lid switches and
            mice that merely report some keys.
        """
        capabilities: dict[int, list[object]] = device.capabilities()
        keyCaps: list[object] = capabilities.get(ecodes.EV_KEY, [])
        return ecodes.KEY_A in keyCaps and ecodes.KEY_ENTER in keyCaps


class GrabRefCounter:
    """Reference-counted exclusive grab of evdev devices.

    A device can be a pointer and a keyboard at once, so a pointer grab and a
    keyboard grab may both claim it. The kernel grab is taken on the first
    claim and released on the last.

    Example:
        >>> from types import SimpleNamespace
        >>> calls = []
        >>> device = SimpleNamespace(
        ...     fd=7,
        ...     grab=lambda: calls.append("grab"),
        ...     ungrab=lambda: calls.append("ungrab"),
        ... )
        >>> registry = SimpleNamespace(pathForFd_get=lambda fd: f"/dev/input/event{fd}")
        >>> counter = GrabRefCounter(registry)
        >>> counter.grab_apply(device)
        ('grabbed', '/dev/input/event7')
        >>> counter.grab_apply(device)
        ('already_grabbed', '/dev/input/event7')
        >>> counter.ungrab_apply(device)
        ('deferred', '/dev/input/event7')
        >>> counter.ungrab_apply(device)
        ('released', '/dev/input/event7')
        >>> calls
        ['grab', 'ungrab']
    """

    def __init__(self, registry: DeviceRegistry) -> None:
        """Start with nothing grabbed.

        Args:
            registry: Registry used to report device paths.
        """
        self._registry: DeviceRegistry = registry
        self._refcountByFd: dict[int, int] = {}

    def grab_apply(self, device: InputDevice) -> tuple[str, str]:
        """Claim a device, taking the kernel grab if this is the first claim.

        Args:
            device: Device to grab.

        Returns:
            ``(status, devicePath)``. The status is ``"grabbed"`` when the
            kernel grab was taken, ``"already_grabbed"`` when the device was
            already held and only the count rose, and ``"failed"`` when the
            kernel grab raised, in which case nothing is counted.

        Example:
            >>> from types import SimpleNamespace
            >>> registry = SimpleNamespace(pathForFd_get=lambda fd: "/dev/input/event7")
            >>> device = SimpleNamespace(fd=7, grab=lambda: None)
            >>> GrabRefCounter(registry).grab_apply(device)
            ('grabbed', '/dev/input/event7')
        """
        fd: int = device.fd
        path: str = self._registry.pathForFd_get(fd)
        currentCount: int = self._refcountByFd.get(fd, 0)
        if currentCount > 0:
            self._refcountByFd[fd] = currentCount + 1
            return GRAB_STATUS_ALREADY_GRABBED, path
        try:
            device.grab()
            self._refcountByFd[fd] = 1
            return GRAB_STATUS_GRABBED, path
        except Exception:
            return GRAB_STATUS_FAILED, path

    def ungrab_apply(self, device: InputDevice) -> tuple[str, str]:
        """Drop one claim on a device, releasing the kernel grab on the last.

        Args:
            device: Device to release.

        Returns:
            ``(status, devicePath)``. The status is ``"released"`` when the
            kernel grab was released, ``"deferred"`` when another claim still
            holds the device, and ``"failed"`` when the device was not held
            or the kernel release raised.

        Example:
            >>> from types import SimpleNamespace
            >>> registry = SimpleNamespace(pathForFd_get=lambda fd: "/dev/input/event7")
            >>> device = SimpleNamespace(fd=7, ungrab=lambda: None)
            >>> GrabRefCounter(registry).ungrab_apply(device)
            ('failed', '/dev/input/event7')
        """
        fd: int = device.fd
        path: str = self._registry.pathForFd_get(fd)
        currentCount: int = self._refcountByFd.get(fd, 0)
        if currentCount <= 0:
            return GRAB_STATUS_FAILED, path
        if currentCount > 1:
            self._refcountByFd[fd] = currentCount - 1
            return GRAB_STATUS_DEFERRED, path
        try:
            device.ungrab()
            self._refcountByFd.pop(fd, None)
            return GRAB_STATUS_RELEASED, path
        except Exception:
            # Recover from stale userspace state: if kernel ungrab fails,
            # drop local refcount so future grab attempts re-issue a real grab.
            self._refcountByFd.pop(fd, None)
            return GRAB_STATUS_FAILED, path

    def grabbed_check(self, fd: int) -> bool:
        """Report whether a device is currently held.

        Args:
            fd: File descriptor of the device.

        Returns:
            True if at least one claim holds the device.

        Example:
            >>> from types import SimpleNamespace
            >>> registry = SimpleNamespace(pathForFd_get=lambda fd: "/dev/input/event7")
            >>> GrabRefCounter(registry).grabbed_check(7)
            False
        """
        return self._refcountByFd.get(fd, 0) > 0


class InputEventQueue:
    """Bounded, thread-safe queue of captured input events.

    The daemon's reader thread adds events and its command loop drains them.
    When the queue is full the oldest event is dropped to make room.

    Example:
        >>> from tx2tx.common.types import EventType
        >>> from tx2tx.wayland.protocol import KeyRecord
        >>> queue = InputEventQueue(maxEvents=2)
        >>> for keycode in (30, 31, 32):
        ...     queue.event_add(KeyRecord(EventType.KEY_PRESS, keycode, None, 0, "kbd"))
        >>> [record.keycode for record in queue.events_drain()]
        [31, 32]
        >>> queue.events_drain()
        []
    """

    def __init__(self, maxEvents: int = EVENT_QUEUE_CAPACITY) -> None:
        """Create an empty queue.

        Args:
            maxEvents: Most events held at once; adding to a full queue drops
                the oldest.
        """
        self._lock: threading.Lock = threading.Lock()
        self._events: deque[InputEventRecord] = deque(maxlen=maxEvents)

    def event_add(self, record: InputEventRecord) -> None:
        """Append one captured event.

        Args:
            record: The event to queue.

        Example:
            >>> from tx2tx.common.types import EventType
            >>> from tx2tx.wayland.protocol import KeyRecord
            >>> queue = InputEventQueue()
            >>> queue.event_add(KeyRecord(EventType.KEY_PRESS, 30, None, 0, "kbd"))
        """
        with self._lock:
            self._events.append(record)

    def events_drain(self) -> list[InputEventRecord]:
        """Remove and return everything queued.

        Returns:
            The queued events, oldest first. Empty if nothing was queued.

        Example:
            >>> InputEventQueue().events_drain()
            []
        """
        with self._lock:
            events: list[InputEventRecord] = list(self._events)
            self._events.clear()
        return events

    def events_clear(self) -> None:
        """Discard everything queued.

        Example:
            >>> queue = InputEventQueue()
            >>> queue.events_clear()
            >>> queue.events_drain()
            []
        """
        with self._lock:
            self._events.clear()
