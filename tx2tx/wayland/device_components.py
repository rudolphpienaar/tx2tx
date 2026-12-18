"""Wayland helper device component primitives."""

from __future__ import annotations

import os
import threading
from collections import deque
from typing import Any

from evdev import InputDevice, ecodes


class DeviceRegistry:
    """Discovers and classifies evdev devices for helper usage."""

    def __init__(self, devicePaths: list[str] | None) -> None:
        """Initialize and classify input devices.

        Args:
            devicePaths: Optional explicit device paths.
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

    def devices_all(self) -> list[InputDevice]:
        """Return all tracked devices."""
        return self._devices

    def devices_mouse(self) -> list[InputDevice]:
        """Return pointer-class devices."""
        return self._mouseDevices

    def devices_keyboard(self) -> list[InputDevice]:
        """Return keyboard-class devices."""
        return self._keyboardDevices

    def mouseFds_get(self) -> set[int]:
        """Return mouse device file descriptors."""
        return self._mouseFds

    def keyboardFds_get(self) -> set[int]:
        """Return keyboard device file descriptors."""
        return self._keyboardFds

    def typingKeyboardFds_get(self) -> set[int]:
        """Return typing-keyboard device file descriptors."""
        return self._typingKeyboardFds

    def pathForFd_get(self, fd: int) -> str:
        """Resolve device path for fd.

        Args:
            fd: Device file descriptor.

        Returns:
            Device path or 'unknown'.
        """
        return self._pathByFd.get(fd, "unknown")

    def _devices_open(self, devicePaths: list[str] | None) -> list[InputDevice]:
        """Open evdev devices.

        Args:
            devicePaths: Optional explicit device paths.

        Returns:
            Opened devices.
        """
        paths: list[str]
        if devicePaths is None:
            paths = [
                os.path.join("/dev/input", entry)
                for entry in os.listdir("/dev/input")
                if entry.startswith("event")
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
        """Determine whether device is pointer-like.

        Args:
            device: Input device.

        Returns:
            True when device has pointer characteristics.
        """
        capabilities: dict[int, Any] = device.capabilities()
        relCaps = capabilities.get(ecodes.EV_REL, [])
        if ecodes.REL_X in relCaps or ecodes.REL_Y in relCaps:
            return True
        keyCaps = capabilities.get(ecodes.EV_KEY, [])
        return ecodes.BTN_LEFT in keyCaps or ecodes.BTN_RIGHT in keyCaps

    def _deviceIsTypingKeyboard_check(self, device: InputDevice) -> bool:
        """Determine whether device is a typing keyboard.

        Args:
            device: Input device.

        Returns:
            True when the device exposes alphanumeric typing keys.
        """
        capabilities: dict[int, Any] = device.capabilities()
        keyCaps = capabilities.get(ecodes.EV_KEY, [])
        return ecodes.KEY_A in keyCaps and ecodes.KEY_ENTER in keyCaps


class GrabRefCounter:
    """Tracks exclusive grab reference counts per device fd."""

    def __init__(self, registry: DeviceRegistry) -> None:
        """Initialize grab tracker.

        Args:
            registry: Device registry.
        """
        self._registry: DeviceRegistry = registry
        self._refcountByFd: dict[int, int] = {}

    def grab_apply(self, device: InputDevice) -> tuple[str, str]:
        """Apply refcounted grab.

        Args:
            device: Device to grab.

        Returns:
            Tuple of (status, devicePath).
        """
        fd: int = device.fd
        path: str = self._registry.pathForFd_get(fd)
        currentCount: int = self._refcountByFd.get(fd, 0)
        if currentCount > 0:
            self._refcountByFd[fd] = currentCount + 1
            return "already_grabbed", path
        try:
            device.grab()
            self._refcountByFd[fd] = 1
            return "grabbed", path
        except Exception:
            return "failed", path

    def ungrab_apply(self, device: InputDevice) -> tuple[str, str]:
        """Apply refcounted ungrab.

        Args:
            device: Device to ungrab.

        Returns:
            Tuple of (status, devicePath).
        """
        fd: int = device.fd
        path: str = self._registry.pathForFd_get(fd)
        currentCount: int = self._refcountByFd.get(fd, 0)
        if currentCount <= 0:
            return "failed", path
        if currentCount > 1:
            self._refcountByFd[fd] = currentCount - 1
            return "deferred", path
        try:
            device.ungrab()
            self._refcountByFd.pop(fd, None)
            return "released", path
        except Exception:
            # Recover from stale userspace state: if kernel ungrab fails,
            # drop local refcount so future grab attempts re-issue a real grab.
            self._refcountByFd.pop(fd, None)
            return "failed", path

    def grabbed_check(self, fd: int) -> bool:
        """Check whether a device fd is currently grabbed.

        Args:
            fd: Device file descriptor.

        Returns:
            True when refcount indicates an active grab.
        """
        return self._refcountByFd.get(fd, 0) > 0


class InputEventQueue:
    """Thread-safe queue of helper event payloads."""

    def __init__(self, maxEvents: int = 8192) -> None:
        """Initialize queue."""
        self._lock: threading.Lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=maxEvents)

    def event_add(self, payload: dict[str, Any]) -> None:
        """Append an event payload.

        Args:
            payload: Event payload.
        """
        with self._lock:
            self._events.append(payload)

    def events_drain(self) -> list[dict[str, Any]]:
        """Drain all queued payloads.

        Returns:
            Collected payload list.
        """
        with self._lock:
            events: list[dict[str, Any]] = list(self._events)
            self._events.clear()
        return events

    def events_clear(self) -> None:
        """Clear all queued payloads.

        Returns:
            None.
        """
        with self._lock:
            self._events.clear()
