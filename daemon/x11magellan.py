"""X11 "Magellan" protocol server (legacy 3Dconnexion X11 driver protocol).

Faithful re-implementation of spacenavd's proto_x11.c so that native X11
applications using the old 3Dconnexion SDK (xdrvlib.c / MagellanInit) --
e.g. BricsCAD -- receive 6-axis motion and button events from our daemon.

Protocol summary (as implemented by spacenavd and the original 3DxWare
driver, replicated here exactly):

* The driver creates a small unmapped InputOutput window ("Magellan
  Window", class "magellan"/"magellan_win") on the default screen and
  stores its window id in the property `CommandEvent` (type
  "MagellanCmdType", format 32) on every screen's root window (and, for
  good measure, on the command window itself -- the original 3DxWare
  driver did that too and some clients double-check it).

* A client registers by sending a ClientMessage (format 16, message_type
  "CommandEvent") to the driver window with:
      data.s[0] = (client_window >> 16) & 0xffff   (high word)
      data.s[1] = client_window & 0xffff           (low word)
      data.s[2] = 27695                            (CMD_APP_WINDOW)
  Registering a root window id is ignored (the free SDK sets the root
  window on exit instead of a real unregister).

* A client sets the (global!) sensitivity with:
      data.s[0..1] = the 4 bytes of a native-endian C float
      data.s[2]    = 27696                         (CMD_APP_SENS)

* Motion: ClientMessage to each client window, message_type
  "MotionEvent", format 16:
      data.s[0] = data.s[1] = 0
      data.s[2..7] = tx, ty, tz, rx, ry, rz  (each: (short)(value * sens))
      data.s[8]    = period (ms since previous motion event)

* Buttons: ClientMessage, message_type "ButtonPressEvent" or
  "ButtonReleaseEvent", format 16, data.s[2] = button number.

* A BadWindow error from sending to a client window means the client is
  gone: it is dropped from the list (spacenavd behaviour; no
  StructureNotify tracking).

All Xlib calls happen on the asyncio event loop thread only.
"""

import asyncio
import logging
import os
import struct

from Xlib import X, display as xdisplay, error as xerror
from Xlib.protocol import event as xevent

log = logging.getLogger(__name__)

# enum cmd_msg (proto_x11.c)
CMD_APP_WINDOW = 27695
CMD_APP_SENS = 27696

_BADWINDOW_CODE = 3  # X protocol BadWindow error code


def _open_display(name=None):
    """Open an X display: explicit name, then $DISPLAY, then probe."""
    candidates = []
    if name:
        candidates.append(name)
    else:
        env = os.environ.get("DISPLAY")
        if env:
            candidates.append(env)
        candidates += [":0", ":1"]
    # like proto_x11.c: make sure XAUTHORITY is set when started from init
    if not os.environ.get("XAUTHORITY"):
        home = os.path.expanduser("~")
        xauth = os.path.join(home, ".Xauthority")
        if os.path.exists(xauth):
            os.environ["XAUTHORITY"] = xauth
    last_err = None
    for cand in candidates:
        try:
            dpy = xdisplay.Display(cand)
            return dpy, cand
        except (xerror.DisplayError, xerror.DisplayConnectionError) as e:
            last_err = e
    raise xerror.DisplayConnectionError(
        "no X display reachable (tried %s): %s" % (candidates, last_err))


def _shorts(ev):
    """Return the 10 unsigned shorts of a format-16 ClientMessage."""
    fmt, data = ev.data
    if fmt != 16:
        return None
    if isinstance(data, (bytes, bytearray)):
        return struct.unpack("=10H", bytes(data[:20]).ljust(20, b"\0"))
    return list(data)[:10]


def _s16(v):
    """Unsigned 16-bit -> signed short (two's complement)."""
    v &= 0xFFFF
    return v - 0x10000 if v >= 0x8000 else v


class X11Magellan:
    """Legacy X11 Magellan protocol server, driven by an asyncio loop.

    Usage:
        mag = X11Magellan()                # or X11Magellan(display=":1")
        mag.on_client_change = lambda n: ...
        mag.start(loop)
        mag.send_motion(tx, ty, tz, rx, ry, rz, period_ms)
        mag.send_button(index, pressed)
        mag.stop()
    """

    def __init__(self, display=None):
        self._display_name = display
        self._dpy = None
        self._loop = None
        self._win = None            # our command window (Xlib Window object)
        self._fd = None
        self._clients = []          # list of client window ids (ints)
        self._root_ids = set()
        self._sens = 1.0            # global, like spacenavd's x11_sens
        self._atoms = {}
        self.on_client_change = None  # callback: fn(count)

    # ------------------------------------------------------------------ API

    @property
    def clients(self):
        """Number of registered X11 clients."""
        return len(self._clients)

    @property
    def running(self):
        return self._dpy is not None

    def start(self, loop=None):
        """Connect to X, create the Magellan window, publish properties and
        start listening for client registrations on *loop*."""
        if self._dpy:
            return
        self._loop = loop or asyncio.get_event_loop()

        dpy, name = _open_display(self._display_name)
        self._dpy = dpy
        log.info("x11magellan: connected to X display %s", name)

        dpy.set_error_handler(self._on_x_error)

        # Intern the protocol atoms.
        for a in ("MotionEvent", "ButtonPressEvent", "ButtonReleaseEvent",
                  "DeviceDisconnectEvent", "CommandEvent", "MagellanCmdType",
                  "WM_DELETE_WINDOW"):
            self._atoms[a] = dpy.intern_atom(a)

        screen = dpy.screen(dpy.get_default_screen())
        root = screen.root

        # Dummy unmapped 10x10 InputOutput window (proto_x11.c init_x11).
        win = root.create_window(
            0, 0, 10, 10, 0,
            screen.root_depth,
            X.InputOutput,
            X.CopyFromParent,
            background_pixel=screen.black_pixel,
            border_pixel=screen.black_pixel,
            colormap=screen.default_colormap.id,
        )
        win.set_wm_protocols([self._atoms["WM_DELETE_WINDOW"]])
        win.set_wm_name("Magellan Window")
        win.set_wm_class("magellan", "magellan_win")
        self._win = win

        # Publish the CommandEvent property on every root window (and on the
        # command window itself), pointing at our command window.
        self._root_ids = set()
        for i in range(dpy.screen_count()):
            scr_root = dpy.screen(i).root
            self._root_ids.add(scr_root.id)
            scr_root.change_property(
                self._atoms["CommandEvent"], self._atoms["MagellanCmdType"],
                32, [win.id], X.PropModeReplace)
        win.change_property(
            self._atoms["CommandEvent"], self._atoms["MagellanCmdType"],
            32, [win.id], X.PropModeReplace)
        dpy.flush()

        self._fd = dpy.fileno()
        self._loop.add_reader(self._fd, self._process_xevents)

    def stop(self):
        """Remove properties, destroy the window, close the connection."""
        dpy = self._dpy
        if not dpy:
            return
        if self._fd is not None and self._loop is not None:
            self._loop.remove_reader(self._fd)
            self._fd = None
        try:
            for i in range(dpy.screen_count()):
                dpy.screen(i).root.delete_property(self._atoms["CommandEvent"])
            if self._win:
                self._win.destroy()
            # full round-trip: make sure the server processed the deletes
            # before we close the connection (flush alone can race)
            dpy.sync()
            dpy.close()
        except (xerror.ConnectionClosedError, OSError):
            pass
        except Exception:
            log.exception("x11magellan: error during X shutdown")
        self._dpy = None
        self._win = None
        if self._clients:
            self._clients = []
            self._notify_clients()

    def send_motion(self, tx, ty, tz, rx, ry, rz, period_ms):
        """Send a MotionEvent ClientMessage to every registered client.

        Axis order on the wire: data.s[2..7] = tx, ty, tz, rx, ry, rz
        (values multiplied by the client-set sensitivity, truncated to
        short like C's (short)(float) cast); data.s[8] = period in ms.
        """
        if not self._dpy or not self._clients:
            return
        vals = []
        for v in (tx, ty, tz, rx, ry, rz):
            s = int(float(v) * self._sens)       # C truncation toward zero
            s = max(-32768, min(32767, s))
            vals.append(s & 0xFFFF)
        data = [0, 0] + vals + [int(period_ms) & 0xFFFF, 0]
        self._send_to_clients(self._atoms["MotionEvent"], data)

    def send_button(self, index, pressed):
        """Send a ButtonPress/ButtonReleaseEvent (data.s[2] = button number)."""
        if not self._dpy or not self._clients:
            return
        mtype = self._atoms["ButtonPressEvent" if pressed
                            else "ButtonReleaseEvent"]
        data = [0, 0, int(index) & 0xFFFF, 0, 0, 0, 0, 0, 0, 0]
        self._send_to_clients(mtype, data)

    # ------------------------------------------------------------ internals

    def _send_to_clients(self, message_type, shorts10):
        dpy = self._dpy
        for wid in list(self._clients):
            ev = xevent.ClientMessage(
                window=wid,
                client_type=message_type,
                data=(16, shorts10),
            )
            try:
                dpy.send_event(wid, ev, event_mask=0, propagate=False)
            except (xerror.ConnectionClosedError, OSError):
                self._connection_lost()
                return
        try:
            dpy.flush()
        except (xerror.ConnectionClosedError, OSError):
            self._connection_lost()

    def _process_xevents(self):
        """add_reader callback: drain pending X events / errors."""
        dpy = self._dpy
        if not dpy:
            return
        try:
            while dpy.pending_events():
                ev = dpy.next_event()
                self._handle_xevent(ev)
        except (xerror.ConnectionClosedError, OSError):
            self._connection_lost()

    def _handle_xevent(self, ev):
        if ev.type != X.ClientMessage:
            return
        if ev.client_type != self._atoms["CommandEvent"]:
            return
        s = _shorts(ev)
        if not s:
            return
        cmd = _s16(s[2])
        if cmd == CMD_APP_WINDOW:
            win_id = ((s[0] & 0xFFFF) << 16) | (s[1] & 0xFFFF)
            self._set_client_window(win_id)
        elif cmd == CMD_APP_SENS:
            # first 4 bytes of data.s reinterpreted as a native C float
            try:
                sens = struct.unpack("=f", struct.pack("=2H", s[0], s[1]))[0]
            except struct.error:
                return
            if sens == sens and 0.0 <= sens < 1000.0:  # NaN / sanity guard
                self._sens = sens
                log.info("x11magellan: client sensitivity set to %g", sens)

    def _set_client_window(self, win_id):
        # ignore root windows (free SDK "unregister" convention)
        if win_id in self._root_ids or win_id == 0:
            return
        if win_id in self._clients:
            return
        self._clients.append(win_id)
        log.info("x11magellan: new X11 client window 0x%x (%d total)",
                 win_id, len(self._clients))
        self._notify_clients()

    def _remove_client_window(self, win_id):
        if win_id in self._clients:
            self._clients.remove(win_id)
            log.info("x11magellan: dropped X11 client window 0x%x (%d left)",
                     win_id, len(self._clients))
            self._notify_clients()

    def _notify_clients(self):
        cb = self.on_client_change
        if cb:
            try:
                cb(len(self._clients))
            except Exception:
                log.exception("x11magellan: on_client_change callback failed")

    def _on_x_error(self, err, request):
        """Async X error handler: BadWindow on send -> drop that client."""
        code = getattr(err, "code", None)
        rid = getattr(err, "resource_id", None)
        rid = getattr(rid, "id", rid)  # may be an Xlib Resource object
        if code == _BADWINDOW_CODE and rid is not None:
            self._remove_client_window(int(rid))
        else:
            log.warning("x11magellan: X error %s", err)

    def _connection_lost(self):
        log.error("x11magellan: lost connection to the X server")
        if self._fd is not None and self._loop is not None:
            try:
                self._loop.remove_reader(self._fd)
            except Exception:
                pass
            self._fd = None
        self._dpy = None
        self._win = None
        if self._clients:
            self._clients = []
            self._notify_clients()


# --------------------------------------------------------------------- demo

def _demo(display=None):
    """Standalone demo server: deterministic sine-ish motion + buttons.

    Motion pattern (before sensitivity): with k = counter % 50,
        tx=k, ty=-k, tz=2k, rx=-2k, ry=3k, rz=-3k, period=16
    Buttons: every 50 motion frames, press+release button (counter//50) % 3.
    """
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    mag = X11Magellan(display=display)
    mag.on_client_change = lambda n: log.info("demo: client count = %d", n)
    mag.start(loop)
    print("DEMO-READY win=0x%x display_fd=%d" % (mag._win.id, mag._fd),
          flush=True)

    async def pump():
        k = 0
        pending_release = None
        while True:
            i = k % 50
            mag.send_motion(i, -i, 2 * i, -2 * i, 3 * i, -3 * i, 16)
            if pending_release is not None:
                mag.send_button(pending_release, False)
                pending_release = None
            if i == 49:
                bnum = (k // 50) % 3
                mag.send_button(bnum, True)
                pending_release = bnum
            k += 1
            await asyncio.sleep(0.016)

    import signal
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, loop.stop)

    task = loop.create_task(pump())
    try:
        loop.run_forever()
    except KeyboardInterrupt:
        pass
    finally:
        task.cancel()
        mag.stop()
        loop.close()


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="X11 Magellan protocol server")
    p.add_argument("--demo", action="store_true",
                   help="run a demo server emitting test motion/buttons")
    p.add_argument("--display", default=None, help="X display (e.g. :1)")
    args = p.parse_args()
    if args.demo:
        _demo(args.display)
    else:
        p.error("only --demo mode is available standalone")
