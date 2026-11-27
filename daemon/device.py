"""Couche device : lecture HID brute du SpaceMouse, neutralisation de l'émulation
souris du noyau, hotplug, LEDs.

Rapports du SpaceMouse Enterprise (256f:c633), cf. docs/hid-descriptor.md :
  0x01 : 6 axes int16 LE  (tx, ty, tz, rx, ry, rz), plage ±350
  0x03 : bitmap 32 bits, 31 boutons
  0x1C : jusqu'à 6 codes de touche uint16 LE (0 = vide). Source fiable pour TOUS les
         boutons, y compris ceux hors du bitmap 32 bits (codes > 32, ex. 0x67/0x68).
  0x1D : mêmes codes, pour les touches à double fonction maintenues (appui long).
  0x04 (output) : 2 bits LED

Les anciens modèles (SpaceNavigator, SpacePilot…) envoient les axes en deux
rapports : 0x01 = translation, 0x02 = rotation. Les deux formats sont gérés.
"""
from __future__ import annotations

import asyncio
import fcntl
import glob
import logging
import os
import struct
from dataclasses import dataclass, field
from typing import Callable, Optional

log = logging.getLogger("spacemouse.device")

VENDOR_3DX = 0x256F
VENDOR_LOGITECH = 0x046D  # anciens produits 3Dconnexion
VIRTUAL_PRODUCT = 0xC6FF  # PID du SpaceMouse virtuel créé par daemon/vhid.py

# ioctls hidraw (linux/hidraw.h)
def _IOC(dir_, nr, size):  # type 'H'
    return (dir_ << 30) | (size << 16) | (ord("H") << 8) | nr
HIDIOCGRAWINFO = _IOC(2, 0x03, 8)
def HIDIOCSFEATURE(n): return _IOC(3, 0x06, n)
def HIDIOCGFEATURE(n): return _IOC(3, 0x07, n)


@dataclass
class DeviceInfo:
    hidraw: str
    event: Optional[str]
    vendor: int
    product: int
    name: str
    usb_path: Optional[str] = None  # /dev/bus/usb/BBB/DDD (pour le LCD)

    @property
    def is_enterprise(self) -> bool:
        return (self.vendor, self.product) == (VENDOR_3DX, 0xC633)

    @property
    def model(self):
        from daemon import models
        return models.for_usb(self.vendor, self.product)


@dataclass
class Motion:
    tx: int = 0; ty: int = 0; tz: int = 0
    rx: int = 0; ry: int = 0; rz: int = 0

    def as_tuple(self):
        return (self.tx, self.ty, self.tz, self.rx, self.ry, self.rz)

    @property
    def idle(self) -> bool:
        return not any(self.as_tuple())


def _read_sysfs(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def _descriptor_score(hpath: str) -> int:
    """Classe les interfaces HID d'un même périphérique : le récepteur universel
    (et certains modèles) exposent plusieurs interfaces ; seule celle qui porte le
    rapport 6 axes (id 0x01, plage ±350) nous intéresse."""
    try:
        with open(os.path.join(hpath, "device", "report_descriptor"), "rb") as f:
            d = f.read()
    except OSError:
        return 0
    score = 0
    if b"\x85\x01\x16\xa2\xfe" in d:      # rapport 1 : axes int16, min -350
        score += 4
    if b"\x05\x01\x09\x08" in d:            # usage Multi-axis Controller
        score += 2
    if d[:4] == b"\x05\x01\x09\x02":        # souris (émulation) : à éviter
        score -= 3
    return score


def _priority(product: int, score: int) -> int:
    # Le récepteur universel (c652) peut être branché sans souris associée : s'il y a
    # aussi une SpaceMouse directe (USB ou Bluetooth), on préfère cette dernière.
    return score - (1 if product == 0xC652 else 0)


def enumerate_devices() -> list[DeviceInfo]:
    """Liste les SpaceMouse présents via /sys (sans dépendance pyudev).
    Trie pour présenter d'abord l'interface 6 axes de chaque périphérique."""
    found = []
    for hpath in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent = _read_sysfs(os.path.join(hpath, "device", "uevent"))
        kv = dict(line.split("=", 1) for line in uevent.splitlines() if "=" in line)
        if kv.get("HID_PHYS", "") == "spacemouse-virtual":
            continue   # notre propre device virtuel (uhid)
        hid_id = kv.get("HID_ID", "")  # ex: 0003:0000256F:0000C633 (0005 = Bluetooth)
        try:
            _, vend, prod = hid_id.split(":")
            vendor, product = int(vend, 16), int(prod, 16)
        except ValueError:
            continue
        if vendor not in (VENDOR_3DX, VENDOR_LOGITECH):
            continue
        if vendor == VENDOR_LOGITECH and not (0xC620 <= product <= 0xC62F):
            continue
        if product == VIRTUAL_PRODUCT:   # notre propre device virtuel (uhid)
            continue
        name = kv.get("HID_NAME", "SpaceMouse")
        # noeud evdev associé (même device HID)
        event = None
        for e in glob.glob(os.path.join(hpath, "device", "input", "input*", "event*")):
            event = "/dev/input/" + os.path.basename(e)
            break
        # device USB parent (pour libusb / LCD)
        usb = None
        real = os.path.realpath(os.path.join(hpath, "device"))
        p = real
        for _ in range(6):
            p = os.path.dirname(p)
            if os.path.exists(os.path.join(p, "busnum")):
                busnum = int(_read_sysfs(os.path.join(p, "busnum")))
                devnum = int(_read_sysfs(os.path.join(p, "devnum")))
                usb = f"/dev/bus/usb/{busnum:03d}/{devnum:03d}"
                break
        # usb reste None pour une SpaceMouse en Bluetooth : pas de LCD/libusb, mais valide
        info = DeviceInfo("/dev/" + os.path.basename(hpath), event, vendor, product, name, usb)
        found.append((_priority(product, _descriptor_score(hpath)), info))
    found.sort(key=lambda t: -t[0])
    # une seule interface par périphérique USB : la mieux notée
    seen, result = set(), []
    for score, info in found:
        key = info.usb_path or info.hidraw
        if key in seen or score < 0:
            continue
        seen.add(key)
        result.append(info)
    return result


class SpaceMouse:
    """Un SpaceMouse ouvert : lit les rapports hidraw et publie les évènements.

    Callbacks (appelés dans la boucle asyncio) :
      on_motion(Motion)             à chaque rapport d'axes
      on_button(index:int, pressed) index 0..30 (bitmap 0x03, anciens modèles)
      on_key(code:int, pressed)     code de touche 0x1C (1..~176), tous modèles récents
      on_longpress(code:int, pressed) code 0x1D (touche double fonction maintenue)
      on_raw(report_id, bytes)      tout rapport non décodé
    """

    def __init__(self, info: DeviceInfo, *, grab: bool = True):
        self.info = info
        self.grab = grab
        self.on_motion: Optional[Callable[[Motion], None]] = None
        self.on_button: Optional[Callable[[int, bool], None]] = None
        self.on_key: Optional[Callable[[int, bool], None]] = None
        self.on_longpress: Optional[Callable[[int, bool], None]] = None
        self._keys: set[int] = set()
        self._longkeys: set[int] = set()
        self.on_raw: Optional[Callable[[int, bytes], None]] = None
        self.on_disconnect: Optional[Callable[[], None]] = None
        self._fd = -1
        self._evfd = -1
        self._buttons = 0
        self._motion = Motion()
        self._pending_translation = None  # anciens modèles : rapport 1 puis 2
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    # ---- ouverture / fermeture -------------------------------------------------
    def open(self):
        self._fd = os.open(self.info.hidraw, os.O_RDWR | os.O_NONBLOCK)
        if self.grab and self.info.event:
            self._grab_evdev()
        log.info("ouvert %s (%s)", self.info.hidraw, self.info.name)

    def _grab_evdev(self):
        """EVIOCGRAB sur le noeud evdev : le noyau cesse de générer les
        mouvements de souris/joystick pour ce device (le curseur ne saute plus).
        Le flux hidraw n'est pas affecté."""
        EVIOCGRAB = (1 << 30) | (4 << 16) | (ord("E") << 8) | 0x90
        try:
            self._evfd = os.open(self.info.event, os.O_RDONLY | os.O_NONBLOCK)
            fcntl.ioctl(self._evfd, EVIOCGRAB, 1)
            log.info("evdev %s capturé (émulation souris neutralisée)", self.info.event)
        except OSError as e:
            log.warning("impossible de capturer %s : %s", self.info.event, e)

    def close(self):
        if self._loop and self._fd >= 0:
            self._loop.remove_reader(self._fd)
        for fd in (self._fd, self._evfd):
            if fd >= 0:
                try: os.close(fd)
                except OSError: pass
        self._fd = self._evfd = -1

    # ---- asyncio -------------------------------------------------------------
    def attach(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop
        loop.add_reader(self._fd, self._readable)

    def _readable(self):
        try:
            while True:
                data = os.read(self._fd, 64)
                if not data:
                    break
                self._handle_report(data)
        except BlockingIOError:
            return
        except OSError as e:
            log.warning("lecture %s : %s (déconnexion ?)", self.info.hidraw, e)
            self.close()
            if self.on_disconnect:
                self.on_disconnect()

    # ---- décodage --------------------------------------------------------------
    def _handle_report(self, data: bytes):
        rid = data[0]
        if rid == 0x01:
            if len(data) >= 13:            # Enterprise & modèles récents : 6 axes
                vals = struct.unpack("<6h", data[1:13])
                self._motion = Motion(*vals)
                self._emit_motion()
            elif len(data) >= 7:           # anciens modèles : translation seule
                self._pending_translation = struct.unpack("<3h", data[1:7])
        elif rid == 0x02 and len(data) >= 7:   # anciens modèles : rotation
            t = self._pending_translation or (0, 0, 0)
            r = struct.unpack("<3h", data[1:7])
            self._motion = Motion(*t, *r)
            self._emit_motion()
        elif rid == 0x03 and len(data) >= 3:
            bits = int.from_bytes(data[1:], "little")
            changed = bits ^ self._buttons
            self._buttons = bits
            if self.on_button:
                for i in range(32):
                    if changed & (1 << i):
                        self.on_button(i, bool(bits & (1 << i)))
        elif rid in (0x1C, 0x1D) and len(data) >= 3:
            n = (len(data) - 1) // 2
            codes = {c for c in struct.unpack(f"<{n}H", data[1:1 + 2 * n]) if c}
            current = self._keys if rid == 0x1C else self._longkeys
            cb = self.on_key if rid == 0x1C else self.on_longpress
            for c in sorted(codes - current):
                if cb: cb(c, True)
            for c in sorted(current - codes):
                if cb: cb(c, False)
            if rid == 0x1C: self._keys = codes
            else: self._longkeys = codes
        else:
            if self.on_raw:
                self.on_raw(rid, data[1:])

    def _emit_motion(self):
        if self.on_motion:
            self.on_motion(self._motion)

    # ---- sorties ---------------------------------------------------------------
    def set_leds(self, on: bool):
        """Rapport de sortie 0x04 : 2 bits LED (anneau lumineux)."""
        try:
            os.write(self._fd, bytes([0x04, 0x03 if on else 0x00]))
        except OSError as e:
            log.warning("LED : %s", e)

    def get_feature(self, rid: int, size: int) -> Optional[bytes]:
        buf = bytearray(size + 1); buf[0] = rid
        try:
            fcntl.ioctl(self._fd, HIDIOCGFEATURE(len(buf)), buf, True)
            return bytes(buf)
        except OSError:
            return None

    def set_feature(self, payload: bytes):
        fcntl.ioctl(self._fd, HIDIOCSFEATURE(len(payload)), bytearray(payload), True)

    @property
    def buttons(self) -> int:
        return self._buttons


async def _demo():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    devs = enumerate_devices()
    if not devs:
        raise SystemExit("aucun SpaceMouse détecté")
    dev = SpaceMouse(devs[0])
    dev.on_motion = lambda m: print(f"\rAXES {m.as_tuple()}      ", end="", flush=True)
    dev.on_button = lambda i, p: print(f"\nBIT {i+1} {'appui' if p else 'relâché'}")
    dev.on_key = lambda c, p: print(f"\nTOUCHE code={c} (0x{c:02x}) {'appui' if p else 'relâché'}")
    dev.on_longpress = lambda c, p: print(f"\nAPPUI LONG code={c} {'début' if p else 'fin'}")
    dev.on_raw = lambda rid, d: print(f"\nRAW {rid:#04x} {d.hex(' ')}")
    dev.open()
    dev.attach(asyncio.get_running_loop())
    print(f"{dev.info.name} : {dev.info.hidraw} evdev={dev.info.event} usb={dev.info.usb_path}")
    await asyncio.Event().wait()

if __name__ == "__main__":
    try:
        asyncio.run(_demo())
    except KeyboardInterrupt:
        pass
