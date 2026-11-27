"""Daemon SpaceMouse : assemble device, profils, détection d'application,
injection clavier, serveur spacenavd (Blender/FreeCAD), menus radiaux.

Lancement : python3 -m daemon.main   (depuis la racine du projet)
Options   : --config CHEMIN  --verbose  --no-grab
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import keymap  # noqa: E402
from daemon.appdetect import AppDetector, FocusInfo  # noqa: E402
from daemon.device import SpaceMouse, Motion, enumerate_devices  # noqa: E402
from daemon import models  # noqa: E402
from daemon.keyinject import KeyInjector, parse_chord  # noqa: E402
from daemon.profiles import Config, Profile, DeviceSettings, Action, CONFIG_PATH  # noqa: E402
from daemon.scrollemu import AbsPanBackend, OrbitEmulator, ScrollEmulator  # noqa: E402
from daemon.spnav_server import SpnavServer, SpnavDevInfo  # noqa: E402
from daemon.x11magellan import X11Magellan  # noqa: E402
from daemon.vhid import VirtualSpaceMouse  # noqa: E402

log = logging.getLogger("spacemouse")
AXIS_RANGE = 350.0
GUI_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "gui", "spacemouse_settings.py")


class Daemon:
    def __init__(self, config_path: str, grab: bool = True):
        self.base_config_path = config_path
        self.config_path = config_path
        self.model: models.Model = models.for_usb(0x256F, 0xC633)
        self.grab = grab
        self.config = Config.load(config_path)
        self._config_mtime = self._mtime()
        self.device: SpaceMouse | None = None
        self.focus = FocusInfo()
        self.profile: Profile = self.config.profile_for(None)
        self.settings: DeviceSettings = self.config.settings_for(self.profile)
        self.speed_factor = 1.0          # modifié par speed_up / speed_down
        self.lock_t = self.lock_r = False
        self.held_chords: dict[str, str] = {}   # bouton -> accord maintenu
        self.injector: KeyInjector | None = None
        self.scroller: ScrollEmulator | None = None
        self.orbiter: OrbitEmulator | None = None
        self.pan2d: OrbitEmulator | None = None
        self.x11: X11Magellan | None = None
        self.spnav: SpnavServer | None = None
        self.radial = None
        self.radial_button: str | None = None
        self.radial_profile: Profile | None = None
        self.vhid: VirtualSpaceMouse | None = None
        self._focus_event: asyncio.Event | None = None
        self._last_motion_t = time.monotonic()
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- démarrage --------------------------------------------------------------
    async def run(self):
        self._loop = asyncio.get_running_loop()
        try:
            self.injector = KeyInjector()
        except Exception as e:  # noqa: BLE001
            log.error("uinput indisponible (%s) : pas d'injection clavier", e)
        try:
            self.scroller = ScrollEmulator()
            self.orbiter = OrbitEmulator()
            self.orbiter.loop = self._loop
            self.pan2d = OrbitEmulator(pan_only=True, zoom_ctrl=True, pixels_per_sec=1100.0)
            self.pan2d.loop = self._loop
        except Exception as e:  # noqa: BLE001
            log.error("uinput indisponible (%s) : pas d'émulation molette/orbite", e)
        m = self.model
        self.spnav = SpnavServer(dev_info=SpnavDevInfo(name="3Dconnexion " + m.name,
                                                       nbuttons=len(m.buttons), type=m.spnav_type))
        try:
            path = await self.spnav.start()
            log.info("serveur spacenavd sur %s", path)
        except Exception as e:  # noqa: BLE001
            log.error("serveur spacenavd : %s", e); self.spnav = None
        try:
            self.vhid = VirtualSpaceMouse()
            self.vhid.create(self._loop)
        except OSError as e:
            log.warning("SpaceMouse virtuel indisponible (%s) : les applications Wine liront le vrai device", e)
            self.vhid = None
        try:
            self.x11 = X11Magellan()
            self.x11.start(self._loop)
            self.x11.on_client_change = lambda n: log.info("clients X11 Magellan : %d", n)
            log.info("protocole X11 Magellan actif (BricsCAD…)")
        except Exception as e:  # noqa: BLE001
            log.warning("protocole X11 Magellan indisponible : %s", e)
            self.x11 = None
        self.detector = AppDetector(self._on_focus)
        await self.detector.start()
        # Pointeur absolu pour les glissers émulés : sans accélération ni dérive.
        # Activé sur écran unique (le mappage multi-écrans sera ajouté au besoin).
        try:
            import gi  # type: ignore
            gi.require_version("Gtk", "4.0")
            from gi.repository import Gdk, Gtk  # type: ignore
            Gtk.init()
            display = Gdk.Display.get_default()
            mons = display.get_monitors() if display else None
            if mons and mons.get_n_items() == 1:
                geo = mons.get_item(0).get_geometry()
                backend = AbsPanBackend(geo.width, geo.height)
                for emu in (self.orbiter, self.pan2d):
                    if emu is not None:
                        emu.abs_backend = backend
                        emu.get_pointer = self.detector.get_pointer
                log.info("glissers émulés en mode pointeur absolu (%dx%d)", geo.width, geo.height)
            else:
                log.info("multi-écrans ou affichage inconnu : glissers en mode relatif")
        except Exception as e:  # noqa: BLE001
            log.warning("pointeur absolu indisponible : %s", e)
        try:
            from daemon.radial import RadialOverlay
            import gi; from gi.repository import Gtk  # noqa
            Gtk.init()
            self.radial = RadialOverlay()
            asyncio.create_task(self._pump_glib())
        except Exception as e:  # noqa: BLE001
            log.warning("menus radiaux indisponibles : %s", e)
        asyncio.create_task(self._watch_config())
        asyncio.create_task(self._emu_ticker())
        await self._device_loop()

    async def _emu_ticker(self):
        """Horloge à 90 Hz des émulateurs 2D/orbite : mouvement régulier même quand
        le capteur, tenu en butée constante, n'envoie plus de rapports HID."""
        while True:
            try:
                mode = self.profile.motion_mode
                if mode == "scroll" and self.scroller:
                    self.scroller.tick()
                elif mode == "orbit" and self.orbiter:
                    self.orbiter.tick()
                elif mode == "pan2d" and self.pan2d:
                    self.pan2d.tick()
            except Exception as e:  # noqa: BLE001
                log.exception("ticker émulation : %s", e)
                await asyncio.sleep(1)
            await asyncio.sleep(1 / 90)

    async def _pump_glib(self):
        from gi.repository import GLib
        ctx = GLib.MainContext.default()
        while True:
            while ctx.pending():
                ctx.iteration(False)
            await asyncio.sleep(0.016)

    async def _device_loop(self):
        while True:
            if self.device is None:
                devs = enumerate_devices()
                if devs:
                    dev = SpaceMouse(devs[0], grab=self.grab)
                    try:
                        dev.open()
                    except OSError as e:
                        log.error("ouverture %s : %s", devs[0].hidraw, e)
                        await asyncio.sleep(3); continue
                    self.model = models.for_usb(dev.info.vendor, dev.info.product)
                    log.info("modèle détecté : %s (%04x:%04x)", self.model.name, dev.info.vendor, dev.info.product)
                    self._switch_config_for_model(self.model)
                    dev.on_motion = self._on_motion
                    dev.on_key = self._on_key
                    dev.on_button = self._on_bit
                    dev.on_longpress = self._on_longpress
                    dev.on_disconnect = self._on_disconnect
                    dev.attach(self._loop)
                    self.device = dev
                    self._apply_device_settings()
                    if self.spnav:
                        self.spnav.send_dev_event(0)
                    log.info("SpaceMouse prêt (%s)", dev.info.name)
            await asyncio.sleep(2)

    def _on_disconnect(self):
        log.warning("SpaceMouse déconnecté")
        self.device = None
        if self.spnav:
            self.spnav.send_dev_event(1)

    # ---- configuration -----------------------------------------------------------
    def _switch_config_for_model(self, model: models.Model):
        """Charge le fichier de réglages propre au modèle branché (créé au besoin).
        Chaque modèle garde ainsi ses réglages quand on change de SpaceMouse."""
        path = models.config_path_for(model, self.base_config_path)
        fresh = not os.path.exists(path)
        if path == self.config_path and not fresh and self.config is not None:
            return
        self.config_path = path
        self.config = Config.load(path)
        if fresh:
            _adapt_new_config(self.config, model)
            self.config.save(path)
        self._config_mtime = self._mtime()
        log.info("réglages du modèle %s : %s", model.id, path)
        self._select_profile()

    def _mtime(self):
        try: return os.stat(self.config_path).st_mtime
        except OSError: return 0

    async def _watch_config(self):
        while True:
            await asyncio.sleep(1)
            m = self._mtime()
            if m != self._config_mtime:
                self._config_mtime = m
                try:
                    self.config = Config.load(self.config_path)
                    self._select_profile()
                    log.info("configuration rechargée")
                except Exception as e:  # noqa: BLE001
                    log.error("config invalide : %s", e)

    def _on_focus(self, info: FocusInfo):
        self.focus = info
        if self._focus_event is None:
            self._focus_event = asyncio.Event()
        ours = "SpaceMouse" in (info.title or "")
        if not ours:
            # l'application a repris le focus : débloque l'injection et sélectionne son profil
            self._focus_event.set()
            self._select_profile()

    def _select_profile(self):
        p = self.config.profile_for(self.focus)
        if p.id != self.profile.id:
            log.info("profil actif : %s (%s)", p.name, self.focus.exe or self.focus.wm_class)
        if p.id != self.profile.id:
            if self.scroller: self.scroller.idle()
            if self.orbiter: self.orbiter.idle()
            if self.pan2d: self.pan2d.idle()
        self.profile = p
        self.settings = self.config.settings_for(p)
        self._apply_device_settings()

    def _apply_device_settings(self):
        if not self.device:
            return
        self.device.set_leds(self.settings.led)
        # durée d'appui long (feature 0x15, unités de 4 ms)
        try:
            self.device.set_feature(bytes([0x15, max(1, min(255, self.settings.longpress_ms // 4))]))
        except OSError:
            pass

    # ---- mouvement --------------------------------------------------------------
    def _on_motion(self, m: Motion):
        now = time.monotonic()
        period = int((now - self._last_motion_t) * 1000)
        self._last_motion_t = now
        if self.radial and self.radial.is_open:
            self.radial.motion(m.tx, m.ty)
            return
        s = self.settings
        vals = list(m.as_tuple())
        dz = s.deadzone * AXIS_RANGE
        out = []
        for i, a in enumerate(("tx", "ty", "tz", "rx", "ry", "rz")):
            v = float(vals[i])
            if abs(v) < dz:
                v = 0.0
            else:
                v = (abs(v) - dz) / (AXIS_RANGE - dz) * AXIS_RANGE * (1 if v > 0 else -1)
            v *= s.speed * s.axis_speed.get(a, 1.0) * self.speed_factor
            if s.invert.get(a):
                v = -v
            out.append(v)
        if s.swap_yz:
            out[1], out[2], out[4], out[5] = out[2], out[1], out[5], out[4]
        if s.lock_translation or self.lock_t:
            out[0] = out[1] = out[2] = 0.0
        if s.lock_rotation or self.lock_r:
            out[3] = out[4] = out[5] = 0.0
        if s.dominant:
            k = max(range(6), key=lambda i: abs(out[i]))
            out = [out[i] if i == k else 0.0 for i in range(6)]
        if self.profile.motion_mode == "scroll":
            if self.scroller:
                self.scroller.motion(*out)
                if all(v == 0 for v in out):
                    self.scroller.idle()
            return
        if self.profile.motion_mode == "orbit":
            if self.orbiter:
                self.orbiter.motion(*out)
                if all(v == 0 for v in out):
                    self.orbiter.idle()
            return
        if self.profile.motion_mode == "pan2d":
            if self.pan2d:
                self.pan2d.motion(*out)
                if all(v == 0 for v in out):
                    self.pan2d.idle()
            return
        if self.vhid:
            self.vhid.send_motion(*out)
        if self.spnav:
            tx, ty, tz, rx, ry, rz = out
            # convention spacenavd pour le SpaceMouse Enterprise (DF_SWAPYZ | DF_INVYZ)
            self.spnav.send_motion(int(tx), int(-tz), int(-ty), int(rx), int(-rz), int(-ry), period)
        if self.x11 and self.x11.clients:
            tx, ty, tz, rx, ry, rz = out
            self.x11.send_motion(int(tx), int(-tz), int(-ty), int(rx), int(-rz), int(-ry), period)

    # ---- boutons ----------------------------------------------------------------
    def _on_key(self, code: int, pressed: bool):
        name = self.model.name_override.get(code) or keymap.name_for(code)
        if pressed:
            log.info("bouton %s (profil %s)", name, self.profile.id)
        # menu radial ouvert : nouvel appui sur le même bouton = activer la sélection
        # (ou fermer s'il n'y a pas de sélection) ; ESC = fermer. Les autres boutons sont ignorés.
        if self.radial and self.radial.is_open:
            if pressed and name == self.radial_button:
                self.radial.activate_selected(); self.radial_button = None; self.radial_profile = None
            elif pressed and name == "ESC":
                self.radial.close(); self.radial_button = None; self.radial_profile = None
            elif pressed:
                # autre bouton assigné à un menu radial : on bascule directement sur ce menu
                prof = self.radial_profile or self.profile
                other = prof.buttons.get(name)
                if other is not None and other.type == "radial":
                    self._open_radial(str(other.value), name)
            return
        # Un bouton avec une action assignée est toujours géré par le driver ; les autres
        # sont transmis à l'application (plugin Rhino, Blender…). buttons_mode est ignoré.
        action = self.profile.buttons.get(name)
        if action is None or action.type == "none":
            self._forward_button(code, pressed)
            return
        self._run_action(action, pressed, name)

    def _forward_button(self, code: int, pressed: bool):
        """Bouton non capturé par le driver : transmis aux applications (socket spacenavd
        pour Blender/FreeCAD, device HID virtuel pour les plugins Wine)."""
        idx = keymap.CODE_TO_SPNAV_INDEX.get(code) if self.model.v3_reports else code - 1
        if self.spnav and idx is not None:
            self.spnav.send_button(idx, pressed)
        if self.x11 and self.x11.clients and idx is not None:
            self.x11.send_button(idx, pressed)
        if self.vhid:
            self.vhid.send_key(code, pressed)

    def _on_bit(self, bit: int, pressed: bool):
        """Rapport 0x03 (bitmap) : seuls les modèles sans rapport 0x1C l'utilisent
        (bit du bitmap = code V3DK - 1). L'Enterprise est servi par _on_key."""
        if self.model.v3_reports:
            return
        self._on_key(bit + 1, pressed)

    def _on_longpress(self, code: int, pressed: bool):
        name = keymap.name_for(code)
        alt = keymap.LONGPRESS_ALT.get(name, name + "_LONG")
        action = self.profile.buttons.get(alt)
        if action and action.type != "none":
            self._run_action(action, pressed, alt)
        elif pressed:
            log.debug("appui long %s (aucune action)", alt)

    def _run_action(self, a: Action, pressed: bool, name: str):
        t = a.type
        if pressed:
            log.info("action %s : %s %s", name, t, a.label or a.value)
        if t == "key":
            mods, key = parse_chord(str(a.value))
            if not mods and key in (29, 42, 56, 125, 100):   # ctrl/shift/alt/super/altgr seuls : maintien
                if self.injector:
                    (self.injector.press if pressed else self.injector.release)(str(a.value))
            elif pressed and self.injector:
                asyncio.create_task(self.injector.tap(str(a.value)))
        elif t == "macro" and pressed and self.injector:
            asyncio.create_task(self.injector.run_macro(list(a.value or []), char_delay_ms=self.settings.macro_char_delay_ms))
        elif t == "text" and pressed and self.injector:
            asyncio.create_task(self.injector.type_text(str(a.value), delay_ms=self.settings.macro_char_delay_ms))
        elif t == "command" and pressed:
            subprocess.Popen(str(a.value), shell=True, start_new_session=True)
        elif t == "radial" and pressed:
            self._open_radial(str(a.value), name)
        elif t == "driver" and pressed:
            self._driver_action(str(a.value))

    def _open_radial(self, menu_id: str, button: str):
        prof = self.radial_profile if (self.radial and self.radial.is_open and self.radial_profile) else self.profile
        self.radial_profile = prof
        self.radial_button = button
        menu = prof.radial_menus.get(menu_id)
        if not menu or not self.radial:
            log.warning("menu radial %r introuvable", menu_id); return
        self.radial_button = button
        labels = [i.label or (str(i.value) if i.value else "") for i in menu.items]
        icons = None
        try:
            from daemon.icons import icon_for
            app = prof.id if prof.id in ("rhino", "bricscad", "blender") else None
            if app:
                icons = [icon_for(app, i.to_dict(), size=48, dark=True) for i in menu.items]
        except Exception as e:  # noqa: BLE001
            log.debug("icônes : %s", e)
        def activate(idx):
            asyncio.create_task(self._run_after_focus_back(menu.items[idx], f"{menu_id}[{idx}]"))
        self.radial.open(menu.title or menu_id, labels, activate, icons,
                         size=self.settings.radial_size, opacity=self.settings.radial_opacity,
                         show_labels=self.settings.radial_show_labels, show_icons=self.settings.radial_show_icons)

    async def _run_after_focus_back(self, action: Action, name: str, timeout: float = 0.6):
        """Après fermeture du menu radial, attend que l'application reprenne le focus
        (signal de l'extension GNOME) avant d'injecter les touches, sinon elles partent
        dans le vide ou sont mises en attente."""
        if action.type in ("key", "macro", "text") and self._focus_event is not None:
            self._focus_event.clear()
            try:
                await asyncio.wait_for(self._focus_event.wait(), timeout)
            except asyncio.TimeoutError:
                pass
            await asyncio.sleep(0.03)
        self._run_action(action, True, name)

    def _driver_action(self, what: str):
        if what == "fit":
            self._forward_button(keymap.NAME_TO_CODE["FIT"], True); self._forward_button(keymap.NAME_TO_CODE["FIT"], False)
        elif what == "lock_rotation":
            self.lock_r = not self.lock_r; log.info("verrou rotation %s", self.lock_r)
        elif what == "lock_translation":
            self.lock_t = not self.lock_t; log.info("verrou translation %s", self.lock_t)
        elif what == "dominant":
            self.settings.dominant = not self.settings.dominant
        elif what == "speed_up":
            self.speed_factor = min(4.0, self.speed_factor * 1.25); log.info("vitesse x%.2f", self.speed_factor)
        elif what == "speed_down":
            self.speed_factor = max(0.1, self.speed_factor / 1.25); log.info("vitesse x%.2f", self.speed_factor)
        elif what == "led_toggle":
            self.settings.led = not self.settings.led; self._apply_device_settings()
        elif what == "open_settings":
            env = dict(os.environ, SPACEMOUSE_CONFIG=self.base_config_path)
            subprocess.Popen([sys.executable, GUI_SCRIPT], start_new_session=True, env=env)
        else:
            log.warning("action driver inconnue : %s", what)


def _adapt_new_config(cfg: Config, model: models.Model):
    """Config créée pour un modèle : ne garder que ses boutons et donner des
    valeurs par défaut utiles aux modèles à deux boutons."""
    allowed = set(model.buttons)
    for p in cfg.profiles:
        p.buttons = {k: v for k, v in p.buttons.items() if k in allowed}
        if len(model.buttons) <= 2:
            first_menu = next(iter(p.radial_menus), None)
            if first_menu and "1" not in p.buttons:
                from daemon.profiles import Action
                p.buttons["1"] = Action("radial", first_menu, "Menu radial")
            if "2" not in p.buttons:
                from daemon.profiles import Action
                p.buttons["2"] = Action("driver", "fit", "Ajuster")


def main():
    ap = argparse.ArgumentParser(description="Daemon SpaceMouse")
    ap.add_argument("--config", default=os.environ.get("SPACEMOUSE_CONFIG", CONFIG_PATH))
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--no-grab", action="store_true", help="ne pas neutraliser l'émulation souris du noyau")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    d = Daemon(args.config, grab=not args.no_grab)
    loop = asyncio.new_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, loop.stop)
    try:
        loop.run_until_complete(d.run())
    except RuntimeError:
        pass
    finally:
        for t in asyncio.all_tasks(loop):
            t.cancel()
        try:
            loop.run_until_complete(asyncio.gather(*asyncio.all_tasks(loop), return_exceptions=True))
        except Exception:  # noqa: BLE001
            pass
        if d.device: d.device.close()
        if d.injector: d.injector.close()
        if d.scroller: d.scroller.close()
        if d.orbiter: d.orbiter.close()
        if d.pan2d: d.pan2d.close()
        if d.x11:
            try: d.x11.stop()
            except Exception: pass
        if d.vhid: d.vhid.destroy()
        log.info("arrêt")


if __name__ == "__main__":
    main()
