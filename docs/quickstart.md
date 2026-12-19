# tx2tx Quick Start Guide

tx2tx shares one keyboard and mouse between machines. The server runs where the keyboard and mouse are; a client runs on every other machine.

## What Works

- Server on X11, Wayland (through a helper) or macOS; client on X11 or Wayland.
- Several named clients, each placed west, east, north or south of the server.
- Pointer motion, buttons, wheel and keyboard, forwarded to the client that has control.
- Switching by screen edge or by the prefix hotkey; return by pushing back through the edge.
- Panic key, and automatic return to the server when a client is lost.
- Client reconnection.

## What Does Not

- Diagonal placements (`northeast` and the like): a client given one is logged and skipped.
- A Mac cannot be a client.
- Clipboard, drag-and-drop and file transfer are not shared.
- The connection is plain TCP: use it on a network you trust.

See `docs/limitations.adoc` for the full list.

## Install

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .              # X11 server or client
pip install -e ".[wayland]"   # Wayland backend
pip install -e ".[macos]"     # macOS server
```

## Run

### Server

```bash
tx2tx                      # X11
tx2tx --backend macos      # macOS
```

On macOS, first allow your terminal under System Settings > Privacy & Security > Accessibility. tx2tx says so and stops if it is not allowed.

Wayland:

```bash
sudo --preserve-env=PATH,WAYLAND_DISPLAY,XDG_RUNTIME_DIR,DBUS_SESSION_BUS_ADDRESS,DISPLAY \
  tx2tx \
  --backend wayland \
  --wayland-calibrate \
  --wayland-helper "tx2tx-wayland-helper"
```

### Client

```bash
tx2tx --server <server-ip>:24800 --name <client-name>
```

The name must be one listed under `clients:` in the server's `config.yml`.

## Use

- Hold the pointer against the edge a client sits beyond; after a moment it appears on the client.
- Push back through the edge of the client's screen that faces the server to return.
- `Ctrl+/` then `1`, `2` or `0` jumps west, east or back to the server.
- `F12` returns control to the server at once.

## Configuration

Edit `config.yml`:

```yaml
server:
  host: "0.0.0.0"
  port: 24800
  edge_threshold: 1        # pixels in from each side that count as the edge
  poll_interval_ms: 20
  panic_key: "F12"
  max_clients: 2

clients:
  - name: "tabmux"
    position: "west"
  - name: "penguin"
    position: "east"

client:
  server_address: "localhost:24800"
  reconnect:
    enabled: true
    max_attempts: 5
    delay_seconds: 2

backend:
  name: "x11"  # or "wayland", or "macos" for a server
```

## Troubleshooting

- **`Address already in use`**: another server holds the port. Stop it, or start with `--port 25000` and give clients the same port.
- **`macOS refused to create an event tap`**: the terminal is not allowed under Accessibility. Allow it and restart the terminal.
- **Client stops with `Input injection not available for selected backend`**: the client's X server cannot inject input. Use one with the XTEST extension (`xdpyinfo | grep XTEST`).
- **Wayland helper permission errors**: the helper needs `/dev/input/*` and `/dev/uinput`. Run it with enough privilege or add udev rules.
- **Client cannot connect**: check the address and port, that both machines are on the same network, and that the server is listening on an address the client can reach (`host: "0.0.0.0"`).
- **Nothing happens at the edge**: the client's name must match a `clients:` entry, and the client must be connected. The server log shows each client as it connects.
- **Stuck on a client**: press `F12`, or stop the server.

## Related Docs

- `README.md`
- `docs/testing.md`
- `docs/limitations.adoc`
- `docs/architecture.adoc`
