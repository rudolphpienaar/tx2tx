"""Command line of the stand-alone server command.

Key components:
    - arguments_parse: parse ``sys.argv`` for the server.

Typical usage:
    args = arguments_parse()
    server_run(args)

Dependencies:
    Standard library ``argparse`` and the tx2tx build label. Every option
    defaults to ``None`` (or False) so the config file decides unless the
    command line speaks.
"""

from __future__ import annotations

import argparse

from tx2tx import BUILD_LABEL


def arguments_parse() -> argparse.Namespace:
    """Parse the stand-alone server command line from ``sys.argv``.

    Returns:
        The parsed options.

    Raises:
        SystemExit: On ``--help``, ``--version`` or an invalid command line.

    Example:
        >>> args = arguments_parse()  # doctest: +SKIP
    """
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        description="tx2tx server - captures and broadcasts input events"
    )
    parser.add_argument("--version", action="version", version=f"tx2tx {BUILD_LABEL}")
    _coreArgs_populate(parser)
    _waylandArgs_populate(parser)
    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="Server name for logging and identification (default: from config)",
    )
    return parser.parse_args()


def _coreArgs_populate(parser: argparse.ArgumentParser) -> None:
    """Populate backend-agnostic core server arguments.

    Args:
        parser: Target argument parser.
    """
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to config file (default: search standard locations)",
    )
    parser.add_argument(
        "--host",
        type=str,
        default=None,
        help="Host address to bind to (overrides config)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Port to listen on (overrides config)",
    )
    parser.add_argument(
        "--edge-threshold",
        type=int,
        default=None,
        dest="edge_threshold",
        help="Pixels from edge to trigger screen transition (overrides config)",
    )
    parser.add_argument(
        "--display",
        type=str,
        default=None,
        help="X11 display name (overrides config)",
    )
    parser.add_argument(
        "--backend",
        type=str,
        default=None,
        help="Input backend to use: x11, wayland, or macos (server only). Defaults to x11.",
    )


def _waylandArgs_populate(parser: argparse.ArgumentParser) -> None:
    """Populate Wayland-specific server arguments.

    Args:
        parser: Target argument parser.
    """
    parser.add_argument(
        "--wayland-helper",
        type=str,
        default=None,
        help="Wayland helper command for privileged input operations.",
    )
    parser.add_argument(
        "--wayland-screen-width",
        type=int,
        default=None,
        help="Wayland screen width override (pixels).",
    )
    parser.add_argument(
        "--wayland-screen-height",
        type=int,
        default=None,
        help="Wayland screen height override (pixels).",
    )
    parser.add_argument(
        "--wayland-calibrate",
        action="store_true",
        help="Wayland: warp cursor to center on startup to sync helper state.",
    )
    parser.add_argument(
        "--wayland-pointer-provider",
        type=str,
        choices=["helper", "gnome", "gnome_bridge"],
        default=None,
        help="Wayland pointer coordinate provider (default: helper).",
    )
    parser.add_argument(
        "--wayland-gnome-bridge-socket",
        type=str,
        default=None,
        help="Unix socket path for GNOME truth bridge provider.",
    )
