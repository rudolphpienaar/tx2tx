# tx2tx tests

```
tests/
├── conftest.py        # shared fixtures
├── config_multi.yml   # multi-client configuration fixture
└── unit/              # unit tests, one module per source module
```

Run them with `make test`, or `pytest tests/unit/test_protocol.py` for one module.

The Wayland helper tests import `evdev`, which builds only on Linux; they are skipped elsewhere.
