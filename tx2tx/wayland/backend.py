"""Wayland implementations of the tx2tx display, capture and injection backends.

A Wayland compositor does not let an ordinary client read global input, warp
the pointer or inject events, so everything here is delegated to a privileged
helper process (see ``tx2tx.wayland.helper_daemon``) reached through
``WaylandHelperClient``. The pointer position can optionally come from GNOME
Shell instead of the helper's own estimate.

Key components:
    - WaylandDisplayBackend: screen geometry, pointer position, cursor warp
      and exclusive pointer and keyboard grabs.
    - WaylandInputCapturer: turns the helper's captured events into tx2tx
      ``MouseEvent`` and ``KeyEvent`` objects.
    - WaylandInputInjector: sends tx2tx events to the helper for injection.

Typical usage:
    display = WaylandDisplayBackend(
        helperCommand="sudo tx2tx-wayland-helper", screenWidth=1920, screenHeight=1080
    )
    display.connection_establish()
    capturer = WaylandInputCapturer(displayBackend=display)
    events, modifierState = capturer.inputEvents_read()

Dependencies:
    A helper command that speaks the protocol in ``tx2tx.wayland.protocol``.
    Keysym lookup needs python-evdev and python-xlib and degrades to
    keycode-only events without them. Positions are pixels; captured keycodes
    are Linux evdev codes and leave here as X11 keycodes (evdev code plus 8).
"""

from __future__ import annotations

import dataclasses
import logging
import time

from tx2tx.common.types import (
    EventType,
    KeyEvent,
    MouseEvent,
    PointerDelta,
    Position,
    Screen,
)
from tx2tx.input.backend import DisplayBackend, InputCapturer, InputEvent, InputInjector
from tx2tx.wayland.gnome_pointer import GnomePointerProvider
from tx2tx.wayland.gnome_truth_bridge import GnomeTruthBridgePointerProvider
from tx2tx.wayland.helper import WaylandHelperClient
from tx2tx.wayland.keysym_mapping import (
    evdevKeycodeFromKeysym_get,
    keysymFromEvdevKeycode_get,
)
from tx2tx.wayland.protocol import (
    GrabSummary,
    InputEventBatch,
    KeyboardGrabSummary,
    KeyRecord,
    MouseButtonRecord,
)

logger = logging.getLogger(__name__)

POINTER_PROVIDER_HELPER: str = "helper"
POINTER_PROVIDER_GNOME: str = "gnome"
POINTER_PROVIDER_GNOME_BRIDGE: str = "gnome_bridge"

_POINTER_HEALTH_LOG_INTERVAL_SECONDS: float = 5.0
_SAMPLE_AGE_UNAVAILABLE: str = "n/a"

_KEYBOARD_GRAB_MAX_ATTEMPTS: int = 3
# Gives a restarted helper time to open its devices before the next attempt.
_KEYBOARD_GRAB_RETRY_DELAY_SECONDS: float = 0.05

_EVENT_RATE_WINDOW_SECONDS: float = 30.0
_EVENT_RATE_WARNING_PER_SECOND: float = 300.0

# X11 keycodes are Linux evdev keycodes shifted by 8, and the core protocol
# can only carry keycodes 8 to 255.
_X11_KEYCODE_OFFSET: int = 8
_X11_KEYCODE_MIN: int = 8
_X11_KEYCODE_MAX: int = 255

_POINTER_GRAB_LOG_FORMAT: str = (
    "Wayland pointer grab: grabbed=%s already_grabbed=%s failed=%s "
    "grabbed_devices=%s already_grabbed_devices=%s failed_devices=%s"
)
_KEYBOARD_GRAB_LOG_FORMAT: str = (
    "Wayland keyboard grab (attempt %s/%s): grabbed=%s already_grabbed=%s failed=%s "
    "typing_grabbed=%s required_failed=%s grabbed_devices=%s "
    "already_grabbed_devices=%s failed_devices=%s required_failed_devices=%s"
)
_KEY_SKIP_LOG_FORMATS: dict[EventType, str] = {
    EventType.KEY_PRESS: (
        "Skipping unsupported Wayland key press: linux_keycode=%s x11_keycode=%s"
    ),
    EventType.KEY_RELEASE: (
        "Skipping unsupported Wayland key release: linux_keycode=%s x11_keycode=%s"
    ),
}


class WaylandDisplayBackend(DisplayBackend):
    """Display backend that works through the privileged Wayland helper.

    Example:
        >>> display = WaylandDisplayBackend(
        ...     helperCommand="tx2tx-wayland-helper", screenWidth=1920, screenHeight=1080
        ... )
        >>> display.screenGeometry_get()
        Screen(width=1920, height=1080)
    """

    def __init__(
        self,
        helperCommand: str | None,
        screenWidth: int | None,
        screenHeight: int | None,
        pointerProvider: str = POINTER_PROVIDER_HELPER,
        gnomeBridgeSocket: str | None = None,
    ) -> None:
        """Configure the backend; the helper is not started yet.

        Args:
            helperCommand: Command line that starts the helper. Required.
            screenWidth: Screen width in pixels, overriding what the helper
                reports. Used only together with ``screenHeight``.
            screenHeight: Screen height in pixels, overriding what the helper
                reports. Used only together with ``screenWidth``.
            pointerProvider: Where the pointer position comes from:
                ``"helper"`` (the helper's estimate), ``"gnome"`` (GNOME Shell
                over D-Bus) or ``"gnome_bridge"`` (the GNOME truth-bridge
                socket). The GNOME sources fall back to the helper when they
                fail.
            gnomeBridgeSocket: Path of the truth-bridge Unix socket; required
                when ``pointerProvider`` is ``"gnome_bridge"``.

        Raises:
            RuntimeError: If ``helperCommand`` is empty, or ``pointerProvider``
                is ``"gnome_bridge"`` and ``gnomeBridgeSocket`` is empty.
        """
        if not helperCommand:
            raise RuntimeError(
                "Wayland backend requires a helper command. "
                "Provide --wayland-helper or set it in config."
            )
        self._helper: WaylandHelperClient = WaylandHelperClient(helperCommand)
        self._screenOverride: Screen | None = None
        self._pointerProvider: str = pointerProvider
        self._gnomePointerProvider: GnomePointerProvider | None = None
        self._gnomeTruthBridgeProvider: GnomeTruthBridgePointerProvider | None = None
        self._cursorHideUnsupportedWarned: bool = False
        self._pointerProviderFallbackCount: int = 0
        self._pointerHealthLastLogSeconds: float = 0.0
        if pointerProvider == POINTER_PROVIDER_GNOME:
            self._gnomePointerProvider = GnomePointerProvider()
        if pointerProvider == POINTER_PROVIDER_GNOME_BRIDGE:
            if not gnomeBridgeSocket:
                raise RuntimeError("Wayland gnome_bridge pointer provider requires a socket path.")
            self._gnomeTruthBridgeProvider = GnomeTruthBridgePointerProvider(
                socketPath=gnomeBridgeSocket
            )
        if screenWidth is not None and screenHeight is not None:
            self._screenOverride = Screen(width=screenWidth, height=screenHeight)

    def connection_establish(self) -> None:
        """Start the helper process and complete its handshake.

        Raises:
            RuntimeError: If the helper fails to start or to answer.

        Example:
            >>> display.connection_establish()  # doctest: +SKIP
        """
        self._helper.connection_establish()

    def connection_close(self) -> None:
        """Close the truth-bridge socket, if any, and stop the helper.

        Example:
            >>> display.connection_close()  # doctest: +SKIP
        """
        if self._gnomeTruthBridgeProvider is not None:
            self._gnomeTruthBridgeProvider.connection_close()
        self._helper.connection_close()

    def connection_sync(self) -> None:
        """Wait until the helper has handled every earlier command.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> display.connection_sync()  # doctest: +SKIP
        """
        self._helper.connection_sync()

    def screenGeometry_get(self) -> Screen:
        """Return the screen size.

        Returns:
            The configured override when both dimensions were given,
            otherwise what the helper reports.

        Raises:
            RuntimeError: If the helper is asked and does not know the screen
                size, or the helper connection fails.

        Example:
            >>> display = WaylandDisplayBackend("tx2tx-wayland-helper", 1280, 720)
            >>> display.screenGeometry_get()
            Screen(width=1280, height=720)
        """
        if self._screenOverride is not None:
            return self._screenOverride

        width, height = self._helper.screenGeometry_get()
        return Screen(width=width, height=height)

    def pointerPosition_get(self) -> Position:
        """Return the current pointer position from the best available source.

        The truth bridge is tried first, then GNOME Shell, each only if
        configured; a source that fails is logged once, counted, and the next
        one is tried. The helper's estimate is the last resort.

        Returns:
            The pointer position in pixels.

        Raises:
            RuntimeError: If the helper has to be asked and its connection
                fails.

        Example:
            >>> display.pointerPosition_get()  # doctest: +SKIP
            Position(x=960, y=540)
        """
        if self._gnomeTruthBridgeProvider is not None:
            try:
                x, y, sampleAgeSeconds = self._gnomeTruthBridgeProvider.pointerPositionWithAge_get()
                self._pointerHealthMaybe_log(
                    source=POINTER_PROVIDER_GNOME_BRIDGE,
                    sampleAgeSeconds=sampleAgeSeconds,
                )
                return Position(x=x, y=y)
            except Exception as error:
                self._pointerProviderFallbackCount += 1
                self._gnomeTruthBridgeProvider.fallback_log(error)

        if self._gnomePointerProvider is not None:
            try:
                x, y = self._gnomePointerProvider.pointerPosition_get()
                self._pointerHealthMaybe_log(
                    source=POINTER_PROVIDER_GNOME,
                    sampleAgeSeconds=None,
                )
                return Position(x=x, y=y)
            except Exception as error:
                self._pointerProviderFallbackCount += 1
                self._gnomePointerProvider.fallback_log(error)

        x, y = self._helper.pointerPosition_get()
        self._pointerHealthMaybe_log(
            source=POINTER_PROVIDER_HELPER,
            sampleAgeSeconds=None,
        )
        return Position(x=x, y=y)

    def _pointerHealthMaybe_log(
        self,
        source: str,
        sampleAgeSeconds: float | None,
    ) -> None:
        """Log which pointer source is in use, at most once per interval.

        Args:
            source: The source that produced the current pointer sample.
            sampleAgeSeconds: Age of that sample, for a streaming source;
                None for a source queried on demand.
        """
        nowSeconds: float = time.monotonic()
        elapsedSeconds: float = nowSeconds - self._pointerHealthLastLogSeconds
        if elapsedSeconds < _POINTER_HEALTH_LOG_INTERVAL_SECONDS:
            return
        self._pointerHealthLastLogSeconds = nowSeconds
        sampleAgeText: str = (
            f"{sampleAgeSeconds:.3f}s" if sampleAgeSeconds is not None else _SAMPLE_AGE_UNAVAILABLE
        )
        logger.info(
            "[POINTER HEALTH] provider=%s source=%s sample_age=%s fallback_count=%s",
            self._pointerProvider,
            source,
            sampleAgeText,
            self._pointerProviderFallbackCount,
        )

    def pointerDelta_read(self, anchor: Position) -> PointerDelta:
        """Read raw pointer-device motion since the last reading.

        The helper sees device motion directly, so nothing is measured from
        the cursor and no compositor pointer query is involved.

        Args:
            anchor: Not used; the helper needs no parking position.

        Returns:
            Device motion since the previous call.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> display.pointerDelta_read(Position(x=960, y=540))  # doctest: +SKIP
            PointerDelta(dx=4, dy=-2)
        """
        return self._helper.pointerDelta_read()

    def cursorPosition_set(self, position: Position) -> None:
        """Move the cursor and reset the helper's pointer estimate.

        Args:
            position: Target position in pixels.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> display.cursorPosition_set(Position(x=960, y=540))  # doctest: +SKIP
        """
        self._helper.cursorPosition_set(position.x, position.y)

    def pointer_grab(self) -> None:
        """Grab every pointer device exclusively.

        The outcome is logged; grabbing nothing is a warning, not an error.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> display.pointer_grab()  # doctest: +SKIP
        """
        result: GrabSummary = self._helper.pointer_grab()
        effectiveGrabbed: int = result.grabbed + result.alreadyGrabbed
        logger.info(
            _POINTER_GRAB_LOG_FORMAT,
            result.grabbed,
            result.alreadyGrabbed,
            result.failed,
            result.grabbedDevices,
            result.alreadyGrabbedDevices,
            result.failedDevices,
        )
        if effectiveGrabbed == 0:
            logger.warning(
                "Wayland pointer grab did not capture any devices (failed=%s).",
                result.failed,
            )

    def pointer_ungrab(self) -> None:
        """Release the pointer grab.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> display.pointer_ungrab()  # doctest: +SKIP
        """
        _ = self._helper.pointer_ungrab()

    def keyboard_grab(self) -> None:
        """Grab every keyboard exclusively, or refuse.

        A grab counts only if no typing keyboard failed and at least one is
        held: a keyboard left ungrabbed would keep typing into the local
        session while the user believes the remote one has the keys. An
        incomplete grab restarts the helper and tries again, three attempts
        in all.

        Raises:
            RuntimeError: If the grab is still incomplete after the last
                attempt, or the helper connection fails.

        Example:
            >>> display.keyboard_grab()  # doctest: +SKIP
        """
        maxAttempts: int = _KEYBOARD_GRAB_MAX_ATTEMPTS
        lastResult: KeyboardGrabSummary | None = None

        for attempt in range(1, maxAttempts + 1):
            result: KeyboardGrabSummary = self._helper.keyboard_grab()
            lastResult = result
            effectiveGrabbed: int = result.grabbed + result.alreadyGrabbed
            logger.info(
                _KEYBOARD_GRAB_LOG_FORMAT,
                attempt,
                maxAttempts,
                result.grabbed,
                result.alreadyGrabbed,
                result.failed,
                result.typingGrabbed,
                result.requiredFailed,
                result.grabbedDevices,
                result.alreadyGrabbedDevices,
                result.failedDevices,
                result.requiredFailedDevices,
            )

            if result.requiredFailed <= 0 and result.typingGrabbed > 0 and effectiveGrabbed > 0:
                return

            if attempt < maxAttempts:
                logger.warning(
                    "Wayland keyboard grab incomplete on attempt %s; "
                    "restarting helper and retrying",
                    attempt,
                )
                self._helper.connection_restart()
                time.sleep(_KEYBOARD_GRAB_RETRY_DELAY_SECONDS)

        if lastResult is None:
            raise RuntimeError("Wayland keyboard grab did not return a result")

        if lastResult.requiredFailed > 0:
            raise RuntimeError(
                "Wayland keyboard grab failed on required typing keyboard device(s): "
                f"{lastResult.requiredFailedDevices}. "
                "Refusing REMOTE mode to prevent local-only keystrokes."
            )
        if lastResult.typingGrabbed <= 0:
            raise RuntimeError(
                "Wayland keyboard grab captured zero typing keyboards. "
                "Refusing REMOTE mode to prevent local-only keystrokes."
            )
        raise RuntimeError(
            "Wayland keyboard exclusive grab failed after retries; refusing REMOTE mode."
        )

    def keyboard_ungrab(self) -> None:
        """Release the keyboard grab.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> display.keyboard_ungrab()  # doctest: +SKIP
        """
        _ = self._helper.keyboard_ungrab()

    def cursor_hide(self) -> None:
        """Ask the helper to hide the cursor.

        A helper that cannot do so is warned about once and otherwise
        tolerated.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> display.cursor_hide()  # doctest: +SKIP
        """
        supported: bool = self._helper.cursor_hide()
        if not supported and not self._cursorHideUnsupportedWarned:
            logger.warning(
                "Wayland helper does not implement cursor hide/show; "
                "server-side ghost cursor may remain visible in REMOTE mode."
            )
            self._cursorHideUnsupportedWarned = True

    def cursor_show(self) -> None:
        """Ask the helper to show the cursor.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> display.cursor_show()  # doctest: +SKIP
        """
        _ = self._helper.cursor_show()

    def sessionNative_check(self) -> bool:
        """Ask the helper whether it runs on a native session.

        Returns:
            True if the helper reports a native session.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> display.sessionNative_check()  # doctest: +SKIP
            False
        """
        return self._helper.sessionNative_check()

    def helper_get(self) -> WaylandHelperClient:
        """Return the helper client this backend owns.

        Returns:
            The client, for the capturer and injector that share it.

        Example:
            >>> display = WaylandDisplayBackend("tx2tx-wayland-helper", None, None)
            >>> type(display.helper_get()).__name__
            'WaylandHelperClient'
        """
        return self._helper


class WaylandInputCapturer(InputCapturer):
    """Input capturer fed by the helper's captured-event queue.

    Example:
        >>> display = WaylandDisplayBackend("tx2tx-wayland-helper", None, None)
        >>> capturer = WaylandInputCapturer(displayBackend=display)
        >>> capturer.inputEvents_read()  # doctest: +SKIP
        ([], 0)
    """

    def __init__(self, displayBackend: WaylandDisplayBackend) -> None:
        """Attach to a display backend's helper.

        Args:
            displayBackend: The backend whose helper captures the input.
        """
        self._displayBackend: WaylandDisplayBackend = displayBackend
        self._eventRateWindowStart: float = time.monotonic()
        self._eventRateWindowCount: int = 0

    def inputEvents_read(self) -> tuple[list[InputEvent], int]:
        """Drain the helper's captured events as tx2tx events.

        Button events keep their position and button number. Key events
        leave as X11 keycodes with a keysym where one can be resolved; a key
        with neither a keysym nor a valid X11 keycode is dropped.

        Returns:
            ``(events, modifierState)``: the events oldest first, and the
            X11-style modifier bitmask held when they were drained.

        Raises:
            RuntimeError: If the helper connection fails.

        Example:
            >>> events, modifierState = capturer.inputEvents_read()  # doctest: +SKIP
        """
        batch: InputEventBatch = self._displayBackend.helper_get().inputEvents_read()
        self._eventRateTelemetry_record(batch.receivedCount)
        events: list[InputEvent] = []

        for record in batch.events:
            if isinstance(record, MouseButtonRecord):
                events.append(
                    MouseEvent(
                        eventType=record.eventType,
                        position=Position(x=record.x, y=record.y),
                        button=record.button,
                    )
                )
                continue
            keyEvent: KeyEvent | None = self._keyEvent_build(record)
            if keyEvent is not None:
                events.append(keyEvent)

        return events, batch.modifierState

    def _keyEvent_build(self, record: KeyRecord) -> KeyEvent | None:
        """Turn one captured key record into a tx2tx key event.

        Args:
            record: The captured press or release.

        Returns:
            The key event, with an X11 keycode and the best keysym available;
            None, after a debug log, when the key has no keysym and its X11
            keycode falls outside the range the X11 protocol can carry.
        """
        linuxKeycode: int = record.keycode
        x11Keycode: int = linuxKeycode + _X11_KEYCODE_OFFSET
        keysym: int | None = record.keysym
        if keysym is None:
            keysym = keysymFromEvdevKeycode_get(linuxKeycode)
        if keysym is None and not (_X11_KEYCODE_MIN <= x11Keycode <= _X11_KEYCODE_MAX):
            logger.debug(_KEY_SKIP_LOG_FORMATS[record.eventType], linuxKeycode, x11Keycode)
            return None
        return KeyEvent(
            eventType=record.eventType,
            keycode=x11Keycode,
            keysym=keysym,
            state=record.state,
        )

    def _eventRateTelemetry_record(self, rawEventCount: int) -> None:
        """Count captured events and warn about a sustained flood.

        Args:
            rawEventCount: Number of events the helper returned in one poll.
        """
        self._eventRateWindowCount += rawEventCount
        now: float = time.monotonic()
        elapsedSeconds: float = now - self._eventRateWindowStart
        if elapsedSeconds < _EVENT_RATE_WINDOW_SECONDS:
            return

        eventsPerSecond: float = self._eventRateWindowCount / elapsedSeconds
        if eventsPerSecond >= _EVENT_RATE_WARNING_PER_SECOND:
            logger.warning(
                "[INPUT RATE] High helper event rate: %.1f events/sec over %.1fs",
                eventsPerSecond,
                elapsedSeconds,
            )
        self._eventRateWindowStart = now
        self._eventRateWindowCount = 0


class WaylandInputInjector(InputInjector):
    """Input injector that writes through the helper's virtual devices.

    Example:
        >>> display = WaylandDisplayBackend("tx2tx-wayland-helper", None, None)
        >>> injector = WaylandInputInjector(displayBackend=display)
        >>> injector.injectionReady_check()
        True
    """

    def __init__(self, displayBackend: WaylandDisplayBackend) -> None:
        """Attach to a display backend's helper.

        Args:
            displayBackend: The backend whose helper injects the input.
        """
        self._displayBackend: WaylandDisplayBackend = displayBackend

    def injectionReady_check(self) -> bool:
        """Report whether injection is available.

        Returns:
            Always True: the helper creates its virtual devices at startup.

        Example:
            >>> display = WaylandDisplayBackend("tx2tx-wayland-helper", None, None)
            >>> WaylandInputInjector(displayBackend=display).injectionReady_check()
            True
        """
        return True

    def mouseEvent_inject(self, event: MouseEvent) -> None:
        """Inject a mouse move or button event.

        Args:
            event: The event to inject. Only its type, pixel position and
                button are sent; a normalised point is ignored.

        Raises:
            RuntimeError: If the helper rejects the event or its connection
                fails.

        Example:
            >>> press = MouseEvent(EventType.MOUSE_BUTTON_PRESS, position=Position(3, 4), button=1)
            >>> injector.mouseEvent_inject(press)  # doctest: +SKIP
        """
        self._displayBackend.helper_get().mouseEvent_inject(event)

    def keyEvent_inject(self, event: KeyEvent) -> None:
        """Inject a key press or release.

        A key event arrives with an X11 keycode and, usually, a keysym. The
        helper's virtual keyboard takes Linux evdev codes, so the event is
        converted first; a key with no evdev code is dropped.

        Args:
            event: The event to inject, as received from the server.

        Raises:
            RuntimeError: If the helper rejects the event or its connection
                fails.

        Example:
            >>> press = KeyEvent(EventType.KEY_PRESS, keycode=38, keysym=0x61)
            >>> injector.keyEvent_inject(press)  # doctest: +SKIP
        """
        evdevKeycode: int | None = evdevKeycode_resolve(event)
        if evdevKeycode is None:
            logger.debug(
                "Skipping key with no evdev code: x11_keycode=%s keysym=%s",
                event.keycode,
                event.keysym,
            )
            return
        self._displayBackend.helper_get().keyEvent_inject(
            dataclasses.replace(event, keycode=evdevKeycode)
        )


def evdevKeycode_resolve(event: KeyEvent) -> int | None:
    """Find the Linux evdev code of the key a received key event names.

    The keysym is tried first, because keycodes differ between kinds of
    server; the X11 keycode, which on Linux is the evdev code plus 8, is the
    fallback.

    Args:
        event: Key event as received from the server.

    Returns:
        The evdev key code, or None if the keysym is unknown and the keycode
        is below the X11 offset.

    Example:
        >>> evdevKeycode_resolve(KeyEvent(EventType.KEY_PRESS, keycode=38))
        30
        >>> evdevKeycode_resolve(KeyEvent(EventType.KEY_PRESS, keycode=3)) is None
        True
    """
    if event.keysym is not None:
        mapped: int | None = evdevKeycodeFromKeysym_get(event.keysym)
        if mapped is not None:
            return mapped
    evdevKeycode: int = event.keycode - _X11_KEYCODE_OFFSET
    if evdevKeycode <= 0:
        return None
    return evdevKeycode
