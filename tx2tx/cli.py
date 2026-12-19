"""Unified ``tx2tx`` command line: one command for server and client.

The command runs as a server unless a client flag is given (``--server``,
``--client`` or ``--software-cursor``), in which case it connects to a server
as a client. The server and client packages are imported only once the mode
is known, so that neither mode pays for the other's dependencies.

Key components:
    - arguments_parse: define and parse the command line.
    - logLevelOverride_get: pick the log level asked for by flag, if any.
    - clientMode_checkIsEnabled: decide between client and server mode.
    - clientMode_run: run as a client.
    - serverMode_run: run as a server.
    - main: entry point of the ``tx2tx`` console script.

Typical usage:
    tx2tx                              # server
    tx2tx --server 192.168.1.100:24800 # client

Dependencies:
    tx2tx.client.runtime and tx2tx.server.main, each imported on demand.
    Exit status is 0 on a normal stop or Ctrl+C and 1 on an error.
"""

from __future__ import annotations

import argparse
import sys
from typing import NoReturn

from tx2tx import BUILD_LABEL

EXIT_SUCCESS: int = 0
EXIT_FAILURE: int = 1
# Most restrictive first: when several level flags are given, the quietest wins.
LOG_LEVEL_PRECEDENCE: tuple[str, ...] = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")


def arguments_parse() -> argparse.Namespace:
    """Define the ``tx2tx`` command line and parse ``sys.argv``.

    Returns:
        Namespace with one attribute per flag, named after the flag with
        dashes replaced by underscores.

    Example:
        >>> sys.argv = ["tx2tx", "--server", "desk:24800", "--info"]
        >>> args = arguments_parse()
        >>> args.server, args.info, args.debug
        ('desk:24800', True, False)
    """
    parser = argparse.ArgumentParser(
        prog="tx2tx",
        description="Share mouse/keyboard across networked X11, Wayland and macOS machines",
    )

    parser.add_argument("--version", action="version", version=f"tx2tx {BUILD_LABEL}")

    # Mode selection: --server means client mode (connect to server)
    # No --server means run as server
    parser.add_argument(
        "--server",
        type=str,
        metavar="HOST:PORT",
        default=None,
        help="Connect to server at HOST:PORT (client mode). If omitted, run as server.",
    )

    # Common options
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to config file (default: search standard locations)",
    )

    parser.add_argument(
        "--display", type=str, default=None, help="X11 display name (overrides config)"
    )

    parser.add_argument(
        "--backend",
        type=str,
        default=None,
        help="Input backend to use: x11, wayland, or macos (server only). Defaults to x11.",
    )

    parser.add_argument(
        "--wayland-helper",
        type=str,
        default=None,
        help="Wayland helper command for privileged input operations.",
    )

    parser.add_argument(
        "--wayland-calibrate",
        action="store_true",
        help="Wayland: warp cursor to center on startup to sync helper state.",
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
        "--wayland-pointer-provider",
        type=str,
        choices=["helper", "gnome", "gnome_bridge"],
        default=None,
        help="Wayland pointer coordinate provider (server mode; default: helper).",
    )
    parser.add_argument(
        "--wayland-gnome-bridge-socket",
        type=str,
        default=None,
        help="Unix socket path for GNOME truth bridge provider (server mode).",
    )

    # Server-specific options
    parser.add_argument(
        "--host", type=str, default=None, help="[Server] Host address to bind to (overrides config)"
    )

    parser.add_argument(
        "--port", type=int, default=None, help="[Server] Port to listen on (overrides config)"
    )

    parser.add_argument(
        "--edge-threshold",
        type=int,
        default=None,
        dest="edge_threshold",
        help="[Server] Pixels from edge to trigger transition (overrides config)",
    )

    parser.add_argument(
        "--name", type=str, default=None, help="[Server] Server name for logging (overrides config)"
    )

    parser.add_argument(
        "--overlay",
        action="store_true",
        help="[Server] Enable fullscreen overlay window to hide cursor (Crostini workaround)",
    )

    parser.add_argument(
        "--x11native",
        action="store_true",
        help="[Server] Optimize for native X11 (disables Crostini workarounds, uses blank cursor)",
    )

    parser.add_argument(
        "--software-cursor",
        action="store_true",
        help="[Client] Enable software rendered cursor (useful if hardware cursor is invisible)",
    )

    parser.add_argument(
        "--client", type=str, default=None, help="[Client] Client name from config (e.g., 'phomux')"
    )

    parser.add_argument(
        "--die-on-disconnect",
        action="store_true",
        help="[Server] Exit server immediately if a client disconnects",
    )

    parser.add_argument(
        "--debug", action="store_true", help="Enable debug logging (overrides config)"
    )

    parser.add_argument(
        "--info", action="store_true", help="Enable info logging (overrides config)"
    )

    parser.add_argument(
        "--warning", action="store_true", help="Enable warning logging (overrides config)"
    )

    parser.add_argument(
        "--error", action="store_true", help="Enable error logging (overrides config)"
    )

    parser.add_argument(
        "--critical", action="store_true", help="Enable critical logging (overrides config)"
    )

    return parser.parse_args()


def main() -> NoReturn:
    """Run ``tx2tx`` as a client or a server and exit the process.

    Exits with status 0 when the chosen mode stops normally or is interrupted
    from the keyboard, and with status 1, after printing the error, when it
    fails.

    Example:
        >>> main()  # doctest: +SKIP
    """
    args = arguments_parse()

    logLevelOverride: str | None = logLevelOverride_get(args)

    try:
        argsWithLogLevel_apply(args, logLevelOverride)
        if clientMode_checkIsEnabled(args):
            clientMode_run(args)
        else:
            serverMode_run(args)
        sys.exit(EXIT_SUCCESS)

    except KeyboardInterrupt:
        print("\nShutting down...")
        sys.exit(EXIT_SUCCESS)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(EXIT_FAILURE)


def logLevelOverride_get(args: argparse.Namespace) -> str | None:
    """Pick the log level asked for by flag, if any.

    When several level flags are given, the most restrictive one wins, so
    that ``--debug --info`` logs at INFO.

    Args:
        args: Parsed command line, read for ``critical``, ``error``,
            ``warning``, ``info`` and ``debug``.

    Returns:
        The ``logging`` level name, or ``None`` when no level flag was given
        and the config should decide.

    Example:
        >>> flags = {"critical": False, "error": False, "warning": False}
        >>> logLevelOverride_get(argparse.Namespace(**flags, info=True, debug=True))
        'INFO'
        >>> logLevelOverride_get(argparse.Namespace(**flags, info=False, debug=False)) is None
        True
    """
    for levelName in LOG_LEVEL_PRECEDENCE:
        if getattr(args, levelName.lower()):
            return levelName
    return None


def argsWithLogLevel_apply(args: argparse.Namespace, logLevel: str | None) -> None:
    """Record the chosen log level on the namespace, for the mode to read.

    Args:
        args: Parsed command line; gains a ``log_level`` attribute when a
            level is given, and is otherwise left without one.
        logLevel: ``logging`` level name, or ``None`` to leave the config's
            level in force.

    Example:
        >>> args = argparse.Namespace()
        >>> argsWithLogLevel_apply(args, "INFO")
        >>> args.log_level
        'INFO'
    """
    if logLevel is not None:
        args.log_level = logLevel


def clientMode_checkIsEnabled(args: argparse.Namespace) -> bool:
    """Decide whether the command line asks for client mode.

    Args:
        args: Parsed command line, read for ``server``, ``client`` and
            ``software_cursor``.

    Returns:
        ``True`` if any client flag was given, ``False`` for server mode.

    Example:
        >>> flags = argparse.Namespace(server=None, client=None, software_cursor=False)
        >>> clientMode_checkIsEnabled(flags)
        False
        >>> flags.server = "desk:24800"
        >>> clientMode_checkIsEnabled(flags)
        True
    """
    return bool(args.server or args.client or args.software_cursor)


def clientMode_run(args: argparse.Namespace) -> None:
    """Run tx2tx as a client until its connection ends.

    ``--client NAME`` doubles as the client's name unless ``--name`` gives
    one.

    Args:
        args: Parsed command line; ``name`` is filled in from ``client``
            when it is empty.

    Example:
        >>> clientMode_run(arguments_parse())  # doctest: +SKIP
    """
    if args.client and not args.name:
        args.name = args.client

    from tx2tx.client.runtime import client_run

    client_run(args)


def serverMode_run(args: argparse.Namespace) -> None:
    """Run tx2tx as a server.

    Translates the overlay flags into the tri-state the server expects:
    ``--x11native`` forces the overlay off, ``--overlay`` forces it on, and
    with neither the config decides.

    Args:
        args: Parsed command line; gains an ``overlay_enabled`` attribute
            that is ``True``, ``False`` or ``None``.

    Example:
        >>> serverMode_run(arguments_parse())  # doctest: +SKIP
    """
    overlayEnabled: bool | None = True if args.overlay else None
    if args.x11native:
        overlayEnabled = False
    args.overlay_enabled = overlayEnabled
    _serverEntry_run(args)


def _serverEntry_run(args: argparse.Namespace) -> None:
    """Import the server entry point and hand it the command line.

    The only place this module touches the server package, so that client
    mode never imports it.

    Args:
        args: Parsed command line, with ``overlay_enabled`` set.
    """
    from tx2tx.server.main import server_run

    server_run(args)


if __name__ == "__main__":
    main()
