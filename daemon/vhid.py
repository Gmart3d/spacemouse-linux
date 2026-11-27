"""SpaceMouse virtuel via /dev/uhid.

Le daemon prend le vrai device pour lui et republie un périphérique HID virtuel
« 3Dconnexion SpaceMouse Enterprise » (même VID, PID configurable) qui ne porte
que ce que l'on veut laisser voir aux applications qui lisent le HID
directement (plugins 3Dconnexion sous Wine, jeux…) : les 6 axes, et les
boutons non capturés par le driver. Wine (winebus) l'expose comme un vrai
périphérique HID / Raw Input.

Rapports du device virtuel (mêmes formats que le vrai) :
  0x01 IN : 6 x int16 (tx ty tz rx ry rz), ±350
  0x03 IN : bitmap 32 bits de boutons
  0x1C IN : 6 x uint16 codes de touche
  0x04 OUT : LEDs (ignoré)
"""
from __future__ import annotations

import asyncio
import logging
import os
import struct
from typing import Optional

log = logging.getLogger("spacemouse.vhid")

UHID_PATH = "/dev/uhid"
# événements uhid (linux/uhid.h)
UHID_CREATE2, UHID_DESTROY, UHID_START, UHID_STOP, UHID_OPEN, UHID_CLOSE, UHID_OUTPUT = 11, 1, 2, 3, 4, 5, 6
UHID_INPUT2 = 12
UHID_GET_REPORT, UHID_GET_REPORT_REPLY, UHID_SET_REPORT, UHID_SET_REPORT_REPLY = 9, 10, 13, 14
BUS_USB = 0x03

# Descripteur : copie réduite de celui du SpaceMouse Enterprise (docs/hid-descriptor.md)
REPORT_DESCRIPTOR = bytes.fromhex(
    "05010908a101"
    "a100850116a2fe265e013688fa467805550c6511093009310932093309340935751095068102c0"   # 0x01 : 6 axes
    "a1028503050105091901291f15002501350045017501951f810295018103c0"                   # 0x03 : 31 boutons
    "a102851c0501050919002aff00150026ff00350046ff00751095068100c0"                     # 0x1C : 6 codes
    "a10285040508094b094c15002501950275019102950175069103c0"                           # 0x04 : LEDs (out)
    "c0"
)


class VirtualSpaceMouse:
    def __init__(self, name: str = "3Dconnexion SpaceMouse Enterprise", vendor: int = 0x256F,
                 product: int = 0xC6FF, version: int = 0x0442):
        self.name, self.vendor, self.product, self.version = name, vendor, product, version
        self._fd = -1
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self.opened_by_apps = 0
        self._keys: list[int] = []
        self._bitmap = 0

    # ---- cycle de vie ---------------------------------------------------------
    def create(self, loop: asyncio.AbstractEventLoop):
        self._fd = os.open(UHID_PATH, os.O_RDWR | os.O_CLOEXEC | os.O_NONBLOCK)
        self._loop = loop
        # struct uhid_create2_req : name[128] phys[64] uniq[64] rd_size(u16) bus(u16)
        #   vendor(u32) product(u32) version(u32) country(u32) rd_data[4096]
        rd = REPORT_DESCRIPTOR
        req = struct.pack("<128s64s64sHHIIII4096s", self.name.encode(), b"spacemouse-virtual",
                          b"", len(rd), BUS_USB, self.vendor, self.product, self.version, 0, rd)
        os.write(self._fd, struct.pack("<I", UHID_CREATE2) + req)
        loop.add_reader(self._fd, self._readable)
        log.info("SpaceMouse virtuel créé (%04x:%04x) via uhid", self.vendor, self.product)

    def destroy(self):
        if self._fd >= 0:
            try:
                if self._loop: self._loop.remove_reader(self._fd)
                os.write(self._fd, struct.pack("<I", UHID_DESTROY))
                os.close(self._fd)
            except OSError:
                pass
            self._fd = -1

    def _readable(self):
        try:
            while True:
                data = os.read(self._fd, 4380)
                if not data: return
                ev = struct.unpack_from("<I", data)[0]
                if ev == UHID_OPEN:
                    self.opened_by_apps += 1; log.debug("device virtuel ouvert par une application")
                elif ev == UHID_CLOSE:
                    self.opened_by_apps = max(0, self.opened_by_apps - 1)
                elif ev == UHID_GET_REPORT:
                    # struct uhid_get_report_req { u32 id; u8 rnum; u8 rtype; }
                    rid, rnum, rtype = struct.unpack_from("<IBB", data, 4)
                    body = self._report_for(rnum)
                    reply = struct.pack("<IIhH", UHID_GET_REPORT_REPLY, rid, 0 if body else -22, len(body)) + body
                    os.write(self._fd, reply.ljust(4 + 4 + 2 + 2 + 4096, b"\0"))
                elif ev == UHID_SET_REPORT:
                    rid = struct.unpack_from("<I", data, 4)[0]
                    os.write(self._fd, struct.pack("<IIh", UHID_SET_REPORT_REPLY, rid, 0))
                # UHID_OUTPUT (LEDs) : ignoré
        except BlockingIOError:
            return
        except OSError as e:
            log.warning("uhid : %s", e)

    def _report_for(self, rnum: int) -> bytes:
        if rnum == 0x03:
            return bytes([0x03]) + self._bitmap.to_bytes(4, "little")
        if rnum == 0x1C:
            return bytes([0x1C]) + b"".join(struct.pack("<H", k) for k in (self._keys + [0] * 6)[:6])
        if rnum == 0x01:
            return bytes([0x01]) + bytes(12)
        return b""

    # ---- émission -------------------------------------------------------------
    def _input(self, report: bytes):
        if self._fd < 0: return
        try:
            os.write(self._fd, struct.pack("<IH", UHID_INPUT2, len(report)) + report)
        except OSError as e:
            log.debug("uhid input : %s", e)

    def send_motion(self, tx: int, ty: int, tz: int, rx: int, ry: int, rz: int):
        clamp = lambda v: max(-350, min(350, int(v)))
        self._input(bytes([0x01]) + struct.pack("<6h", *(clamp(v) for v in (tx, ty, tz, rx, ry, rz))))

    def send_key(self, code: int, pressed: bool):
        """Transmet un bouton (code V3DK) : met à jour le bitmap 0x03 et la liste 0x1C."""
        if pressed and code not in self._keys:
            self._keys.append(code)
        elif not pressed and code in self._keys:
            self._keys.remove(code)
        if 1 <= code <= 32:
            bit = 1 << (code - 1)
            self._bitmap = (self._bitmap | bit) if pressed else (self._bitmap & ~bit)
        self._input(self._report_for(0x03))
        self._input(self._report_for(0x1C))


async def _demo():
    logging.basicConfig(level=logging.DEBUG)
    v = VirtualSpaceMouse(); v.create(asyncio.get_running_loop())
    import math, time
    t0 = time.monotonic()
    try:
        while True:
            t = time.monotonic() - t0
            v.send_motion(int(200 * math.sin(t)), 0, 0, 0, 0, int(200 * math.cos(t)))
            await asyncio.sleep(0.01)
    finally:
        v.destroy()

if __name__ == "__main__":
    try: asyncio.run(_demo())
    except KeyboardInterrupt: pass
