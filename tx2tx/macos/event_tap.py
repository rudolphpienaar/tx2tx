"""The Quartz event tap that captures, and can withhold, local input.

An active event tap sits between the window server and every application.
Each keyboard and pointer event passes through a callback, which records it
and decides whether the local desktop still receives it. While a client has
control the callback withholds events, which is how this backend grabs the
keyboard and pointer.

The system delivers nothing past an active tap until its callback returns,
so the tap is serviced on a thread of its own and never waits for the server
loop. If the callback stalls anyway, the system disables the tap and input
reaches the desktop again; the callback re-enables the tap when told so.

Key components:
    - EventTap: the tap, its thread, the grab switches and the event queue.

Typical usage:
    tap = EventTap()
    tap.tap_start()
    tap.keyboardGrab_set(True)
    events, modifierState = tap.events_drain()
    tap.tap_stop()

Dependencies:
    pyobjc-framework-Quartz. The program that runs tx2tx (the terminal, when
    started from one) must be allowed under System Settings, Privacy &
    Security, Accessibility; without that the tap cannot be created. The
    system withholds keyboard events from every tap while a password field
    has secure input.
"""

from __future__ import annotations

import logging
import threading
from collections import deque

import Quartz

from tx2tx.common.types import PointerDelta, Position
from tx2tx.input.backend import InputEvent
from tx2tx.macos.events import TapEvent, TapEventKind, TapEventTranslator

logger: logging.Logger = logging.getLogger(__name__)

# Events kept while nobody drains the queue; older ones are dropped.
EVENT_QUEUE_MAX: int = 1024
# How long tap_start waits for the tap thread to report, in seconds.
TAP_START_TIMEOUT_SECONDS: float = 5.0
# How long tap_stop waits for the tap thread to end, in seconds.
TAP_STOP_TIMEOUT_SECONDS: float = 2.0

_TAP_THREAD_NAME: str = "tx2tx-event-tap"

_EVENT_KINDS: dict[int, TapEventKind] = {
    Quartz.kCGEventKeyDown: TapEventKind.KEY_DOWN,
    Quartz.kCGEventKeyUp: TapEventKind.KEY_UP,
    Quartz.kCGEventFlagsChanged: TapEventKind.FLAGS_CHANGED,
    Quartz.kCGEventLeftMouseDown: TapEventKind.BUTTON_DOWN,
    Quartz.kCGEventRightMouseDown: TapEventKind.BUTTON_DOWN,
    Quartz.kCGEventOtherMouseDown: TapEventKind.BUTTON_DOWN,
    Quartz.kCGEventLeftMouseUp: TapEventKind.BUTTON_UP,
    Quartz.kCGEventRightMouseUp: TapEventKind.BUTTON_UP,
    Quartz.kCGEventOtherMouseUp: TapEventKind.BUTTON_UP,
    Quartz.kCGEventScrollWheel: TapEventKind.SCROLL,
    Quartz.kCGEventMouseMoved: TapEventKind.MOTION,
    Quartz.kCGEventLeftMouseDragged: TapEventKind.MOTION,
    Quartz.kCGEventRightMouseDragged: TapEventKind.MOTION,
    Quartz.kCGEventOtherMouseDragged: TapEventKind.MOTION,
}

_TAP_DISABLED_TYPES: frozenset[int] = frozenset(
    {Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput}
)


def _eventMask_build() -> int:
    """Build the mask of event types the tap asks for.

    Returns:
        The bitwise OR of the mask bit of every type in ``_EVENT_KINDS``.
    """
    mask: int = 0
    for eventType in _EVENT_KINDS:
        mask |= Quartz.CGEventMaskBit(eventType)
    return mask


def tapEvent_extract(eventType: int, event: object) -> TapEvent | None:
    """Copy the fields the translator needs out of a ``CGEvent``.

    Args:
        eventType: ``CGEventType`` the tap callback was given.
        event: The ``CGEvent``.

    Returns:
        The tap event, or None for an event type the tap does not handle.

    Example:
        >>> source = Quartz.CGEventCreateKeyboardEvent(None, 0x00, True)  # doctest: +SKIP
        >>> tapEvent_extract(Quartz.kCGEventKeyDown, source).keycode  # doctest: +SKIP
        0
    """
    kind: TapEventKind | None = _EVENT_KINDS.get(eventType)
    if kind is None:
        return None
    flags: int = int(Quartz.CGEventGetFlags(event))
    if kind.keyboardKind_check():
        return TapEvent(
            kind=kind,
            flags=flags,
            keycode=_field_read(event, Quartz.kCGKeyboardEventKeycode),
            autorepeat=_field_read(event, Quartz.kCGKeyboardEventAutorepeat) != 0,
        )
    location = Quartz.CGEventGetLocation(event)
    position: Position = Position(x=int(location.x), y=int(location.y))
    if kind == TapEventKind.SCROLL:
        return TapEvent(
            kind=kind,
            flags=flags,
            position=position,
            scrollContinuous=_field_read(event, Quartz.kCGScrollWheelEventIsContinuous) != 0,
            scrollLinesY=_field_read(event, Quartz.kCGScrollWheelEventDeltaAxis1),
            scrollLinesX=_field_read(event, Quartz.kCGScrollWheelEventDeltaAxis2),
            scrollPointsY=float(_field_read(event, Quartz.kCGScrollWheelEventPointDeltaAxis1)),
            scrollPointsX=float(_field_read(event, Quartz.kCGScrollWheelEventPointDeltaAxis2)),
        )
    return TapEvent(
        kind=kind,
        flags=flags,
        position=position,
        buttonNumber=_field_read(event, Quartz.kCGMouseEventButtonNumber),
        deltaX=_field_read(event, Quartz.kCGMouseEventDeltaX),
        deltaY=_field_read(event, Quartz.kCGMouseEventDeltaY),
    )


def _field_read(event: object, field: int) -> int:
    """Read one integer field of a ``CGEvent``.

    Args:
        event: The ``CGEvent``.
        field: ``CGEventField`` to read.

    Returns:
        The field's value.
    """
    return int(Quartz.CGEventGetIntegerValueField(event, field))


class EventTap:
    """An active Quartz event tap, serviced on its own thread.

    Example:
        >>> tap = EventTap()  # doctest: +SKIP
        >>> tap.tap_start()  # doctest: +SKIP
        >>> events, modifierState = tap.events_drain()  # doctest: +SKIP
        >>> tap.tap_stop()  # doctest: +SKIP
    """

    def __init__(self) -> None:
        """Create the tap's state; the tap itself is created by ``tap_start``."""
        self._translator: TapEventTranslator = TapEventTranslator()
        self._events: deque[InputEvent] = deque(maxlen=EVENT_QUEUE_MAX)
        self._lock: threading.Lock = threading.Lock()
        self._pointerGrabbed: bool = False
        self._keyboardGrabbed: bool = False
        self._deltaX: int = 0
        self._deltaY: int = 0
        self._thread: threading.Thread | None = None
        self._started: threading.Event = threading.Event()
        self._tapCreated: bool = False
        self._stopping: bool = False
        self._machPort: object | None = None
        self._runLoop: object | None = None

    def tap_start(self) -> None:
        """Create the tap and start the thread that services it.

        Raises:
            RuntimeError: If the tap is already running, the system refuses
                to create it, or the thread does not report in time. A
                refusal means the Accessibility permission is missing.

        Example:
            >>> tap.tap_start()  # doctest: +SKIP
        """
        if self._thread is not None:
            raise RuntimeError("Event tap is already running")
        self._started.clear()
        self._tapCreated = False
        self._stopping = False
        thread: threading.Thread = threading.Thread(
            target=self._tapThread_run, name=_TAP_THREAD_NAME, daemon=True
        )
        thread.start()
        if not self._started.wait(TAP_START_TIMEOUT_SECONDS):
            raise RuntimeError("Event tap thread did not start")
        if not self._tapCreated:
            thread.join(TAP_STOP_TIMEOUT_SECONDS)
            raise RuntimeError(
                "macOS refused to create an event tap. Allow the program that runs tx2tx "
                "(your terminal) under System Settings > Privacy & Security > Accessibility, "
                "then start tx2tx again."
            )
        self._thread = thread

    def tap_stop(self) -> None:
        """Stop the tap and end its thread; safe to call when not running.

        Both grabs are released first, so the desktop has its input back
        whatever state the tap was in.

        Example:
            >>> tap.tap_stop()  # doctest: +SKIP
        """
        self._pointerGrabbed = False
        self._keyboardGrabbed = False
        thread: threading.Thread | None = self._thread
        if thread is None:
            return
        # Disabling the tap is reported to the callback like a system
        # disable; the flag keeps the callback from enabling it again.
        self._stopping = True
        Quartz.CGEventTapEnable(self._machPort, False)
        Quartz.CFRunLoopStop(self._runLoop)
        thread.join(TAP_STOP_TIMEOUT_SECONDS)
        self._thread = None
        self._machPort = None
        self._runLoop = None

    def pointerGrab_set(self, grabbed: bool) -> None:
        """Withhold pointer events from the desktop, or stop withholding them.

        Args:
            grabbed: True to withhold buttons, wheel and motion events, and
                to start counting mouse movement from zero.

        Example:
            >>> tap.pointerGrab_set(True)  # doctest: +SKIP
        """
        with self._lock:
            self._pointerGrabbed = grabbed
            self._deltaX = 0
            self._deltaY = 0

    def keyboardGrab_set(self, grabbed: bool) -> None:
        """Withhold keyboard events from the desktop, or stop withholding them.

        Args:
            grabbed: True to withhold keys and modifier changes.

        Example:
            >>> tap.keyboardGrab_set(True)  # doctest: +SKIP
        """
        self._keyboardGrabbed = grabbed

    def events_drain(self) -> tuple[list[InputEvent], int]:
        """Take the input events captured since the last call.

        Returns:
            The events in arrival order, and the X11 modifier mask of the
            latest event seen.

        Example:
            >>> events, modifierState = tap.events_drain()  # doctest: +SKIP
        """
        with self._lock:
            events: list[InputEvent] = list(self._events)
            self._events.clear()
            return events, self._translator.modifierState_get()

    def pointerDelta_take(self) -> PointerDelta:
        """Take the mouse movement withheld since the last call.

        Movement is counted only while the pointer is grabbed. A withheld
        motion event does not move the cursor, so the event's own deltas are
        the only record of how far the mouse travelled.

        Returns:
            Movement in points; zero if the mouse has not moved.

        Example:
            >>> tap.pointerDelta_take()  # doctest: +SKIP
            PointerDelta(dx=4, dy=-2)
        """
        with self._lock:
            delta: PointerDelta = PointerDelta(dx=self._deltaX, dy=self._deltaY)
            self._deltaX = 0
            self._deltaY = 0
            return delta

    def tapEvent_process(self, tapEvent: TapEvent) -> bool:
        """Record one tap event and decide whether the desktop receives it.

        Args:
            tapEvent: Event copied out of the tap.

        Returns:
            True if the event should be withheld from the desktop.

        Example:
            >>> tap = EventTap()  # doctest: +SKIP
            >>> tap.keyboardGrab_set(True)  # doctest: +SKIP
            >>> tap.tapEvent_process(  # doctest: +SKIP
            ...     TapEvent(kind=TapEventKind.KEY_DOWN, keycode=0x00)
            ... )
            True
        """
        with self._lock:
            self._events.extend(self._translator.tapEvent_translate(tapEvent))
            if tapEvent.kind == TapEventKind.MOTION and self._pointerGrabbed:
                self._deltaX += tapEvent.deltaX
                self._deltaY += tapEvent.deltaY
        if tapEvent.kind.keyboardKind_check():
            return self._keyboardGrabbed
        return self._pointerGrabbed

    def _tapThread_run(self) -> None:
        """Create the tap, attach it to this thread's run loop, and run it."""
        machPort = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionDefault,
            _eventMask_build(),
            self._tapCallback_handle,
            None,
        )
        if machPort is None:
            self._started.set()
            return
        runLoopSource = Quartz.CFMachPortCreateRunLoopSource(None, machPort, 0)
        self._machPort = machPort
        self._runLoop = Quartz.CFRunLoopGetCurrent()
        Quartz.CFRunLoopAddSource(self._runLoop, runLoopSource, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(machPort, True)
        self._tapCreated = True
        self._started.set()
        Quartz.CFRunLoopRun()
        Quartz.CFMachPortInvalidate(machPort)

    def _tapCallback_handle(
        self, proxy: object, eventType: int, event: object, refcon: object
    ) -> object | None:
        """Handle one event from the tap.

        Args:
            proxy: Tap proxy; unused.
            eventType: ``CGEventType`` of the event.
            event: The ``CGEvent``.
            refcon: User data given at creation; unused.

        Returns:
            The event, to let it through, or None to withhold it.
        """
        if eventType in _TAP_DISABLED_TYPES:
            if self._stopping:
                return event
            logger.warning("Event tap was disabled by the system; enabling it again")
            Quartz.CGEventTapEnable(self._machPort, True)
            return event
        tapEvent: TapEvent | None = tapEvent_extract(eventType, event)
        if tapEvent is None:
            return event
        if self.tapEvent_process(tapEvent):
            return None
        return event
