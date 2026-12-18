"""Wayland backend for tx2tx: input capture and injection through a privileged helper.

A Wayland compositor gives an ordinary client no way to read global input,
warp the pointer or inject events. This package does all three below the
compositor, with a small privileged helper process that reads evdev devices
and writes to uinput, and an unprivileged client that drives it.

Key components:
    - backend: the ``DisplayBackend``, ``InputCapturer`` and ``InputInjector``
      implementations tx2tx selects with ``--backend wayland``.
    - helper: client that starts the helper process and talks to it.
    - helper_daemon: the privileged helper, installed as
      ``tx2tx-wayland-helper``.
    - protocol: the JSON exchanged between the two.
    - device_components: device discovery, grab counting and the event queue
      used by the helper.
    - keysym_mapping: evdev key code to X11 keysym.
    - gnome_pointer, gnome_truth_bridge: optional pointer position sources
      on GNOME.
    - keyboard_probe: diagnostic that prints the keys the helper captures.

Typical usage:
    from tx2tx.wayland.backend import WaylandDisplayBackend, WaylandInputCapturer

    display = WaylandDisplayBackend(
        helperCommand="sudo tx2tx-wayland-helper", screenWidth=1920, screenHeight=1080
    )
    capturer = WaylandInputCapturer(displayBackend=display)

Dependencies:
    Linux. The helper needs python-evdev (the ``wayland`` extra), read access
    to ``/dev/input`` and write access to ``/dev/uinput``; the client side
    needs neither and imports without evdev.
"""
