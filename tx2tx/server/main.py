"""Server entry points.

``server_run`` is what the ``tx2tx`` command calls for server mode; ``main``
is the stand-alone server command with its own argument parser.

Key components:
    - server_run: build a session and run the loop until stopped.
    - main: parse the server command line, run, and exit.

Typical usage:
    from tx2tx.server.main import server_run

    server_run(args)

Dependencies:
    The server's ``bootstrap``, ``cli``, ``loop`` and ``session`` modules.
"""

from __future__ import annotations

import argparse
import logging
import sys
from typing import NoReturn

from tx2tx.server.bootstrap import session_build
from tx2tx.server.cli import arguments_parse
from tx2tx.server.loop import loopTick_process
from tx2tx.server.session import ServerSession

logger: logging.Logger = logging.getLogger(__name__)

EXIT_SUCCESS: int = 0
EXIT_FAILURE: int = 1


def server_run(args: argparse.Namespace) -> None:
    """Run a server until its network listener is stopped.

    Args:
        args: Parsed command line of the ``tx2tx`` command or of the
            stand-alone server command.

    Raises:
        SystemExit: If start-up fails; see ``session_build``.
        Exception: Any error from the loop, after it has been logged. The
            listener and the display connection are closed either way.

    Example:
        >>> server_run(args)  # doctest: +SKIP
    """
    session: ServerSession = session_build(args)
    try:
        session.network.server_start()
        logger.info("Server running. Press Ctrl+C to stop.")
        while session.network.isRunning:
            loopTick_process(session)
    except Exception as error:
        logger.error("Server error: %s", error, exc_info=True)
        raise
    finally:
        session.network.server_stop()
        session.displayManager.connection_close()


def main() -> NoReturn:
    """Run the stand-alone server command and exit.

    Example:
        >>> main()  # doctest: +SKIP
    """
    args: argparse.Namespace = arguments_parse()
    try:
        server_run(args)
    except KeyboardInterrupt:
        print("\nShutting down...")
        sys.exit(EXIT_SUCCESS)
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(EXIT_FAILURE)
    sys.exit(EXIT_SUCCESS)


if __name__ == "__main__":
    main()
