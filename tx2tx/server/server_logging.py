"""Server logging configuration helpers.

This module owns runtime logging setup for the server process, including
version-tagged formatting and optional file handler wiring.
"""

from __future__ import annotations

import logging

from tx2tx import BUILD_LABEL

__all__ = [
    "logFormatWithVersion_get",
    "logging_setup",
]


def logging_setup(level: str, logFormat: str, logFile: str | None) -> None:
    """Configure logging handlers and version-tagged format string.

    Args:
        level:
            Effective log level token (for example `INFO` or `DEBUG`).
        logFormat:
            Base formatter string.
        logFile:
            Optional log file path.
    """
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if logFile:
        handlers.append(logging.FileHandler(logFile))

    enhancedFormat: str = logFormatWithVersion_get(logFormat)
    logging.basicConfig(
        level=getattr(logging, level.upper()),
        format=enhancedFormat,
        handlers=handlers,
    )


def logFormatWithVersion_get(logFormat: str) -> str:
    """Inject runtime version tag into timestamped log format.

    Args:
        logFormat:
            Base formatter string.

    Returns:
        Formatter string with embedded version token.
    """
    return logFormat.replace("%(asctime)s", f"%(asctime)s [v{BUILD_LABEL}]")
