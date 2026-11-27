"""Menu radial à l'écran (GTK4), piloté par le SpaceMouse ou la souris.

Utilisation : RadialOverlay.open(menu, on_activate) ; motion(tx, ty) pour
sélectionner un secteur avec le capteur ; release() active le secteur choisi ;
close() ferme. Le contexte GLib doit être pompé par la boucle asyncio (voir main.py).
"""
from __future__ import annotations

import logging
import math
from typing import Callable, Optional

import cairo

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, Gdk, GLib  # noqa: E402

log = logging.getLogger("spacemouse.radial")

_CSS = b"""
window.radial { background: transparent; }
"""


class RadialOverlay:
    def __init__(self):
        self.win: Optional[Gtk.Window] = None
        self.items = []
        self.title = ""
        self.selected = -1
        self.on_activate: Optional[Callable[[int], None]] = None
        self._hover = -1
        self._css_done = False

    @property
    def is_open(self) -> bool:
        return self.win is not None

    # ---- cycle de vie -----------------------------------------------------------
    def open(self, title: str, labels: list[str], on_activate: Callable[[int], None],
             icons: Optional[list[Optional[str]]] = None, *, size: int = 420, opacity: float = 0.92,
             show_labels: bool = True, show_icons: bool = True):
        """Ouvre le menu ; il reste affiché jusqu'à activation d'un élément, nouvel appui
        sur le bouton (activate_selected), Échap, ou clic hors du menu (perte du focus).
        icons : chemins PNG (ou None) par élément, dessinés au-dessus du libellé."""
        if self.win:
            self.close()
        self.title, self.items, self.on_activate, self.selected = title, labels, on_activate, -1
        self._icons = []
        for path in (icons or []):
            surf = None
            if path:
                try:
                    surf = cairo.ImageSurface.create_from_png(path)
                except Exception as e:  # noqa: BLE001
                    log.debug("icône %s : %s", path, e)
            self._icons.append(surf)
        if not self._css_done:
            prov = Gtk.CssProvider(); prov.load_from_data(_CSS)
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self._css_done = True
        win = Gtk.Window(title="SpaceMouse — " + title, decorated=False, resizable=False)
        win.add_css_class("radial")
        size = max(260, min(900, int(size)))
        if len(labels) > 8:
            size = int(size * 1.2)
        self._opacity = max(0.0, min(1.0, float(opacity)))
        self._show_labels, self._show_icons = show_labels, show_icons
        if not show_icons:
            self._icons = [None] * len(self._icons)
        win.set_default_size(size, size)
        area = Gtk.DrawingArea(content_width=size, content_height=size)
        area.set_draw_func(self._draw)
        motion = Gtk.EventControllerMotion(); motion.connect("motion", self._on_mouse_motion)
        area.add_controller(motion)
        click = Gtk.GestureClick(); click.connect("released", self._on_click)
        area.add_controller(click)
        key = Gtk.EventControllerKey(); key.connect("key-pressed", self._on_key)
        win.add_controller(key)
        win.set_child(area)
        win.present()
        self.win, self.area = win, area
        # clic dans une autre fenêtre (Rhino…) : le menu perd le focus et se ferme
        self._focus_handler = win.connect("notify::is-active", self._on_active_changed)
        self._opened_at = GLib.get_monotonic_time()
        GLib.timeout_add(60, self._place_at_pointer, win)

    def _place_at_pointer(self, win) -> bool:
        """Centre le menu sous le pointeur. 1) extension GNOME (Wayland), 2) X11 via xdotool."""
        if self.win is not win:
            return False
        try:
            from gi.repository import Gio
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            res = bus.call_sync("org.spacemouse.Focus", "/org/spacemouse/Focus", "org.spacemouse.Focus",
                                "MoveWindowToPointer", GLib.Variant("(s)", (win.get_title(),)),
                                None, Gio.DBusCallFlags.NONE, 500, None)
            if res.unpack()[0]:
                return False
        except Exception as e:  # noqa: BLE001  (extension absente ou ancienne version)
            log.debug("extension GNOME : %s", e)
        try:
            import shutil, subprocess
            surface = win.get_surface()
            if shutil.which("xdotool") and hasattr(surface, "get_xid"):
                out = subprocess.run(["xdotool", "getmouselocation"], capture_output=True, text=True, timeout=1).stdout
                kv = dict(kvp.split(":", 1) for kvp in out.split() if ":" in kvp)
                px, py = int(kv["x"]), int(kv["y"])
                w, h = win.get_width() or 420, win.get_height() or 420
                subprocess.run(["xdotool", "windowmove", str(surface.get_xid()), str(max(0, px - w // 2)), str(max(0, py - h // 2))], timeout=1)
        except Exception as e:  # noqa: BLE001
            log.debug("placement X11 : %s", e)
        return False

    def _on_active_changed(self, win, _pspec):
        if self.win is win and not win.is_active():
            # ignorer la perte de focus dans les 300 ms suivant l'ouverture (délai d'activation)
            if GLib.get_monotonic_time() - self._opened_at > 300_000:
                self.close()

    def close(self):
        if self.win:
            self.win.destroy(); self.win = None

    # ---- entrées ----------------------------------------------------------------
    def motion(self, tx: float, ty: float, threshold: float = 60.0):
        """Sélection par inclinaison/poussée du capteur (axes X et Y du device)."""
        if not self.win or not self.items:
            return
        mag = math.hypot(tx, ty)
        if mag < threshold:
            return
        self.selected = self._sector_for_angle(math.atan2(-ty, tx))
        self.area.queue_draw()

    def activate_selected(self):
        """Nouvel appui sur le bouton : active l'élément sélectionné, sinon ferme le menu."""
        idx = self.selected if self.selected >= 0 else self._hover
        self.close()
        if idx >= 0 and self.on_activate:
            self.on_activate(idx)

    release = activate_selected  # compatibilité

    def _sector_for_angle(self, angle: float) -> int:
        n = len(self.items)
        # secteur 0 en haut, sens horaire
        a = (math.pi / 2 - angle) % (2 * math.pi)
        return int((a + math.pi / n) % (2 * math.pi) / (2 * math.pi) * n)

    def _on_mouse_motion(self, _c, x, y):
        cx, cy = self.area.get_width() / 2, self.area.get_height() / 2
        if math.hypot(x - cx, y - cy) < 46 * min(self.area.get_width(), self.area.get_height()) / 420.0:
            self._hover = -1
        else:
            self._hover = self._sector_for_angle(math.atan2(cy - y, x - cx))
        self.area.queue_draw()

    def _on_click(self, *_):
        if self._hover >= 0:
            self.selected = self._hover
        self.release()

    def _on_key(self, _c, keyval, *_):
        if keyval == Gdk.KEY_Escape:
            self.close(); return True
        return False

    # ---- rendu ------------------------------------------------------------------
    def _draw(self, _area, cr, w, h):
        n = max(len(self.items), 1)
        k = min(w, h) / 420.0   # facteur d'échelle par rapport à la taille de référence
        cx, cy, r_out, r_in = w / 2, h / 2, min(w, h) / 2 - 8, 46 * k
        style = self.area.get_style_context()
        fg = style.get_color()
        dark = Adw.StyleManager.get_default().get_dark()
        op = getattr(self, "_opacity", 0.92)
        base = (0.13, 0.13, 0.14, op) if dark else (0.98, 0.98, 0.98, op)
        hi = (0.20, 0.52, 0.89, 0.95)
        for i, label in enumerate(self.items):
            a0 = -math.pi / 2 + (i - 0.5) * 2 * math.pi / n
            a1 = a0 + 2 * math.pi / n
            sel = i == self.selected or (self.selected < 0 and i == self._hover)
            # fond du secteur (sans trait de découpe)
            cr.new_path()
            cr.arc(cx, cy, r_out, a0, a1)
            cr.arc_negative(cx, cy, r_in + 4, a1, a0)
            cr.close_path()
            cr.set_source_rgba(*base); cr.fill()
            am = (a0 + a1) / 2; rm = (r_out + r_in) / 2
            tx, ty = cx + rm * math.cos(am), cy + rm * math.sin(am)
            icon = self._icons[i] if i < len(getattr(self, "_icons", [])) else None
            fsize = (15 if n <= 8 else (12 if n <= 12 else 10)) * k
            show_label = getattr(self, "_show_labels", True) or icon is None
            isz = (40 if n <= 8 else 30) * k * (1.0 if show_label else 1.3)
            icy = ty - (fsize * 0.9 if show_label else 0)   # centre de l'icône (ou du libellé seul)
            if sel:
                # halo bleu dégradé autour de l'icône, à la place du secteur plein
                hr = (isz if icon is not None else fsize * 2.2) * 1.15
                grad = cairo.RadialGradient(tx, icy if icon is not None else ty, 0, tx, icy if icon is not None else ty, hr)
                grad.add_color_stop_rgba(0.0, hi[0], hi[1], hi[2], 0.85)
                grad.add_color_stop_rgba(0.55, hi[0], hi[1], hi[2], 0.45)
                grad.add_color_stop_rgba(1.0, hi[0], hi[1], hi[2], 0.0)
                cr.set_source(grad)
                cr.arc(tx, icy if icon is not None else ty, hr, 0, 2 * math.pi); cr.fill()
            if icon is not None:
                sz = isz * (1.12 if sel else 1.0)
                iw, ih = icon.get_width(), icon.get_height()
                cr.save()
                cr.translate(tx - sz / 2, icy - sz / 2)
                cr.scale(sz / iw, sz / ih)
                cr.set_source_surface(icon, 0, 0); cr.paint()
                cr.restore()
                ty += isz / 2 + 2
            if not show_label:
                continue
            cr.select_font_face("Sans", 0, 1 if sel else 0); cr.set_font_size(fsize)
            ext = cr.text_extents(label or "—")
            cr.move_to(tx - ext.width / 2, ty + ext.height / 2)
            if sel:
                cr.set_source_rgba(1, 1, 1, 1) if dark else cr.set_source_rgba(0.1, 0.1, 0.1, 1)
            else:
                cr.set_source_rgba(fg.red, fg.green, fg.blue, 1)
            cr.show_text(label or "—")
        # centre : nom de l'outil survolé/sélectionné, sinon titre du menu
        cur = self.selected if self.selected >= 0 else self._hover
        center = self.items[cur] if 0 <= cur < len(self.items) and self.items[cur] else self.title
        cr.new_path(); cr.arc(cx, cy, r_in, 0, 2 * math.pi)
        cr.set_source_rgba(*base); cr.fill()
        cr.select_font_face("Sans", 0, 1); cr.set_font_size(12 * k)
        # réduire la police si le texte dépasse le disque central
        while cr.text_extents(center).width > r_in * 1.8 and cr.get_font_matrix().xx > 7 * k:
            cr.set_font_size(cr.get_font_matrix().xx * 0.9)
        ext = cr.text_extents(center)
        cr.move_to(cx - ext.width / 2, cy + ext.height / 2)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 1)
        cr.show_text(center)
