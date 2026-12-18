"""Unit tests for server jump-hotkey parsing and sequence processing."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import cast

from tx2tx.common.config import Config
from tx2tx.common.types import EventType, KeyEvent, ScreenContext
from tx2tx.input.backend import InputEvent
from tx2tx.server.runtime import (
    JumpHotkeyRuntimeConfig,
    jumpHotkeyConfig_parse,
    jumpHotkeyEvents_process,
)
from tx2tx.server.state import serverState


class TestJumpHotkeyConfigParse:
    """Tests for jumpHotkeyConfig_parse."""

    def test_parse_ctrl_slash_sequence(self) -> None:
        """Parse configured Ctrl+/ sequence with 0/1/2 actions.

        Returns:
            None.
        """
        config = cast(
            Config,
            SimpleNamespace(
                server=SimpleNamespace(
                    jumpHotkey=SimpleNamespace(
                        enabled=True,
                        prefixKey="/",
                        prefixModifiers=["Ctrl"],
                        timeoutMs=800,
                        westKey="1",
                        eastKey="2",
                        centerKey="0",
                    )
                )
            ),
        )

        parsed = jumpHotkeyConfig_parse(config)

        assert parsed.enabled is True
        assert parsed.prefixKeysym == 0x2F
        assert 0x1F in parsed.prefixAltKeysyms
        assert 61 in parsed.prefixKeycodes
        assert parsed.prefixModifierMask == 0x4
        assert parsed.actionKeysymsToContext[0x31] == ScreenContext.WEST
        assert parsed.actionKeysymsToContext[0x32] == ScreenContext.EAST
        assert parsed.actionKeysymsToContext[0x30] == ScreenContext.CENTER
        assert parsed.actionKeycodesToContext[10] == ScreenContext.WEST
        assert parsed.actionKeycodesToContext[11] == ScreenContext.EAST
        assert parsed.actionKeycodesToContext[19] == ScreenContext.CENTER


class TestJumpHotkeyEventsProcess:
    """Tests for jumpHotkeyEvents_process."""

    def teardown_method(self) -> None:
        """Reset global server state after each test.

        Returns:
            None.
        """
        serverState.state_reset()

    def test_prefix_then_west_action_on_release(self) -> None:
        """Ctrl+/ then 1 release should resolve WEST and consume keys.

        Returns:
            None.
        """
        config = JumpHotkeyRuntimeConfig(
            enabled=True,
            prefixKeysym=0x2F,
            prefixAltKeysyms={0x1F},
            prefixKeycodes={61},
            prefixModifierMask=0x4,
            timeoutSeconds=0.8,
            actionKeysymsToContext={
                0x31: ScreenContext.WEST,
                0x32: ScreenContext.EAST,
                0x30: ScreenContext.CENTER,
            },
            actionKeycodesToContext={
                10: ScreenContext.WEST,
                11: ScreenContext.EAST,
                19: ScreenContext.CENTER,
            },
        )
        events: list[InputEvent] = [
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=0, keysym=0x2F, state=0x4),
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=0, keysym=0x31, state=0x0),
            KeyEvent(eventType=EventType.KEY_RELEASE, keycode=0, keysym=0x31, state=0x0),
        ]

        filteredEvents, targetContext = jumpHotkeyEvents_process(
            inputEvents=events,
            modifierState=0x4,
            jumpHotkey=config,
        )

        assert targetContext == ScreenContext.WEST
        assert filteredEvents == []

    def test_non_sequence_key_passthrough(self) -> None:
        """Unrelated key should pass through unchanged.

        Returns:
            None.
        """
        config = JumpHotkeyRuntimeConfig(
            enabled=True,
            prefixKeysym=0x2F,
            prefixAltKeysyms={0x1F},
            prefixKeycodes={61},
            prefixModifierMask=0x4,
            timeoutSeconds=0.8,
            actionKeysymsToContext={0x31: ScreenContext.WEST},
            actionKeycodesToContext={10: ScreenContext.WEST},
        )
        keyEvent = KeyEvent(eventType=EventType.KEY_PRESS, keycode=0, keysym=0x61, state=0x0)

        filteredEvents, targetContext = jumpHotkeyEvents_process(
            inputEvents=[keyEvent],
            modifierState=0x0,
            jumpHotkey=config,
        )

        assert targetContext is None
        assert filteredEvents == [keyEvent]

    def test_action_press_without_release_does_not_trigger(self) -> None:
        """Action key press alone should not trigger jump until release.

        Returns:
            None.
        """
        config = JumpHotkeyRuntimeConfig(
            enabled=True,
            prefixKeysym=0x2F,
            prefixAltKeysyms={0x1F},
            prefixKeycodes={61},
            prefixModifierMask=0x4,
            timeoutSeconds=0.8,
            actionKeysymsToContext={0x31: ScreenContext.WEST},
            actionKeycodesToContext={10: ScreenContext.WEST},
        )
        events: list[InputEvent] = [
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=61, keysym=0x2F, state=0x4),
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=10, keysym=0x31, state=0x0),
        ]

        filteredEvents, targetContext = jumpHotkeyEvents_process(
            inputEvents=events,
            modifierState=0x4,
            jumpHotkey=config,
        )

        assert targetContext is None
        assert filteredEvents == []

    def test_ctrl_slash_control_char_prefix_matches(self) -> None:
        """Ctrl+/ control-char prefix (^_, 0x1f) should arm sequence.

        Returns:
            None.
        """
        config = JumpHotkeyRuntimeConfig(
            enabled=True,
            prefixKeysym=0x2F,
            prefixAltKeysyms={0x1F},
            prefixKeycodes={61},
            prefixModifierMask=0x4,
            timeoutSeconds=0.8,
            actionKeysymsToContext={0x32: ScreenContext.EAST},
            actionKeycodesToContext={11: ScreenContext.EAST},
        )
        events: list[InputEvent] = [
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=0, keysym=0x1F, state=0x4),
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=11, keysym=None, state=0x0),
            KeyEvent(eventType=EventType.KEY_RELEASE, keycode=11, keysym=None, state=0x0),
        ]

        filteredEvents, targetContext = jumpHotkeyEvents_process(
            inputEvents=events,
            modifierState=0x4,
            jumpHotkey=config,
        )

        assert targetContext == ScreenContext.EAST
        assert filteredEvents == []

    def test_keycode_fallback_matches_when_keysym_missing(self) -> None:
        """Keycode fallback should resolve action when keysym is missing.

        Returns:
            None.
        """
        config = JumpHotkeyRuntimeConfig(
            enabled=True,
            prefixKeysym=0x2F,
            prefixAltKeysyms={0x1F},
            prefixKeycodes={61},
            prefixModifierMask=0x4,
            timeoutSeconds=0.8,
            actionKeysymsToContext={0x31: ScreenContext.WEST},
            actionKeycodesToContext={10: ScreenContext.WEST},
        )
        events: list[InputEvent] = [
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=61, keysym=None, state=0x4),
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=10, keysym=None, state=0x0),
            KeyEvent(eventType=EventType.KEY_RELEASE, keycode=10, keysym=None, state=0x0),
        ]

        filteredEvents, targetContext = jumpHotkeyEvents_process(
            inputEvents=events,
            modifierState=0x4,
            jumpHotkey=config,
        )

        assert targetContext == ScreenContext.WEST
        assert filteredEvents == []

    def test_expired_arm_state_does_not_consume_action_key(self) -> None:
        """Expired armed state should not consume unrelated action press.

        Returns:
            None.
        """
        config = JumpHotkeyRuntimeConfig(
            enabled=True,
            prefixKeysym=0x2F,
            prefixAltKeysyms={0x1F},
            prefixKeycodes={61},
            prefixModifierMask=0x4,
            timeoutSeconds=0.8,
            actionKeysymsToContext={0x31: ScreenContext.WEST},
            actionKeycodesToContext={10: ScreenContext.WEST},
        )
        serverState.jumpHotkeyArmedUntil = time.time() - 1.0
        serverState.jumpHotkeyPendingTargetContext = ScreenContext.WEST
        actionPressEvent = KeyEvent(
            eventType=EventType.KEY_PRESS,
            keycode=10,
            keysym=0x31,
            state=0x0,
        )

        filteredEvents, targetContext = jumpHotkeyEvents_process(
            inputEvents=[actionPressEvent],
            modifierState=0x0,
            jumpHotkey=config,
        )

        assert targetContext is None
        assert filteredEvents == [actionPressEvent]

    def test_prefix_then_keyboard_resync_action_on_release(self) -> None:
        """Ctrl+/ then k release should resolve keyboard re-sync action.

        Returns:
            None.
        """
        config = JumpHotkeyRuntimeConfig(
            enabled=True,
            prefixKeysym=0x2F,
            prefixAltKeysyms={0x1F},
            prefixKeycodes={61},
            prefixModifierMask=0x4,
            timeoutSeconds=0.8,
            actionKeysymsToContext={0x31: ScreenContext.WEST},
            actionKeycodesToContext={10: ScreenContext.WEST},
        )
        events: list[InputEvent] = [
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=61, keysym=0x2F, state=0x4),
            KeyEvent(eventType=EventType.KEY_PRESS, keycode=45, keysym=0x006B, state=0x0),
            KeyEvent(eventType=EventType.KEY_RELEASE, keycode=45, keysym=0x006B, state=0x0),
        ]

        filteredEvents, action = jumpHotkeyEvents_process(
            inputEvents=events,
            modifierState=0x4,
            jumpHotkey=config,
        )

        assert action == "keyboard_resync"
        assert filteredEvents == []
