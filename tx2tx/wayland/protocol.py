"""Wire protocol shared by the Wayland helper client and the helper daemon.

The unprivileged tx2tx process (``WaylandHelperClient``) and the privileged
helper (``WaylandHelperDaemon``) exchange newline-delimited JSON over the
helper's stdin and stdout. A request is ``{"cmd": <name>, "payload": {...}}``;
a response is ``{"ok": true, "result": {...}}`` or
``{"ok": false, "error": <message>}``.

This module is the single description of that exchange. The ``*Wire`` typed
dictionaries spell the JSON exactly as it travels; the frozen dataclasses are
what the rest of the package works with; the ``*_serialize`` and ``*_parse``
functions convert between the two, and are the only place the wire spelling
appears. The two ends may be different installed versions, so command names,
keys, value types, key order and the defaults applied to a missing key are
part of the contract and must not change.

Key components:
    - COMMAND_*: the command names.
    - GrabSummary, KeyboardGrabSummary, UngrabSummary: outcome of one grab or
      ungrab request across a device class.
    - MouseButtonRecord, KeyRecord: one captured input event.
    - InputEventBatch: the events drained by one ``input_events_read``.
    - grabSummary_serialize, grabSummary_parse and their keyboard and ungrab
      counterparts: summary to and from JSON.
    - inputEventRecord_serialize, inputEventBatch_parse: captured events to
      and from JSON.
    - mouseEvent_serialize, keyEvent_serialize: injection requests to JSON.

Typical usage:
    summary = GrabSummary(1, 0, 0, ["/dev/input/event3"], [], [])
    wire = grabSummary_serialize(summary)      # daemon, before json.dumps
    summary = grabSummary_parse(wire)          # client, after json.loads

Dependencies:
    Standard library and ``tx2tx.common.types`` only; importing this module
    never needs evdev. Coordinates are pixels, keycodes are Linux evdev key
    codes, modifier state is an X11-style modifier bitmask.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

from tx2tx.common.types import EventType, KeyEvent, MouseEvent

COMMAND_HELLO: str = "hello"
COMMAND_SCREEN_GEOMETRY_GET: str = "screen_geometry_get"
COMMAND_POINTER_POSITION_GET: str = "pointer_position_get"
COMMAND_POINTER_DELTA_READ: str = "pointer_delta_read"
COMMAND_CURSOR_POSITION_SET: str = "cursor_position_set"
COMMAND_POINTER_GRAB: str = "pointer_grab"
COMMAND_POINTER_UNGRAB: str = "pointer_ungrab"
COMMAND_KEYBOARD_GRAB: str = "keyboard_grab"
COMMAND_KEYBOARD_UNGRAB: str = "keyboard_ungrab"
COMMAND_CURSOR_HIDE: str = "cursor_hide"
COMMAND_CURSOR_SHOW: str = "cursor_show"
COMMAND_INPUT_EVENTS_READ: str = "input_events_read"
COMMAND_INJECT_MOUSE: str = "inject_mouse"
COMMAND_INJECT_KEY: str = "inject_key"
COMMAND_SESSION_IS_NATIVE: str = "session_is_native"
COMMAND_SYNC: str = "sync"
COMMAND_SHUTDOWN: str = "shutdown"

SOURCE_DEVICE_UNKNOWN: str = "unknown"

_MOUSE_BUTTON_TYPE_VALUES: tuple[str, ...] = (
    EventType.MOUSE_BUTTON_PRESS.value,
    EventType.MOUSE_BUTTON_RELEASE.value,
)
_KEY_TYPE_VALUES: tuple[str, ...] = (EventType.KEY_PRESS.value, EventType.KEY_RELEASE.value)


class RequestWire(TypedDict, total=False):
    """One request line, as the client writes it.

    Attributes:
        cmd: Command name, one of the ``COMMAND_*`` constants.
        payload: Command arguments; an empty object for most commands, and
            absent from the ``shutdown`` request the client sends on close.

    Example:
        >>> request: RequestWire = {"cmd": COMMAND_SYNC, "payload": {}}
        >>> request["cmd"]
        'sync'
    """

    cmd: str
    payload: dict[str, object]


class ResponseWire(TypedDict, total=False):
    """One response line, as the daemon writes it.

    Attributes:
        ok: True when the command succeeded. A missing key means failure.
        result: The command's result object; present when ``ok`` is true.
        error: Text of the exception the command raised; present when ``ok``
            is false.

    Example:
        >>> response: ResponseWire = {"ok": False, "error": "Unknown command: x"}
        >>> response.get("ok", False)
        False
    """

    ok: bool
    result: object
    error: str


class GeometryWire(TypedDict):
    """Result of ``screen_geometry_get``.

    Attributes:
        width: Screen width in pixels.
        height: Screen height in pixels.

    Example:
        >>> geometry: GeometryWire = {"width": 1920, "height": 1080}
        >>> geometry["width"]
        1920
    """

    width: int
    height: int


class PositionWire(TypedDict):
    """Result of ``pointer_position_get`` and payload of ``cursor_position_set``.

    Attributes:
        x: Horizontal pixel coordinate.
        y: Vertical pixel coordinate.

    Example:
        >>> position: PositionWire = {"x": 10, "y": 20}
        >>> position["y"]
        20
    """

    x: int
    y: int


class DeltaWire(TypedDict):
    """Result of ``pointer_delta_read``.

    Attributes:
        dx: Horizontal device motion since the last read, positive rightward.
        dy: Vertical device motion since the last read, positive downward.

    Example:
        >>> delta: DeltaWire = {"dx": 4, "dy": -2}
        >>> delta["dx"]
        4
    """

    dx: int
    dy: int


class GrabWire(TypedDict, total=False):
    """Result of ``pointer_grab``.

    Attributes:
        grabbed: Devices newly grabbed by this request. Missing means 0.
        already_grabbed: Devices that were already held. Missing means 0.
        failed: Devices whose grab failed. Missing means 0.
        grabbed_devices: Paths of the newly grabbed devices. Missing means
            none.
        already_grabbed_devices: Paths of the devices already held. Missing
            means none.
        failed_devices: Paths of the devices whose grab failed. Missing means
            none.

    Example:
        >>> wire: GrabWire = {"grabbed": 1, "grabbed_devices": ["/dev/input/event3"]}
        >>> wire.get("failed", 0)
        0
    """

    grabbed: int
    already_grabbed: int
    failed: int
    grabbed_devices: list[str]
    already_grabbed_devices: list[str]
    failed_devices: list[str]


class KeyboardGrabWire(GrabWire, total=False):
    """Result of ``keyboard_grab``: the pointer keys plus typing-keyboard keys.

    Attributes:
        typing_grabbed: Typing keyboards now held, newly or already. Missing
            means 0.
        required_failed: Typing keyboards whose grab failed. Missing means 0.
        required_failed_devices: Paths of those typing keyboards. Missing
            means none.

    Example:
        >>> wire: KeyboardGrabWire = {"grabbed": 1, "typing_grabbed": 1}
        >>> wire.get("required_failed", 0)
        0
    """

    typing_grabbed: int
    required_failed: int
    required_failed_devices: list[str]


class UngrabWire(TypedDict, total=False):
    """Result of ``pointer_ungrab`` and ``keyboard_ungrab``.

    Attributes:
        released: Devices whose kernel grab was released. Missing means 0.
        deferred_release: Devices still held by another grab reference.
            Missing means 0.
        failed: Devices that were not grabbed or whose release failed. Missing
            means 0.
        released_devices: Paths of the released devices. Missing means none.
        deferred_release_devices: Paths of the devices still held. Missing
            means none.
        failed_devices: Paths of the failed devices. Missing means none.

    Example:
        >>> wire: UngrabWire = {"released": 2}
        >>> wire.get("deferred_release", 0)
        0
    """

    released: int
    deferred_release: int
    failed: int
    released_devices: list[str]
    deferred_release_devices: list[str]
    failed_devices: list[str]


class CursorSupportWire(TypedDict, total=False):
    """Result of ``cursor_hide`` and ``cursor_show``.

    Attributes:
        supported: False when the helper cannot hide or show the cursor.
            Missing means True.
        reason: Why the operation is unsupported.

    Example:
        >>> wire: CursorSupportWire = {"supported": False, "reason": "not implemented"}
        >>> wire.get("supported", True)
        False
    """

    supported: bool
    reason: str


class SessionWire(TypedDict, total=False):
    """Result of ``session_is_native``.

    Attributes:
        native: True when the helper runs on a native session. Missing means
            False.

    Example:
        >>> wire: SessionWire = {"native": False}
        >>> wire.get("native", False)
        False
    """

    native: bool


class InputEventWire(TypedDict, total=False):
    """One captured event inside the ``input_events_read`` result.

    A mouse-button event carries ``event_type``, ``x``, ``y``, ``button`` and
    ``source_device``; a key event carries ``event_type``, ``keycode``,
    ``keysym``, ``state`` and ``source_device``.

    Attributes:
        event_type: An ``EventType`` value such as ``"key_press"``.
        x: Pointer x in pixels when the button changed.
        y: Pointer y in pixels when the button changed.
        button: X11-style button number.
        keycode: Linux evdev key code.
        keysym: X11 keysym, or null when the daemon did not resolve one.
        state: X11-style modifier bitmask after the key change, or null.
        source_device: Path of the device that produced the event.

    Example:
        >>> wire: InputEventWire = {"event_type": "key_press", "keycode": 30}
        >>> wire.get("keysym") is None
        True
    """

    event_type: str
    x: int
    y: int
    button: int
    keycode: int
    keysym: int | None
    state: int | None
    source_device: str


class InputEventsWire(TypedDict, total=False):
    """Result of ``input_events_read``.

    Attributes:
        events: Captured events, oldest first. Missing means none.
        modifier_state: X11-style modifier bitmask held when the events were
            drained. Missing means 0.

    Example:
        >>> wire: InputEventsWire = {"events": [], "modifier_state": 4}
        >>> wire.get("modifier_state", 0)
        4
    """

    events: list[InputEventWire]
    modifier_state: int


class MouseInjectWire(TypedDict, total=False):
    """Payload of ``inject_mouse``.

    Attributes:
        event_type: ``"mouse_move"``, ``"mouse_button_press"`` or
            ``"mouse_button_release"``.
        x: Absolute x in pixels; sent only when the event has a position.
        y: Absolute y in pixels; sent only when the event has a position.
        button: X11-style button number; sent only when the event has one, and
            required for the two button event types.

    Example:
        >>> wire: MouseInjectWire = {"event_type": "mouse_button_press", "button": 1}
        >>> wire.get("x") is None
        True
    """

    event_type: str
    x: int
    y: int
    button: int


class KeyInjectWire(TypedDict, total=False):
    """Payload of ``inject_key``.

    Attributes:
        event_type: ``"key_press"`` or ``"key_release"``.
        keycode: Key code to write to the virtual keyboard. Required.
        keysym: X11 keysym; sent only when the event has one.
        state: X11-style modifier bitmask; sent only when the event has one.

    Example:
        >>> wire: KeyInjectWire = {"event_type": "key_press", "keycode": 30}
        >>> wire["keycode"]
        30
    """

    event_type: str
    keycode: int
    keysym: int
    state: int


@dataclass(frozen=True)
class GrabSummary:
    """Outcome of one grab request across a class of devices.

    Attributes:
        grabbed: Number of devices newly grabbed by this request.
        alreadyGrabbed: Number of devices that were already held, whose
            reference count was raised instead.
        failed: Number of devices whose grab failed.
        grabbedDevices: Paths of the newly grabbed devices.
        alreadyGrabbedDevices: Paths of the devices already held.
        failedDevices: Paths of the devices whose grab failed.

    Example:
        >>> GrabSummary(1, 0, 0, ["/dev/input/event3"], [], []).grabbed
        1
    """

    grabbed: int
    alreadyGrabbed: int
    failed: int
    grabbedDevices: list[str]
    alreadyGrabbedDevices: list[str]
    failedDevices: list[str]


@dataclass(frozen=True)
class KeyboardGrabSummary:
    """Outcome of one keyboard grab request.

    Attributes:
        grabbed: Number of keyboards newly grabbed by this request.
        alreadyGrabbed: Number of keyboards that were already held.
        failed: Number of keyboards whose grab failed.
        grabbedDevices: Paths of the newly grabbed keyboards.
        alreadyGrabbedDevices: Paths of the keyboards already held.
        failedDevices: Paths of the keyboards whose grab failed.
        typingGrabbed: Number of typing keyboards now held, newly or already.
        requiredFailed: Number of typing keyboards whose grab failed.
        requiredFailedDevices: Paths of those typing keyboards.

    Example:
        >>> summary = KeyboardGrabSummary(1, 0, 0, ["/dev/input/event4"], [], [], 1, 0, [])
        >>> summary.typingGrabbed
        1
    """

    grabbed: int
    alreadyGrabbed: int
    failed: int
    grabbedDevices: list[str]
    alreadyGrabbedDevices: list[str]
    failedDevices: list[str]
    typingGrabbed: int
    requiredFailed: int
    requiredFailedDevices: list[str]


@dataclass(frozen=True)
class UngrabSummary:
    """Outcome of one ungrab request across a class of devices.

    Attributes:
        released: Number of devices whose kernel grab was released.
        deferredRelease: Number of devices still held by another reference.
        failed: Number of devices that were not grabbed or whose release
            failed.
        releasedDevices: Paths of the released devices.
        deferredReleaseDevices: Paths of the devices still held.
        failedDevices: Paths of the failed devices.

    Example:
        >>> UngrabSummary(1, 0, 0, ["/dev/input/event3"], [], []).released
        1
    """

    released: int
    deferredRelease: int
    failed: int
    releasedDevices: list[str]
    deferredReleaseDevices: list[str]
    failedDevices: list[str]


@dataclass(frozen=True)
class MouseButtonRecord:
    """One captured mouse-button press or release.

    Wheel motion is captured as a press and a release of buttons 4 to 7.

    Attributes:
        eventType: ``EventType.MOUSE_BUTTON_PRESS`` or
            ``EventType.MOUSE_BUTTON_RELEASE``.
        x: Pointer x in pixels when the button changed.
        y: Pointer y in pixels when the button changed.
        button: X11-style button number.
        sourceDevice: Path of the device that produced the event.

    Example:
        >>> record = MouseButtonRecord(EventType.MOUSE_BUTTON_PRESS, 5, 6, 1, "/dev/input/event3")
        >>> record.button
        1
    """

    eventType: EventType
    x: int
    y: int
    button: int
    sourceDevice: str


@dataclass(frozen=True)
class KeyRecord:
    """One captured key press or release.

    Attributes:
        eventType: ``EventType.KEY_PRESS`` or ``EventType.KEY_RELEASE``.
        keycode: Linux evdev key code.
        keysym: X11 keysym, or None when the daemon did not resolve one.
        state: X11-style modifier bitmask after the key change, or None when
            the daemon did not report one.
        sourceDevice: Path of the device that produced the event.

    Example:
        >>> KeyRecord(EventType.KEY_PRESS, 30, None, 0, "/dev/input/event4").keycode
        30
    """

    eventType: EventType
    keycode: int
    keysym: int | None
    state: int | None
    sourceDevice: str


InputEventRecord = MouseButtonRecord | KeyRecord


@dataclass(frozen=True)
class InputEventBatch:
    """The events drained by one ``input_events_read`` request.

    Attributes:
        events: Recognised events, oldest first.
        receivedCount: Number of events the daemon sent, including any whose
            event type this version does not recognise and so left out of
            ``events``.
        modifierState: X11-style modifier bitmask held when the events were
            drained.

    Example:
        >>> InputEventBatch(events=[], receivedCount=0, modifierState=0).modifierState
        0
    """

    events: list[InputEventRecord]
    receivedCount: int
    modifierState: int


def grabSummary_serialize(summary: GrabSummary) -> GrabWire:
    """Convert a pointer grab summary to its ``pointer_grab`` result object.

    Args:
        summary: Outcome of the grab request.

    Returns:
        The JSON object, with its keys in wire order.

    Example:
        >>> grabSummary_serialize(GrabSummary(1, 0, 0, ["/dev/input/event3"], [], []))
        ... # doctest: +NORMALIZE_WHITESPACE
        {'grabbed': 1, 'already_grabbed': 0, 'failed': 0,
         'grabbed_devices': ['/dev/input/event3'], 'already_grabbed_devices': [],
         'failed_devices': []}
    """
    return {
        "grabbed": summary.grabbed,
        "already_grabbed": summary.alreadyGrabbed,
        "failed": summary.failed,
        "grabbed_devices": summary.grabbedDevices,
        "already_grabbed_devices": summary.alreadyGrabbedDevices,
        "failed_devices": summary.failedDevices,
    }


def grabSummary_parse(wire: GrabWire) -> GrabSummary:
    """Read a ``pointer_grab`` result object.

    Args:
        wire: The decoded result object. Any key may be missing.

    Returns:
        The summary, with 0 for a missing count and an empty list for a
        missing device list.

    Example:
        >>> grabSummary_parse({"grabbed": 1, "grabbed_devices": ["/dev/input/event3"]})
        ... # doctest: +NORMALIZE_WHITESPACE
        GrabSummary(grabbed=1, alreadyGrabbed=0, failed=0,
                    grabbedDevices=['/dev/input/event3'], alreadyGrabbedDevices=[],
                    failedDevices=[])
    """
    return GrabSummary(
        grabbed=int(wire.get("grabbed", 0)),
        alreadyGrabbed=int(wire.get("already_grabbed", 0)),
        failed=int(wire.get("failed", 0)),
        grabbedDevices=list(wire.get("grabbed_devices", [])),
        alreadyGrabbedDevices=list(wire.get("already_grabbed_devices", [])),
        failedDevices=list(wire.get("failed_devices", [])),
    )


def keyboardGrabSummary_serialize(summary: KeyboardGrabSummary) -> KeyboardGrabWire:
    """Convert a keyboard grab summary to its ``keyboard_grab`` result object.

    Args:
        summary: Outcome of the grab request.

    Returns:
        The JSON object, with its keys in wire order.

    Example:
        >>> summary = KeyboardGrabSummary(1, 0, 0, ["/dev/input/event4"], [], [], 1, 0, [])
        >>> list(keyboardGrabSummary_serialize(summary))
        ... # doctest: +NORMALIZE_WHITESPACE
        ['grabbed', 'already_grabbed', 'failed', 'grabbed_devices',
         'already_grabbed_devices', 'failed_devices', 'typing_grabbed',
         'required_failed', 'required_failed_devices']
    """
    return {
        "grabbed": summary.grabbed,
        "already_grabbed": summary.alreadyGrabbed,
        "failed": summary.failed,
        "grabbed_devices": summary.grabbedDevices,
        "already_grabbed_devices": summary.alreadyGrabbedDevices,
        "failed_devices": summary.failedDevices,
        "typing_grabbed": summary.typingGrabbed,
        "required_failed": summary.requiredFailed,
        "required_failed_devices": summary.requiredFailedDevices,
    }


def keyboardGrabSummary_parse(wire: KeyboardGrabWire) -> KeyboardGrabSummary:
    """Read a ``keyboard_grab`` result object.

    Args:
        wire: The decoded result object. Any key may be missing.

    Returns:
        The summary, with 0 for a missing count and an empty list for a
        missing device list.

    Example:
        >>> summary = keyboardGrabSummary_parse({"grabbed": 1, "typing_grabbed": 1})
        >>> (summary.grabbed, summary.typingGrabbed, summary.requiredFailedDevices)
        (1, 1, [])
    """
    return KeyboardGrabSummary(
        grabbed=int(wire.get("grabbed", 0)),
        alreadyGrabbed=int(wire.get("already_grabbed", 0)),
        failed=int(wire.get("failed", 0)),
        grabbedDevices=list(wire.get("grabbed_devices", [])),
        alreadyGrabbedDevices=list(wire.get("already_grabbed_devices", [])),
        failedDevices=list(wire.get("failed_devices", [])),
        typingGrabbed=int(wire.get("typing_grabbed", 0)),
        requiredFailed=int(wire.get("required_failed", 0)),
        requiredFailedDevices=list(wire.get("required_failed_devices", [])),
    )


def ungrabSummary_serialize(summary: UngrabSummary) -> UngrabWire:
    """Convert an ungrab summary to its result object.

    Args:
        summary: Outcome of the ungrab request.

    Returns:
        The JSON object, with its keys in wire order.

    Example:
        >>> ungrabSummary_serialize(UngrabSummary(1, 0, 0, ["/dev/input/event3"], [], []))
        ... # doctest: +NORMALIZE_WHITESPACE
        {'released': 1, 'deferred_release': 0, 'failed': 0,
         'released_devices': ['/dev/input/event3'], 'deferred_release_devices': [],
         'failed_devices': []}
    """
    return {
        "released": summary.released,
        "deferred_release": summary.deferredRelease,
        "failed": summary.failed,
        "released_devices": summary.releasedDevices,
        "deferred_release_devices": summary.deferredReleaseDevices,
        "failed_devices": summary.failedDevices,
    }


def ungrabSummary_parse(wire: UngrabWire) -> UngrabSummary:
    """Read a ``pointer_ungrab`` or ``keyboard_ungrab`` result object.

    Args:
        wire: The decoded result object. Any key may be missing.

    Returns:
        The summary, with 0 for a missing count and an empty list for a
        missing device list.

    Example:
        >>> ungrabSummary_parse({"released": 2}).deferredReleaseDevices
        []
    """
    return UngrabSummary(
        released=int(wire.get("released", 0)),
        deferredRelease=int(wire.get("deferred_release", 0)),
        failed=int(wire.get("failed", 0)),
        releasedDevices=list(wire.get("released_devices", [])),
        deferredReleaseDevices=list(wire.get("deferred_release_devices", [])),
        failedDevices=list(wire.get("failed_devices", [])),
    )


def inputEventRecord_serialize(record: InputEventRecord) -> InputEventWire:
    """Convert one captured event to its JSON object.

    Args:
        record: A captured mouse-button or key event.

    Returns:
        The JSON object, with its keys in wire order. A key event always
        carries ``keysym`` and ``state``, null when they are None.

    Example:
        >>> inputEventRecord_serialize(
        ...     KeyRecord(EventType.KEY_PRESS, 30, None, 1, "/dev/input/event4")
        ... )  # doctest: +NORMALIZE_WHITESPACE
        {'event_type': 'key_press', 'keycode': 30, 'keysym': None, 'state': 1,
         'source_device': '/dev/input/event4'}
    """
    if isinstance(record, MouseButtonRecord):
        return {
            "event_type": record.eventType.value,
            "x": record.x,
            "y": record.y,
            "button": record.button,
            "source_device": record.sourceDevice,
        }
    return {
        "event_type": record.eventType.value,
        "keycode": record.keycode,
        "keysym": record.keysym,
        "state": record.state,
        "source_device": record.sourceDevice,
    }


def inputEventRecord_parse(wire: InputEventWire) -> InputEventRecord | None:
    """Read one captured event from its JSON object.

    Args:
        wire: The decoded event object.

    Returns:
        A ``MouseButtonRecord`` or ``KeyRecord``, or None when ``event_type``
        is missing or is not a button or key event. A missing or null
        ``keysym`` or ``state`` becomes None; a missing ``source_device``
        becomes ``"unknown"``.

    Raises:
        KeyError: If a button event lacks ``x``, ``y`` or ``button``, or a key
            event lacks ``keycode``.

    Example:
        >>> inputEventRecord_parse({"event_type": "key_release", "keycode": 30, "state": 4})
        ... # doctest: +NORMALIZE_WHITESPACE
        KeyRecord(eventType=<EventType.KEY_RELEASE: 'key_release'>, keycode=30,
                  keysym=None, state=4, sourceDevice='unknown')
        >>> inputEventRecord_parse({"event_type": "screen_enter"}) is None
        True
    """
    wireType: str | None = wire.get("event_type")
    sourceDevice: str = str(wire.get("source_device", SOURCE_DEVICE_UNKNOWN))
    if wireType in _MOUSE_BUTTON_TYPE_VALUES:
        return MouseButtonRecord(
            eventType=EventType(wireType),
            x=int(wire["x"]),
            y=int(wire["y"]),
            button=int(wire["button"]),
            sourceDevice=sourceDevice,
        )
    if wireType in _KEY_TYPE_VALUES:
        keysym: int | None = wire.get("keysym")
        state: int | None = wire.get("state")
        return KeyRecord(
            eventType=EventType(wireType),
            keycode=int(wire["keycode"]),
            keysym=int(keysym) if keysym is not None else None,
            state=int(state) if state is not None else None,
            sourceDevice=sourceDevice,
        )
    return None


def inputEventBatch_parse(wire: InputEventsWire) -> InputEventBatch:
    """Read an ``input_events_read`` result object.

    Args:
        wire: The decoded result object.

    Returns:
        The batch. A missing ``events`` key means no events and a missing
        ``modifier_state`` means 0. Events of an unrecognised type are counted
        in ``receivedCount`` but left out of ``events``.

    Raises:
        KeyError: If a button or key event lacks a required key.

    Example:
        >>> batch = inputEventBatch_parse(
        ...     {
        ...         "events": [
        ...             {"event_type": "key_press", "keycode": 30},
        ...             {"event_type": "screen_enter"},
        ...         ],
        ...         "modifier_state": 1,
        ...     }
        ... )
        >>> (len(batch.events), batch.receivedCount, batch.modifierState)
        (1, 2, 1)
    """
    eventWires: list[InputEventWire] = wire.get("events", [])
    modifierState: int = int(wire.get("modifier_state", 0))
    events: list[InputEventRecord] = []
    for eventWire in eventWires:
        record: InputEventRecord | None = inputEventRecord_parse(eventWire)
        if record is not None:
            events.append(record)
    return InputEventBatch(
        events=events, receivedCount=len(eventWires), modifierState=modifierState
    )


def mouseEvent_serialize(event: MouseEvent) -> MouseInjectWire:
    """Convert a mouse event to the payload of an ``inject_mouse`` request.

    Args:
        event: The event to inject. Its normalised point, if any, is not sent.

    Returns:
        The JSON object, with its keys in wire order: ``event_type``, then
        ``x`` and ``y`` if the event has a position, then ``button`` if it has
        one.

    Example:
        >>> from tx2tx.common.types import Position
        >>> mouseEvent_serialize(
        ...     MouseEvent(EventType.MOUSE_BUTTON_PRESS, position=Position(3, 4), button=1)
        ... )
        {'event_type': 'mouse_button_press', 'x': 3, 'y': 4, 'button': 1}
    """
    payload: MouseInjectWire = {"event_type": event.eventType.value}
    if event.position is not None:
        payload["x"] = event.position.x
        payload["y"] = event.position.y
    if event.button is not None:
        payload["button"] = event.button
    return payload


def keyEvent_serialize(event: KeyEvent) -> KeyInjectWire:
    """Convert a key event to the payload of an ``inject_key`` request.

    Args:
        event: The event to inject.

    Returns:
        The JSON object, with its keys in wire order: ``event_type`` and
        ``keycode``, then ``keysym`` and ``state`` if the event has them.

    Example:
        >>> keyEvent_serialize(KeyEvent(EventType.KEY_PRESS, keycode=38, keysym=97))
        {'event_type': 'key_press', 'keycode': 38, 'keysym': 97}
    """
    payload: KeyInjectWire = {
        "event_type": event.eventType.value,
        "keycode": event.keycode,
    }
    if event.keysym is not None:
        payload["keysym"] = event.keysym
    if event.state is not None:
        payload["state"] = event.state
    return payload
