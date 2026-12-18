"""Stand-alone entry point for the tx2tx client.

Runs the client with its own, smaller command line, without going through the
unified ``tx2tx`` command.

Key components:
    - main: parse the client command line, run the client, and exit.

Typical usage:
    python -m tx2tx.client.main --server 192.168.1.100:24800

Dependencies:
    tx2tx.client.cli for the command line and tx2tx.client.runtime for the
    client itself.
"""

from __future__ import annotations

import sys
from typing import NoReturn

from tx2tx.client.cli import arguments_parse
from tx2tx.client.runtime import client_run

EXIT_SUCCESS: int = 0
EXIT_FAILURE: int = 1


def main() -> NoReturn:
    """Run the client from the command line and exit the process.

    Exits with status 0 when the client stops normally or is interrupted
    from the keyboard, and with status 1, after printing the error, when it
    fails.

    Example:
        >>> main()  # doctest: +SKIP
    """
    args = arguments_parse()
    try:
        client_run(args)
    except KeyboardInterrupt:
        print("\nShutting down...")
        sys.exit(EXIT_SUCCESS)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(EXIT_FAILURE)
    sys.exit(EXIT_SUCCESS)


if __name__ == "__main__":
    main()
