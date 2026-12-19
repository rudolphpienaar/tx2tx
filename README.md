# tx2tx

tx2tx shares one keyboard and mouse across several machines on a network, in the manner of Synergy or Barrier. A server runs on the machine the keyboard and mouse are attached to; a client runs on each other machine and replays what the server sends. Push the pointer off an edge of the server's screen and it carries on onto the neighbouring machine.

It exists for display stacks where the usual tools fail: termux-x11 on Android, Wayland sessions, Crostini and other containers, and mixtures of these with macOS.

## What It Does

- Shares the server's keyboard and mouse with named clients placed `west`, `east`, `north` or `south` of it.
- Runs the server on X11, on Wayland (through a privileged helper) or on macOS; runs clients on X11 or Wayland.
- Switches by pushing the pointer through a screen edge, or by a prefix hotkey (`Ctrl+/` then a target key).
- Drives the remote pointer by the mouse's motion, so one pixel of mouse travel is one pixel on the client whatever the two screens' resolutions are.
- Recovers by itself: a lost client, a failed send or the panic key returns control to the server's own desktop.

## Backends

| Backend | Server | Client | How |
|---|---|---|---|
| `x11` | yes | yes | `python-xlib`; pointer and keyboard grabs for capture, XTest for injection |
| `wayland` | yes | yes | a privileged helper process: `evdev` for capture, `uinput` for injection |
| `macos` | yes | no | a Quartz event tap for capture; there is no injection |

Notes on each:

- **X11** covers termux-x11, Crostini and ordinary X sessions. The client needs the XTEST extension.
- **Wayland** needs the helper to have access to `/dev/input/*` and `/dev/uinput`, typically through `sudo` or udev rules. Server and helper must be the same tx2tx version.
- **macOS** needs the program that runs tx2tx (your terminal) to be allowed under System Settings > Privacy & Security > Accessibility. Command is sent as Super and Option as Alt; keys are mapped by position for a US ANSI keyboard. The server's screen is the main display.

## Install

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .              # X11 server or client; on a Mac, the macOS server
pip install -e ".[wayland]"   # adds evdev, for the Wayland backend
```

On a Mac the plain install also brings in pyobjc's Quartz bindings, which the macOS backend needs.

## Quick Start

The server is the machine with the keyboard and mouse. Each client's `--name` must match a name under `clients:` in the server's `config.yml`, which is what gives it a position.

### macOS server, X11 clients

```bash
# On the Mac
tx2tx --backend macos

# On each client (termux-x11, or any X11 session with XTEST)
tx2tx --server <server-ip>:24800 --name <client-name>
```

### X11 server, X11 client

```bash
tx2tx                                                   # server
tx2tx --server <server-ip>:24800 --name <client-name>   # client
```

### Wayland server, X11 client

```bash
sudo --preserve-env=PATH,WAYLAND_DISPLAY,XDG_RUNTIME_DIR,DBUS_SESSION_BUS_ADDRESS,DISPLAY \
  tx2tx \
  --backend wayland \
  --wayland-pointer-provider helper \
  --wayland-calibrate \
  --wayland-helper "tx2tx-wayland-helper"

tx2tx --server <server-ip>:24800 --name <client-name>   # client
```

- `--wayland-pointer-provider gnome` asks GNOME Shell for the pointer position, if the helper's own estimate drifts.
- `--wayland-pointer-provider gnome_bridge` reads it from the extension in `gnome_extension/tx2tx-truth-bridge/`, with `--wayland-gnome-bridge-socket /tmp/tx2tx-gnome-truth.sock`.

## Using It

- **Go to a client:** hold the pointer against the edge the client sits beyond. It must stay there briefly, so brushing the edge does nothing.
- **Come back:** push the pointer back through the edge of the client's screen that faces the server. A short, deliberate push is needed; the other three edges are walls.
- **Jump without the mouse:** `Ctrl+/` then `1` (west), `2` (east) or `0` (back to the server).
- **If anything sticks:** the panic key, `F12` by default, returns control to the server at once. On an Apple keyboard the top row sends media keys unless Fn is held, so press `Fn+F12`, or set `server.panic_key` to another key. Stopping the server always releases the keyboard and mouse, and so does the client disconnecting.

While a client has control, the server's own pointer is hidden and held at the centre of its screen.

## Configuration

`config.yml` holds the defaults; command-line flags override it. The parts most often changed:

- `clients`: each client's name and position.
- `server.edge_threshold`: how many pixels in from each side of the screen count as its edge. `1` is the outermost row or column.
- `server.jump_hotkey`: the prefix and the target keys.
- `server.panic_key`: the key that returns control to the server.
- `backend.name`: `x11`, `wayland` or, for a server, `macos`; `backend.wayland` holds the helper settings.
- `client.server_address`, `client.display`: where a client connects and which X display it injects into.

`server.velocity_threshold`, found in older files, is accepted and ignored: a crossing is decided by how long the pointer stays at the edge, not by its speed.

Run `tx2tx --help` for the flags. `--server HOST:PORT` selects client mode; without it tx2tx runs as a server.

## Project Structure

```
tx2tx/
├── config.yml             # Default configuration
├── docs/                  # Architecture, quick start, testing, limitations
├── gnome_extension/       # GNOME Shell extension for the gnome_bridge provider
├── tests/                 # Unit tests
└── tx2tx/
    ├── server/            # Session, polling loop, transitions, hotkeys, network
    ├── client/            # Receive loop, message dispatch, network
    ├── protocol/          # Message definitions and serialization
    ├── common/            # Config, shared types, settings, logging
    ├── input/             # Backend protocols, factory, pointer tracker
    ├── x11/               # X11 backend
    ├── wayland/           # Wayland backend and its helper daemon
    └── macos/             # macOS server backend
```

## Documentation

- `docs/quickstart.md`: install, run, configure, troubleshoot.
- `docs/testing.md`: checking a server and client by hand.
- `docs/overview.adoc`, `docs/problem.adoc`: what tx2tx is for.
- `docs/architecture.adoc`: the server and client designs, with a document for each.
- `docs/limitations.adoc`: what does not work, or works only in part.
- `docs/devstart.adoc`, `CONTRIBUTING.md`: working on the code.

## License

MIT
