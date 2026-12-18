"""Read the pointer position from GNOME Shell over D-Bus.

The Wayland helper only estimates where the pointer is, by integrating
relative motion. GNOME Shell knows the real position, and on sessions where
``org.gnome.Shell.Eval`` is permitted it can be asked with a ``gdbus`` call.
This provider does that, one subprocess per query.

Key components:
    - GnomePointerProvider: queries GNOME Shell for the pointer position.

Typical usage:
    provider = GnomePointerProvider()
    try:
        x, y = provider.pointerPosition_get()
    except Exception as error:
        provider.fallback_log(error)

Dependencies:
    The ``gdbus`` command on ``PATH`` and a GNOME Shell that allows
    ``org.gnome.Shell.Eval`` (unsafe mode on GNOME 41 and later). When tx2tx
    runs as root under ``sudo``, the call is made as ``$SUDO_USER`` so that it
    reaches that user's session bus. Coordinates are compositor pixels.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess

logger = logging.getLogger(__name__)

_GDBUS_TIMEOUT_SECONDS: float = 1.0
_ROOT_UID: int = 0
_COORDINATE_COUNT: int = 2
_BRACKETED_LIST_PATTERN: str = r"\[[^\]]+\]"
_INTEGER_PATTERN: str = r"-?\d+"


class GnomePointerProvider:
    """Pointer position source backed by GNOME Shell's ``Eval`` D-Bus method.

    Example:
        >>> provider = GnomePointerProvider()
        >>> provider.pointerPosition_get()  # doctest: +SKIP
        (960, 540)
    """

    _METHOD: str = "org.gnome.Shell.Eval"
    _OBJECT_PATH: str = "/org/gnome/Shell"
    _DEST: str = "org.gnome.Shell"
    _JS: str = "JSON.stringify(global.get_pointer())"

    def __init__(self) -> None:
        """Create a provider that has not yet warned about falling back."""
        self._warned: bool = False

    def pointerPosition_get(self) -> tuple[int, int]:
        """Ask GNOME Shell where the pointer is.

        Returns:
            ``(x, y)`` in compositor pixels.

        Raises:
            RuntimeError: If ``gdbus`` exits with an error, prints nothing, or
                prints something no coordinates can be read from.
            subprocess.TimeoutExpired: If ``gdbus`` does not answer within a
                second.
            OSError: If ``gdbus`` (or ``sudo``) cannot be executed.

        Example:
            >>> GnomePointerProvider().pointerPosition_get()  # doctest: +SKIP
            (960, 540)
        """
        command: list[str] = [
            "gdbus",
            "call",
            "--session",
            "--dest",
            self._DEST,
            "--object-path",
            self._OBJECT_PATH,
            "--method",
            self._METHOD,
            self._JS,
        ]

        # Root has no session bus of its own: when tx2tx is started with sudo,
        # the shell to ask is the one of the user who ran sudo.
        sudoUser: str | None = os.environ.get("SUDO_USER")
        if os.geteuid() == _ROOT_UID and sudoUser:
            command = ["sudo", "-u", sudoUser, *command]

        completed: subprocess.CompletedProcess[str] = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=_GDBUS_TIMEOUT_SECONDS,
        )
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr.strip() or "gdbus call failed")

        output: str = completed.stdout.strip()
        if not output:
            raise RuntimeError("gdbus returned empty output")

        try:
            return self._coordinates_parse(output)
        except Exception as exc:
            raise RuntimeError(f"unexpected gdbus output: {output}") from exc

    @staticmethod
    def _coordinates_parse(output: str) -> tuple[int, int]:
        """Extract the pointer x and y from the output of the ``Eval`` call.

        GNOME Shell answers with a tuple whose second member is the JSON text
        of ``[x, y, modifiers]``, quoted either way:
        ``(true, '[x,y,mods]')`` or ``(true, "[x,y,mods]")``. The bracketed
        list is decoded as JSON; failing that, the first two integers anywhere
        in the output are taken.

        Args:
            output: Standard output of the ``gdbus call``, stripped.

        Returns:
            ``(x, y)`` in compositor pixels.

        Raises:
            ValueError: If the output holds no bracketed list of at least two
                values and fewer than two integers, or holds a bracketed list
                that is not valid JSON.

        Example:
            >>> GnomePointerProvider._coordinates_parse("(true, '[101,202,16]')")
            (101, 202)
            >>> GnomePointerProvider._coordinates_parse("x=-5 y=7")
            (-5, 7)
        """
        bracketMatch: re.Match[str] | None = re.search(_BRACKETED_LIST_PATTERN, output)
        if bracketMatch:
            values = json.loads(bracketMatch.group(0))
            if isinstance(values, list) and len(values) >= _COORDINATE_COUNT:
                return int(values[0]), int(values[1])

        numbers: list[str] = re.findall(_INTEGER_PATTERN, output)
        if len(numbers) >= _COORDINATE_COUNT:
            return int(numbers[0]), int(numbers[1])

        raise ValueError("no coordinates found")

    def fallback_log(self, error: Exception) -> None:
        """Warn, the first time only, that the helper's estimate is used instead.

        Args:
            error: The failure that caused the fallback.

        Example:
            >>> provider = GnomePointerProvider()
            >>> provider.fallback_log(RuntimeError("gdbus call failed"))
        """
        if not self._warned:
            logger.warning("GNOME pointer provider unavailable, falling back to helper: %s", error)
            self._warned = True
