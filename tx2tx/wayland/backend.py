"""Wayland backend implementations using a privileged helper."""

from __future__ import annotations

import logging
import time
from typing import Any

from tx2tx.common.types import EventType, KeyEvent, MouseEvent, Position, Screen
from tx2tx.input.backend import DisplayBackend, InputCapturer, InputEvent, InputInjector
from tx2tx.wayland.gnome_pointer import GnomePointerProvider
from tx2tx.wayland.gnome_truth_bridge import GnomeTruthBridgePointerProvider
from tx2tx.wayland.helper import WaylandHelperClient
from tx2tx.wayland.keysym_mapping import keysymFromEvdevKeycode_get

logger = logging.getLogger(__name__)
_POINTER_HEALTH_LOG_INTERVAL_SECONDS: float = 5.0


def _keysym_from_evdev(keycode: int) -> int | None:
    """Best-effort mapping from evdev keycode to X11 keysym.

    Args:
        keycode: evdev keycode

    Returns:
        X11 keysym integer or None if unknown.
    """
    return keysymFromEvdevKeycode_get(keycode)


class WaylandDisplayBackend(DisplayBackend):
    """Display backend backed by a privileged Wayland helper."""

    def __init__(
        self,
        helperCommand: str | None,
        screenWidth: int | None,
        screenHeight: int | None,
        pointerProvider: str = "helper",
        gnomeBridgeSocket: str | None = None,
    ) -> None:
        """Initialize Wayland display backend.

        Args:
            helperCommand: helperCommand value.
            screenWidth: screenWidth value.
            screenHeight: screenHeight value.
            pointerProvider: pointerProvider value.
            gnomeBridgeSocket: gnomeBridgeSocket value.

        Returns:
            Result value.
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
        if pointerProvider == "gnome":
            self._gnomePointerProvider = GnomePointerProvider()
        if pointerProvider == "gnome_bridge":
            if not gnomeBridgeSocket:
                raise RuntimeError("Wayland gnome_bridge pointer provider requires a socket path.")
            self._gnomeTruthBridgeProvider = GnomeTruthBridgePointerProvider(
                socketPath=gnomeBridgeSocket
            )
        if screenWidth is not None and screenHeight is not None:
            self._screenOverride = Screen(width=screenWidth, height=screenHeight)

    def connection_establish(self) -> None:
        """Establish connection to the Wayland helper.

        Args:
            None.

        Returns:
            Result value.
        """
        """Establish connection to the Wayland helper."""
        self._helper.connection_establish()

    def connection_close(self) -> None:
        """Close connection to the Wayland helper.

        Args:
            None.

        Returns:
            Result value.
        """
        """Close connection to the Wayland helper."""
        if self._gnomeTruthBridgeProvider is not None:
            self._gnomeTruthBridgeProvider.connection_close()
        self._helper.connection_close()

    def connection_sync(self) -> None:
        """Synchronize helper state.

        Args:
            None.

        Returns:
            Result value.
        """
        """Synchronize helper state."""
        self._helper.connection_sync()

    def screenGeometry_get(self) -> Screen:
        """Return screen geometry from helper or override.

        Args:
            None.

        Returns:
            Screen geometry.
        """
        """Return screen geometry from helper or override."""
        if self._screenOverride is not None:
            return self._screenOverride

        width, height = self._helper.screenGeometry_get()
        return Screen(width=width, height=height)

    def pointerPosition_get(self) -> Position:
        """Return current pointer position from helper.

        Args:
            None.

        Returns:
            Pointer position.
        """
        """Return current pointer position from helper."""
        if self._gnomeTruthBridgeProvider is not None:
            try:
                x, y, sampleAgeSeconds = self._gnomeTruthBridgeProvider.pointerPositionWithAge_get()
                self._pointerHealthMaybe_log(
                    source="gnome_bridge",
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
                    source="gnome",
                    sampleAgeSeconds=None,
                )
                return Position(x=x, y=y)
            except Exception as error:
                self._pointerProviderFallbackCount += 1
                self._gnomePointerProvider.fallback_log(error)

        x, y = self._helper.pointerPosition_get()
        self._pointerHealthMaybe_log(
            source="helper",
            sampleAgeSeconds=None,
        )
        return Position(x=x, y=y)

    def _pointerHealthMaybe_log(
        self,
        source: str,
        sampleAgeSeconds: float | None,
    ) -> None:
        """Emit periodic pointer-provider health telemetry.

        Args:
            source:
                Effective provider source for the current pointer sample.
            sampleAgeSeconds:
                Optional sample age for streaming providers.
        """
        nowSeconds: float = time.monotonic()
        elapsedSeconds: float = nowSeconds - self._pointerHealthLastLogSeconds
        if elapsedSeconds < _POINTER_HEALTH_LOG_INTERVAL_SECONDS:
            return
        self._pointerHealthLastLogSeconds = nowSeconds
        sampleAgeText: str = f"{sampleAgeSeconds:.3f}s" if sampleAgeSeconds is not None else "n/a"
        logger.info(
            "[POINTER HEALTH] provider=%s source=%s sample_age=%s fallback_count=%s",
            self._pointerProvider,
            source,
            sampleAgeText,
            self._pointerProviderFallbackCount,
        )

    def cursorPosition_set(self, position: Position) -> None:
        """Set cursor position via helper.

        Args:
            position: position value.

        Returns:
            Result value.
        """
        """Set cursor position via helper."""
        self._helper.cursorPosition_set(position.x, position.y)

    def pointer_grab(self) -> None:
        """Grab pointer via helper.

        Args:
            None.

        Returns:
            Result value.
        """
        """Grab pointer via helper."""
        result: dict[str, Any] = self._helper.pointer_grab()
        effectiveGrabbed: int = int(result.get("grabbed", 0)) + int(
            result.get("already_grabbed", 0)
        )
        logger.info(
            "Wayland pointer grab: grabbed=%s already_grabbed=%s failed=%s grabbed_devices=%s already_grabbed_devices=%s failed_devices=%s",
            result.get("grabbed", 0),
            result.get("already_grabbed", 0),
            result.get("failed", 0),
            result.get("grabbed_devices", []),
            result.get("already_grabbed_devices", []),
            result.get("failed_devices", []),
        )
        if effectiveGrabbed == 0:
            logger.warning(
                "Wayland pointer grab did not capture any devices (failed=%s).",
                result.get("failed", 0),
            )

    def pointer_ungrab(self) -> None:
        """Release pointer grab via helper.

        Args:
            None.

        Returns:
            Result value.
        """
        """Release pointer grab via helper."""
        _ = self._helper.pointer_ungrab()

    def keyboard_grab(self) -> None:
        """Grab keyboard via helper.

        Args:
            None.

        Returns:
            Result value.
        """
        """Grab keyboard via helper."""
        maxAttempts: int = 3
        lastResult: dict[str, Any] | None = None

        for attempt in range(1, maxAttempts + 1):
            result: dict[str, Any] = self._helper.keyboard_grab()
            lastResult = result
            effectiveGrabbed: int = int(result.get("grabbed", 0)) + int(
                result.get("already_grabbed", 0)
            )
            logger.info(
                "Wayland keyboard grab (attempt %s/%s): grabbed=%s already_grabbed=%s failed=%s typing_grabbed=%s required_failed=%s grabbed_devices=%s already_grabbed_devices=%s failed_devices=%s required_failed_devices=%s",
                attempt,
                maxAttempts,
                result.get("grabbed", 0),
                result.get("already_grabbed", 0),
                result.get("failed", 0),
                result.get("typing_grabbed", 0),
                result.get("required_failed", 0),
                result.get("grabbed_devices", []),
                result.get("already_grabbed_devices", []),
                result.get("failed_devices", []),
                result.get("required_failed_devices", []),
            )

            requiredFailed: int = int(result.get("required_failed", 0))
            typingGrabbed: int = int(result.get("typing_grabbed", 0))
            if requiredFailed <= 0 and typingGrabbed > 0 and effectiveGrabbed > 0:
                return

            if attempt < maxAttempts:
                logger.warning(
                    "Wayland keyboard grab incomplete on attempt %s; restarting helper and retrying",
                    attempt,
                )
                self._helper.connection_restart()
                time.sleep(0.05)

        if lastResult is None:
            raise RuntimeError("Wayland keyboard grab did not return a result")

        if int(lastResult.get("required_failed", 0)) > 0:
            raise RuntimeError(
                "Wayland keyboard grab failed on required typing keyboard device(s): "
                f"{lastResult.get('required_failed_devices', [])}. "
                "Refusing REMOTE mode to prevent local-only keystrokes."
            )
        if int(lastResult.get("typing_grabbed", 0)) <= 0:
            raise RuntimeError(
                "Wayland keyboard grab captured zero typing keyboards. "
                "Refusing REMOTE mode to prevent local-only keystrokes."
            )
        raise RuntimeError(
            "Wayland keyboard exclusive grab failed after retries; refusing REMOTE mode."
        )

    def keyboard_ungrab(self) -> None:
        """Release keyboard grab via helper.

        Args:
            None.

        Returns:
            Result value.
        """
        """Release keyboard grab via helper."""
        _ = self._helper.keyboard_ungrab()

    def cursor_hide(self) -> None:
        """Hide cursor via helper.

        Args:
            None.

        Returns:
            Result value.
        """
        """Hide cursor via helper."""
        supported: bool = self._helper.cursor_hide()
        if not supported and not self._cursorHideUnsupportedWarned:
            logger.warning(
                "Wayland helper does not implement cursor hide/show; "
                "server-side ghost cursor may remain visible in REMOTE mode."
            )
            self._cursorHideUnsupportedWarned = True

    def cursor_show(self) -> None:
        """Show cursor via helper.

        Args:
            None.

        Returns:
            Result value.
        """
        """Show cursor via helper."""
        _ = self._helper.cursor_show()

    def session_isNative_check(self) -> bool:
        """Return True if helper reports native session.

        Args:
            None.

        Returns:
            True if session is native.
        """
        """Return True if helper reports native session."""
        return self._helper.session_isNative_check()

    def helper_get(self) -> WaylandHelperClient:
        """Return underlying helper client.

        Args:
            None.

        Returns:
            Result value.
        """
        """Return underlying helper client."""
        return self._helper


class WaylandInputCapturer(InputCapturer):
    """Input capturer using Wayland helper event stream."""

    def __init__(self, displayBackend: WaylandDisplayBackend) -> None:
        """Initialize Wayland input capturer.

        Args:
            displayBackend: displayBackend value.

        Returns:
            Result value.
        """
        self._displayBackend: WaylandDisplayBackend = displayBackend
        self._eventRateWindowStart: float = time.monotonic()
        self._eventRateWindowCount: int = 0

    def inputEvents_read(self) -> tuple[list[InputEvent], int]:
        """Read pending input events from helper.

        Args:
            None.

        Returns:
            Tuple of input events and modifier state.
        """
        rawEvents, modifierState = self._displayBackend.helper_get().inputEvents_read()
        self._eventRateTelemetry_record(len(rawEvents))
        events: list[InputEvent] = []

        for event in rawEvents:
            eventType: str | None = event.get("event_type")
            if eventType == EventType.MOUSE_BUTTON_PRESS.value:
                events.append(
                    MouseEvent(
                        eventType=EventType.MOUSE_BUTTON_PRESS,
                        position=Position(x=int(event["x"]), y=int(event["y"])),
                        button=int(event["button"]),
                    )
                )
            elif eventType == EventType.MOUSE_BUTTON_RELEASE.value:
                events.append(
                    MouseEvent(
                        eventType=EventType.MOUSE_BUTTON_RELEASE,
                        position=Position(x=int(event["x"]), y=int(event["y"])),
                        button=int(event["button"]),
                    )
                )
            elif eventType == EventType.KEY_PRESS.value:
                linuxKeycode: int = int(event["keycode"])
                x11Keycode: int = linuxKeycode + 8
                keysym: int | None = (
                    int(event["keysym"]) if event.get("keysym") is not None else None
                )
                if keysym is None:
                    keysym = _keysym_from_evdev(linuxKeycode)
                if keysym is None and not (8 <= x11Keycode <= 255):
                    logger.debug(
                        "Skipping unsupported Wayland key press: linux_keycode=%s x11_keycode=%s",
                        linuxKeycode,
                        x11Keycode,
                    )
                    continue
                events.append(
                    KeyEvent(
                        eventType=EventType.KEY_PRESS,
                        keycode=x11Keycode,
                        keysym=keysym,
                        state=(int(event["state"]) if event.get("state") is not None else None),
                    )
                )
            elif eventType == EventType.KEY_RELEASE.value:
                linuxKeycode: int = int(event["keycode"])
                x11Keycode: int = linuxKeycode + 8
                keysym: int | None = (
                    int(event["keysym"]) if event.get("keysym") is not None else None
                )
                if keysym is None:
                    keysym = _keysym_from_evdev(linuxKeycode)
                if keysym is None and not (8 <= x11Keycode <= 255):
                    logger.debug(
                        "Skipping unsupported Wayland key release: linux_keycode=%s x11_keycode=%s",
                        linuxKeycode,
                        x11Keycode,
                    )
                    continue
                events.append(
                    KeyEvent(
                        eventType=EventType.KEY_RELEASE,
                        keycode=x11Keycode,
                        keysym=keysym,
                        state=(int(event["state"]) if event.get("state") is not None else None),
                    )
                )

        return events, modifierState

    def _eventRateTelemetry_record(self, rawEventCount: int) -> None:
        """Record helper event volume and report sustained abnormal rates.

        Args:
            rawEventCount: Number of raw helper events from one poll.

        Returns:
            None.
        """
        self._eventRateWindowCount += rawEventCount
        now: float = time.monotonic()
        elapsedSeconds: float = now - self._eventRateWindowStart
        if elapsedSeconds < 30.0:
            return

        eventsPerSecond: float = self._eventRateWindowCount / elapsedSeconds
        if eventsPerSecond >= 300.0:
            logger.warning(
                "[INPUT RATE] High helper event rate: %.1f events/sec over %.1fs",
                eventsPerSecond,
                elapsedSeconds,
            )
        self._eventRateWindowStart = now
        self._eventRateWindowCount = 0


class WaylandInputInjector(InputInjector):
    """Input injector using Wayland helper injection."""

    def __init__(self, displayBackend: WaylandDisplayBackend) -> None:
        """Initialize Wayland input injector.

        Args:
            displayBackend: displayBackend value.

        Returns:
            Result value.
        """
        self._displayBackend: WaylandDisplayBackend = displayBackend

    def injectionReady_check(self) -> bool:
        """Return True if helper injection is available.

        Args:
            None.

        Returns:
            True if input injection is supported.
        """
        """Return True if helper injection is available."""
        return True

    def mouseEvent_inject(self, event: MouseEvent) -> None:
        """Inject a mouse event via helper.

        Args:
            event: event value.

        Returns:
            Result value.
        """
        """Inject a mouse event via helper."""
        payload: dict[str, Any] = {"event_type": event.eventType.value}
        if event.position is not None:
            payload["x"] = event.position.x
            payload["y"] = event.position.y
        if event.button is not None:
            payload["button"] = event.button
        self._displayBackend.helper_get().mouseEvent_inject(payload)

    def keyEvent_inject(self, event: KeyEvent) -> None:
        """Inject a key event via helper.

        Args:
            event: event value.

        Returns:
            Result value.
        """
        """Inject a key event via helper."""
        payload: dict[str, Any] = {
            "event_type": event.eventType.value,
            "keycode": event.keycode,
        }
        if event.keysym is not None:
            payload["keysym"] = event.keysym
        if event.state is not None:
            payload["state"] = event.state
        self._displayBackend.helper_get().keyEvent_inject(payload)
