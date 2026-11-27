"""Émulation 2D pour les applications sans support 3D (Scribus, navigateurs,
visionneuses PDF…) : le capteur pilote le défilement et le zoom.

Mapping par défaut :
  pousser/tirer (ty)   -> défilement vertical
  gauche/droite (tx)   -> défilement horizontal
  monter/descendre (tz)-> zoom (Ctrl + molette, convention de la plupart des applis)

Sortie via un périphérique uinput « molette haute résolution » (REL_WHEEL_HI_RES,
120 unités par cran) : défilement fluide sous GNOME/libinput.
"""
from __future__ import annotations

import logging
import time

import evdev
from evdev import ecodes as e

log = logging.getLogger("spacemouse.scroll")

AXIS_RANGE = 350.0
NOTCH = 120           # unités hi-res par cran de molette


class ScrollEmulator:
    def __init__(self, notches_per_sec: float = 9.0, deadzone: float = 0.06):
        caps = {
            e.EV_REL: [e.REL_WHEEL, e.REL_HWHEEL, e.REL_WHEEL_HI_RES, e.REL_HWHEEL_HI_RES],
            e.EV_KEY: [e.KEY_LEFTCTRL, e.BTN_MIDDLE],
        }
        self.ui = evdev.UInput(caps, name="SpaceMouse scroll wheel", vendor=0x256F, product=0x0002, version=1)
        self.rate = notches_per_sec
        self.deadzone = deadzone
        self._acc_v = self._acc_h = self._acc_z = 0.0   # accumulateurs en unités hi-res
        self._emitted_v = self._emitted_h = self._emitted_z = 0  # crans entiers déjà émis
        self._ctrl_held = False
        self._last = time.monotonic()
        self._mode = "scroll"            # "scroll" ou "zoom", avec hystérésis
        self._mode_since = 0.0
        self._sm = [0.0, 0.0, 0.0]       # valeurs lissées (v, h, z)
        # instrumentation : gaps des rapports capteur et des émissions molette
        self._stat_hid: list[float] = []
        self._stat_out: list[float] = []
        self._stat_t = 0.0

    def close(self):
        self._set_ctrl(False)
        self.ui.close()

    # ------------------------------------------------------------------
    def motion(self, tx: float, ty: float, tz: float, rx: float, ry: float, rz: float):
        """Mémorise la consigne ; l'émission est faite par tick() à cadence fixe."""
        nv = max(-1.0, min(1.0, -ty / AXIS_RANGE))
        nh = max(-1.0, min(1.0, tx / AXIS_RANGE))
        nz = max(-1.0, min(1.0, -tz / AXIS_RANGE))
        mag = (nv * nv + nh * nh) ** 0.5
        if mag < self.deadzone:
            v = h = 0.0
        else:
            k = ((mag - self.deadzone) / (1 - self.deadzone)) ** 1.2 / mag
            v, h = nv * k, nh * k
        if abs(nz) < self.deadzone:
            z = 0.0
        else:
            z = (((abs(nz) - self.deadzone) / (1 - self.deadzone)) ** 1.2) * (1 if nz > 0 else -1)
        self._target = (v, h, z)
        now = time.monotonic()
        if getattr(self, "_report_t", 0):
            self._stat_hid.append(now - self._report_t)
        self._report_t = now

    def tick(self):
        """À appeler à cadence fixe (~90 Hz) : intègre la consigne et émet.
        Le mouvement reste régulier même quand le capteur, immobile en butée,
        n'envoie plus de rapports (il ne signale que les changements)."""
        now = time.monotonic()
        dt = min(0.05, now - self._last)
        self._last = now
        v, h, z = getattr(self, "_target", (0.0, 0.0, 0.0))
        age = now - getattr(self, "_report_t", 0)
        if age > 0.15:          # trou radio Bluetooth : fondu sur 300 ms au lieu d'une coupure
            fade = max(0.0, 1.0 - (age - 0.15) / 0.30)
            v *= fade; h *= fade; z *= fade
        a = min(1.0, dt * 14)
        self._sm[0] += (v - self._sm[0]) * a
        self._sm[1] += (h - self._sm[1]) * a
        self._sm[2] += (z - self._sm[2]) * a
        sv, sh, sz = self._sm
        want = "zoom" if abs(sz) > max(abs(sv), abs(sh)) * 1.6 + 0.04 else "scroll"
        if want != self._mode:
            if now - self._mode_since > 0.08:
                self._mode = want
                self._mode_since = now
                if want == "scroll":
                    self._acc_z = 0.0
                else:
                    self._acc_v = self._acc_h = 0.0
        else:
            self._mode_since = now
        if self._mode == "zoom":
            self._acc_z += z * self.rate * 0.6 * NOTCH * dt
        else:
            self._acc_v += v * self.rate * NOTCH * dt
            self._acc_h += h * self.rate * NOTCH * dt
        self._flush()
        # statistiques toutes les 3 s d'activité
        if (v or h or z):
            self._stat_out.append(now)
            if self._stat_t == 0:
                self._stat_t = now
            elif now - self._stat_t > 3.0:
                hid = sorted(x * 1000 for x in self._stat_hid[-400:])
                outs = self._stat_out[-400:]
                og = sorted((b - a) * 1000 for a, b in zip(outs, outs[1:]))
                def med(l): return round(l[len(l)//2], 1) if l else None
                log.debug("stats scroll : %d rapports capteur (gap méd %s ms, max %s ms) ; %d ticks émis (gap méd %s ms, max %s ms)",
                         len(hid), med(hid), round(hid[-1],1) if hid else None,
                         len(og)+1, med(og), round(og[-1],1) if og else None)
                self._stat_hid.clear(); self._stat_out.clear(); self._stat_t = now

    def idle(self):
        """Appelé quand le capteur revient au repos : relâche Ctrl."""
        self._target = (0.0, 0.0, 0.0)
        self._acc_v = self._acc_h = self._acc_z = 0.0
        self._flush(final=True)

    # ------------------------------------------------------------------
    def _flush(self, final: bool = False):
        wrote = False
        if self._mode == "zoom" and not final:
            self._set_ctrl(True)
            wrote |= self._emit(e.REL_WHEEL_HI_RES, e.REL_WHEEL, "_acc_z")
        else:
            self._set_ctrl(False)
            wrote |= self._emit(e.REL_WHEEL_HI_RES, e.REL_WHEEL, "_acc_v")
            wrote |= self._emit(e.REL_HWHEEL_HI_RES, e.REL_HWHEEL, "_acc_h")
        if final:
            self._set_ctrl(False)
            self._mode = "scroll"
            self._sm = [0.0, 0.0, 0.0]
        if wrote:
            self.ui.syn()

    def _emit(self, code_hi, code_lo, acc_name) -> bool:
        acc = getattr(self, acc_name)
        step = int(acc)
        if step == 0:
            return False
        setattr(self, acc_name, acc - step)
        self.ui.write(e.EV_REL, code_hi, step)
        # compat applis sans hi-res : un REL_WHEEL par tranche de 120 accumulée
        name = "_emitted" + acc_name[4:]
        total = getattr(self, name) + step
        notches, rem = divmod(total, NOTCH) if total >= 0 else (-((-total) // NOTCH), total % NOTCH - (NOTCH if total % NOTCH else 0))
        if notches:
            self.ui.write(e.EV_REL, code_lo, notches)
        setattr(self, name, total - notches * NOTCH)
        return True

    def _set_ctrl(self, held: bool):
        if held == self._ctrl_held:
            return
        self.ui.write(e.EV_KEY, e.KEY_LEFTCTRL, 1 if held else 0)
        self.ui.syn()
        self._ctrl_held = held


class AbsPanBackend:
    """Pointeur virtuel ABSOLU (même principe que la souris d'une machine
    virtuelle QEMU) : les positions sont envoyées en coordonnées écran, le
    compositeur n'applique AUCUNE accélération. Le glisser émulé revient donc
    exactement à son point d'origine à chaque recyclage : zéro dérive.

    L'origine du geste est prise au centre d'un petit carré autour de la
    position du curseur fournie par le daemon de manière asynchrone (extension
    GNOME) ; à défaut, le centre de l'écran est utilisé."""

    RANGE = 65535

    def __init__(self, screen_w: int, screen_h: int):
        from evdev import AbsInfo
        caps = {
            e.EV_ABS: [(e.ABS_X, AbsInfo(0, 0, self.RANGE, 0, 0, 0)),
                       (e.ABS_Y, AbsInfo(0, 0, self.RANGE, 0, 0, 0))],
            e.EV_KEY: [e.BTN_LEFT, e.BTN_MIDDLE, e.BTN_RIGHT,
                       e.KEY_LEFTSHIFT, e.KEY_LEFTCTRL, e.KEY_LEFTALT],
        }
        self.ui = evdev.UInput(caps, name="SpaceMouse absolute pointer",
                               vendor=0x256F, product=0x0004, version=1)
        self.w, self.h = screen_w, screen_h

    def close(self):
        self.ui.close()

    def to_abs(self, x: float, y: float):
        return (int(max(0, min(self.w - 1, x)) * self.RANGE / max(1, self.w - 1)),
                int(max(0, min(self.h - 1, y)) * self.RANGE / max(1, self.h - 1)))

    def set_pos(self, x: float, y: float):
        ax, ay = self.to_abs(x, y)
        self.ui.write(e.EV_ABS, e.ABS_X, ax)
        self.ui.write(e.EV_ABS, e.ABS_Y, ay)
        self.ui.syn()

    def key(self, code: int, value: int):
        self.ui.write(e.EV_KEY, code, value)
        self.ui.syn()


class OrbitEmulator:
    """Mode « orbite souris » pour les logiciels 3D sans support SpaceMouse
    (BricsCAD…) : le daemon émule les gestes souris de navigation.

      rotation du capteur (rx/rz) -> orbite   : maintien <orbit_chord> + déplacement souris
      translation (tx/ty)         -> panoramique : maintien <pan_chord> + déplacement
      monter/descendre (tz)       -> zoom     : molette

    Accords par défaut (convention AutoCAD/BricsCAD) : orbite = shift+clic molette,
    panoramique = clic molette. Le pointeur doit être au-dessus de la vue 3D,
    comme pour la navigation à la souris.
    """

    MODS = {"shift": e.KEY_LEFTSHIFT, "ctrl": e.KEY_LEFTCTRL, "alt": e.KEY_LEFTALT}
    BTNS = {"middle": e.BTN_MIDDLE, "left": e.BTN_LEFT, "right": e.BTN_RIGHT}

    def __init__(self, orbit_chord: str = "shift+middle", pan_chord: str = "middle",
                 pixels_per_sec: float = 900.0, deadzone: float = 0.06,
                 invert_orbit_x: bool = False, invert_orbit_y: bool = False,
                 pan_only: bool = False, zoom_ctrl: bool = False):
        """pan_only : ignorer les rotations (applications 2D : Scribus, GIMP…).
        zoom_ctrl : zoomer en maintenant Ctrl pendant la molette (convention 2D)."""
        caps = {
            e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_WHEEL_HI_RES],
            e.EV_KEY: [e.BTN_LEFT, e.BTN_MIDDLE, e.BTN_RIGHT, e.KEY_LEFTSHIFT, e.KEY_LEFTCTRL, e.KEY_LEFTALT],
        }
        self.ui = evdev.UInput(caps, name="SpaceMouse orbit pointer", vendor=0x256F, product=0x0003, version=1)
        self.orbit_keys = self._parse(orbit_chord)
        self.pan_keys = self._parse(pan_chord)
        self.speed = pixels_per_sec
        self.deadzone = deadzone
        self.inv_x = -1 if invert_orbit_x else 1
        self.inv_y = -1 if invert_orbit_y else 1
        self.pan_only = pan_only
        self.zoom_ctrl = zoom_ctrl
        self.get_pointer = None          # callable -> (x, y) réel, posé par le daemon
        self._origin = None
        self.abs_backend: AbsPanBackend | None = None    # posé par le daemon si écran unique
        self._abs_pos = None             # position virtuelle courante (x, y) flottants
        self._held: list[int] = []
        self._mode = "idle"          # idle | orbit | pan | zoom
        self._since = 0.0
        self._accx = self._accy = self._accw = 0.0
        self._emitted_w = 0
        self._last = time.monotonic()
        # recyclage de glissement : le curseur réel ne peut pas sortir de l'écran ;
        # au bout de `stroke_budget` px on relâche, on ramène le curseur au point de
        # départ d'un bond (bouton relâché : la vue ne bouge pas), puis on re-presse.
        self.loop = None                     # boucle asyncio (posée par le daemon)
        self.stroke_budget = 180.0
        self._stroke = [0.0, 0.0]
        self._recycling = False
        self._gen = 0

    def _parse(self, chord: str) -> list[int]:
        keys = []
        for part in chord.lower().split("+"):
            part = part.strip()
            code = self.MODS.get(part) or self.BTNS.get(part)
            if code is None:
                raise ValueError(f"accord orbite invalide : {chord!r}")
            keys.append(code)
        return keys

    def close(self):
        self._enter("idle")
        self.ui.close()

    # ------------------------------------------------------------------
    def motion(self, tx: float, ty: float, tz: float, rx: float, ry: float, rz: float):
        """Mémorise la consigne ; l'émission est faite par tick() à cadence fixe."""
        def norm(v):
            n = max(-1.0, min(1.0, v / AXIS_RANGE))
            if abs(n) < self.deadzone:
                return 0.0
            sgn = 1 if n > 0 else -1
            return (((abs(n) - self.deadzone) / (1 - self.deadzone)) ** 1.2) * sgn

        self._target = (norm(rz), norm(rx), norm(tx), norm(-ty), norm(-tz))
        self._report_t = time.monotonic()

    def tick(self):
        now = time.monotonic()
        dt = min(0.05, now - self._last)
        self._last = now
        if self._recycling:
            return
        ox, oy, px, py, zz = getattr(self, "_target", (0, 0, 0, 0, 0))
        age = now - getattr(self, "_report_t", 0)
        if age > 0.15:
            fade = max(0.0, 1.0 - (age - 0.15) / 0.30)
            ox *= fade; oy *= fade; px *= fade; py *= fade; zz *= fade
        mags = {"orbit": 0.0 if self.pan_only else max(abs(ox), abs(oy)),
                "pan": max(abs(px), abs(py)), "zoom": abs(zz)}
        want = max(mags, key=lambda k: mags[k])
        if mags[want] == 0.0:
            want = "idle"
        if want != self._mode and (self._mode == "idle" or now - self._since > 0.15
                                   or mags.get(want, 0) > mags.get(self._mode, 0) * 2):
            self._enter(want)
            self._since = now
        elif want == self._mode:
            self._since = now

        if self._mode == "orbit":
            self._accx += ox * self.speed * dt * self.inv_x
            self._accy += oy * self.speed * dt * self.inv_y
            self._move()
        elif self._mode == "pan":
            self._accx += px * self.speed * dt
            self._accy += py * self.speed * dt
            self._move()
        if self._mode in ("orbit", "pan") and self.abs_backend and self._abs_pos is None:
            pass  # géré dans _enter
        elif self._mode == "zoom":
            self._accw += zz * 9.0 * NOTCH * dt
            step = int(self._accw)
            if step:
                self._accw -= step
                self.ui.write(e.EV_REL, e.REL_WHEEL_HI_RES, step)
                total = self._emitted_w + step
                notches = int(total / NOTCH)
                if notches:
                    self.ui.write(e.EV_REL, e.REL_WHEEL, notches)
                self._emitted_w = total - notches * NOTCH
                self.ui.syn()

    def idle(self):
        self._target = (0, 0, 0, 0, 0)
        self._enter("idle")

    # ------------------------------------------------------------------
    def _move(self):
        if self.abs_backend is not None and self._abs_pos is not None:
            # mode absolu : positions exactes, pas d'accélération, pas de dérive
            dx, dy = self._accx, self._accy
            if abs(dx) < 0.5 and abs(dy) < 0.5:
                return
            self._accx = self._accy = 0.0
            ox, oy = self._abs_origin
            nx = self._abs_pos[0] + dx
            ny = self._abs_pos[1] + dy
            self._abs_pos = (nx, ny)
            self.abs_backend.set_pos(nx, ny)
            if ((nx - ox) ** 2 + (ny - oy) ** 2) ** 0.5 > self.stroke_budget:
                self._recycle_abs()
            return
        dx, dy = int(self._accx), int(self._accy)
        if dx or dy:
            self._accx -= dx; self._accy -= dy
            if dx: self.ui.write(e.EV_REL, e.REL_X, dx)
            if dy: self.ui.write(e.EV_REL, e.REL_Y, dy)
            self.ui.syn()
            self._stroke[0] += dx; self._stroke[1] += dy
            if (self._stroke[0] ** 2 + self._stroke[1] ** 2) ** 0.5 > self.stroke_budget:
                self._recycle()

    def _recycle_abs(self):
        """Mode absolu : relâche, saute exactement à l'origine, re-presse — en une
        seule rafale. Les événements étant traités dans l'ordre par l'application,
        aucune pause n'est nécessaire : le panoramique ne marque plus d'arrêt."""
        for code in reversed(self._held):
            self.abs_backend.key(code, 0)
        self.abs_backend.set_pos(*self._abs_origin)
        self._abs_pos = self._abs_origin
        for code in self._held:
            self.abs_backend.key(code, 1)

    def _recycle(self):
        """Relâche le bouton, ramène le curseur au départ du geste, re-presse.
        Si la position réelle est connue (extension GNOME), le retour est exact,
        insensible à l'accélération du pointeur."""
        if not self._held:
            self._stroke = [0.0, 0.0]
            return
        for code in reversed(self._held):
            self.ui.write(e.EV_KEY, code, 0)
        self.ui.syn()
        bx, by = -int(self._stroke[0]), -int(self._stroke[1])
        if bx: self.ui.write(e.EV_REL, e.REL_X, bx)
        if by: self.ui.write(e.EV_REL, e.REL_Y, by)
        self.ui.syn()
        self._stroke = [0.0, 0.0]
        self._recycling = True
        self._gen += 1
        gen = self._gen
        if self.loop is not None:
            self.loop.call_later(0.03, self._rearm, gen)
        else:
            self._rearm(gen)

    def _rearm(self, gen: int):
        if gen != self._gen or self._mode not in ("orbit", "pan"):
            self._recycling = False
            return
        for code in self._held:
            self.ui.write(e.EV_KEY, code, 1)
        self.ui.syn()
        self._recycling = False

    def _enter(self, mode: str):
        if mode == self._mode:
            return
        self._gen += 1                 # invalide un recentrage en vol
        self._recycling = False
        for code in reversed(self._held):
            if self._abs_pos is not None and self.abs_backend is not None:
                self.abs_backend.key(code, 0)
            else:
                self.ui.write(e.EV_KEY, code, 0)
        self._held = []
        self._abs_pos = None
        self._accx = self._accy = self._accw = 0.0
        self._stroke = [0.0, 0.0]
        if mode == "orbit":
            self._held = list(self.orbit_keys)
        elif mode == "pan":
            self._held = list(self.pan_keys)
        elif mode == "zoom" and self.zoom_ctrl:
            self._held = [e.KEY_LEFTCTRL]
        use_abs = self.abs_backend is not None and mode in ("orbit", "pan")
        if use_abs:
            start = self.get_pointer() if self.get_pointer else None
            if start is None:
                start = (self.abs_backend.w // 2, self.abs_backend.h // 2)
            self._abs_origin = (float(start[0]), float(start[1]))
            self._abs_pos = self._abs_origin
            self.abs_backend.set_pos(*self._abs_origin)
            for code in self._held:
                self.abs_backend.key(code, 1)
        else:
            self._abs_pos = None
            for code in self._held:
                self.ui.write(e.EV_KEY, code, 1)
            self.ui.syn()
        self._mode = mode
