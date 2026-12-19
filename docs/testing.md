# Testing tx2tx by Hand

The unit tests (`make test`) fake every display, so they cannot show that a pointer really crosses from one screen to another. This guide is the manual check for that, with a real server and a real client.

## What You Need

- A server machine with the keyboard and mouse: X11, Wayland or macOS.
- A client machine with an X11 session that has the XTEST extension (termux-x11, or any Linux X session), or a Wayland session with the helper.
- Both on the same network, with the server's port (24800 by default) reachable from the client.
- tx2tx installed on both. They need not be the same version: the messages between them have not changed.

Check the client's X server before starting:

```bash
echo "DISPLAY=$DISPLAY  XDG_SESSION_TYPE=$XDG_SESSION_TYPE"
xdpyinfo | grep -Ei 'XTEST|dimensions'
```

`XTEST` must be listed.

## 1. Start the Server

Give the client a name and a side in the server's `config.yml`:

```yaml
clients:
  - name: "tablet"
    position: "west"
```

Then start it with the backend for that machine:

```bash
tx2tx                      # X11
tx2tx --backend macos      # macOS; the terminal needs the Accessibility permission
```

For Wayland, see the quick start. The server logs its backend, its screen size and the clients it expects, and then waits.

## 2. Start the Client

```bash
tx2tx --server <server-ip>:24800 --name tablet
```

The client logs `Connected to server`, `Input injection ready` and `Client running`. The server logs `Client connected`.

## 3. Check Each Behaviour

Work down this list. `--debug` on the server shows every decision it makes.

| Step | Do this | Expect |
|---|---|---|
| Enter | Hold the pointer against the server's west edge | After a moment the pointer appears at the client's east edge, level with where it left. The server logs `[ENTER] tablet at (...)`. |
| Motion | Move the mouse | The client's pointer follows, one pixel for one pixel. The server's own pointer is hidden. |
| Walls | Push into the client's top, bottom and far edges | The pointer stops at each. |
| Buttons | Click, double-click, drag, right-click | Each acts on the client, where the pointer is. |
| Wheel | Scroll both ways | The client scrolls. |
| Keys | Type letters, digits, punctuation, shifted characters; use Ctrl and Alt shortcuts | Each arrives as typed. Nothing reaches the server's desktop. |
| Return | Push the pointer through the client's east edge | Control returns: the server's pointer reappears just inside its west edge. The server logs `[BOUNDARY] Returning from WEST`. |
| Hotkey | `Ctrl+/` then `1`; then `Ctrl+/` then `0` | Control jumps to the west client and back, with no pointer movement. |
| Panic key | Enter the client, press `F12` | Control returns at once. |
| Lost client | Enter the client, then stop the client | The server returns control to its own desktop by itself. |
| Reconnect | Start the client again | It connects, and entering works as before. |

For a client placed `east`, swap east and west above; the hotkey target is `2`.

## Things to Watch For

- **No held keys after a return.** Hold Shift, enter the client, release Shift there, return: the server must not think Shift is still down, and the client must not either.
- **No replay.** Type on the server while it has control, then enter the client: none of that typing should arrive on the client.
- **No drift.** Move the pointer around the client for a minute and return. Entering again should put it level with where it left, not somewhere left over from before.
- **Unaccelerated motion on Wayland servers.** The remote pointer may feel slower than the local one; see `docs/limitations.adoc`.

## Troubleshooting

- **Server will not start: port in use.** Another server is running. Stop it, or use `--port`.
- **Client cannot connect.** Check the address, that the two machines can reach each other (`ping`), and any firewall on the server.
- **Nothing happens at the edge.** The client's `--name` must match the `clients:` entry exactly, and the server must show it as connected. The pointer must stay on the edge briefly.
- **Pointer enters but does not move on the client.** The client's X server is not accepting injected motion. Under a Wayland compositor that runs X applications individually (rootless Xwayland), XTEST reaches X applications but does not move the compositor's cursor; run the client in a full X session.
- **Keys arrive wrong on the client.** Note which keys, and the keyboard layouts of both machines: keys travel by position, so each side applies its own layout.
- **Stuck on the client.** Press the panic key; failing that, stop the server, which always releases the keyboard and mouse.

## Trying It on One Machine

A server and a client on the same X display prove only that they connect and exchange messages:

```bash
tx2tx                                         # terminal 1
tx2tx --server localhost:24800 --name tablet  # terminal 2
```

The client would inject into the display the server is capturing from, so pointer behaviour means nothing in this arrangement.
