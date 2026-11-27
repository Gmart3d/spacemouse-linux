"""Détection de l'application active (pour les profils par logiciel).

Sources, par ordre de préférence :
  1. Extension GNOME Shell « SpaceMouse Focus » (Wayland et X11) via D-Bus
     org.spacemouse.Focus, signal FocusChanged(wm_class, title, pid).
  2. X11 : xdotool getactivewindow (session X11 uniquement).
Le résultat est un FocusInfo(wm_class, title, pid, exe) ; exe est lu dans
/proc/<pid>/exe ou /proc/<pid>/cmdline, ce qui permet de reconnaître aussi les
programmes Wine (Rhino.exe, bricscad…) dont le wm_class est parfois générique.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable, Optional

log = logging.getLogger("spacemouse.appdetect")


@dataclass(frozen=True)
class FocusInfo:
    wm_class: str = ""
    title: str = ""
    pid: int = 0
    exe: str = ""

    def matches(self, pattern: str) -> bool:
        """pattern insensible à la casse, testé sur wm_class, exe et titre."""
        p = pattern.lower()
        return p in self.wm_class.lower() or p in self.exe.lower() or p in self.title.lower()


def _exe_for_pid(pid: int) -> str:
    if pid <= 0:
        return ""
    try:
        exe = os.path.basename(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        exe = ""
    # Programmes Wine : exe = wine64-preloader, le vrai nom est dans cmdline
    if exe.startswith("wine") or not exe:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
            for a in args:
                a = a.decode(errors="replace")
                if a.lower().endswith(".exe"):
                    return os.path.basename(a.replace("\\", "/"))
        except OSError:
            pass
    return exe


class AppDetector:
    def __init__(self, on_change: Callable[[FocusInfo], None]):
        self.on_change = on_change
        self.current = FocusInfo()
        self._task: Optional[asyncio.Task] = None
        self._glib_task: Optional[asyncio.Task] = None

    async def start(self):
        if await self._start_dbus():
            log.info("détection via extension GNOME (D-Bus)")
            return
        if os.environ.get("XDG_SESSION_TYPE") == "x11" and shutil.which("xdotool"):
            log.info("détection via xdotool (X11)")
            self._task = asyncio.create_task(self._poll_x11())
            return
        log.warning("aucune source de focus : installe l'extension GNOME « SpaceMouse Focus »")

    def stop(self):
        for t in (self._task, self._glib_task):
            if t:
                t.cancel()

    # ---- D-Bus (extension GNOME) --------------------------------------------
    async def _start_dbus(self) -> bool:
        try:
            from gi.repository import Gio, GLib  # type: ignore
        except ImportError:
            return False
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            proxy = Gio.DBusProxy.new_sync(bus, Gio.DBusProxyFlags.NONE, None,
                                           "org.spacemouse.Focus", "/org/spacemouse/Focus",
                                           "org.spacemouse.Focus", None)
            if not proxy.get_name_owner():
                return False
        except GLib.Error as e:
            log.debug("D-Bus indisponible : %s", e)
            return False

        loop = asyncio.get_running_loop()

        def on_signal(_proxy, _sender, signal, params):
            if signal == "FocusChanged":
                wm_class, title, pid = params.unpack()
                loop.call_soon_threadsafe(self._set, FocusInfo(wm_class, title, pid, _exe_for_pid(pid)))
        proxy.connect("g-signal", on_signal)
        self._proxy = proxy
        res = proxy.call_sync("Get", None, Gio.DBusCallFlags.NONE, -1, None)
        wm_class, title, pid = res.unpack()
        self._set(FocusInfo(wm_class, title, pid, _exe_for_pid(pid)))
        self._proxy = proxy  # garder la référence
        self._glib_task = asyncio.create_task(self._pump_glib())
        return True

    async def _pump_glib(self):
        """Fait tourner la boucle GLib pour recevoir les signaux D-Bus."""
        from gi.repository import GLib  # type: ignore
        ctx = GLib.MainContext.default()
        while True:
            while ctx.pending():
                ctx.iteration(False)
            await asyncio.sleep(0.05)

    def get_pointer(self):
        """Position réelle du curseur via l'extension GNOME (None si indisponible).
        Sert au recentrage exact des glissers émulés (l'accélération du pointeur
        rend les déplacements relatifs non inversibles)."""
        proxy = getattr(self, "_proxy", None)
        if proxy is None:
            return None
        try:
            from gi.repository import Gio  # type: ignore
            res = proxy.call_sync("GetPointer", None, Gio.DBusCallFlags.NONE, 25, None)
            x, y = res.unpack()
            return (int(x), int(y))
        except Exception:  # noqa: BLE001
            return None

    # ---- X11 -----------------------------------------------------------------
    async def _poll_x11(self):
        while True:
            try:
                out = subprocess.run(["xdotool", "getactivewindow", "getwindowclassname",
                                      "getwindowname", "getwindowpid"],
                                     capture_output=True, text=True, timeout=1).stdout.splitlines()
                if len(out) >= 3:
                    pid = int(out[2]) if out[2].isdigit() else 0
                    self._set(FocusInfo(out[0], out[1], pid, _exe_for_pid(pid)))
            except Exception as e:  # noqa: BLE001
                log.debug("xdotool : %s", e)
            await asyncio.sleep(0.3)

    def _set(self, info: FocusInfo):
        if info != self.current:
            self.current = info
            log.debug("focus : %s", info)
            self.on_change(info)


if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG, format="%(message)s")
    async def main():
        det = AppDetector(lambda i: print("FOCUS", i))
        await det.start()
        await asyncio.Event().wait()
    asyncio.run(main())
