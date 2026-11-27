"""Wire-level tests for daemon/spnav_server.py.

The client side is a raw AF_UNIX socket speaking the spacenavd protocol with
packets hand-encoded from spacenavd/src/proto.h, so that the server is checked
against the wire format libspnav expects, not against its own helpers.

Run with:  python3 -m unittest tests.test_spnav_server -v
"""
from __future__ import annotations

import asyncio
import math
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from daemon import spnav_server as S  # noqa: E402

# ---- constants re-derived from proto.h (independent of the module) --------
REQ_TAG = 0x7FAA0000
REQ_SET_NAME, REQ_SET_SENS, REQ_GET_SENS, REQ_SET_EVMASK, REQ_GET_EVMASK = 0x1000, 0x1001, 0x1002, 0x1003, 0x1004
REQ_DEV_NAME, REQ_DEV_PATH, REQ_DEV_NAXES, REQ_DEV_NBUTTONS, REQ_DEV_USBID, REQ_DEV_TYPE = range(0x2000, 0x2006)
REQ_SCFG_SENS, REQ_GCFG_SENS = 0x3000, 0x3001
REQ_SCFG_DEADZONE, REQ_GCFG_DEADZONE = 0x3004, 0x3005
REQ_SCFG_INVERT, REQ_GCFG_INVERT = 0x3006, 0x3007
REQ_GCFG_SERDEV = 0x3017
REQ_CFG_SAVE, REQ_CFG_RESTORE, REQ_CFG_RESET = 0x3FFE, 0x3FFF, 0x4000
REQ_CHANGE_PROTO = 0x5500
CONT_BIT = 0x10000
DEV_SMENT = 0x20E
EVMASK_MOTION, EVMASK_BUTTON, EVMASK_DEV, EVMASK_RAWAXIS = 1, 2, 4, 0x10

PKT = struct.Struct("=8i")


def f2i(f: float) -> int:
    return struct.unpack("=i", struct.pack("=f", f))[0]


def i2f(i: int) -> float:
    return struct.unpack("=f", struct.pack("=i", i))[0]


def sock_dir() -> str:
    """A temp dir whose socket path fits in sun_path (108 bytes)."""
    d = tempfile.mkdtemp(prefix="spnavtest-")
    if len(d) > 80:
        d = tempfile.mkdtemp(prefix="spnavtest-", dir="/tmp")
    return d


class RawClient:
    """Minimal libspnav look-alike over a raw stream."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.r, self.w = reader, writer

    @classmethod
    async def connect(cls, path: str) -> "RawClient":
        r, w = await asyncio.open_unix_connection(path)
        return cls(r, w)

    async def close(self) -> None:
        self.w.close()
        await self.w.wait_closed()

    async def read(self, n: int, timeout: float = 1.0) -> bytes:
        return await asyncio.wait_for(self.r.readexactly(n), timeout)

    async def read_packet(self, timeout: float = 1.0) -> tuple[int, list[int]]:
        v = PKT.unpack(await self.read(32, timeout))
        return v[0], list(v[1:])

    async def assert_silent(self, delay: float = 0.1) -> None:
        with_data = True
        try:
            await asyncio.wait_for(self.r.readexactly(1), delay)
        except asyncio.TimeoutError:
            with_data = False
        assert not with_data, "unexpected bytes from server"

    # -- protocol v0
    async def v0_sensitivity(self, sens: float) -> None:
        self.w.write(struct.pack("=f", sens))
        await self.w.drain()

    async def change_proto(self, ver: int) -> int:
        """Return the version the daemon switched to (spnav_open logic)."""
        self.w.write(struct.pack("=I", REQ_TAG | REQ_CHANGE_PROTO | ver))
        await self.w.drain()
        word = struct.unpack("=I", await self.read(4))[0]
        assert (word & 0xFFFFFF00) == (REQ_TAG | REQ_CHANGE_PROTO), hex(word)
        return word & 0xFF

    # -- protocol v1
    async def send_request(self, req: int, data=()) -> int:
        d = list(data) + [0] * (7 - len(list(data)))
        self.w.write(PKT.pack(REQ_TAG | req, *d))
        await self.w.drain()
        return REQ_TAG | req

    async def request(self, req: int, data=()) -> tuple[int, list[int]]:
        """libspnav's request(): returns (status, data[0..6]); type must echo."""
        expect = await self.send_request(req, data)
        typ, rdata = await self.read_packet()
        assert typ == expect, f"type echo mismatch {typ:#x} != {expect:#x}"
        return rdata[6], rdata

    async def request_str(self, req: int) -> str:
        """libspnav's request_str(): reassemble chunks like spnav_recv_str."""
        status, rdata = await self.request(req)
        assert status >= 0
        buf = b""
        expect = rdata[6] & 0xFFFF
        assert (rdata[6] & CONT_BIT) == 0
        while True:
            n = min(expect, 24)
            buf += struct.pack("=6i", *rdata[:6])[:n]
            expect -= n
            if expect == 0:
                return buf.decode()
            typ, rdata = await self.read_packet()
            assert (rdata[6] & CONT_BIT) and (rdata[6] & 0xFFFF) == expect

    async def send_str(self, req: int, text: str) -> None:
        """spnav_send_str() from libspnav proto.c."""
        raw = text.encode()
        length = len(raw)
        pos = 0
        first = True
        while True:
            chunk = raw[pos:pos + 24].ljust(24, b"\0")
            rem = length if first else (length | CONT_BIT)
            self.w.write(struct.pack("=i", REQ_TAG | req) + chunk + struct.pack("=i", rem))
            pos += 24
            length -= 24
            first = False
            if length <= 0:
                break
        await self.w.drain()


class SpnavServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.dir = sock_dir()
        self.path = os.path.join(self.dir, "spnav.sock")
        self.changes: list[int] = []
        cfg = S.SpnavConfig(on_change=lambda c, req: self.changes.append(req))
        self.server = S.SpnavServer(self.path, dev_info={
            "name": "3Dconnexion SpaceMouse Enterprise",   # 33 chars -> 2 chunks
            "path": "/dev/hidraw1", "naxes": 6, "nbuttons": 31,
            "usbid": (0x256F, 0xC633), "type": DEV_SMENT,
        }, config=cfg, fallback=False)
        bound = await self.server.start()
        self.assertEqual(bound, self.path)
        self.clients: list[RawClient] = []

    async def asyncTearDown(self) -> None:
        for c in self.clients:
            await c.close()
        await self.server.stop()
        self.assertFalse(os.path.exists(self.path))
        os.rmdir(self.dir)

    async def connect(self, proto: int | None = 1) -> RawClient:
        c = await RawClient.connect(self.path)
        self.clients.append(c)
        await self.server.wait_for_clients(len(self.clients))
        if proto:
            self.assertEqual(await c.change_proto(proto), min(proto, 1))
        return c

    async def sync(self, c: RawClient) -> None:
        """Round-trip a harmless request so earlier one-way packets are processed."""
        await c.request(REQ_GET_EVMASK)

    # ---- protocol negotiation ---------------------------------------------

    async def test_socket_mode_and_v0_default_state(self) -> None:
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o666)
        c = await self.connect(proto=None)
        sc = self.server.clients[0]
        self.assertEqual(sc.proto, 0)
        self.assertEqual(sc.evmask, EVMASK_MOTION | EVMASK_BUTTON)
        self.assertEqual(sc.sens, 1.0)
        await c.assert_silent()

    async def test_change_proto_to_v1_and_clamping(self) -> None:
        c = await self.connect(proto=None)
        self.assertEqual(await c.change_proto(1), 1)
        sc = self.server.clients[0]
        self.assertEqual(sc.proto, 1)
        self.assertEqual(sc.evmask, EVMASK_MOTION | EVMASK_BUTTON | EVMASK_DEV)
        # a client asking for a newer protocol gets MAX_PROTO_VER back
        c2 = await RawClient.connect(self.path)
        self.clients.append(c2)
        await self.server.wait_for_clients(2)
        self.assertEqual(await c2.change_proto(7), 1)
        # in v1 mode a second CHANGE_PROTO is an unknown 32-byte request -> -1
        status, _ = await c.request(REQ_CHANGE_PROTO | 1)
        self.assertEqual(status, -1)

    async def test_v0_sensitivity_and_nan_ignored(self) -> None:
        c = await self.connect(proto=None)
        sc = self.server.clients[0]
        await c.v0_sensitivity(0.5)
        for _ in range(100):
            if sc.sens == 0.5:
                break
            await asyncio.sleep(0.005)
        self.assertEqual(sc.sens, 0.5)
        await c.v0_sensitivity(math.nan)
        await c.v0_sensitivity(math.inf)
        await asyncio.sleep(0.05)
        self.assertEqual(sc.sens, 0.5)
        # sensitivity survives the protocol upgrade, and GET_SENS returns it
        self.assertEqual(await c.change_proto(1), 1)
        status, d = await c.request(REQ_GET_SENS)
        self.assertEqual(status, 0)
        self.assertEqual(i2f(d[0]), 0.5)

    # ---- per client settings -----------------------------------------------

    async def test_set_name_chunked_no_response(self) -> None:
        c = await self.connect()
        name = "Blender 5.1 SpaceMouse navigation client"   # 40 chars -> 2 chunks
        await c.send_str(REQ_SET_NAME, name)
        await self.sync(c)
        self.assertEqual(self.server.clients[0].name, name)
        await c.assert_silent()       # SET_NAME must not produce a response packet
        # short name (single chunk) and empty name
        await c.send_str(REQ_SET_NAME, "fly")
        await self.sync(c)
        self.assertEqual(self.server.clients[0].name, "fly")
        await c.send_str(REQ_SET_NAME, "")
        await self.sync(c)
        self.assertEqual(self.server.clients[0].name, "")
        # exact multiple of the chunk size
        await c.send_str(REQ_SET_NAME, "x" * 48)
        await self.sync(c)
        self.assertEqual(self.server.clients[0].name, "x" * 48)

    async def test_set_get_sensitivity_v1(self) -> None:
        c = await self.connect()
        status, d = await c.request(REQ_SET_SENS, [f2i(0.25)])
        self.assertEqual(status, 0)
        self.assertEqual(d[0], f2i(0.25))     # request data echoed back
        status, d = await c.request(REQ_GET_SENS)
        self.assertEqual(status, 0)
        self.assertEqual(i2f(d[0]), 0.25)
        status, _ = await c.request(REQ_SET_SENS, [f2i(math.nan)])
        self.assertEqual(status, -1)
        status, d = await c.request(REQ_GET_SENS)
        self.assertEqual(i2f(d[0]), 0.25)

    async def test_set_get_evmask(self) -> None:
        c = await self.connect()
        status, d = await c.request(REQ_GET_EVMASK)
        self.assertEqual((status, d[0]), (0, EVMASK_MOTION | EVMASK_BUTTON | EVMASK_DEV))
        status, _ = await c.request(REQ_SET_EVMASK, [EVMASK_BUTTON | EVMASK_RAWAXIS])
        self.assertEqual(status, 0)
        status, d = await c.request(REQ_GET_EVMASK)
        self.assertEqual(d[0], EVMASK_BUTTON | EVMASK_RAWAXIS)

    # ---- device queries ------------------------------------------------------

    async def test_device_queries(self) -> None:
        c = await self.connect()
        self.assertEqual(await c.request_str(REQ_DEV_NAME), "3Dconnexion SpaceMouse Enterprise")
        self.assertEqual(await c.request_str(REQ_DEV_PATH), "/dev/hidraw1")
        self.assertEqual((await c.request(REQ_DEV_NAXES))[1][0], 6)
        self.assertEqual((await c.request(REQ_DEV_NBUTTONS))[1][0], 31)
        status, d = await c.request(REQ_DEV_USBID)
        self.assertEqual((status, d[0], d[1]), (0, 0x256F, 0xC633))
        status, d = await c.request(REQ_DEV_TYPE)
        self.assertEqual((status, d[0]), (0, DEV_SMENT))
        self.assertEqual(d[0], S.DEV_SMENT)

    async def test_device_name_exact_wire_bytes(self) -> None:
        c = await self.connect()
        expect_type = await c.send_request(REQ_DEV_NAME)
        p1 = await c.read(32)
        p2 = await c.read(32)
        name = b"3Dconnexion SpaceMouse Enterprise"
        self.assertEqual(p1, struct.pack("=i", expect_type) + name[:24] + struct.pack("=i", 33))
        self.assertEqual(p2, struct.pack("=i", expect_type) + name[24:].ljust(24, b"\0")
                         + struct.pack("=i", 9 | CONT_BIT))

    async def test_usbid_failure_when_unknown(self) -> None:
        self.server.dev.vendor = 0
        c = await self.connect()
        status, _ = await c.request(REQ_DEV_USBID)
        self.assertEqual(status, -1)

    # ---- events ------------------------------------------------------------------

    async def test_motion_event_v1_wire_bytes(self) -> None:
        c = await self.connect()
        n = self.server.send_motion(100, -200, 300, -400, 500, -600, 8)
        self.assertEqual(n, 1)
        self.assertEqual(await c.read(32), PKT.pack(0, 100, -200, 300, -400, 500, -600, 8))

    async def test_motion_event_v0_with_sensitivity(self) -> None:
        c = await self.connect(proto=None)
        await c.v0_sensitivity(0.5)
        sc = self.server.clients[0]
        for _ in range(100):
            if sc.sens == 0.5:
                break
            await asyncio.sleep(0.005)
        self.server.send_motion(100, -200, 300, -333, 500, -600, 16)
        # (int32)((float)v * 0.5f): truncation toward zero, -333*0.5 = -166.5 -> -166
        self.assertEqual(await c.read(32), PKT.pack(0, 50, -100, 150, -166, 250, -300, 16))

    async def test_motion_per_client_sensitivity(self) -> None:
        c1 = await self.connect()
        c2 = await self.connect()
        await c2.request(REQ_SET_SENS, [f2i(2.0)])
        self.server.send_motion(10, 20, 30, 40, 50, 60, 5)
        self.assertEqual(await c1.read(32), PKT.pack(0, 10, 20, 30, 40, 50, 60, 5))
        self.assertEqual(await c2.read(32), PKT.pack(0, 20, 40, 60, 80, 100, 120, 5))

    async def test_button_events(self) -> None:
        c = await self.connect()
        self.server.send_button(12, True)
        self.server.send_button(12, False)
        self.assertEqual(await c.read(32), PKT.pack(1, 12, 1, 0, 0, 0, 0, 0))
        self.assertEqual(await c.read(32), PKT.pack(2, 12, 0, 0, 0, 0, 0, 0))

    async def test_evmask_filtering(self) -> None:
        c = await self.connect()
        await c.request(REQ_SET_EVMASK, [EVMASK_BUTTON])
        self.assertEqual(self.server.send_motion(1, 2, 3, 4, 5, 6, 1), 0)
        self.assertEqual(self.server.send_raw_axis(0, 123), 0)
        self.assertEqual(self.server.send_button(3, True), 1)
        self.assertEqual(await c.read(32), PKT.pack(1, 3, 1, 0, 0, 0, 0, 0))
        await c.assert_silent()
        await c.request(REQ_SET_EVMASK, [EVMASK_RAWAXIS | EVMASK_DEV])
        self.server.send_button(3, False)
        self.server.send_raw_axis(4, -77)
        self.server.send_dev_event(S.DEV_ADD)
        self.assertEqual(await c.read(32), PKT.pack(5, 4, -77, 0, 0, 0, 0, 0))
        self.assertEqual(await c.read(32), PKT.pack(3, 0, 0, DEV_SMENT, 0x256F, 0xC633, 0, 0))
        await c.assert_silent()

    async def test_v0_client_never_gets_dev_events(self) -> None:
        c0 = await self.connect(proto=None)
        c1 = await self.connect()
        self.assertEqual(self.server.send_dev_event(S.DEV_RM), 1)
        self.assertEqual(await c1.read(32), PKT.pack(3, 1, 0, DEV_SMENT, 0x256F, 0xC633, 0, 0))
        await c0.assert_silent()

    async def test_cfg_event(self) -> None:
        c = await self.connect()
        await c.request(REQ_SET_EVMASK, [0x08])
        self.server.cfg.sensitivity = 1.5
        self.server.send_cfg_sens_event()
        self.assertEqual(await c.read(32), PKT.pack(4, REQ_GCFG_SENS, f2i(1.5), 0, 0, 0, 0, 0))

    # ---- configuration ------------------------------------------------------------

    async def test_config_requests(self) -> None:
        c = await self.connect()
        status, d = await c.request(REQ_GCFG_SENS)
        self.assertEqual((status, i2f(d[0])), (0, 1.0))
        status, _ = await c.request(REQ_SCFG_SENS, [f2i(3.0)])
        self.assertEqual(status, 0)
        self.assertEqual(self.server.cfg.sensitivity, 3.0)
        self.assertEqual(self.changes, [REQ_SCFG_SENS])
        status, d = await c.request(REQ_GCFG_DEADZONE, [2])
        self.assertEqual((status, d[0], d[1]), (0, 2, 2))
        status, _ = await c.request(REQ_SCFG_DEADZONE, [5, 10])
        self.assertEqual(status, 0)
        status, d = await c.request(REQ_GCFG_DEADZONE, [5])
        self.assertEqual(d[1], 10)
        status, _ = await c.request(REQ_GCFG_DEADZONE, [64])   # MAX_AXES
        self.assertEqual(status, -1)
        status, _ = await c.request(REQ_SCFG_INVERT, [1, 0, 1, 0, 0, 1])
        self.assertEqual(status, 0)
        status, d = await c.request(REQ_GCFG_INVERT)
        self.assertEqual(d[:6], [1, 0, 1, 0, 0, 1])
        self.assertEqual(await c.request_str(REQ_GCFG_SERDEV), "")
        # save has no backend -> -1; restore/reset restore the defaults
        status, _ = await c.request(REQ_CFG_SAVE)
        self.assertEqual(status, -1)
        status, _ = await c.request(REQ_CFG_RESET)
        self.assertEqual(status, 0)
        self.assertEqual(self.server.cfg.sensitivity, 1.0)
        self.assertEqual(self.server.cfg.invert[:6], [0] * 6)
        self.server.cfg.sensitivity = 2.0
        status, _ = await c.request(REQ_CFG_RESTORE)
        self.assertEqual(status, 0)
        self.assertEqual(self.server.cfg.sensitivity, 1.0)
        # unknown request -> status -1 with the type echoed
        status, _ = await c.request(0x4242)
        self.assertEqual(status, -1)

    # ---- lifecycle -----------------------------------------------------------------

    async def test_disconnect_removes_client(self) -> None:
        c = await self.connect()
        self.assertEqual(self.server.client_count, 1)
        await c.close()
        self.clients.remove(c)
        for _ in range(100):
            if self.server.client_count == 0:
                break
            await asyncio.sleep(0.005)
        self.assertEqual(self.server.client_count, 0)
        self.assertEqual(self.server.send_motion(1, 2, 3, 4, 5, 6, 1), 0)

    async def test_refuses_to_replace_live_server(self) -> None:
        other = S.SpnavServer(self.path, dev_info={}, fallback=False)
        with self.assertRaises(RuntimeError):
            await other.start()


class HelpersTest(unittest.TestCase):
    def test_str_roundtrip(self) -> None:
        for text in ["", "abc", "x" * 24, "y" * 25, "z" * 100, "é" * 20]:
            packets = S.pack_str_packets(REQ_TAG | REQ_SET_NAME, text)
            self.assertEqual(len(packets) % 32, 0)
            rcv = S.StrReceiver()
            res = 0
            for i in range(0, len(packets), 32):
                _, data = S.unpack_packet(packets[i:i + 32])
                res = rcv.feed(data)
            self.assertEqual(res, 1, text)
            self.assertEqual(rcv.value, text)

    def test_str_receiver_rejects_bad_sequence(self) -> None:
        rcv = S.StrReceiver()
        self.assertEqual(rcv.feed([0, 0, 0, 0, 0, 0, -1]), -1)
        self.assertEqual(rcv.feed([0, 0, 0, 0, 0, 0, 5 | CONT_BIT]), -1)   # continuation without start

    def test_scale_matches_c_float_cast(self) -> None:
        self.assertEqual(S.SpnavServer._scale(-333, 0.5), -166)
        self.assertEqual(S.SpnavServer._scale(333, 0.5), 166)
        self.assertEqual(S.SpnavServer._scale(350, 1.0), 350)
        self.assertEqual(S.SpnavServer._scale(100, 0.1), 10)
        self.assertEqual(S.SpnavServer._scale(2**31 - 1, 4.0), 2**31 - 1)   # saturates (UB in C)

    def test_fallback_path_candidates(self) -> None:
        srv = S.SpnavServer("/var/run/spnav.sock", dev_info={})
        cands = srv._candidate_paths()
        self.assertEqual(cands[0], "/var/run/spnav.sock")
        self.assertGreater(len(cands), 1)


if __name__ == "__main__":
    unittest.main()
