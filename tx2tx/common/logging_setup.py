"""Logging configuration for a tx2tx process, server or client.

Installs the root logging handlers and stamps the tx2tx build label into
every log line, next to the timestamp.

Key components:
    - logging_setup: configure root logging for a tx2tx process, server or client.

Typical usage:
    logging_setup("INFO", "%(asctime)s %(name)s %(message)s", None)

Dependencies:
    Standard library ``logging`` and the tx2tx build label. The level is a
    ``logging`` level name such as ``"DEBUG"``; case is ignored.
"""

from __future__ import annotations

import logging

from tx2tx import BUILD_LABEL

TIMESTAMP_FIELD: str = "%(asctime)s"


def logging_setup(level: str, logFormat: str, logFile: str | None) -> None:
    """Configure root logging handlers and format for the process.

    Logs always go to standard error; a file handler is added when a log file
    is named. The build label is inserted after the timestamp field of the
    format, so a format without ``%(asctime)s`` is used unchanged.

    Args:
        level: Log level name, such as ``"INFO"``. Case is ignored.
        logFormat: ``logging`` format string from the config.
        logFile: Path of a file to log to as well, or ``None`` for none.

    Raises:
        AttributeError: If ``level`` is not a ``logging`` level name.

    Example:
        >>> logging_setup("INFO", "%(asctime)s %(message)s", None)  # doctest: +SKIP
    """
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if logFile:
        handlers.append(logging.FileHandler(logFile))

    enhancedFormat: str = logFormat.replace(TIMESTAMP_FIELD, f"{TIMESTAMP_FIELD} [v{BUILD_LABEL}]")
    logging.basicConfig(
        level=getattr(logging, level.upper()),
        format=enhancedFormat,
        handlers=handlers,
    )
