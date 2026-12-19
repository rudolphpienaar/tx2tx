# tx2tx tests

```
tests/
├── conftest.py        # shared fixtures
├── config_multi.yml   # multi-client configuration fixture
└── unit/              # unit tests, one module per source module
```

Run them with `make test`, or `pytest tests/unit/test_protocol.py` for one module.

Tests for a backend whose library is absent are skipped: the Wayland helper tests import `evdev`,
which builds only on Linux, and the macOS backend tests import `Quartz`, which exists only on
macOS. The macOS tests fake the Quartz calls and need no Accessibility permission.
