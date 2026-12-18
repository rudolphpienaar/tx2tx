"""Run tx2tx with ``python -m tx2tx``.

Key components:
    - main: the command-line entry point, imported from ``tx2tx.cli``.

Typical usage:
    python -m tx2tx                         # server
    python -m tx2tx --server HOST:PORT      # client

Dependencies:
    tx2tx.cli, which parses the command line and exits the process.
"""

from __future__ import annotations

import sys

from tx2tx.cli import main

if __name__ == "__main__":
    sys.exit(main())
