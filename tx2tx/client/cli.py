"""Client command line and server-address parsing.

Defines the flags of the stand-alone client entry point and the parser for
the ``host:port`` string that names the server to connect to.

Key components:
    - ServerAddress: a parsed ``host:port`` pair.
    - arguments_parse: parse the stand-alone client command line.
    - serverAddress_parse: split and validate a ``host:port`` string.

Typical usage:
    args = arguments_parse()
    address = serverAddress_parse("192.168.1.100:24800")

Dependencies:
    Standard library and the tx2tx build label. Addresses are ``host:port``
    with a decimal port; the host part is not validated.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from tx2tx import BUILD_LABEL

ADDRESS_SEPARATOR: str = ":"


@dataclass(frozen=True)
class ServerAddress:
    """A server endpoint parsed from a ``host:port`` string.

    Attributes:
        host: Host name or IP address, as written.
        port: TCP port number.

    Example:
        >>> ServerAddress(host="localhost", port=24800)
        ServerAddress(host='localhost', port=24800)
    """

    host: str
    port: int


def arguments_parse() -> argparse.Namespace:
    """Parse the stand-alone client command line from ``sys.argv``.

    Returns:
        Namespace with ``config``, ``server``, ``display``, ``backend``,
        ``wayland_helper``, ``wayland_start_x``, ``wayland_start_y``, ``name``
        and ``software_cursor``.

    Example:
        >>> args = arguments_parse()  # doctest: +SKIP
        >>> args.software_cursor  # doctest: +SKIP
        False
    """
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        description="tx2tx client - receives and injects input events"
    )

    parser.add_argument("--version", action="version", version=f"tx2tx {BUILD_LABEL}")
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to config file (default: search standard locations)",
    )
    parser.add_argument(
        "--server",
        type=str,
        default=None,
        help="Server address to connect to (overrides config, e.g., 192.168.1.100:24800)",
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
        help="Input backend to use (e.g., x11, wayland). Defaults to x11.",
    )
    parser.add_argument(
        "--wayland-helper",
        type=str,
        default=None,
        help="Wayland helper command for privileged input operations.",
    )
    parser.add_argument(
        "--wayland-start-x",
        type=int,
        default=None,
        help="Wayland initial cursor X override (pixels).",
    )
    parser.add_argument(
        "--wayland-start-y",
        type=int,
        default=None,
        help="Wayland initial cursor Y override (pixels).",
    )
    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="Client name for logging and identification (e.g., 'phomux')",
    )
    parser.add_argument(
        "--software-cursor",
        action="store_true",
        help="Enable software rendered cursor (useful if hardware cursor is invisible)",
    )

    return parser.parse_args()


def serverAddress_parse(server: str) -> ServerAddress:
    """Split a ``host:port`` string into host and port.

    The split is on the last colon, so everything before it is the host.

    Args:
        server: Server endpoint as ``host:port``.

    Returns:
        The host as written and the port as an integer.

    Raises:
        ValueError: If there is no colon, or the port is not an integer.

    Example:
        >>> serverAddress_parse("192.168.1.100:24800")
        ServerAddress(host='192.168.1.100', port=24800)
        >>> serverAddress_parse("localhost")
        Traceback (most recent call last):
            ...
        ValueError: Server address must be in format host:port
    """
    if ADDRESS_SEPARATOR not in server:
        raise ValueError("Server address must be in format host:port")

    host: str
    portText: str
    host, portText = server.rsplit(ADDRESS_SEPARATOR, 1)
    try:
        port: int = int(portText)
    except ValueError as exc:
        raise ValueError(f"Invalid port number: {portText}") from exc

    return ServerAddress(host=host, port=port)
