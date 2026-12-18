"""tx2tx: network keyboard and mouse sharing across X11 and Wayland desktops.

A server on the machine with the physical keyboard and mouse forwards input
to named clients placed around its screen. This package root holds the
version, which ``pyproject.toml`` reads as the single source of truth.

Key components:
    - __version__: the released version, in PEP 440 form.
    - BUILD_LABEL: the version plus the short git hash of the checkout, for
      logs and ``--version`` output.

Typical usage:
    from tx2tx import BUILD_LABEL
    logger.info("tx2tx server v%s", BUILD_LABEL)

Dependencies:
    Standard library only. ``git`` is used when present to label a checkout;
    without it the label ends in ``dev``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

__version__: str = "4.0.47"
__author__: str = "tx2tx contributors"

GIT_HASH_LENGTH: int = 4
GIT_TIMEOUT_SECONDS: float = 1.0
GIT_HASH_FALLBACK: str = "dev"


def _gitHash_get() -> str:
    """Read the short git hash of the checkout this package was imported from.

    Returns:
        The abbreviated commit hash, or ``dev`` when the package is not in a
        git checkout or ``git`` cannot be run.
    """
    repoPath: Path = Path(__file__).parent.parent
    try:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["git", "rev-parse", f"--short={GIT_HASH_LENGTH}", "HEAD"],
            cwd=repoPath,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return GIT_HASH_FALLBACK
    if result.returncode != 0:
        return GIT_HASH_FALLBACK
    return result.stdout.strip()


BUILD_LABEL: str = f"{__version__}.{_gitHash_get()}"
