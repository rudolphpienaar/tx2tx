"""Diagnostic: grab the keyboards through the helper and print what is captured.

When keys do not reach the remote machine on Wayland, the first question is
whether the helper captures them at all. This command starts the helper
exactly as tx2tx would, grabs the keyboards, and prints one line per key
press and release until interrupted or timed out. While it runs, the grabbed
keyboards do not type into the local session.

Key components:
    - ProbeConfig: the probe's command-line settings.
    - KeyboardProbe: grabs the keyboards and prints captured key events.
    - arguments_parse: command line to ``ProbeConfig``.
    - main: command-line entry point.

Typical usage:
    python -m tx2tx.wayland.keyboard_probe --helper "sudo tx2tx-wayland-helper" --timeout 10

Dependencies:
    A working helper command (see ``tx2tx.wayland.helper_daemon``). Intervals
    and timeouts are seconds. Exits 0 after a clean run and 2 if no keyboard
    could be grabbed.
"""

from __future__ import annotations

import argparse
import contextlib
import signal
import sys
import time
from dataclasses import dataclass
from types import FrameType

from tx2tx.wayland.helper import WaylandHelperClient
from tx2tx.wayland.protocol import InputEventBatch, KeyboardGrabSummary, KeyRecord

EXIT_CLEAN: int = 0
EXIT_NOTHING_GRABBED: int = 2
POLL_INTERVAL_SECONDS: float = 0.01
_TIMESTAMP_FORMAT: str = "%Y-%m-%d %H:%M:%S"


@dataclass
class ProbeConfig:
    """Runtime configuration for the keyboard probe.

    Attributes:
        helperCommand: Command line that starts the helper.
        pollIntervalSec: Pause between two reads of the helper's event
            queue, in seconds.
        timeoutSec: Run time after which the probe stops by itself, in
            seconds, or None to run until interrupted.

    Example:
        >>> ProbeConfig("tx2tx-wayland-helper", pollIntervalSec=0.01, timeoutSec=None)
        ProbeConfig(helperCommand='tx2tx-wayland-helper', pollIntervalSec=0.01, timeoutSec=None)
    """

    helperCommand: str
    pollIntervalSec: float
    timeoutSec: float | None


class KeyboardProbe:
    """Grabs the keyboards through the helper and prints captured key events.

    Example:
        >>> probe = KeyboardProbe(ProbeConfig("tx2tx-wayland-helper", 0.01, 5.0))
        >>> probe.probe_run()  # doctest: +SKIP
        0
    """

    def __init__(self, config: ProbeConfig) -> None:
        """Prepare the probe; the helper is not started yet.

        Args:
            config: Probe settings.
        """
        self._config: ProbeConfig = config
        self._helper: WaylandHelperClient = WaylandHelperClient(config.helperCommand)
        self._running: bool = True
        self._startTimeMonotonic: float = time.monotonic()

    def signalHandle_requestStop(self, signum: int, _frame: FrameType | None) -> None:
        """Ask the probe loop to stop; installed as a signal handler.

        Args:
            signum: Number of the signal received. Not used.
            _frame: Stack frame the signal interrupted. Not used.

        Example:
            >>> probe = KeyboardProbe(ProbeConfig("tx2tx-wayland-helper", 0.01, None))
            >>> signal.signal(signal.SIGINT, probe.signalHandle_requestStop)  # doctest: +SKIP
        """
        _ = signum
        self._running = False

    def probe_run(self) -> int:
        """Start the helper, grab the keyboards and print key events.

        Runs until a signal handler asks it to stop or the configured timeout
        passes. The grab is not released here; call ``probe_close``.

        Returns:
            ``EXIT_CLEAN`` after a normal run, ``EXIT_NOTHING_GRABBED`` if no
            keyboard was newly grabbed.

        Raises:
            RuntimeError: If the helper cannot be started or its connection
                fails.

        Example:
            >>> probe = KeyboardProbe(ProbeConfig("tx2tx-wayland-helper", 0.01, 5.0))
            >>> probe.probe_run()  # doctest: +SKIP
            0
        """
        self._helper.connection_establish()

        grabResult: KeyboardGrabSummary = self._helper.keyboard_grab()
        grabbedCount: int = grabResult.grabbed
        failedCount: int = grabResult.failed
        grabbedDevices: list[str] = grabResult.grabbedDevices
        failedDevices: list[str] = grabResult.failedDevices

        print(
            f"[KEYBOARD_GRAB] grabbed={grabbedCount} failed={failedCount}",
            flush=True,
        )
        print(f"[KEYBOARD_GRAB] grabbed_devices={grabbedDevices}", flush=True)
        print(f"[KEYBOARD_GRAB] failed_devices={failedDevices}", flush=True)

        if grabbedCount <= 0:
            print(
                "[ERROR] No keyboard devices grabbed. Key capture will not work.",
                file=sys.stderr,
                flush=True,
            )
            return EXIT_NOTHING_GRABBED

        while self._running:
            if self._timeoutExceeded_check():
                self._running = False
                break
            batch: InputEventBatch = self._helper.inputEvents_read()
            for record in batch.events:
                if not isinstance(record, KeyRecord):
                    continue
                stateValue: int = record.state if record.state is not None else batch.modifierState
                timestamp: str = time.strftime(_TIMESTAMP_FORMAT)
                print(
                    f"{timestamp} [{record.eventType.value}] keycode={record.keycode} "
                    f"state=0x{stateValue:x} device={record.sourceDevice}",
                    flush=True,
                )
            time.sleep(self._config.pollIntervalSec)

        return EXIT_CLEAN

    def _timeoutExceeded_check(self) -> bool:
        """Report whether the probe has run for its configured timeout.

        Returns:
            True once the timeout has passed; always False without one.
        """
        timeoutSec: float | None = self._config.timeoutSec
        if timeoutSec is None:
            return False
        currentTime: float = time.monotonic()
        elapsedSec: float = currentTime - self._startTimeMonotonic
        return elapsedSec >= timeoutSec

    def probe_close(self) -> None:
        """Release the keyboard grab and stop the helper.

        A failure to release is ignored, because stopping the helper drops
        its grabs anyway.

        Example:
            >>> probe = KeyboardProbe(ProbeConfig("tx2tx-wayland-helper", 0.01, None))
            >>> probe.probe_close()
        """
        with contextlib.suppress(Exception):
            _ = self._helper.keyboard_ungrab()
        self._helper.connection_close()


def arguments_parse() -> ProbeConfig:
    """Parse the command line into a probe configuration.

    Returns:
        The settings given by ``--helper`` (required), ``--poll-interval``
        and ``--timeout``.

    Example:
        >>> sys.argv = ["keyboard_probe", "--helper", "tx2tx-wayland-helper"]  # doctest: +SKIP
        >>> arguments_parse()  # doctest: +SKIP
        ProbeConfig(helperCommand='tx2tx-wayland-helper', pollIntervalSec=0.01, timeoutSec=None)
    """
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        description="Wayland keyboard capture probe (uses tx2tx helper)."
    )
    parser.add_argument(
        "--helper",
        required=True,
        help="Helper command string (e.g. './.venv/bin/tx2tx-wayland-helper').",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=POLL_INTERVAL_SECONDS,
        help="Polling interval in seconds (default: 0.01).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Optional timeout in seconds for automatic graceful exit.",
    )
    args: argparse.Namespace = parser.parse_args()
    return ProbeConfig(
        helperCommand=str(args.helper),
        pollIntervalSec=float(args.poll_interval),
        timeoutSec=(float(args.timeout) if args.timeout is not None else None),
    )


def main() -> int:
    """Run the keyboard probe from the command line.

    Returns:
        The probe's exit code.

    Example:
        >>> sys.exit(main())  # doctest: +SKIP
    """
    config: ProbeConfig = arguments_parse()
    probe: KeyboardProbe = KeyboardProbe(config)
    signal.signal(signal.SIGINT, probe.signalHandle_requestStop)
    signal.signal(signal.SIGTERM, probe.signalHandle_requestStop)

    try:
        return probe.probe_run()
    finally:
        probe.probe_close()


if __name__ == "__main__":
    sys.exit(main())
