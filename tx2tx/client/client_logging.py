"""Client logging policy.

This module centralizes client logging setup and tx2tx version injection into
log message formats.
"""

from __future__ import annotations

import logging

from tx2tx import BUILD_LABEL

__all__ = ["logging_setup"]


def logging_setup(level: str, logFormat: str, logFile: str | None) -> None:
    """Configure client logging handlers and format.

    Args:
        level:
            Log level name.
        logFormat:
            Base logging format string.
        logFile:
            Optional log-file path.
    """
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if logFile:
        handlers.append(logging.FileHandler(logFile))

    enhancedFormat: str = logFormat.replace("%(asctime)s", f"%(asctime)s [v{BUILD_LABEL}]")
    logging.basicConfig(
        level=getattr(logging, level.upper()),
        format=enhancedFormat,
        handlers=handlers,
    )
