"""spacenavd-compatible AF_UNIX protocol server (pure Python, asyncio, stdlib only).

This module lets applications linked against libspnav (Blender, FreeCAD,
OpenSCAD, the libspnav examples...) talk to our daemon exactly as they would
talk to spacenavd.  The wire format is replicated from the reference sources in
``third_party/spacenavd/src`` (proto.h, proto_unix.c, client.c) and
``third_party/libspnav/src`` (spnav.c, proto.c, proto.h), protocol versions 0
and 1 (MAX_PROTO_VER = 1).

Socket path
===========
libspnav looks for the daemon, in this order (libspnav/src/spnav.c, spnav_open):

1. ``$SPNAV_SOCKET`` if the environment variable is set;
2. the ``socket = <path>`` line of ``/etc/spnavrc`` if present;
3. ``/var/run/spnav.sock`` (compiled-in default).

spacenavd runs as root and creates ``/var/run/spnav.sock`` with mode 0777
(``umask(0)`` around bind).  Our daemon typically runs as the desktop user and
cannot create files in ``/var/run``, so :meth:`SpnavServer.start` falls back to
``$XDG_RUNTIME_DIR/spnav.sock`` (then ``/tmp/spnav-<uid>.sock``).  For a real
deployment one of the following is needed so that unmodified clients find us:

* run the daemon with the rights to create ``/var/run/spnav.sock`` (root, or a
  systemd unit / tmpfiles.d entry that pre-creates a user-writable
  ``/run/spnav`` directory and a symlink ``/var/run/spnav.sock`` pointing at
  ``/run/user/<uid>/spnav.sock``);
* or ``sudo ln -sf /run/user/<uid>/spnav.sock /var/run/spnav.sock``;
* or add ``socket = /run/user/<uid>/spnav.sock`` to ``/etc/spnavrc``;
* or export ``SPNAV_SOCKET=/run/user/<uid>/spnav.sock`` in the client's
  environment (handy for testing: ``SPNAV_SOCKET=... ./simple``).

Wire format
===========
All integers are native-endian ``int32_t`` (x86-64: little endian).  There is
no framing beyond the fixed packet sizes.

Events (daemon -> client), 32 bytes = ``int32_t data[8]``, same layout for
protocol v0 and v1 (spacenavd's ``send_uevent`` does not look at the client's
protocol version, only at its event mask and sensitivity)::

    UEV_MOTION    (0): [0, x, y, z, rx, ry, rz, period_ms]
                       axes = (int32)((float)value * client_sensitivity)
    UEV_PRESS     (1): [1, button, 1, 0, 0, 0, 0, 0]
    UEV_RELEASE   (2): [2, button, 0, 0, 0, 0, 0, 0]
    UEV_DEV       (3): [3, op(0 add/1 rm), dev_id, dev_type, vendor, product, 0, 0]
    UEV_CFG       (4): [4, REQ_GCFG_* code, d0, d1, d2, d3, d4, d5]
    UEV_RAWAXIS   (5): [5, axis_index, value, 0, 0, 0, 0, 0]
    UEV_RAWBUTTON (6): [6, button, pressed, 0, 0, 0, 0, 0]

A client only receives the events enabled in its event mask (EVMASK_*).  The
mask defaults to MOTION|BUTTON for v0 clients (which cannot change it) and to
MOTION|BUTTON|DEV once the client switched to protocol v1.

Protocol v0 (client -> daemon): the daemon reads 4 bytes at a time.  Any
finite IEEE-754 float is taken as the client sensitivity.  The value
``REQ_TAG | REQ_CHANGE_PROTO | version`` (0x7faa55xx, a NaN when read as a
float) requests a protocol switch; the daemon answers with the same 4-byte word
carrying the version it actually switched to (clamped to MAX_PROTO_VER).

Protocol v1 (client -> daemon): requests are 32-byte ``struct reqresp
{int32 type; int32 data[7];}``.  ``type`` is ``REQ_TAG | REQ_*``; the daemon
dispatches on ``type & 0xffff`` and echoes ``type`` unchanged in the response
(libspnav checks ``rr.type == req``).  ``data[6]`` of a response is the status
(0 ok, -1 failure) except for string transfers.  Strings (client name, device
name/path, serial device, socket path) are sent as a sequence of reqresp
packets: ``data[0..5]`` carry up to 24 bytes of text, ``data[6]`` carries the
*remaining* length (including the current chunk); the first packet has bit 16
clear, continuation packets have bit 16 (REQSTR_CONT_BIT) set.  A ``data[6]``
of -1 in a first packet signals failure.  REQ_SET_NAME, REQ_SCFG_SERDEV and
REQ_SCFG_SOCKET get *no* response packet at all (spacenavd behaviour).

Motion axis convention
======================
Values passed to :meth:`SpnavServer.send_motion` must already be in
spacenavd's *logical* convention, i.e. what libspnav delivers in
``spnav_event_motion.{x,y,z,rx,ry,rz}``.  spacenavd derives it from the raw
device axes ``D0..D5`` (evdev ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ, which
for the SpaceMouse Enterprise are the six int16 of HID report 0x01 in order
Tx, Ty, Tz, Rx, Ry, Rz) in ``dev.c:read_device`` with the flags
``DF_SWAPYZ | DF_INVYZ`` set for every 3Dconnexion USB device including
DEV_SMENT::

    swap  = [0, 2, 1, 3, 5, 4]           # DF_SWAPYZ
    idx   = swap[raw_idx]
    if idx not in (0, 3): val = -val     # DF_INVYZ: negate every axis except x, rx

which gives, for the values we must feed in::

    x  =  D0 (Tx)        rx =  D3 (Rx)
    y  = -D2 (Tz)        ry = -D5 (Rz)
    z  = -D1 (Ty)        rz = -D4 (Ry)

Resulting frame (right-handed, OpenGL-like): +x = push cap to the right,
+y = lift the cap up, +z = pull the cap towards the user, rotations follow the
right-hand rule about those axes.  ``event.c:process_input`` then applies the
*configuration* (deadzone per raw axis, ``map_axis``, ``swapyz``, ``invert``,
global and per-axis sensitivity) before the per-client sensitivity of
``send_uevent``.  This module applies only the per-client sensitivity; the
daemon is expected to apply :class:`SpnavConfig` (or its own profile system)
before calling ``send_motion``.  ``period_ms`` is the time elapsed since the
previous motion event of the device, in milliseconds.

Manual test
===========
``python3 -m daemon.spnav_server --demo`` starts a server on a temporary
socket and emits a synthetic sine wave; run any libspnav client with
``SPNAV_SOCKET=<printed path>``.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import math
import os
import socket
import stat
import struct
import tempfile
import time
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

log = logging.getLogger("spacemouse.spnav")

__all__ = [
    "SpnavServer", "SpnavConfig", "SpnavDevInfo", "SpnavClient",
    "DEFAULT_SOCK_PATH", "MAX_PROTO_VER",
]

# --------------------------------------------------------------------------
# Protocol constants (spacenavd/src/proto.h, client.h, cfgfile.h)
# --------------------------------------------------------------------------

DEFAULT_SOCK_PATH = "/var/run/spnav.sock"   # SOCK_NAME in spnavd.h, SPNAV_SOCK_PATH in libspnav
MAX_PROTO_VER = 1

# event types on the wire (data[0])
UEV_MOTION, UEV_PRESS, UEV_RELEASE, UEV_DEV, UEV_CFG, UEV_RAWAXIS, UEV_RAWBUTTON = range(7)
MAX_UEV = 7

# event selection mask (client.h EVMASK_* == libspnav SPNAV_EVMASK_*)
EVMASK_MOTION = 0x01
EVMASK_BUTTON = 0x02
EVMASK_DEV = 0x04
EVMASK_CFG = 0x08
EVMASK_RAWAXIS = 0x10
EVMASK_RAWBUTTON = 0x20
EVMASK_V0_DEFAULT = EVMASK_MOTION | EVMASK_BUTTON
EVMASK_V1_DEFAULT = EVMASK_MOTION | EVMASK_BUTTON | EVMASK_DEV

# device change ops (UEV_DEV data[1]); libspnav SPNAV_DEV_ADD / SPNAV_DEV_RM
DEV_ADD, DEV_RM = 0, 1

REQ_TAG = 0x7FAA0000
REQ_BASE = 0x1000

# per-client settings
REQ_SET_NAME = REQ_BASE
REQ_SET_SENS = REQ_BASE + 1
REQ_GET_SENS = REQ_BASE + 2
REQ_SET_EVMASK = REQ_BASE + 3
REQ_GET_EVMASK = REQ_BASE + 4
# device queries
REQ_DEV_NAME = 0x2000
REQ_DEV_PATH = 0x2001
REQ_DEV_NAXES = 0x2002
REQ_DEV_NBUTTONS = 0x2003
REQ_DEV_USBID = 0x2004
REQ_DEV_TYPE = 0x2005
# configuration
REQ_SCFG_SENS = 0x3000
REQ_GCFG_SENS = 0x3001
REQ_SCFG_SENS_AXIS = 0x3002
REQ_GCFG_SENS_AXIS = 0x3003
REQ_SCFG_DEADZONE = 0x3004
REQ_GCFG_DEADZONE = 0x3005
REQ_SCFG_INVERT = 0x3006
REQ_GCFG_INVERT = 0x3007
REQ_SCFG_AXISMAP = 0x3008
REQ_GCFG_AXISMAP = 0x3009
REQ_SCFG_BNMAP = 0x300A
REQ_GCFG_BNMAP = 0x300B
REQ_SCFG_BNACTION = 0x300C
REQ_GCFG_BNACTION = 0x300D
REQ_SCFG_KBMAP = 0x300E
REQ_GCFG_KBMAP = 0x300F
REQ_SCFG_SWAPYZ = 0x3010
REQ_GCFG_SWAPYZ = 0x3011
REQ_SCFG_LED = 0x3012
REQ_GCFG_LED = 0x3013
REQ_SCFG_GRAB = 0x3014
REQ_GCFG_GRAB = 0x3015
REQ_SCFG_SERDEV = 0x3016
REQ_GCFG_SERDEV = 0x3017
REQ_SCFG_REPEAT = 0x3018
REQ_GCFG_REPEAT = 0x3019
REQ_SCFG_SOCKET = 0x301A
REQ_GCFG_SOCKET = 0x301B
REQ_CFG_SAVE = 0x3FFE
REQ_CFG_RESTORE = 0x3FFF
REQ_CFG_RESET = 0x4000
REQ_CHANGE_PROTO = 0x5500

REQSTR_CHUNK_SIZE = 24
REQSTR_CONT_BIT = 0x10000

# device types (proto.h, == libspnav SPNAV_DEV_*)
DEV_UNKNOWN = 0
DEV_SB2003, DEV_SB3003, DEV_SB4000, DEV_SM, DEV_SM5000, DEV_SMCADMAN = range(0x100, 0x106)
(DEV_PLUSXT, DEV_CADMAN, DEV_SMCLASSIC, DEV_SB5000, DEV_STRAVEL, DEV_SPILOT,
 DEV_SNAV, DEV_SEXP, DEV_SNAVNB, DEV_SPILOTPRO, DEV_SMPRO, DEV_NULOOQ,
 DEV_SMW, DEV_SMPROW, DEV_SMENT, DEV_SMCOMP, DEV_SMMOD) = range(0x200, 0x211)

# cfgfile.h
MAX_AXES = 64
MAX_BUTTONS = 64
LED_OFF, LED_ON, LED_AUTO = 0, 1, 2
(BNACT_NONE, BNACT_SENS_RESET, BNACT_SENS_INC, BNACT_SENS_DEC,
 BNACT_DISABLE_ROTATION, BNACT_DISABLE_TRANSLATION, BNACT_DOMINANT_AXIS) = range(7)
MAX_BNACT = 7

_REQ_NAMES = {v: k[4:] for k, v in list(globals().items())
              if k.startswith("REQ_") and isinstance(v, int) and k not in ("REQ_TAG", "REQ_BASE")}

# --------------------------------------------------------------------------
# Low level packing helpers
# --------------------------------------------------------------------------

_I32 = struct.Struct("=i")
_U32 = struct.Struct("=I")
_F32 = struct.Struct("=f")
_PKT = struct.Struct("=8i")          # struct reqresp / event: 8 x int32, 32 bytes
PKT_SIZE = _PKT.size                 # 32

# When a client stalls (never reads), spacenavd's non-blocking write() fails
# with EAGAIN and the event is silently dropped.  We emulate that by dropping
# events once the asyncio write buffer exceeds this many bytes.
WRITE_HIGH_WATER = 256 * 1024


def _i32(v: int) -> int:
    """Wrap an int into the int32 range (two's complement), like a C cast."""
    return ((int(v) + 0x80000000) & 0xFFFFFFFF) - 0x80000000


def _f32(x: float) -> float:
    """Round a Python float to the nearest IEEE-754 single precision value."""
    return _F32.unpack(_F32.pack(x))[0]


def float_to_i32(x: float) -> int:
    """Bit pattern of a C float as int32 (``*(int*)&fval``)."""
    return _I32.unpack(_F32.pack(x))[0]


def i32_to_float(i: int) -> float:
    """C float from an int32 bit pattern (``*(float*)&ival``)."""
    return _F32.unpack(_I32.pack(_i32(i)))[0]


def pack_packet(type_: int, data: Sequence[int] = ()) -> bytes:
    """Pack a 32-byte packet (reqresp or event) from a type and up to 7 ints."""
    vals = [_i32(type_)] + [_i32(v) for v in data]
    vals += [0] * (8 - len(vals))
    return _PKT.pack(*vals)


def unpack_packet(buf: bytes) -> tuple[int, list[int]]:
    vals = _PKT.unpack(buf)
    return vals[0], list(vals[1:])


def pack_str_packets(type_: int, text: str | bytes) -> bytes:
    """Encode a string the way spacenavd's ``spnav_send_str`` does.

    Returns the concatenation of all reqresp packets: the first one carries
    ``data[6] = len``, each following one ``data[6] = remaining | CONT_BIT``.
    An empty string still produces one packet (``data[6] = 0``).
    """
    raw = text.encode("utf-8", "replace") if isinstance(text, str) else bytes(text)
    out = []
    remaining = len(raw)
    pos = 0
    first = True
    while True:
        chunk = raw[pos:pos + REQSTR_CHUNK_SIZE].ljust(REQSTR_CHUNK_SIZE, b"\0")
        rem_field = remaining if first else (remaining | REQSTR_CONT_BIT)
        out.append(_I32.pack(_i32(type_)) + chunk + _I32.pack(_i32(rem_field)))
        pos += REQSTR_CHUNK_SIZE
        remaining -= REQSTR_CHUNK_SIZE
        first = False
        if remaining <= 0:
            break
    return b"".join(out)


class StrReceiver:
    """Reassembles a chunked string, mirroring ``spnav_recv_str`` (proto.c).

    :meth:`feed` returns 1 when the string is complete (available in
    :attr:`value`), 0 when more packets are expected, -1 on protocol error.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self._expect = -1
        self.value: Optional[str] = None

    def feed(self, data: Sequence[int]) -> int:
        rem_field = data[6]
        if rem_field < 0:
            return -1
        length = rem_field & 0xFFFF
        if not (rem_field & REQSTR_CONT_BIT):
            # first packet: (re)allocate
            self._buf = bytearray()
            self._expect = length
        if self._expect < 0 or length != self._expect:
            self._expect = -1
            return -1
        n = min(length, REQSTR_CHUNK_SIZE)
        payload = struct.pack("=6i", *[_i32(v) for v in data[:6]])
        self._buf += payload[:n]
        self._expect -= n
        if self._expect == 0:
            self.value = self._buf.decode("utf-8", "replace")
            self._expect = -1
            return 1
        return 0


# --------------------------------------------------------------------------
# Configuration (mirror of spacenavd's ``struct cfg``, in memory only)
# --------------------------------------------------------------------------

@dataclass
class SpnavConfig:
    """In-memory equivalent of spacenavd's ``struct cfg`` (cfgfile.h).

    Defaults follow ``default_cfg()`` in cfgfile.c.  Only the fields reachable
    through the REQ_SCFG_*/REQ_GCFG_* requests are modelled.  The daemon can
    plug persistence and reactions through the three optional hooks:

    * ``save_hook(cfg) -> int``: called for REQ_CFG_SAVE, must return 0 on
      success, -1 on failure.  Without a hook SAVE fails (-1), like spacenavd
      when ``write_cfg`` fails.
    * ``restore_hook(cfg) -> int``: called for REQ_CFG_RESTORE; if it is
      missing or returns -1 the defaults are restored instead (spacenavd falls
      back to ``default_cfg`` when the file cannot be read) and status 0 is
      returned.
    * ``on_change(cfg, req)``: called after every successful change, with the
      REQ_* code that caused it (spacenavd's ``cfg_changed()`` equivalent).
    """

    sensitivity: float = 1.0
    sens_trans: list[float] = field(default_factory=lambda: [1.0, 1.0, 1.0])
    sens_rot: list[float] = field(default_factory=lambda: [1.0, 1.0, 1.0])
    dead_threshold: list[int] = field(default_factory=lambda: [2] * 6 + [0] * (MAX_AXES - 6))
    invert: list[int] = field(default_factory=lambda: [0] * MAX_AXES)
    map_axis: list[int] = field(default_factory=lambda: list(range(MAX_AXES)))
    map_button: list[int] = field(default_factory=lambda: list(range(MAX_BUTTONS)))
    bnact: list[int] = field(default_factory=lambda: [BNACT_NONE] * MAX_BUTTONS)
    kbmap: list[int] = field(default_factory=lambda: [0] * MAX_BUTTONS)   # X keysym, 0 = none
    swapyz: int = 0
    led: int = LED_ON
    grab_device: int = 1
    serial_dev: str = ""
    repeat_msec: int = -1
    sockpath: str = ""

    save_hook: Optional[Callable[["SpnavConfig"], int]] = field(default=None, repr=False, compare=False)
    restore_hook: Optional[Callable[["SpnavConfig"], int]] = field(default=None, repr=False, compare=False)
    on_change: Optional[Callable[["SpnavConfig", int], None]] = field(default=None, repr=False, compare=False)

    def reset(self) -> None:
        """Restore ``default_cfg()`` values in place (hooks are kept)."""
        fresh = SpnavConfig()
        for name in fresh.__dataclass_fields__:
            if name.endswith("_hook") or name == "on_change":
                continue
            setattr(self, name, getattr(fresh, name))

    def _changed(self, req: int) -> None:
        if self.on_change:
            try:
                self.on_change(self, req)
            except Exception:  # pragma: no cover - hook bugs must not kill the server
                log.exception("config on_change hook failed")


# --------------------------------------------------------------------------
# Device description and per-client state
# --------------------------------------------------------------------------

@dataclass
class SpnavDevInfo:
    """What the REQ_DEV_* queries and UEV_DEV events report about the device."""

    name: str = "3Dconnexion SpaceMouse Enterprise"
    path: str = ""
    naxes: int = 6
    nbuttons: int = 31
    vendor: int = 0x256F
    product: int = 0xC633
    type: int = DEV_SMENT
    id: int = 0         # device index, reported in UEV_DEV data[2]

    @classmethod
    def from_dict(cls, d: dict) -> "SpnavDevInfo":
        d = dict(d)
        usbid = d.pop("usbid", None) or d.pop("usb_id", None)
        if usbid is not None:
            d["vendor"], d["product"] = usbid
        if "devtype" in d:
            d["type"] = d.pop("devtype")
        if "dev_type" in d:
            d["type"] = d.pop("dev_type")
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


class SpnavClient:
    """State of one connected libspnav client (spacenavd's ``struct client``)."""

    _next_id = 0

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        SpnavClient._next_id += 1
        self.id = SpnavClient._next_id
        self.reader = reader
        self.writer = writer
        self.proto = 0
        self.sens = 1.0
        self.evmask = EVMASK_V0_DEFAULT
        self.name: Optional[str] = None
        self.strbuf = StrReceiver()
        self.dropped = 0        # events dropped because of back-pressure

    def __repr__(self) -> str:
        return f"<SpnavClient #{self.id} proto={self.proto} name={self.name!r} sens={self.sens} evmask={self.evmask:#x}>"

    def send(self, payload: bytes) -> bool:
        """Queue bytes for the client; returns False if dropped (stalled client)."""
        transport = self.writer.transport
        if transport.is_closing():
            return False
        if transport.get_write_buffer_size() > WRITE_HIGH_WATER:
            self.dropped += 1
            return False
        self.writer.write(payload)
        return True


# --------------------------------------------------------------------------
# The server
# --------------------------------------------------------------------------

class SpnavServer:
    """Asyncio implementation of the spacenavd UNIX socket protocol.

    Typical use::

        server = SpnavServer(dev_info={"name": "...", "path": "/dev/hidraw1",
                                       "naxes": 6, "nbuttons": 31,
                                       "usbid": (0x256f, 0xc633), "type": DEV_SMENT})
        await server.start()
        ...
        server.send_motion(x, y, z, rx, ry, rz, period_ms)   # from the loop thread
        server.send_button(idx, pressed)
        ...
        await server.stop()

    ``send_*`` methods are synchronous and must be called from the event loop
    thread (use ``loop.call_soon_threadsafe`` otherwise).
    """

    def __init__(self, path: str = DEFAULT_SOCK_PATH, *, dev_info: dict | SpnavDevInfo,
                 config: Optional[SpnavConfig] = None, fallback: bool = True,
                 on_clients_changed: Optional[Callable[["SpnavServer"], None]] = None) -> None:
        self.requested_path = path
        self.path: Optional[str] = None          # actual bound path once started
        self.fallback = fallback
        self.dev = dev_info if isinstance(dev_info, SpnavDevInfo) else SpnavDevInfo.from_dict(dev_info)
        self.cfg = config if config is not None else SpnavConfig()
        self.on_clients_changed = on_clients_changed
        self.clients: list[SpnavClient] = []
        self._server: Optional[asyncio.base_events.Server] = None
        self._tasks: set[asyncio.Task] = set()

    # ---- lifecycle -------------------------------------------------------

    @property
    def client_count(self) -> int:
        return len(self.clients)

    def _candidate_paths(self) -> list[str]:
        paths = [self.requested_path]
        if self.fallback:
            xdg = os.environ.get("XDG_RUNTIME_DIR")
            if xdg:
                paths.append(os.path.join(xdg, "spnav.sock"))
            paths.append(os.path.join(tempfile.gettempdir(), f"spnav-{os.getuid()}.sock"))
        # dedupe, keep order
        seen, out = set(), []
        for p in paths:
            if p not in seen:
                seen.add(p)
                out.append(p)
        return out

    @staticmethod
    def _remove_stale(path: str) -> None:
        """Unlink a leftover socket file, refusing if a server is alive on it."""
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            raise RuntimeError(f"{path} exists and is not a socket")
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(0.2)
        try:
            probe.connect(path)
        except (ConnectionRefusedError, FileNotFoundError, socket.timeout, OSError):
            pass
        else:
            probe.close()
            raise RuntimeError(f"another spacenavd-compatible daemon is listening on {path}")
        finally:
            probe.close()
        os.unlink(path)

    async def start(self) -> str:
        """Create the listening socket. Returns the path actually used."""
        if self._server is not None:
            return self.path  # type: ignore[return-value]
        last_err: Optional[BaseException] = None
        for path in self._candidate_paths():
            try:
                self._remove_stale(path)
                self._server = await asyncio.start_unix_server(self._handle_client, path=path, backlog=8)
            except RuntimeError:
                raise
            except OSError as e:
                last_err = e
                log.info("cannot bind %s: %s", path, e)
                continue
            try:
                os.chmod(path, 0o666)   # spacenavd uses umask(0): any local user may connect
            except OSError as e:  # pragma: no cover
                log.warning("chmod %s failed: %s", path, e)
            self.path = path
            if path != self.requested_path:
                log.warning("listening on %s instead of %s; libspnav clients need "
                            "SPNAV_SOCKET=%s, a 'socket = %s' line in /etc/spnavrc, "
                            "or a symlink at %s", path, self.requested_path, path, path,
                            self.requested_path)
            else:
                log.info("socket path: %s", path)
            return path
        raise OSError(f"could not create the spacenavd socket: {last_err}")

    async def stop(self) -> None:
        if self._server is None:
            return
        server, self._server = self._server, None
        server.close()
        for c in list(self.clients):
            self._close_client(c)
        for t in list(self._tasks):
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        await server.wait_closed()
        if self.path:
            try:
                os.unlink(self.path)
            except OSError:
                pass
        self.path = None

    async def wait_for_clients(self, n: int, timeout: float = 2.0) -> None:
        """Wait until at least ``n`` clients are registered (useful in tests)."""
        deadline = time.monotonic() + timeout
        while len(self.clients) < n:
            if time.monotonic() > deadline:
                raise TimeoutError(f"expected {n} clients, have {len(self.clients)}")
            await asyncio.sleep(0.005)

    # ---- client handling -------------------------------------------------

    def _close_client(self, c: SpnavClient) -> None:
        if c in self.clients:
            self.clients.remove(c)
            self._clients_changed()
        try:
            c.writer.close()
        except Exception:  # pragma: no cover
            pass

    def _clients_changed(self) -> None:
        if self.on_clients_changed:
            try:
                self.on_clients_changed(self)
            except Exception:  # pragma: no cover
                log.exception("on_clients_changed hook failed")

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        c = SpnavClient(reader, writer)
        self.clients.append(c)
        log.info("client #%d connected", c.id)
        self._clients_changed()
        try:
            while True:
                if c.proto == 0:
                    word = _U32.unpack(await reader.readexactly(4))[0]
                    if (word & 0xFFFFFF00) == (REQ_TAG | REQ_CHANGE_PROTO):
                        ver = word & 0xFF
                        if ver > MAX_PROTO_VER:
                            ver = MAX_PROTO_VER
                            word = REQ_TAG | REQ_CHANGE_PROTO | MAX_PROTO_VER
                        c.proto = ver
                        c.send(_U32.pack(word))
                        if c.proto > 0:
                            c.evmask = EVMASK_V1_DEFAULT
                        log.debug("client #%d switched to protocol v%d", c.id, c.proto)
                        continue
                    # protocol v0: only sensitivity comes from clients
                    sens = _F32.unpack(_U32.pack(word))[0]
                    if math.isfinite(sens):
                        c.sens = sens
                else:
                    pkt = await reader.readexactly(PKT_SIZE)
                    self._handle_request(c, pkt)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        except asyncio.CancelledError:
            pass
        finally:
            log.info("client #%d (%s) disconnected", c.id, c.name)
            self._close_client(c)
            if task is not None:
                self._tasks.discard(task)

    # ---- requests (protocol v1) ------------------------------------------

    @staticmethod
    def _resp(c: SpnavClient, type_: int, data: Sequence[int], status: int) -> None:
        vals = list(data[:6]) + [0] * (6 - len(data[:6]))
        c.send(pack_packet(type_, vals + [status]))

    def _handle_request(self, c: SpnavClient, pkt: bytes) -> None:
        type_, data = unpack_packet(pkt)
        req = type_ & 0xFFFF
        cfg = self.cfg
        dev = self.dev
        log.debug("client #%d request %s %s", c.id, _REQ_NAMES.get(req, hex(req)), data)

        def ok(*resp):
            self._resp(c, type_, resp, 0)

        def fail():
            self._resp(c, type_, data, -1)

        def cfg_ok(*resp):
            cfg._changed(req)
            ok(*resp)

        axis_valid = lambda a: 0 <= a < MAX_AXES
        bn_valid = lambda b: 0 <= b < MAX_BUTTONS

        if req == REQ_SET_NAME:
            res = c.strbuf.feed(data)
            if res == -1:
                log.error("SET_NAME: failed to receive string")
            elif res == 1:
                c.name = c.strbuf.value
                log.info("client #%d name: %s", c.id, c.name)
            # no response, as in spacenavd
        elif req == REQ_SET_SENS:
            f = i32_to_float(data[0])
            if math.isfinite(f):
                c.sens = f
                ok(*data)
            else:
                log.warning("client attempted to set invalid client sensitivity")
                fail()
        elif req == REQ_GET_SENS:
            ok(float_to_i32(c.sens))
        elif req == REQ_SET_EVMASK:
            c.evmask = data[0] & 0xFFFFFFFF
            ok(*data)
        elif req == REQ_GET_EVMASK:
            ok(_i32(c.evmask))

        elif req == REQ_DEV_NAME:
            c.send(pack_str_packets(type_, dev.name))
        elif req == REQ_DEV_PATH:
            c.send(pack_str_packets(type_, dev.path))
        elif req == REQ_DEV_NAXES:
            ok(dev.naxes)
        elif req == REQ_DEV_NBUTTONS:
            ok(dev.nbuttons)
        elif req == REQ_DEV_USBID:
            if dev.vendor and dev.product:
                ok(dev.vendor, dev.product)
            else:
                fail()
        elif req == REQ_DEV_TYPE:
            ok(dev.type)

        elif req == REQ_SCFG_SENS:
            f = i32_to_float(data[0])
            if math.isfinite(f):
                cfg.sensitivity = f
                cfg_ok(*data)
            else:
                log.warning("client attempted to set invalid global sensitivity")
                fail()
        elif req == REQ_GCFG_SENS:
            ok(float_to_i32(cfg.sensitivity))
        elif req == REQ_SCFG_SENS_AXIS:
            vec = [i32_to_float(v) for v in data[:6]]
            if not all(math.isfinite(v) for v in vec):
                log.warning("client attempted to set invalid axis sensitivity")
                fail()
            else:
                cfg.sens_trans = vec[:3]
                cfg.sens_rot = vec[3:]
                cfg_ok(*data)
        elif req == REQ_GCFG_SENS_AXIS:
            ok(*[float_to_i32(v) for v in cfg.sens_trans + cfg.sens_rot])
        elif req == REQ_SCFG_DEADZONE:
            if not axis_valid(data[0]):
                fail()
            else:
                cfg.dead_threshold[data[0]] = data[1]
                cfg_ok(*data)
        elif req == REQ_GCFG_DEADZONE:
            if not axis_valid(data[0]):
                fail()
            else:
                ok(data[0], cfg.dead_threshold[data[0]])
        elif req == REQ_SCFG_INVERT:
            for i in range(6):
                cfg.invert[i] = 1 if data[i] else 0
            cfg_ok(*data)
        elif req == REQ_GCFG_INVERT:
            ok(*cfg.invert[:6])
        elif req == REQ_SCFG_AXISMAP:
            if not axis_valid(data[0]) or data[1] < -1 or data[1] >= 6:
                fail()
            else:
                cfg.map_axis[data[0]] = data[1]
                cfg_ok(*data)
        elif req == REQ_GCFG_AXISMAP:
            if not axis_valid(data[0]):
                fail()
            else:
                ok(data[0], cfg.map_axis[data[0]])
        elif req == REQ_SCFG_BNMAP:
            if not bn_valid(data[0]) or not bn_valid(data[1]):
                fail()
            else:
                cfg.map_button[data[0]] = data[1]
                cfg_ok(*data)
        elif req == REQ_GCFG_BNMAP:
            if not bn_valid(data[0]):
                fail()
            else:
                ok(data[0], cfg.map_button[data[0]])
        elif req == REQ_SCFG_BNACTION:
            if not bn_valid(data[0]) or not (0 <= data[1] < MAX_BNACT):
                fail()
            else:
                cfg.bnact[data[0]] = data[1]
                cfg_ok(*data)
        elif req == REQ_GCFG_BNACTION:
            if not bn_valid(data[0]):
                fail()
            else:
                ok(data[0], cfg.bnact[data[0]])
        elif req == REQ_SCFG_KBMAP:
            # spacenavd validates the keysym against X11 (and fails without X11
            # support); we cannot, so any non-negative keysym is stored.
            if not bn_valid(data[0]) or data[1] < 0:
                fail()
            else:
                cfg.kbmap[data[0]] = data[1]
                cfg_ok(*data)
        elif req == REQ_GCFG_KBMAP:
            if not bn_valid(data[0]):
                fail()
            else:
                ok(data[0], cfg.kbmap[data[0]])
        elif req == REQ_SCFG_SWAPYZ:
            cfg.swapyz = 1 if data[0] else 0
            cfg_ok(*data)
        elif req == REQ_GCFG_SWAPYZ:
            ok(cfg.swapyz)
        elif req == REQ_SCFG_LED:
            if not (0 <= data[0] < 3):
                fail()
            else:
                cfg.led = data[0]
                cfg_ok(*data)
        elif req == REQ_GCFG_LED:
            ok(cfg.led)
        elif req == REQ_SCFG_GRAB:
            cfg.grab_device = 1 if data[0] else 0
            cfg_ok(*data)
        elif req == REQ_GCFG_GRAB:
            ok(cfg.grab_device)
        elif req == REQ_SCFG_SERDEV:
            res = c.strbuf.feed(data)
            if res == -1:
                log.error("SCFG_SERDEV: failed to receive string")
            elif res == 1:
                cfg.serial_dev = c.strbuf.value or ""
                cfg._changed(req)
            # no response
        elif req == REQ_GCFG_SERDEV:
            c.send(pack_str_packets(type_, cfg.serial_dev))
        elif req == REQ_SCFG_REPEAT:
            cfg.repeat_msec = data[0]
            cfg_ok(*data)
        elif req == REQ_GCFG_REPEAT:
            ok(cfg.repeat_msec)
        elif req == REQ_SCFG_SOCKET:
            res = c.strbuf.feed(data)
            if res == -1:
                log.error("SCFG_SOCKET: failed to receive string")
            elif res == 1:
                cfg.sockpath = c.strbuf.value or ""
                cfg._changed(req)
            # no response
        elif req == REQ_GCFG_SOCKET:
            c.send(pack_str_packets(type_, cfg.sockpath or (self.path or "")))

        elif req == REQ_CFG_SAVE:
            status = -1
            if cfg.save_hook:
                try:
                    status = 0 if cfg.save_hook(cfg) == 0 else -1
                except Exception:
                    log.exception("config save hook failed")
            self._resp(c, type_, data, status)
        elif req == REQ_CFG_RESTORE:
            restored = -1
            if cfg.restore_hook:
                try:
                    restored = cfg.restore_hook(cfg)
                except Exception:
                    log.exception("config restore hook failed")
            if restored != 0:
                log.info("config restore requested but no saved config available, restoring defaults")
                cfg.reset()
            cfg_ok(*data)
        elif req == REQ_CFG_RESET:
            cfg.reset()
            cfg_ok(*data)
        else:
            log.warning("invalid client request: %s", _REQ_NAMES.get(req, hex(req)))
            fail()

    # ---- event broadcasting ------------------------------------------------

    def _broadcast(self, mask: int, payload: bytes) -> int:
        """Send a fixed payload to every client whose evmask has ``mask``."""
        n = 0
        for c in self.clients:
            if c.evmask & mask and c.send(payload):
                n += 1
        return n

    @staticmethod
    def _scale(value: int, sens: float) -> int:
        """``(int32_t)((float)value * sens)`` with C single-precision semantics."""
        prod = _f32(_f32(value) * _f32(sens))
        if not math.isfinite(prod):
            return 0
        v = int(prod)            # int() truncates toward zero like a C cast
        return max(-0x80000000, min(0x7FFFFFFF, v))   # out-of-range is UB in C: saturate

    def send_motion(self, tx: int, ty: int, tz: int, rx: int, ry: int, rz: int, period_ms: int) -> int:
        """Broadcast a UEV_MOTION event (values in spacenavd's logical convention).

        Each client gets the axes multiplied by its own sensitivity.  Returns
        the number of clients the event was queued to.
        """
        axes = (tx, ty, tz, rx, ry, rz)
        n = 0
        cache: dict[float, bytes] = {}
        for c in self.clients:
            if not (c.evmask & EVMASK_MOTION):
                continue
            payload = cache.get(c.sens)
            if payload is None:
                payload = pack_packet(UEV_MOTION, [self._scale(v, c.sens) for v in axes] + [period_ms])
                cache[c.sens] = payload
            if c.send(payload):
                n += 1
        return n

    def send_button(self, index: int, pressed: bool) -> int:
        """Broadcast a UEV_PRESS / UEV_RELEASE event for logical button ``index``."""
        press = 1 if pressed else 0
        return self._broadcast(EVMASK_BUTTON, pack_packet(UEV_PRESS if press else UEV_RELEASE, [index, press]))

    def send_raw_axis(self, index: int, value: int) -> int:
        """Broadcast a UEV_RAWAXIS event (raw device axis, before any mapping)."""
        return self._broadcast(EVMASK_RAWAXIS, pack_packet(UEV_RAWAXIS, [index, value]))

    def send_raw_button(self, index: int, pressed: bool) -> int:
        """Broadcast a UEV_RAWBUTTON event (raw device button number)."""
        return self._broadcast(EVMASK_RAWBUTTON, pack_packet(UEV_RAWBUTTON, [index, 1 if pressed else 0]))

    def send_dev_event(self, op: int, dev: Optional[SpnavDevInfo] = None) -> int:
        """Broadcast a UEV_DEV event: ``op`` is DEV_ADD or DEV_RM."""
        d = dev or self.dev
        return self._broadcast(EVMASK_DEV, pack_packet(UEV_DEV, [op, d.id, d.type, d.vendor, d.product]))

    def send_cfg_event(self, cfg_req: int, data: Sequence[int] = ()) -> int:
        """Broadcast a UEV_CFG event: ``cfg_req`` is the REQ_GCFG_* code, data up to 6 ints."""
        vals = [_i32(v) for v in list(data)[:6]]
        return self._broadcast(EVMASK_CFG, pack_packet(UEV_CFG, [cfg_req] + vals))

    def send_cfg_sens_event(self) -> int:
        """Convenience: what spacenavd broadcasts when a button action changes the sensitivity."""
        return self.send_cfg_event(REQ_GCFG_SENS, [float_to_i32(self.cfg.sensitivity)])


# --------------------------------------------------------------------------
# Demo CLI
# --------------------------------------------------------------------------

async def _demo(path: str, hz: float, amplitude: int, duration: float) -> None:
    server = SpnavServer(path, dev_info=SpnavDevInfo(path="/dev/hidraw-demo"), fallback=False)
    bound = await server.start()
    print(f"spnav demo server listening on {bound}")
    print(f"try:  SPNAV_SOCKET={bound} ./third_party/libspnav/examples/simple/simple")
    print("      (or spnavcfg, Blender, FreeCAD... with the same environment variable)")
    period = 1.0 / hz
    t0 = time.monotonic()
    last = t0
    next_button = t0 + 2.0
    button_state = False
    try:
        while duration <= 0 or time.monotonic() - t0 < duration:
            await asyncio.sleep(period)
            now = time.monotonic()
            t = now - t0
            axes = [int(amplitude * math.sin(2 * math.pi * 0.25 * t + i * math.pi / 3)) for i in range(6)]
            server.send_motion(*axes, int((now - last) * 1000))
            last = now
            if now >= next_button:
                button_state = not button_state
                server.send_button(0, button_state)
                next_button = now + 2.0
    finally:
        await server.stop()
        print("stopped")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m daemon.spnav_server",
                                     description="spacenavd-compatible protocol server (demo mode)")
    parser.add_argument("--demo", action="store_true", help="run a synthetic motion generator")
    parser.add_argument("--path", default=None, help="socket path (default: $XDG_RUNTIME_DIR/spnav-demo.sock)")
    parser.add_argument("--hz", type=float, default=60.0, help="motion event rate (default 60)")
    parser.add_argument("--amplitude", type=int, default=350, help="sine amplitude (default 350)")
    parser.add_argument("--duration", type=float, default=0, help="seconds to run (0 = until Ctrl-C)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not args.demo:
        parser.print_help()
        return 2
    path = args.path or os.path.join(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(),
                                     "spnav-demo.sock")
    try:
        asyncio.run(_demo(path, args.hz, args.amplitude, args.duration))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
