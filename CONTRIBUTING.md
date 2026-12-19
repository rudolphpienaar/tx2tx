# Contributing to tx2tx

## Style

Python in this repository follows the
[Python style guide](https://github.com/rudolphpienaar/style-guides/blob/main/python/STYLE-GUIDE.md)
from [rudolphpienaar/style-guides](https://github.com/rudolphpienaar/style-guides).
In short:

- Functions and methods are named `subject_verb` (`pointerPosition_get`), with exactly one underscore.
- Variables, parameters and fields are lowerCamelCase.
- Every parameter and return value has a type hint; no `Any`.
- Anything non-primitive a function returns is a named model, not a loose dict or tuple.
- Every module, class and function has a Google-style docstring.

The lint configuration in `pyproject.toml` (`[tool.ruff]`) and `scripts/style_check.py` are copied
from that repository and enforce the guide.

## Checks

```bash
make dev        # create .venv and install tx2tx with the dev dependencies
make lint       # ruff check, ruff format --check, scripts/style_check.py
make typecheck  # mypy
make test       # pytest: unit tests and docstring examples
```

All four pass before a change is proposed.

## Platform notes

The Wayland helper depends on `evdev`, which builds only on Linux, and the macOS backend depends
on pyobjc's `Quartz`, which exists only on macOS. The unit tests of each are skipped where its
library is absent, so a full run needs both platforms.

## Commits

Commit subjects follow [Conventional Commits](https://www.conventionalcommits.org/):
`fix(wayland): ...`, `feat(server): ...`, `refactor: ...`, `docs: ...`, `chore: ...`.
