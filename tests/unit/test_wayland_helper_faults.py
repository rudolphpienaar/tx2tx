"""Unit tests for how the Wayland helper and its client report faults."""

from __future__ import annotations

import shlex
import sys

import pytest

from tx2tx.wayland.helper import WaylandHelperClient

# A stand-in helper: writes far more to stderr than a pipe holds, answers the
# handshake, then exits without answering the next command.
NOISY_HELPER_SOURCE: str = (
    "import sys\n"
    "for index in range(20000):\n"
    "    sys.stderr.write(f'noise line {index}\\n')\n"
    "sys.stdin.readline()\n"
    'sys.stdout.write(\'{"ok": true, "result": {}}\\n\')\n'
    "sys.stdout.flush()\n"
    "sys.stdin.readline()\n"
    "sys.stderr.write('final words\\n')\n"
)


class TestHelperStderr:
    """The client's handling of what the helper writes to stderr.

    Example:
        pytest tests/unit/test_wayland_helper_faults.py::TestHelperStderr
    """

    def test_fullStderrDoesNotBlockAndItsTailIsReported(self) -> None:
        """A chatty helper still answers, and its last words reach the error."""
        command: str = f"{shlex.quote(sys.executable)} -c {shlex.quote(NOISY_HELPER_SOURCE)}"
        helper = WaylandHelperClient(command)
        helper.connection_establish()
        try:
            with pytest.raises(RuntimeError, match="final words"):
                helper.connection_sync()
        finally:
            helper.connection_close()


class TestStoppedReader:
    """The daemon's answer once its device reader has ended.

    Example:
        pytest tests/unit/test_wayland_helper_faults.py::TestStoppedReader
    """

    def test_readsAreRefused(self) -> None:
        """Input is not reported as merely absent when nothing reads devices."""
        pytest.importorskip("evdev")
        from tx2tx.wayland.helper_daemon import InputDeviceManager

        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._readerStopReason = "no readable input device is left"

        with pytest.raises(RuntimeError, match="reader stopped"):
            manager.inputEvents_read()
        with pytest.raises(RuntimeError, match="reader stopped"):
            manager.pointerDelta_take()

    def test_readerRecordsWhyItEnded(self) -> None:
        """A reader that runs out of devices records the reason."""
        pytest.importorskip("evdev")
        from types import SimpleNamespace

        from tx2tx.wayland.helper_daemon import InputDeviceManager

        manager: InputDeviceManager = InputDeviceManager.__new__(InputDeviceManager)
        manager._readerStopReason = None
        manager._registry = SimpleNamespace(allDevices_get=lambda: [])  # type: ignore[assignment]
        manager._disabledDeviceFds = set()

        manager._events_loop()

        assert manager._readerStopReason == "no readable input device is left"
