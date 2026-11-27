"""Schéma vue de dessus du SpaceMouse dessiné en cairo, d'après le relevé
`data/<modèle>_layout.json` (photo produit) : corps, écran LCD (Enterprise),
capuchon et chaque touche à sa position et sa forme réelles. Un hotspot cliquable
par bouton ; l'assignation courante est affichée sur l'écran LCD (touches 1 à 12
de l'Enterprise) ou dans une étiquette de rappel reliée à la touche (autres
touches). Les boutons sans touche physique dédiée (appui long / virtuels) sont
des pastilles en bas de colonne. `set_icons` : icône d'outil de l'application
(PNG, variante claire : la dalle LCD est claire) dessinée dans la case LCD
au-dessus du libellé, ou le pictogramme « menu radial » (RADIAL_GLYPH) pour les
actions de type radial. `Schematic(..., model=...)` charge le schéma du modèle
(model.layout, repli : enterprise_layout.json) et restreint touches et pastilles
à ses boutons (+ fonctions alternatives d'appui long)."""
from __future__ import annotations

import json
import math
import os

import cairo
from typing import Callable, Optional

from common import BUTTON_TAGS, model_buttons  # noqa: I001
from daemon import keymap  # noqa: E402
from icon_loader import RADIAL_GLYPH, paint_icon, surface_for  # noqa: E402
from gi.repository import Gtk, Pango, PangoCairo  # noqa: E402

_HERE = os.path.dirname(os.path.abspath(__file__))

REF_H = 1975.0                              # hauteur de référence (relevé Enterprise)
# étiquettes de rappel de part et d'autre du device, pastilles virtuelles dessous
CALL_W, CALL_GAP, CALL_H, CALL_STEP = 440.0, 50.0, 84.0, 96.0
DX = CALL_W + CALL_GAP                      # décalage du device dans le repère global
LEGEND_H = 70.0

NUMBERED = [str(i) for i in range(1, 13)]
LCD_ORDER = (("1", "2", "3"), ("7", "8", "9")), (("4", "5", "6"), ("10", "11", "12"))
# fonction alternative (appui long) -> touche physique porteuse
_ALT_BASE = {alt: base for base, alt in keymap.LONGPRESS_ALT.items()}

# ---- palette du device (fixe : le device est sombre quel que soit le thème) ----
BODY_TOP, BODY_BOT, BODY_EDGE = (0.22, 0.23, 0.25), (0.15, 0.155, 0.17), (0.08, 0.085, 0.10)
KEY_TOP, KEY_BOT = (0.25, 0.26, 0.285), (0.19, 0.20, 0.22)
KEY_TEXT = (0.84, 0.85, 0.87)
BLUE, BLUE_TEXT, BLUE_LIGHT = (0.23, 0.48, 0.85), (0.42, 0.63, 0.95), (0.55, 0.72, 1.0)
RING_BLUE = (0.14, 0.56, 0.93)                   # anneau lumineux du capuchon (#2f9bff/#1e7fe8)
LCD_SCREEN, LCD_BAR, LCD_TEXT = (0.80, 0.84, 0.86), (0.58, 0.63, 0.66), (0.14, 0.16, 0.18)
# socle argenté du Compact, échantillonné sur la photo produit (clair, dégradé vertical doux)
RING_TOP, RING_BOT = (0.84, 0.845, 0.855), (0.62, 0.625, 0.64)


def _load_layout(model) -> dict:
    """Relevé du modèle, mis à l'échelle de référence (hauteur REF_H) pour que
    touches, textes et étiquettes gardent des proportions comparables."""
    name = (model.layout if model is not None else "") or "enterprise_layout.json"
    path = os.path.join(_HERE, "data", name)
    if not os.path.exists(path):
        path = os.path.join(_HERE, "data", "enterprise_layout.json")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    k = REF_H / float(raw["canvas"][1])
    lay: dict = {"canvas": [float(raw["canvas"][0]) * k, REF_H]}
    body_in, body = raw.get("body", {}), {}
    if "shade" in body_in:
        body["shade"] = body_in["shade"]
    if "outline" in body_in:
        body["outline"] = [[px * k, py * k] for px, py in body_in["outline"]]
        body["corner_radius"] = body_in.get("corner_radius", 40) * k
        for poly in ("top_gloss", "top_strip"):
            if poly in body_in:
                body[poly] = [[px * k, py * k] for px, py in body_in[poly]]
    for key in ("circle", "base_ring"):
        if key in body_in:
            c = body_in[key]
            body[key] = {"center": [c["center"][0] * k, c["center"][1] * k], "radius": c["radius"] * k}
    lay["body"] = body
    if "puck" in raw:
        p = raw["puck"]
        lay["puck"] = {"center": [p["center"][0] * k, p["center"][1] * k],
                       "ring_radius": p["ring_radius"] * k, "ring_width": p["ring_width"] * k,
                       "cap_radius": p["cap_radius"] * k, "cap_inner": p["cap_inner"] * k,
                       "dome": p.get("dome", False), "ticks": p.get("ticks", False),
                       "cap_rim": p.get("cap_rim", False)}
    if "lcd" in raw:
        lcd = raw["lcd"]
        lay["lcd"] = {"rect": [v * k for v in lcd["rect"]], "title_h": lcd["title_h"] * k,
                      "panels": [[v * k for v in p] for p in lcd["panels"]],
                      "cols": lcd["cols"], "rows": lcd["rows"]}
    for key in ("brand", "brand_name", "brand_top"):
        if key in raw:
            lay[key] = [raw[key][0] * k, raw[key][1] * k]
    lay["buttons"] = {}
    for n, b in raw.get("buttons", {}).items():
        nb = {**b}
        if "rect" in b:
            nb["rect"] = [v * k for v in b["rect"]]
        if "radii" in b:
            nb["radii"] = [v * k for v in b["radii"]]
        if "r" in b:                         # rayon de coin imposé (relevé photo)
            nb["r"] = b["r"] * k
        if "arc" in b:                       # croissant le long d'un cercle (Compact)
            a = b["arc"]
            nb["arc"] = {"center": [a["center"][0] * k, a["center"][1] * k],
                         "radius": a["radius"] * k, "width": a["width"] * k,
                         "start": a["start"], "end": a["end"]}
        if "wedge" in b:                     # secteur d'anneau (touches 1-4 du Pro)
            wd = b["wedge"]
            nb["wedge"] = {"center": [wd["center"][0] * k, wd["center"][1] * k],
                           "r_inner": wd["r_inner"] * k, "r_outer": wd["r_outer"] * k,
                           "start": wd["start"], "end": wd["end"],
                           "corner": wd.get("corner", 8) * k}
            if "rect" not in b:              # boîte englobante pour les étiquettes
                nb["rect"] = _wedge_bbox(nb["wedge"])
        lay["buttons"][n] = nb
    return lay


def _wedge_bbox(wd) -> list[float]:
    """Boîte englobante [x, y, w, h] d'un secteur d'anneau (pour les étiquettes
    de rappel et le placement des colonnes)."""
    cx, cy = wd["center"]
    a0, a1 = math.radians(wd["start"]), math.radians(wd["end"])
    pts = []
    for r in (wd["r_inner"], wd["r_outer"]):
        for a in (a0, a1):
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    a = math.ceil(a0 / (math.pi / 2)) * math.pi / 2
    while a < a1:                            # extrema cardinaux de l'arc externe
        pts.append((cx + wd["r_outer"] * math.cos(a), cy + wd["r_outer"] * math.sin(a)))
        a += math.pi / 2
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]


def _rounded_rect(cr, x, y, w, h, r):
    r = max(0.0, min(r, w / 2, h / 2))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _rounded_rect4(cr, x, y, w, h, radii):
    """Rectangle arrondi à rayons de coins indépendants [hg, hd, bd, bg]."""
    m = min(w / 2, h / 2)
    tl, tr, br, bl = (max(0.0, min(r, m)) for r in radii)
    cr.new_sub_path()
    cr.arc(x + w - tr, y + tr, tr, -math.pi / 2, 0)
    cr.arc(x + w - br, y + h - br, br, 0, math.pi / 2)
    cr.arc(x + bl, y + h - bl, bl, math.pi / 2, math.pi)
    cr.arc(x + tl, y + tl, tl, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _rounded_polygon(cr, pts, r):
    """Polygone aux sommets arrondis (rayon r, réduit sur les arêtes courtes)."""
    n = len(pts)
    cr.new_sub_path()
    for i in range(n):
        px, py = pts[i]
        ax, ay = pts[i - 1]
        bx, by = pts[(i + 1) % n]
        ua, ub = (ax - px, ay - py), (bx - px, by - py)
        la, lb = math.hypot(*ua), math.hypot(*ub)
        d = min(r, la / 2, lb / 2)
        p1 = (px + ua[0] / la * d, py + ua[1] / la * d)
        p2 = (px + ub[0] / lb * d, py + ub[1] / lb * d)
        if i == 0:
            cr.move_to(*p1)
        else:
            cr.line_to(*p1)
        # arc approché par une courbe quadratique de contrôle P
        cr.curve_to(p1[0] + (px - p1[0]) * 2 / 3, p1[1] + (py - p1[1]) * 2 / 3,
                    p2[0] + (px - p2[0]) * 2 / 3, p2[1] + (py - p2[1]) * 2 / 3, p2[0], p2[1])
    cr.close_path()


def _wedge_path(cr, cx, cy, r0, r1, a0, a1, rc):
    """Secteur d'anneau aux coins arrondis (touches 1-4 du Pro) : bord interne =
    arc de rayon r0 (cuvette du capuchon), bord externe = arc de rayon r1 (épaule
    du corps), flancs radiaux aux angles a0 < a1 (radians), congés de rayon rc."""
    rc = max(0.5, min(rc, (r1 - r0) / 2.2))
    do = math.asin(min(1.0, rc / (r1 - rc)))     # retrait angulaire des congés externes
    di = math.asin(min(1.0, rc / (r0 + rc)))     # … et internes

    def at(r, a):
        return cx + r * math.cos(a), cy + r * math.sin(a)
    cr.new_sub_path()
    ox, oy = at(r1 - rc, a0 + do)                # congé externe côté a0
    cr.arc(ox, oy, rc, a0 - math.pi / 2, a0 + do)
    cr.arc(cx, cy, r1, a0 + do, a1 - do)         # arc externe
    ox, oy = at(r1 - rc, a1 - do)                # congé externe côté a1
    cr.arc(ox, oy, rc, a1 - do, a1 + math.pi / 2)
    ix, iy = at(r0 + rc, a1 - di)                # congé interne côté a1
    cr.arc(ix, iy, rc, a1 + math.pi / 2, a1 + math.pi - di)
    cr.arc_negative(cx, cy, r0, a1 - di, a0 + di)  # arc interne (sens rétrograde)
    ix, iy = at(r0 + rc, a0 + di)                # congé interne côté a0
    cr.arc(ix, iy, rc, a0 + di + math.pi, a0 + 3 * math.pi / 2)
    cr.close_path()


def _layout(cr, text, size, bold=False, max_w=None):
    layout = PangoCairo.create_layout(cr)
    fd = Pango.FontDescription()
    fd.set_family("Cantarell, Sans")
    fd.set_absolute_size(size * Pango.SCALE)
    if bold:
        fd.set_weight(Pango.Weight.BOLD)
    layout.set_font_description(fd)
    layout.set_text(text, -1)
    if max_w:
        layout.set_width(int(max_w * Pango.SCALE))
        layout.set_ellipsize(Pango.EllipsizeMode.END)
    return layout


def _text(cr, text, cx, cy, size, rgb, alpha=1.0, bold=False, max_w=None, align="center", angle=0.0,
          emboss=False):
    """Texte centré en (cx, cy) ; `align` = center | left (cx = bord gauche) ; `angle` en degrés.
    `emboss` : léger relief gravé (double sombre décalé sous le texte clair)."""
    layout = _layout(cr, text, size, bold, max_w)
    if max_w:
        layout.set_alignment({"center": Pango.Alignment.CENTER, "left": Pango.Alignment.LEFT}[align])
    _ink, logical = layout.get_pixel_extents()
    tw = max_w if max_w else logical.width
    cr.save()
    cr.translate(cx, cy)
    if angle:
        cr.rotate(math.radians(angle))
    tx = -tw / 2 if align == "center" else 0
    ty = -logical.height / 2
    if emboss:
        cr.set_source_rgba(0, 0, 0, 0.55 * alpha)
        cr.move_to(tx, ty + size * 0.07)
        PangoCairo.show_layout(cr, layout)
    cr.set_source_rgba(*rgb, alpha)
    cr.move_to(tx, ty)
    PangoCairo.show_layout(cr, layout)
    cr.restore()
    return logical.width, logical.height


def _text_size(cr, text, size, bold=False):
    _ink, logical = _layout(cr, text, size, bold).get_pixel_extents()
    return logical.width, logical.height


def _camera_icon(cr, cx, cy, s, rgb, alpha):
    """Petit pictogramme appareil photo (largeur ≈ s)."""
    cr.save()
    cr.set_source_rgba(*rgb, alpha)
    _rounded_rect(cr, cx - s / 2, cy - s * 0.3, s, s * 0.66, s * 0.1)
    cr.fill()
    _rounded_rect(cr, cx - s * 0.2, cy - s * 0.42, s * 0.4, s * 0.16, s * 0.04)
    cr.fill()
    cr.set_source_rgba(*KEY_BOT, 1)
    cr.arc(cx, cy + 0.03 * s, s * 0.2, 0, 2 * math.pi)
    cr.fill()
    cr.set_source_rgba(*rgb, alpha)
    cr.arc(cx, cy + 0.03 * s, s * 0.11, 0, 2 * math.pi)
    cr.fill()
    cr.restore()


def _lock_icon(cr, cx, cy, s, rgb, alpha):
    """Cadenas (hauteur ≈ s)."""
    cr.save()
    cr.set_source_rgba(*rgb, alpha)
    _rounded_rect(cr, cx - s * 0.36, cy - s * 0.05, s * 0.72, s * 0.55, s * 0.08)
    cr.fill()
    cr.set_line_width(s * 0.12)
    cr.arc(cx, cy - s * 0.12, s * 0.22, math.pi, 2 * math.pi)
    cr.stroke()
    cr.set_source_rgba(*KEY_BOT, 1)
    cr.arc(cx, cy + s * 0.2, s * 0.07, 0, 2 * math.pi)
    cr.fill()
    cr.restore()


def _radial_glyph(cr, cx, cy, r, rgb, alpha):
    """Pictogramme « menu radial » : disque découpé en 6 secteurs autour d'un moyeu."""
    cr.save()
    cr.set_source_rgba(*rgb, alpha)
    cr.set_line_width(r * 0.16)
    cr.arc(cx, cy, r, 0, 2 * math.pi)
    cr.stroke()
    cr.arc(cx, cy, r * 0.3, 0, 2 * math.pi)
    cr.fill()
    for i in range(6):
        a = -math.pi / 2 + i * math.pi / 3 + math.pi / 6
        cr.move_to(cx + r * 0.3 * math.cos(a), cy + r * 0.3 * math.sin(a))
        cr.line_to(cx + r * math.cos(a), cy + r * math.sin(a))
    cr.stroke()
    # secteur « sélectionné »
    cr.set_source_rgba(*rgb, alpha * 0.55)
    cr.move_to(cx, cy)
    cr.arc(cx, cy, r, -math.pi / 2 - math.pi / 6, -math.pi / 2 + math.pi / 6)
    cr.close_path()
    cr.fill()
    cr.restore()


def _rotate_icon(cr, cx, cy, r, rgb, alpha):
    """Flèche circulaire (verrou rotation)."""
    cr.save()
    cr.set_source_rgba(*rgb, alpha)
    cr.set_line_width(r * 0.28)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.arc(cx, cy, r, math.radians(-50), math.radians(230))
    cr.stroke()
    ex, ey = cx + r * math.cos(math.radians(-50)), cy + r * math.sin(math.radians(-50))
    cr.move_to(ex + r * 0.45, ey - r * 0.55)
    cr.line_to(ex - r * 0.45, ey - r * 0.4)
    cr.line_to(ex + r * 0.1, ey + r * 0.45)
    cr.close_path()
    cr.fill()
    cr.restore()


class Schematic(Gtk.DrawingArea):
    """Widget schéma. `set_labels` : dict nom -> texte d'assignation ; `set_icons` : dict nom ->
    chemin PNG ou RADIAL_GLYPH (touches 1 à 12, Enterprise). `on_activate(name)` au clic,
    `on_hover(name | None)` au survol. `set_selected(name)` met la touche en surbrillance.
    `model` : daemon.models.Model dont on dessine le schéma (None : Enterprise)."""

    def __init__(self, on_activate: Callable[[str], None], on_hover: Optional[Callable[[Optional[str]], None]] = None,
                 model=None):
        super().__init__(hexpand=True, vexpand=True)
        self._on_activate = on_activate
        self._on_hover = on_hover
        self._labels: dict[str, str] = {}
        self._icons: dict[str, str] = {}
        self._hover: Optional[str] = None
        self._selected: Optional[str] = None
        self._lcd_title = "3Dconnexion"
        self.set_model(model)
        self.set_draw_func(self._draw)
        click = Gtk.GestureClick()
        click.connect("released", self._on_click)
        self.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", lambda *_: self._set_hover(None))
        self.add_controller(motion)
        self.set_cursor_from_name("default")

    # ---- modèle ---------------------------------------------------------------
    def set_model(self, model):
        """Charge le schéma du modèle et recalcule touches, pastilles et étiquettes."""
        self._model = model
        self._model_name = model.name if model is not None else "SpaceMouse Enterprise"
        self._lay = _load_layout(model)
        self._dev_w, self._dev_h = self._lay["canvas"]
        self._W, self._H = self._dev_w + 2 * DX, self._dev_h + LEGEND_H
        names = model_buttons(model)
        self._phys = {n: b for n, b in self._lay["buttons"].items() if n in names}
        self._lcd = self._lay.get("lcd") if (model is None or model.has_lcd) else None
        # touches numérotées affichées dans l'écran LCD (pas d'étiquette de rappel)
        self._lcd_cells = [n for n in NUMBERED if n in self._phys] if self._lcd else []
        self._virtual = [n for n in names if n not in self._phys]
        self._virtual_hint = {n: f"appui long sur {_ALT_BASE[n]}" for n in self._virtual
                              if _ALT_BASE.get(n) in self._phys}
        self._callouts = self._place_callouts()      # nom -> (x, y, w, h) dans le repère global
        self.set_content_width(400)
        self.set_content_height(int(400 * self._H / self._W))
        self.queue_draw()

    # ---- API ----------------------------------------------------------------
    def set_labels(self, labels: dict[str, str]):
        self._labels = dict(labels)
        self.queue_draw()

    def set_icons(self, icons: dict[str, str]):
        """nom de touche -> chemin PNG (icône de l'application) ou RADIAL_GLYPH ; les touches
        absentes n'ont pas d'icône."""
        self._icons = {k: v for k, v in icons.items() if v}
        self.queue_draw()

    def set_selected(self, name: Optional[str]):
        self._selected = name
        self.queue_draw()

    def set_lcd_title(self, title: str):
        """Texte de la barre de titre de l'écran LCD (nom du profil)."""
        self._lcd_title = title or "3Dconnexion"
        self.queue_draw()

    # ---- placement des étiquettes de rappel ---------------------------------
    def _virtual_side(self, name: str) -> str:
        """Côté de la colonne où ranger un bouton virtuel : celui de sa touche
        porteuse (appui long), sinon à gauche."""
        base = _ALT_BASE.get(name)
        b = self._phys.get(base)
        if b is not None:
            return "left" if b["rect"][0] + b["rect"][2] / 2 < self._dev_w / 2 else "right"
        return "left"

    def _place_callouts(self):
        """Une colonne d'étiquettes de chaque côté : touches physiques (hors cases LCD) en
        face de leur touche, puis les boutons virtuels en bas de colonne."""
        out = {}
        for side in ("left", "right"):
            names = [n for n, b in self._phys.items() if n not in self._lcd_cells
                     and ((b["rect"][0] + b["rect"][2] / 2 < self._dev_w / 2) == (side == "left"))]
            names.sort(key=lambda n: self._phys[n]["rect"][1] + self._phys[n]["rect"][3] / 2)
            ys = [self._phys[n]["rect"][1] + self._phys[n]["rect"][3] / 2 - CALL_H / 2 for n in names]
            for n in self._virtual:
                if self._virtual_side(n) == side:
                    names.append(n)
                    ys.append((ys[-1] if ys else 500) + CALL_STEP + 30)
            for i in range(1, len(ys)):                      # écarter les chevauchements vers le bas
                ys[i] = max(ys[i], ys[i - 1] + CALL_STEP)
            over = ys[-1] + CALL_H - (self._dev_h - 40) if ys else 0
            if over > 0:                                     # puis remonter si l'on dépasse
                for i in range(len(ys)):
                    ys[i] -= over
                for i in range(len(ys) - 2, -1, -1):
                    ys[i] = min(ys[i], ys[i + 1] - CALL_STEP)
            x = 0.0 if side == "left" else self._W - CALL_W
            for n, y in zip(names, ys):
                out[n] = (x, y, CALL_W, CALL_H)
        return out

    # ---- géométrie ----------------------------------------------------------
    def _transform(self):
        w, h = self.get_width(), self.get_height()
        s = min(w / self._W, h / self._H)
        return s, (w - self._W * s) / 2, (h - self._H * s) / 2

    @staticmethod
    def _in_button(b, lx, ly):
        if b.get("shape") == "wedge":        # point dans le secteur d'anneau de la touche
            wd = b["wedge"]
            cx, cy = wd["center"]
            r = math.hypot(lx - cx, ly - cy)
            tol = wd["corner"] * 0.35        # tolérance aux congés des coins
            if not (wd["r_inner"] - tol <= r <= wd["r_outer"] + tol):
                return False
            ang = math.degrees(math.atan2(ly - cy, lx - cx))
            ta = math.degrees(tol / max(r, 1.0))
            ang = wd["start"] - ta + (ang - wd["start"] + ta) % 360.0
            return ang <= wd["end"] + ta
        if b.get("shape") == "arc":          # point dans le secteur d'anneau du croissant
            a = b["arc"]
            cx, cy = a["center"]
            if abs(math.hypot(lx - cx, ly - cy) - a["radius"]) > a["width"] / 2:
                return False
            ang = math.degrees(math.atan2(ly - cy, lx - cx)) % 360
            s, e = a["start"] % 360, a["end"] % 360
            return (s <= ang <= e) if s <= e else (ang >= s or ang <= e)
        x, y, w, h = b["rect"]
        tilt = b.get("tilt", 0)
        if tilt:  # ramener le point dans le repère non incliné de la touche
            cx, cy = x + w / 2, y + h / 2
            a = -math.radians(tilt)
            dx, dy = lx - cx, ly - cy
            lx = cx + dx * math.cos(a) - dy * math.sin(a)
            ly = cy + dx * math.sin(a) + dy * math.cos(a)
        if not (x <= lx <= x + w and y <= ly <= y + h):
            return False
        # coins arrondis : la zone cliquable épouse la forme dessinée
        shape = b.get("shape")
        if shape not in ("key", "pill", "square") or b.get("taper"):
            return True
        if b.get("radii"):
            rr = b["radii"]                  # [hg, hd, bd, bg]
        else:
            base = {"key": 12, "pill": min(w, h) * 0.34, "square": 16}[shape]
            rr = [b.get("r", base)] * 4
        m = min(w / 2, h / 2)
        for r_, (kx, ky) in zip(rr, ((x, y), (x + w, y), (x + w, y + h), (x, y + h))):
            r_ = max(0.0, min(r_, m))
            ccx = kx + (r_ if kx == x else -r_)
            ccy = ky + (r_ if ky == y else -r_)
            if ((lx < ccx) if kx == x else (lx > ccx)) and ((ly < ccy) if ky == y else (ly > ccy)):
                return math.hypot(lx - ccx, ly - ccy) <= r_
        return True

    def _hit(self, px, py) -> Optional[str]:
        s, ox, oy = self._transform()
        gx, gy = (px - ox) / s, (py - oy) / s
        for n, b in self._phys.items():
            if self._in_button(b, gx - DX, gy):
                return n
        for n, (x, y, w, h) in self._callouts.items():
            if x <= gx <= x + w and y <= gy <= y + h:
                return n
        return None

    def _set_hover(self, n):
        if n != self._hover:
            self._hover = n
            self.set_cursor_from_name("pointer" if n else "default")
            self.queue_draw()
            if self._on_hover:
                self._on_hover(n)

    def _on_motion(self, _c, x, y):
        self._set_hover(self._hit(x, y))

    def _on_click(self, _g, _n_press, x, y):
        n = self._hit(x, y)
        if n:
            self._selected = n
            self.queue_draw()
            self._on_activate(n)

    # ---- dessin -------------------------------------------------------------
    def _draw(self, _area, cr, _width, _height):
        fgc = self.get_color()
        fg = (fgc.red, fgc.green, fgc.blue)
        s, ox, oy = self._transform()
        cr.translate(ox, oy)
        cr.scale(s, s)
        self._draw_callouts(cr, fg)
        cr.save()
        cr.translate(DX, 0)
        if "outline" in self._lay["body"]:
            self._draw_body(cr)
        else:
            self._draw_body_round(cr)
        if self._lcd:
            self._draw_lcd(cr)
        self._draw_puck(cr)
        for n, b in self._phys.items():
            self._draw_button(cr, n, b)
        cr.restore()

    # corps -------------------------------------------------------------------
    @staticmethod
    def _cube_glyph(cr, cx, cy, s, rgb, alpha):
        """Petit cube filaire du logo 3Dconnexion (hauteur ≈ s)."""
        cr.save()
        cr.set_source_rgba(*rgb, alpha)
        cr.set_line_width(s * 0.14)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        k = s / 2
        pts = [(0, -k), (0.87 * k, -0.5 * k), (0.87 * k, 0.5 * k),
               (0, k), (-0.87 * k, 0.5 * k), (-0.87 * k, -0.5 * k)]
        cr.move_to(cx + pts[-1][0], cy + pts[-1][1])
        for px, py in pts:
            cr.line_to(cx + px, cy + py)
        cr.close_path()
        cr.stroke()
        for i in (0, 2, 4):
            cr.move_to(cx, cy)
            cr.line_to(cx + pts[i][0], cy + pts[i][1])
        cr.stroke()
        cr.restore()

    def _draw_brand(self, cr):
        """Sérigraphies : logo et nom du modèle, aux positions du relevé."""
        if "brand" in self._lay:
            bx, by = self._lay["brand"]
            if "top_gloss" in self._lay["body"]:
                # logo argenté sur le bandeau laqué (Enterprise) : cube + texte
                tw, _ = _text_size(cr, "3Dconnexion", 44, True)
                self._cube_glyph(cr, bx - tw / 2 - 36, by, 44, (0.84, 0.85, 0.87), 0.95)
                _text(cr, "3Dconnexion", bx + 26, by, 44, (0.84, 0.85, 0.87), 0.95, bold=True)
            else:
                _text(cr, "3Dconnexion", bx, by, 42, (0.80, 0.81, 0.83), 0.85, bold=True, emboss=True)
        if "brand_name" in self._lay:
            _text(cr, self._model_name, *self._lay["brand_name"], 30, KEY_TEXT, 0.25, emboss=True)

    def _draw_top_strip(self, cr, pts):
        """Bandeau trapézoïdal noir brillant en haut du corps (Pro), logo argenté."""
        ymin, ymax = min(p[1] for p in pts), max(p[1] for p in pts)
        _rounded_polygon(cr, pts, 18)
        g = cairo.LinearGradient(0, ymin, 0, ymax)
        g.add_color_stop_rgb(0, 0.10, 0.105, 0.12)
        g.add_color_stop_rgb(0.45, 0.055, 0.06, 0.07)
        g.add_color_stop_rgb(1, 0.03, 0.032, 0.04)
        cr.set_source(g)
        cr.fill()
        # reflet diagonal du vernis
        cr.save()
        _rounded_polygon(cr, pts, 18)
        cr.clip()
        g = cairo.LinearGradient(0, ymin, 0, ymin + (ymax - ymin) * 0.55)
        g.add_color_stop_rgba(0, 1, 1, 1, 0.14)
        g.add_color_stop_rgba(1, 1, 1, 1, 0.0)
        cr.set_source(g)
        cr.paint()
        cr.restore()
        _rounded_polygon(cr, pts, 18)
        cr.set_source_rgba(0, 0, 0, 0.55)
        cr.set_line_width(3)
        cr.stroke()
        if "brand_top" in self._lay:
            _text(cr, "3Dconnexion", *self._lay["brand_top"], 32, (0.82, 0.83, 0.85), 0.95, bold=True)

    def _draw_body(self, cr):
        body = self._lay["body"]
        pts, r = body["outline"], body["corner_radius"]
        y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
        # ombre portée douce (deux passes)
        for dy, grow, a in ((22, 10, 0.16), (12, 3, 0.30)):
            cr.save()
            cr.translate(0, dy)
            _rounded_polygon(cr, pts, r)
            cr.set_source_rgba(0, 0, 0, a)
            cr.set_line_width(grow * 2)
            cr.fill_preserve()
            cr.stroke()
            cr.restore()
        shade = body.get("shade")
        # corps : dégradé multi-tons (haut éclairé, creux médian, bas mat)
        _rounded_polygon(cr, pts, r)
        g = cairo.LinearGradient(0, y0, 0, y1)
        if shade == "matte_black":
            # Enterprise : plastique noir mat, presque noir en bas (photo produit)
            g.add_color_stop_rgb(0.00, 0.225, 0.23, 0.245)
            g.add_color_stop_rgb(0.22, 0.185, 0.19, 0.205)
            g.add_color_stop_rgb(0.50, 0.135, 0.14, 0.155)
            g.add_color_stop_rgb(0.78, 0.095, 0.098, 0.11)
            g.add_color_stop_rgb(1.00, 0.078, 0.08, 0.092)
        elif shade == "charcoal_radial":
            # Pro : anthracite mat, légèrement plus sombre vers les bords
            g.add_color_stop_rgb(0.00, 0.215, 0.22, 0.238)
            g.add_color_stop_rgb(0.40, 0.188, 0.193, 0.21)
            g.add_color_stop_rgb(0.75, 0.155, 0.16, 0.175)
            g.add_color_stop_rgb(1.00, 0.17, 0.175, 0.19)
        else:
            g.add_color_stop_rgb(0.00, 0.245, 0.255, 0.28)
            g.add_color_stop_rgb(0.18, *BODY_TOP)
            g.add_color_stop_rgb(0.45, 0.185, 0.195, 0.215)
            g.add_color_stop_rgb(0.72, 0.165, 0.17, 0.19)
            g.add_color_stop_rgb(1.00, *BODY_BOT)
        cr.set_source(g)
        cr.fill_preserve()
        cr.set_source_rgb(*BODY_EDGE)
        cr.set_line_width(4)
        cr.stroke()
        # liseré clair intérieur (arête biseautée)
        cr.save()
        _rounded_polygon(cr, pts, r)
        cr.clip()
        _rounded_polygon(cr, pts, r)
        cr.set_source_rgba(1, 1, 1, 0.09)
        cr.set_line_width(12)
        cr.stroke()
        if shade == "matte_black":
            # zone encaissée sous le bandeau laqué : les touches 1-12 baignent dans
            # une plage presque noire qui se fond dans le corps (photo produit)
            if "top_gloss" in body:
                gy = max(p[1] for p in body["top_gloss"])
                g = cairo.LinearGradient(0, gy, 0, gy + 215)
                g.add_color_stop_rgba(0, 0, 0, 0.004, 0.62)
                g.add_color_stop_rgba(0.75, 0, 0, 0.004, 0.34)
                g.add_color_stop_rgba(1, 0, 0, 0.004, 0.0)
                cr.set_source(g)
                cr.rectangle(0, gy, self._dev_w, 215)
                cr.fill()
            # flancs concaves : arête éclairée qui suit la taille (volume des côtés)
            cr.save()
            cr.rectangle(0, self._dev_h * 0.50, self._dev_w, self._dev_h * 0.48)
            cr.clip()
            _rounded_polygon(cr, pts, r)
            cr.set_source_rgba(1, 1, 1, 0.075)
            cr.set_line_width(54)
            cr.stroke()
            _rounded_polygon(cr, pts, r)
            cr.set_source_rgba(1, 1, 1, 0.08)
            cr.set_line_width(14)
            cr.stroke()
            cr.restore()
            # modelé du repose-poignet : large lueur douce au centre, bas presque noir
            rx, ry = self._dev_w / 2, self._dev_h * 0.60
            g = cairo.RadialGradient(rx, ry, 60, rx, ry, self._dev_h * 0.46)
            g.add_color_stop_rgba(0, 1, 1, 1, 0.075)
            g.add_color_stop_rgba(1, 1, 1, 1, 0.0)
            cr.set_source(g)
            cr.rectangle(0, self._dev_h * 0.38, self._dev_w, self._dev_h * 0.50)
            cr.fill()
            g = cairo.LinearGradient(0, self._dev_h * 0.72, 0, self._dev_h)
            g.add_color_stop_rgba(0, 0, 0, 0, 0.0)
            g.add_color_stop_rgba(1, 0, 0, 0.004, 0.26)
            cr.set_source(g)
            cr.rectangle(0, self._dev_h * 0.72, self._dev_w, self._dev_h * 0.28)
            cr.fill()
        elif shade == "charcoal_radial":
            # Pro : lumière radiale douce autour de la cuvette du capuchon
            p = self._lay.get("puck")
            lx, ly = p["center"] if p else (self._dev_w / 2, self._dev_h * 0.4)
            g = cairo.RadialGradient(lx, ly, 40, lx, ly, self._dev_w * 0.40)
            g.add_color_stop_rgba(0, 1, 1, 1, 0.10)
            g.add_color_stop_rgba(0.6, 1, 1, 1, 0.045)
            g.add_color_stop_rgba(1, 1, 1, 1, 0.0)
            cr.set_source(g)
            cr.paint()
            # arêtes des flancs sculptés (ailes porte-touches) éclairées
            cr.save()
            cr.rectangle(0, self._dev_h * 0.22, self._dev_w, self._dev_h * 0.48)
            cr.clip()
            _rounded_polygon(cr, pts, r)
            cr.set_source_rgba(1, 1, 1, 0.07)
            cr.set_line_width(26)
            cr.stroke()
            cr.restore()
            # reflet satiné en bas du repose-poignet (photo : bas légèrement plus clair)
            g = cairo.LinearGradient(0, self._dev_h * 0.80, 0, self._dev_h * 0.99)
            g.add_color_stop_rgba(0, 1, 1, 1, 0.0)
            g.add_color_stop_rgba(1, 1, 1, 1, 0.055)
            cr.set_source(g)
            cr.rectangle(0, self._dev_h * 0.80, self._dev_w, self._dev_h * 0.19)
            cr.fill()
        if "top_gloss" in body:
            # bandeau supérieur Enterprise : noir laqué profond, reflet diagonal
            gloss = body["top_gloss"]
            gy = max(p[1] for p in gloss)
            gx0, gx1 = min(p[0] for p in gloss), max(p[0] for p in gloss)
            _rounded_polygon(cr, gloss, r)
            g = cairo.LinearGradient(0, 0, 0, gy)
            g.add_color_stop_rgb(0, 0.045, 0.047, 0.055)
            g.add_color_stop_rgb(0.6, 0.022, 0.024, 0.03)
            g.add_color_stop_rgb(1, 0.012, 0.013, 0.018)
            cr.set_source(g)
            cr.fill()
            # vernis : large reflet diagonal (fenêtre), net côté gauche, noir côté droit
            cr.save()
            _rounded_polygon(cr, gloss, r)
            cr.clip()
            g = cairo.LinearGradient(gx0 + (gx1 - gx0) * 0.18, gy * 1.15,
                                     gx0 + (gx1 - gx0) * 0.72, -gy * 0.25)
            g.add_color_stop_rgba(0.0, 1, 1, 1, 0.15)
            g.add_color_stop_rgba(0.40, 1, 1, 1, 0.105)
            g.add_color_stop_rgba(0.52, 1, 1, 1, 0.015)
            g.add_color_stop_rgba(1.0, 1, 1, 1, 0.0)
            cr.set_source(g)
            cr.paint()
            cr.restore()
            cr.move_to(gx0, gy)
            cr.line_to(gx1, gy)
            cr.set_source_rgba(0, 0, 0, 0.5)
            cr.set_line_width(3)
            cr.stroke()
        if "top_strip" in body:
            self._draw_top_strip(cr, body["top_strip"])
        if shade is None:
            # reflet doux sur le repose-poignet
            rx, ry = self._dev_w / 2, self._dev_h * 0.84
            g = cairo.RadialGradient(rx, ry, 50, rx, ry, 700)
            g.add_color_stop_rgba(0, 1, 1, 1, 0.05)
            g.add_color_stop_rgba(1, 1, 1, 1, 0.0)
            cr.set_source(g)
            cr.rectangle(0, self._dev_h * 0.66, self._dev_w, self._dev_h * 0.34)
            cr.fill()
        # occlusion ambiante : autour de la cuvette du capuchon…
        p = self._lay.get("puck")
        if p:
            cx, cy = p["center"]
            wr = p["ring_radius"] + p["ring_width"] + 30      # rayon de la cuvette (cf. _draw_puck)
            g = cairo.RadialGradient(cx, cy, wr * 0.8, cx, cy, wr * 1.45)
            g.add_color_stop_rgba(0.0, 0, 0, 0, 0.26)
            g.add_color_stop_rgba(0.55, 0, 0, 0, 0.10)
            g.add_color_stop_rgba(1.0, 0, 0, 0, 0.0)
            cr.set_source(g)
            cr.arc(cx, cy, wr * 1.45, 0, 2 * math.pi)
            cr.fill()
            # …et sous la rangée de touches du haut
            kt = [b for b in self._phys.values() if b["rect"][1] + b["rect"][3] < cy - p["ring_radius"]]
            if kt:
                ky = max(b["rect"][1] + b["rect"][3] for b in kt)
                g = cairo.LinearGradient(0, ky - 8, 0, ky + 46)
                g.add_color_stop_rgba(0, 0, 0, 0, 0.14)
                g.add_color_stop_rgba(1, 0, 0, 0, 0.0)
                cr.rectangle(0, ky - 8, self._dev_w, 54)
                cr.set_source(g)
                cr.fill()
        cr.restore()
        self._draw_brand(cr)

    def _draw_body_round(self, cr):
        """Modèles ronds (Compact / Navigator / Wireless) : large socle argenté brossé
        + module noir arrondi, comme sur la photo produit."""
        body = self._lay["body"]
        disc = body["circle"]
        ring = body.get("base_ring", disc)
        cx, cy = disc["center"]
        rr, dr = ring["radius"], disc["radius"]
        # ombre portée du socle (deux passes, douce)
        cr.set_source_rgba(0, 0, 0, 0.16)
        cr.arc(cx, cy + 26, rr + 8, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgba(0, 0, 0, 0.32)
        cr.arc(cx, cy + 14, rr + 2, 0, 2 * math.pi)
        cr.fill()
        # anneau argenté clair (socle), dégradé vertical doux (#d6 -> #9e)
        g = cairo.LinearGradient(cx, cy - rr, cx, cy + rr)
        g.add_color_stop_rgb(0, *RING_TOP)
        g.add_color_stop_rgb(0.4, 0.78, 0.785, 0.795)
        g.add_color_stop_rgb(0.75, 0.70, 0.705, 0.715)
        g.add_color_stop_rgb(1, *RING_BOT)
        cr.set_source(g)
        cr.arc(cx, cy, rr, 0, 2 * math.pi)
        cr.fill()
        # léger brossage radial (très discret sur l'aluminium clair)
        cr.save()
        cr.arc(cx, cy, rr - 2, 0, 2 * math.pi)
        cr.clip()
        cr.set_line_width(2)
        for i in range(120):
            a = i * math.pi / 60 + 0.013
            lum, alpha = ((1, 1, 1), 0.05) if i % 2 == 0 else ((0, 0, 0), 0.03)
            cr.set_source_rgba(*lum, alpha)
            cr.move_to(cx + (dr + 4) * math.cos(a), cy + (dr + 4) * math.sin(a))
            cr.line_to(cx + rr * math.cos(a), cy + rr * math.sin(a))
            cr.stroke()
        cr.restore()
        # arêtes du socle
        cr.set_source_rgba(0, 0, 0, 0.40)
        cr.set_line_width(3)
        cr.arc(cx, cy, rr, 0, 2 * math.pi)
        cr.stroke()
        cr.set_source_rgba(1, 1, 1, 0.65)
        cr.set_line_width(2)
        cr.arc(cx, cy, rr - 4, 0, 2 * math.pi)
        cr.stroke()
        # logo sérigraphié sombre, en bas du socle argenté
        if "brand" in self._lay:
            _text(cr, "3Dconnexion", *self._lay["brand"], 46, (0.22, 0.23, 0.25), 0.9, bold=True)
        # module noir arrondi (dessus du device), satiné
        cr.set_source_rgba(0, 0, 0, 0.30)          # occlusion entre socle et module
        cr.arc(cx, cy + 5, dr + 10, 0, 2 * math.pi)
        cr.fill()
        g = cairo.RadialGradient(cx - dr * 0.25, cy - dr * 0.35, dr * 0.15, cx, cy, dr)
        g.add_color_stop_rgb(0, 0.21, 0.215, 0.235)
        g.add_color_stop_rgb(0.55, 0.155, 0.16, 0.175)
        g.add_color_stop_rgb(0.85, 0.115, 0.12, 0.135)
        g.add_color_stop_rgb(1, 0.085, 0.09, 0.10)
        cr.set_source(g)
        cr.arc(cx, cy, dr, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(*BODY_EDGE)
        cr.set_line_width(4)
        cr.arc(cx, cy, dr, 0, 2 * math.pi)
        cr.stroke()
        # arête supérieure éclairée du module (bord bombé)
        cr.set_source_rgba(1, 1, 1, 0.14)
        cr.set_line_width(5)
        cr.arc(cx, cy, dr - 5, math.radians(150), math.radians(390))
        cr.stroke()

    # écran LCD ---------------------------------------------------------------
    def _draw_lcd(self, cr):
        lcd = self._lcd
        x, y, w, h = lcd["rect"]
        th = lcd["title_h"]
        # dalle encastrée dans le bandeau laqué : fin liseré clair tout autour (photo)
        _rounded_rect(cr, x - 8, y - 8, w + 16, h + 16, 8)
        cr.set_source_rgb(0.04, 0.042, 0.05)
        cr.fill()
        # fond de la dalle : sombre, visible entre et autour des panneaux clairs
        _rounded_rect(cr, x, y, w, h, 4)
        cr.set_source_rgb(0.13, 0.135, 0.15)
        cr.fill()
        _rounded_rect(cr, x - 2, y - 2, w + 4, h + 4, 5)
        cr.set_source_rgba(0.92, 0.93, 0.94, 0.75)
        cr.set_line_width(2.5)
        cr.stroke()
        # barre de titre gris foncé, texte blanc (photo : « profil » centré)
        cr.rectangle(x + 4, y + 4, w - 8, th - 4)
        g = cairo.LinearGradient(0, y, 0, y + th)
        g.add_color_stop_rgb(0, 0.355, 0.365, 0.385)
        g.add_color_stop_rgb(1, 0.285, 0.295, 0.315)
        cr.set_source(g)
        cr.fill()
        _text(cr, self._lcd_title, x + w / 2, y + 2 + th / 2, 22, (0.95, 0.96, 0.97), 0.95,
              bold=True, max_w=w - 40)
        # panneaux clairs (dalle presque blanche, photo produit)
        cols, rows = lcd["cols"], lcd["rows"]
        for pi, (px, py, pw, ph) in enumerate(lcd["panels"]):
            cr.rectangle(px, py, pw, ph)
            g = cairo.LinearGradient(px, py, px + pw, py + ph)
            g.add_color_stop_rgb(0, 0.90, 0.91, 0.92)
            g.add_color_stop_rgb(1, 0.82, 0.835, 0.85)
            cr.set_source(g)
            cr.fill()
            cw, ch = pw / cols, ph / rows
            for ri, names in enumerate(LCD_ORDER[pi]):
                for ci, n in enumerate(names):
                    cx, cy = px + ci * cw, py + ri * ch
                    hot, sel = n == self._hover, n == self._selected
                    if sel or hot:
                        cr.rectangle(cx + 2, cy + 2, cw - 4, ch - 4)
                        cr.set_source_rgba(*BLUE, 0.45 if sel else 0.20)
                        cr.fill()
                    cr.rectangle(cx, cy, cw, ch)
                    cr.set_source_rgba(0.25, 0.27, 0.30, 0.55)
                    cr.set_line_width(2)
                    cr.stroke()
                    _text(cr, n, cx + 8, cy + 13, 20, LCD_TEXT, 0.5, bold=True, max_w=40, align="left")
                    lbl = self._labels.get(n, "")
                    icon = self._icons.get(n)
                    surf = None
                    if icon == RADIAL_GLYPH:
                        _radial_glyph(cr, cx + cw / 2, cy + 30, 20, LCD_TEXT, 0.9)
                    elif icon:
                        surf = surface_for(icon)
                        if surf is not None:
                            paint_icon(cr, surf, cx + cw / 2, cy + 30, 48)
                    with_icon = icon == RADIAL_GLYPH or surf is not None
                    if lbl and lbl != "—":
                        if with_icon:
                            _text(cr, lbl, cx + cw / 2, cy + ch - 20, 30, LCD_TEXT, 0.95, max_w=cw - 8)
                        else:
                            _text(cr, lbl, cx + cw / 2, cy + ch / 2 + 9, 36, LCD_TEXT, 0.95, max_w=cw - 10)
                    else:
                        _text(cr, "—", cx + cw / 2, cy + ch / 2 + 9, 36, LCD_TEXT, 0.3)
        # reflet diagonal du verre (continuité du vernis du bandeau)
        cr.save()
        _rounded_rect(cr, x, y, w, h, 4)
        cr.clip()
        g = cairo.LinearGradient(x + w * 0.10, y + h * 1.3, x + w * 0.52, y - h * 0.5)
        g.add_color_stop_rgba(0.0, 1, 1, 1, 0.14)
        g.add_color_stop_rgba(0.45, 1, 1, 1, 0.07)
        g.add_color_stop_rgba(0.60, 1, 1, 1, 0.0)
        cr.set_source(g)
        cr.paint()
        cr.restore()

    # capuchon ----------------------------------------------------------------
    def _draw_puck(self, cr):
        p = self._lay.get("puck")
        if not p:
            return
        cx, cy = p["center"]
        rr, rw, cap, inner = p["ring_radius"], p["ring_width"], p["cap_radius"], p["cap_inner"]
        dome = p.get("dome")
        # cuvette sombre, bord supérieur ombré (occlusion), bord externe fondu
        wr = rr * 1.22 if dome else rr + rw + 30
        polished = self._lay["body"].get("shade") == "charcoal_radial"   # bol satiné du Pro
        g = cairo.RadialGradient(cx, cy, cap, cx, cy, wr)
        if polished:
            g.add_color_stop_rgb(0, 0.185, 0.19, 0.205)
            g.add_color_stop_rgb(0.72, 0.225, 0.23, 0.245)
            g.add_color_stop_rgb(0.9, 0.19, 0.195, 0.21)
            g.add_color_stop_rgba(1, 0.17, 0.175, 0.19, 0)
        else:
            g.add_color_stop_rgb(0, 0.085, 0.09, 0.105)
            g.add_color_stop_rgb(0.72, 0.115, 0.12, 0.135)
            g.add_color_stop_rgb(0.9, 0.10, 0.105, 0.12)
            g.add_color_stop_rgba(1, 0.10, 0.105, 0.12, 0)
        cr.set_source(g)
        cr.arc(cx, cy, wr, 0, 2 * math.pi)
        cr.fill()
        if not dome:
            # bol poli autour du capuchon : il renvoie la lumière en haut (photo)
            cr.save()
            cr.arc(cx, cy, wr, 0, 2 * math.pi)
            cr.clip()
            g = cairo.LinearGradient(cx, cy - wr, cx, cy + wr * 0.35)
            g.add_color_stop_rgba(0, 1, 1, 1, 0.22 if polished else 0.16)
            g.add_color_stop_rgba(0.55, 1, 1, 1, 0.07 if polished else 0.05)
            g.add_color_stop_rgba(1, 1, 1, 1, 0.0)
            cr.set_source(g)
            cr.paint()
            cr.restore()
        if dome:
            # gorge circulaire de la cuvette, juste au-delà de l'anneau bleu
            cr.set_source_rgba(0, 0, 0, 0.5)
            cr.set_line_width(rw * 0.6)
            cr.arc(cx, cy, rr + rw * 2.2, 0, 2 * math.pi)
            cr.stroke()
            cr.set_source_rgba(1, 1, 1, 0.07)
            cr.set_line_width(3)
            cr.arc(cx, cy, rr + rw * 2.2 + rw * 0.5, math.radians(185), math.radians(355))
            cr.stroke()
        # halo externe + anneau bleu éclairé (fin et net sous le dôme du Compact)
        halo = ((rw * 2.6, 0.10), (rw * 1.8, 0.18)) if dome else \
            ((rw * 3.4, 0.08), (rw * 2.2, 0.15), (rw * 1.5, 0.24))
        for lw, a in halo:
            cr.set_source_rgba(*RING_BLUE, a)
            cr.set_line_width(lw)
            cr.arc(cx, cy, rr, 0, 2 * math.pi)
            cr.stroke()
        cr.set_source_rgb(*RING_BLUE)
        cr.set_line_width(rw)
        cr.arc(cx, cy, rr, 0, 2 * math.pi)
        cr.stroke()
        # pointe de brillance du néon : plus clair en haut
        cr.set_source_rgba(*BLUE_LIGHT, 0.9)
        cr.set_line_width(rw * 0.45)
        cr.arc(cx, cy, rr, math.radians(195), math.radians(345))
        cr.stroke()
        cr.set_source_rgba(1, 1, 1, 0.5)
        cr.set_line_width(rw * 0.22)
        cr.arc(cx, cy, rr, math.radians(215), math.radians(325))
        cr.stroke()
        if p.get("ticks"):
            # quatre petits traits de repère N/E/S/O en travers de l'anneau bleu
            cr.set_source_rgba(0.02, 0.02, 0.03, 0.9)
            cr.set_line_width(rw * 0.42)
            for ang in (0, 90, 180, 270):
                a = math.radians(ang)
                cr.move_to(cx + (rr - rw * 2.0) * math.cos(a), cy + (rr - rw * 2.0) * math.sin(a))
                cr.line_to(cx + (rr + rw * 2.0) * math.cos(a), cy + (rr + rw * 2.0) * math.sin(a))
                cr.stroke()
        # ombre du capuchon dans la cuvette
        g = cairo.RadialGradient(cx + 3, cy + 8, cap * 0.8, cx + 3, cy + 8, cap + 14)
        g.add_color_stop_rgba(0, 0, 0, 0, 0.5)
        g.add_color_stop_rgba(1, 0, 0, 0, 0.0)
        cr.set_source(g)
        cr.arc(cx + 3, cy + 8, cap + 14, 0, 2 * math.pi)
        cr.fill()
        if dome:
            self._draw_dome(cr, cx, cy, cap)
            return
        # capuchon plat (Enterprise / Pro) : jupe tronconique sombre, disque supérieur
        # cerclé d'un anneau argenté brillant (photo produit)
        rim = p.get("cap_rim")
        g = cairo.LinearGradient(cx, cy - cap, cx, cy + cap)
        g.add_color_stop_rgb(0, 0.38, 0.385, 0.40)
        g.add_color_stop_rgb(0.45, 0.17, 0.175, 0.19)
        g.add_color_stop_rgb(1, 0.06, 0.062, 0.072)
        cr.set_source(g)
        cr.arc(cx, cy, cap, 0, 2 * math.pi)
        cr.fill()
        # joints de moulage de la jupe (N/E/S/O), discrets
        cr.set_source_rgba(0, 0, 0, 0.22)
        cr.set_line_width(cap * 0.025)
        for ang in (0, 90, 180, 270):
            a = math.radians(ang)
            cr.move_to(cx + (inner + cap * 0.10) * math.cos(a), cy + (inner + cap * 0.10) * math.sin(a))
            cr.line_to(cx + cap * 0.97 * math.cos(a), cy + cap * 0.97 * math.sin(a))
            cr.stroke()
        # arêtes de la jupe
        cr.set_source_rgba(0, 0, 0, 0.55)
        cr.set_line_width(3)
        cr.arc(cx, cy, cap, 0, 2 * math.pi)
        cr.stroke()
        cr.set_source_rgba(1, 1, 1, 0.12)
        cr.set_line_width(4)
        cr.arc(cx, cy, cap - 4, math.radians(190), math.radians(350))
        cr.stroke()
        # anneau argenté au bord du disque supérieur
        rw_ring = inner * (0.10 if rim else 0.08)
        g = cairo.LinearGradient(cx, cy - inner, cx, cy + inner)
        g.add_color_stop_rgb(0, 0.93, 0.935, 0.94)
        g.add_color_stop_rgb(0.45, 0.78, 0.785, 0.80)
        g.add_color_stop_rgb(0.75, 0.56, 0.565, 0.58)
        g.add_color_stop_rgb(1, 0.82, 0.825, 0.84)
        cr.set_source(g)
        cr.set_line_width(rw_ring)
        cr.arc(cx, cy, inner - rw_ring / 2, 0, 2 * math.pi)
        cr.stroke()
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.set_line_width(2)
        cr.arc(cx, cy, inner, 0, 2 * math.pi)
        cr.stroke()
        ri = inner - rw_ring
        if rim:
            # Enterprise : disque supérieur anthracite brossé
            g = cairo.LinearGradient(cx, cy - ri, cx, cy + ri)
            g.add_color_stop_rgb(0, 0.40, 0.405, 0.42)
            g.add_color_stop_rgb(0.55, 0.30, 0.305, 0.32)
            g.add_color_stop_rgb(1, 0.165, 0.17, 0.185)
            cr.set_source(g)
            cr.arc(cx, cy, ri, 0, 2 * math.pi)
            cr.fill()
            # brossage circulaire : fins anneaux concentriques à peine visibles
            cr.save()
            cr.arc(cx, cy, ri - 2, 0, 2 * math.pi)
            cr.clip()
            cr.set_line_width(1.5)
            for i in range(6):
                rr2 = ri * (0.25 + 0.12 * i)
                cr.set_source_rgba(1, 1, 1, 0.02 if i % 2 else 0.035)
                cr.arc(cx, cy, rr2, 0, 2 * math.pi)
                cr.stroke()
            # douce lumière venant du haut
            g = cairo.LinearGradient(cx, cy - ri, cx, cy + ri * 0.2)
            g.add_color_stop_rgba(0, 1, 1, 1, 0.10)
            g.add_color_stop_rgba(1, 1, 1, 1, 0.0)
            cr.set_source(g)
            cr.paint()
            cr.restore()
        else:
            # Pro : disque supérieur noir laqué, reflet clair dans la moitié basse
            g = cairo.LinearGradient(cx, cy - ri, cx, cy + ri)
            g.add_color_stop_rgb(0, 0.025, 0.027, 0.035)
            g.add_color_stop_rgb(0.6, 0.04, 0.042, 0.05)
            g.add_color_stop_rgb(1, 0.06, 0.063, 0.075)
            cr.set_source(g)
            cr.arc(cx, cy, ri, 0, 2 * math.pi)
            cr.fill()
            cr.save()
            cr.arc(cx, cy, ri - 1.5, 0, 2 * math.pi)
            cr.clip()
            g = cairo.RadialGradient(cx - ri * 0.3, cy + ri * 0.85, ri * 0.1,
                                     cx - ri * 0.3, cy + ri * 0.85, ri * 1.15)
            g.add_color_stop_rgba(0, 0.75, 0.77, 0.80, 0.55)
            g.add_color_stop_rgba(0.55, 0.55, 0.57, 0.60, 0.22)
            g.add_color_stop_rgba(1, 1, 1, 1, 0.0)
            cr.set_source(g)
            cr.paint()
            cr.restore()

    def _draw_dome(self, cr, cx, cy, cap):
        """Grand capuchon-dôme noir brillant du Compact : reflet « horizon » large
        dans la moitié haute, noir profond dessous (cf. photo produit)."""
        # horizon : arc elliptique aplati, sommet vers cy - 0.24·cap, bords vers cy - 0.06·cap
        hcy, hf, hr = cy - cap * 0.05, 0.20, cap * 0.985

        def horizon_path(extra=0.0):
            cr.save()
            cr.translate(cx, hcy)
            cr.scale(1.0, hf)
            cr.new_path()
            cr.arc(0, 0, hr + extra, math.radians(183), math.radians(357))
            cr.restore()
        # base du dôme
        g = cairo.LinearGradient(cx, cy - cap, cx, cy + cap)
        g.add_color_stop_rgb(0, 0.09, 0.093, 0.105)
        g.add_color_stop_rgb(0.45, 0.05, 0.052, 0.06)
        g.add_color_stop_rgb(1, 0.055, 0.057, 0.066)
        cr.set_source(g)
        cr.arc(cx, cy, cap, 0, 2 * math.pi)
        cr.fill()
        cr.save()
        cr.arc(cx, cy, cap - 2, 0, 2 * math.pi)
        cr.clip()
        # voile brillant de la moitié haute (reflet de la fenêtre), jusqu'à l'horizon
        g = cairo.LinearGradient(cx, cy - cap, cx, cy + cap * 0.05)
        g.add_color_stop_rgba(0, 1, 1, 1, 0.22)
        g.add_color_stop_rgba(0.5, 1, 1, 1, 0.11)
        g.add_color_stop_rgba(1, 1, 1, 1, 0.03)
        cr.set_source(g)
        cr.paint()
        # vignette : le pourtour du dôme reste sombre, le reflet est au centre
        g = cairo.RadialGradient(cx, cy - cap * 0.2, cap * 0.45, cx, cy - cap * 0.2, cap * 1.1)
        g.add_color_stop_rgba(0, 0, 0, 0, 0)
        g.add_color_stop_rgba(1, 0, 0, 0.01, 0.42)
        cr.set_source(g)
        cr.paint()
        # sous l'horizon : noir profond qui suit la courbe, léger renvoi de lumière en bas
        horizon_path()
        cr.line_to(cx + cap, cy + cap)
        cr.line_to(cx - cap, cy + cap)
        cr.close_path()
        g = cairo.LinearGradient(cx, cy - cap * 0.25, cx, cy + cap)
        g.add_color_stop_rgb(0, 0.012, 0.012, 0.018)
        g.add_color_stop_rgb(0.7, 0.022, 0.022, 0.028)
        g.add_color_stop_rgb(1, 0.07, 0.072, 0.082)
        cr.set_source(g)
        cr.fill()
        # ligne d'horizon lumineuse
        horizon_path()
        cr.set_source_rgba(1, 1, 1, 0.20)
        cr.set_line_width(8)
        cr.stroke()
        horizon_path()
        cr.set_source_rgba(1, 1, 1, 0.38)
        cr.set_line_width(3.5)
        cr.stroke()
        # fin liseré clair sur le bord supérieur du dôme
        cr.set_source_rgba(1, 1, 1, 0.28)
        cr.set_line_width(4)
        cr.arc(cx, cy, cap - 4, math.radians(195), math.radians(345))
        cr.stroke()
        cr.restore()
        # arête sombre du pourtour
        cr.set_source_rgba(0, 0, 0, 0.6)
        cr.set_line_width(3)
        cr.arc(cx, cy, cap, 0, 2 * math.pi)
        cr.stroke()

    # touches -----------------------------------------------------------------
    @staticmethod
    def _key_face(cr, x, y, w, h, r, taper, radii=None):
        """Contour d'une touche : rectangle arrondi, trapèze arrondi (clé de voûte,
        bord inférieur rétréci de `taper`×w de chaque côté) pour les arcs de touches,
        ou rayons de coins indépendants (`radii`, touches 1-12 de l'Enterprise)."""
        if taper:
            d = w * taper
            _rounded_polygon(cr, [(x, y), (x + w, y), (x + w - d, y + h), (x + d, y + h)], r)
        elif radii:
            _rounded_rect4(cr, x, y, w, h, radii)
        else:
            _rounded_rect(cr, x, y, w, h, r)

    def _draw_button(self, cr, name, b):
        if b["shape"] == "arc":
            self._draw_arc_button(cr, name, b)
            return
        if b["shape"] == "wedge":
            self._draw_wedge_button(cr, name, b)
            return
        x, y, w, h = b["rect"]
        shape, tilt = b["shape"], b.get("tilt", 0)
        taper = b.get("taper", 0)
        radii = b.get("radii")
        gloss = b.get("style") == "gloss"
        plateau = b.get("plateau")
        hot, sel = name == self._hover, name == self._selected
        cr.save()
        if tilt:
            cx, cy = x + w / 2, y + h / 2
            cr.translate(cx, cy)
            cr.rotate(math.radians(tilt))
            cr.translate(-cx, -cy)
        r = {"key": 12, "pill": min(w, h) * 0.34, "square": 16}[shape]
        if taper:
            r = 22                      # touches en éventail du Pro : coins plus doux
        if "r" in b:
            r = b["r"]                  # rayon de coin relevé sur la photo

        def face(fx, fy, fw, fh):
            self._key_face(cr, fx, fy, fw, fh, r, taper, radii)
        # ombre portée douce (deux passes)
        face(x + 3, y + 9, w, h)
        cr.set_source_rgba(0, 0, 0, 0.22)
        cr.fill()
        face(x + 1, y + 6, w, h)
        cr.set_source_rgba(0, 0, 0, 0.48)
        cr.fill()
        # halo doux de sélection
        if sel:
            face(x, y, w, h)
            cr.set_source_rgba(*BLUE, 0.35)
            cr.set_line_width(16)
            cr.stroke()
        # face : dégradé vertical du capuchon
        face(x, y, w, h)
        g = cairo.LinearGradient(x, y, x, y + h)
        if sel:
            g.add_color_stop_rgb(0, 0.32, 0.54, 0.88)
            g.add_color_stop_rgb(0.5, 0.25, 0.46, 0.80)
            g.add_color_stop_rgb(1, 0.19, 0.38, 0.72)
        elif hot:   # survol : capuchon un peu plus clair
            g.add_color_stop_rgb(0, 0.31, 0.32, 0.35)
            g.add_color_stop_rgb(0.5, 0.275, 0.285, 0.31)
            g.add_color_stop_rgb(1, 0.235, 0.245, 0.27)
        elif gloss:  # touches 1-12 Enterprise : capuchon noir vernis, net dégradé haut→bas
            g.add_color_stop_rgb(0, 0.315, 0.32, 0.34)
            g.add_color_stop_rgb(0.35, 0.235, 0.24, 0.26)
            g.add_color_stop_rgb(0.75, 0.15, 0.155, 0.17)
            g.add_color_stop_rgb(1, 0.10, 0.104, 0.115)
        elif plateau:  # collerette du capuchon : plus sombre que le plateau
            g.add_color_stop_rgb(0, 0.206, 0.214, 0.234)
            g.add_color_stop_rgb(0.55, 0.168, 0.175, 0.193)
            g.add_color_stop_rgb(1, 0.136, 0.142, 0.158)
        else:
            g.add_color_stop_rgb(0, *KEY_TOP)
            g.add_color_stop_rgb(0.5, 0.222, 0.232, 0.255)
            g.add_color_stop_rgb(1, *KEY_BOT)
        cr.set_source(g)
        cr.fill()
        if plateau:
            # plateau surélevé : face supérieure plus claire, cernée par la
            # collerette sombre, filet de lumière sur son arête haute
            pi = max(3.0, min(w, h) * 0.17)
            px_, py_, pw_, ph_ = x + pi, y + pi, w - 2 * pi, h - 2 * pi
            pr = max(3.0, r - pi * 0.65)

            def pface(dx=0.0, dy=0.0):
                self._key_face(cr, px_ + dx, py_ + dy, pw_, ph_, pr, taper, None)
            pface(0, 2)                       # ombre du plateau sur la collerette
            cr.set_source_rgba(0, 0, 0, 0.28)
            cr.fill()
            pface()
            g = cairo.LinearGradient(0, py_, 0, py_ + ph_)
            if sel:
                g.add_color_stop_rgb(0, 0.38, 0.60, 0.93)
                g.add_color_stop_rgb(1, 0.25, 0.46, 0.80)
            elif hot:
                g.add_color_stop_rgb(0, 0.345, 0.355, 0.385)
                g.add_color_stop_rgb(1, 0.285, 0.295, 0.32)
            else:
                g.add_color_stop_rgb(0, 0.295, 0.305, 0.332)
                g.add_color_stop_rgb(0.55, 0.258, 0.268, 0.293)
                g.add_color_stop_rgb(1, 0.222, 0.232, 0.255)
            cr.set_source(g)
            cr.fill()
            cr.save()
            pface()
            cr.clip()
            pface(0.5, 1)
            cr.set_source_rgba(1, 1, 1, 0.24)
            cr.set_line_width(2.4)
            cr.stroke()
            cr.restore()
        else:
            # biseau : filet de lumière sur l'arête haute, ombre sur l'arête basse
            cr.save()
            face(x, y, w, h)
            cr.clip()
            face(x + 1, y + 1, w - 2, h + 6)
            cr.set_source_rgba(1, 1, 1, 0.38 if gloss else 0.27)
            cr.set_line_width(3.5 if gloss else 2.8)
            cr.stroke()
            if gloss:
                # reflet vernis : bande claire juste sous l'arête haute
                g = cairo.LinearGradient(x, y, x, y + h * 0.42)
                g.add_color_stop_rgba(0, 1, 1, 1, 0.14)
                g.add_color_stop_rgba(1, 1, 1, 1, 0.0)
                cr.set_source(g)
                cr.rectangle(x, y, w, h * 0.42)
                cr.fill()
            face(x + 1, y - 6, w - 2, h + 5)
            cr.set_source_rgba(0, 0, 0, 0.38)
            cr.set_line_width(3)
            cr.stroke()
            cr.restore()
        # contour
        face(x, y, w, h)
        if sel or hot:
            cr.set_source_rgba(*BLUE_LIGHT, 1 if sel else 0.9)
            cr.set_line_width(6 if sel else 3)
        else:
            cr.set_source_rgba(0, 0, 0, 0.7)
            cr.set_line_width(2)
        cr.stroke()
        # marquages (gravures réduites sur les capuchons à plateau : elles doivent
        # tenir sur la face supérieure, pas sur la collerette)
        def fs(v):
            return v * 0.76 if plateau else v
        col = (1, 1, 1) if sel else KEY_TEXT
        sub_col = (0.85, 0.92, 1.0) if sel else BLUE_TEXT
        cx, cy = x + w / 2, y + h / 2
        label = b.get("label", name)
        sub = b.get("sub")
        if b.get("vertical_text"):
            _text(cr, label, cx, cy, fs(34), col, 1, bold=True, angle=-90, emboss=True)
        elif name == "ROTATION":
            _rotate_icon(cr, cx, cy, fs(16), col, 1)
        elif name == "LOCK":
            _lock_icon(cr, cx, cy - 12, 40, col, 1)
            _text(cr, label, cx, cy + 26, 24, col, 1, bold=True, emboss=True)
        elif b.get("icon") == "camera":
            # libellé puis petit appareil photo, comme sur la sérigraphie réelle
            tw, _ = _text_size(cr, label, 34, True)
            total = tw + 14 + 40
            _text(cr, label, cx - total / 2 + tw / 2, cy, 34, col, 1, bold=True, emboss=True)
            _camera_icon(cr, cx + total / 2 - 20, cy, 40, sub_col, 1)
        elif sub and b.get("sub_below"):
            # fonction secondaire gravée sous la principale (ISO1 / ISO2)
            _text(cr, label, cx, cy - 13, 32, col, 1, bold=True, emboss=True)
            _text(cr, sub, cx, cy + 17, 24, sub_col, 1, bold=True, emboss=True)
        elif sub:
            size, sub_size = (fs(36), fs(28)) if shape == "square" else (fs(34), fs(28))
            tw, _ = _text_size(cr, label, size, True)
            sw, _ = _text_size(cr, sub, sub_size, True)
            boxed = b.get("boxed")
            pad = 10 if boxed else 0
            total = tw + 2 * pad + 10 + sw
            lx = cx - total / 2 + pad + tw / 2
            _text(cr, label, lx, cy, size, col, 1, bold=True, emboss=True)
            if boxed:
                # lettre principale encadrée (sérigraphie [T]B, [F]BK, [R]L)
                _rounded_rect(cr, lx - tw / 2 - pad, cy - size * 0.62, tw + 2 * pad, size * 1.24, 7)
                cr.set_source_rgba(*col, 0.85)
                cr.set_line_width(3)
                cr.stroke()
            _text(cr, sub, cx + total / 2 - sw / 2, cy + 3, sub_size, sub_col, 1, bold=True, emboss=True)
        else:
            size = {"key": 40, "pill": 34, "square": 30}[shape]
            if label in ("⟲", "⟳"):
                size = 42               # flèche de roulis gravée en grand (photo)
            elif len(label) > 4:
                size -= 4
            _text(cr, label, cx, cy, fs(size), col, 1, bold=True,
                  max_w=w * 0.78 if plateau else w - 12, emboss=True)
        if b.get("dots"):
            # points de repère en relief de part et d'autre du chiffre (· 8 ·)
            cr.set_source_rgba(*col, 0.8)
            for dx in (-42, 42):
                cr.arc(cx + dx, cy, 4.5, 0, 2 * math.pi)
                cr.fill()
        cr.restore()

    def _draw_wedge_button(self, cr, name, b):
        """Touche « coin d'éventail » du Pro (1-4) : secteur d'anneau aux coins
        arrondis dont le bord interne épouse la cuvette du capuchon et le bord
        externe l'épaule du corps ; collerette sombre + plateau clair surélevé,
        chiffre gravé orienté selon la bissectrice du secteur."""
        wd = b["wedge"]
        cx, cy = wd["center"]
        r0, r1 = wd["r_inner"], wd["r_outer"]
        a0, a1 = math.radians(wd["start"]), math.radians(wd["end"])
        rc = wd["corner"]
        rx, ry, rw, rh = b["rect"]
        hot, sel = name == self._hover, name == self._selected
        cr.save()

        def face(dx=0.0, dy=0.0, inset=0.0, rcf=None):
            cr.save()
            cr.translate(dx, dy)
            ia = inset / ((r0 + r1) / 2)
            _wedge_path(cr, cx, cy, r0 + inset, r1 - inset, a0 + ia, a1 - ia,
                        rc if rcf is None else rcf)
            cr.restore()
        # ombre de contact douce (deux passes, comme les autres touches)
        face(3, 9)
        cr.set_source_rgba(0, 0, 0, 0.22)
        cr.fill()
        face(1, 6)
        cr.set_source_rgba(0, 0, 0, 0.48)
        cr.fill()
        if sel:
            face()
            cr.set_source_rgba(*BLUE, 0.35)
            cr.set_line_width(16)
            cr.stroke()
        # collerette (pied du capuchon), plus sombre que le plateau
        face()
        g = cairo.LinearGradient(0, ry, 0, ry + rh)
        if sel:
            g.add_color_stop_rgb(0, 0.30, 0.51, 0.85)
            g.add_color_stop_rgb(1, 0.17, 0.35, 0.68)
        elif hot:
            g.add_color_stop_rgb(0, 0.27, 0.28, 0.305)
            g.add_color_stop_rgb(1, 0.205, 0.215, 0.235)
        else:
            g.add_color_stop_rgb(0, 0.206, 0.214, 0.234)
            g.add_color_stop_rgb(0.55, 0.168, 0.175, 0.193)
            g.add_color_stop_rgb(1, 0.136, 0.142, 0.158)
        cr.set_source(g)
        cr.fill()
        # plateau surélevé, plus clair
        pi = (r1 - r0) * 0.115
        prc = max(2.0, rc - pi * 0.55)
        face(0, 1.8, pi, prc)                # ombre du plateau sur la collerette
        cr.set_source_rgba(0, 0, 0, 0.28)
        cr.fill()
        face(0, 0, pi, prc)
        g = cairo.LinearGradient(0, ry, 0, ry + rh)
        if sel:
            g.add_color_stop_rgb(0, 0.38, 0.60, 0.93)
            g.add_color_stop_rgb(1, 0.25, 0.46, 0.80)
        elif hot:
            g.add_color_stop_rgb(0, 0.345, 0.355, 0.385)
            g.add_color_stop_rgb(1, 0.285, 0.295, 0.32)
        else:
            g.add_color_stop_rgb(0, 0.295, 0.305, 0.332)
            g.add_color_stop_rgb(0.55, 0.258, 0.268, 0.293)
            g.add_color_stop_rgb(1, 0.222, 0.232, 0.255)
        cr.set_source(g)
        cr.fill()
        # filet de lumière sur l'arête haute du plateau
        cr.save()
        face(0, 0, pi, prc)
        cr.clip()
        face(0.5, 1, pi, prc)
        cr.set_source_rgba(1, 1, 1, 0.24)
        cr.set_line_width(2.4)
        cr.stroke()
        cr.restore()
        # contour
        face()
        if sel or hot:
            cr.set_source_rgba(*BLUE_LIGHT, 1 if sel else 0.9)
            cr.set_line_width(6 if sel else 3)
        else:
            cr.set_source_rgba(0, 0, 0, 0.7)
            cr.set_line_width(2)
        cr.stroke()
        # chiffre gravé, droit vers l'extérieur du secteur
        am = (a0 + a1) / 2
        rm = (r0 + r1) / 2
        col = (1, 1, 1) if sel else KEY_TEXT
        _text(cr, b.get("label", name), cx + rm * math.cos(am), cy + rm * math.sin(am),
              40, col, 1, bold=True, angle=math.degrees(am) + 90, emboss=True)
        cr.restore()

    def _draw_arc_button(self, cr, name, b):
        """Bouton « croissant » du Compact : arc épais à bouts ronds qui épouse le bord
        du module noir, légèrement en saillie, avec une petite encoche près de chaque
        extrémité (cf. photo produit)."""
        a = b["arc"]
        cx, cy = a["center"]
        rad, w = a["radius"], a["width"]
        a0, a1 = math.radians(a["start"]), math.radians(a["end"])
        if a1 < a0:
            a1 += 2 * math.pi
        hot, sel = name == self._hover, name == self._selected
        cr.save()
        cr.set_line_cap(cairo.LINE_CAP_ROUND)

        def arc_path(shrink=0.0):
            cr.new_path()
            cr.arc(cx, cy, rad, a0 + shrink, a1 - shrink)
        # ombre portée (le bouton est en saillie)
        cr.save()
        cr.translate(2, 7)
        arc_path()
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.set_line_width(w)
        cr.stroke()
        cr.restore()
        # halo de sélection
        if sel:
            arc_path()
            cr.set_source_rgba(*BLUE, 0.35)
            cr.set_line_width(w + 26)
            cr.stroke()
        # face : dégradé vertical comme les autres touches
        y0, y1 = cy - rad - w / 2, cy + rad + w / 2
        g = cairo.LinearGradient(0, y0, 0, y1)
        if sel:
            g.add_color_stop_rgb(0, 0.32, 0.54, 0.88)
            g.add_color_stop_rgb(1, 0.19, 0.38, 0.72)
        elif hot:
            g.add_color_stop_rgb(0, 0.30, 0.31, 0.34)
            g.add_color_stop_rgb(1, 0.21, 0.22, 0.24)
        else:
            g.add_color_stop_rgb(0, 0.21, 0.215, 0.235)
            g.add_color_stop_rgb(1, 0.125, 0.13, 0.145)
        arc_path()
        cr.set_source(g)
        cr.set_line_width(w)
        cr.stroke()
        # arête éclairée côté extérieur, ombre côté intérieur
        mid = (a0 + a1) / 2
        outer = rad + w * 0.30
        cr.set_source_rgba(1, 1, 1, 0.40 if hot or sel else 0.28)
        cr.set_line_width(w * 0.14)
        cr.new_path()
        cr.arc(cx, cy, outer, a0 + 0.03, a1 - 0.03)
        cr.stroke()
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.set_line_width(w * 0.12)
        cr.new_path()
        cr.arc(cx, cy, rad - w * 0.33, a0 + 0.04, a1 - 0.04)
        cr.stroke()
        # contour (surligné au survol / à la sélection) : anneau bleu autour du croissant
        if sel or hot:
            cr.push_group()
            cr.set_source_rgb(*BLUE_LIGHT)
            cr.set_line_width(w + (12 if sel else 6))
            arc_path()
            cr.stroke()
            cr.set_operator(cairo.OPERATOR_CLEAR)
            cr.set_line_width(w)
            arc_path()
            cr.stroke()
            cr.pop_group_to_source()
            cr.paint_with_alpha(1 if sel else 0.9)
        # encoches près des extrémités
        cr.set_source_rgba(0, 0, 0, 0.55)
        cr.set_line_width(w * 0.10)
        for ea in (a0 + 0.10, a1 - 0.10):
            cr.move_to(cx + (rad - w * 0.42) * math.cos(ea), cy + (rad - w * 0.42) * math.sin(ea))
            cr.line_to(cx + (rad + w * 0.42) * math.cos(ea), cy + (rad + w * 0.42) * math.sin(ea))
            cr.stroke()
        # discret numéro au centre du croissant
        lx, ly = cx + rad * math.cos(mid), cy + rad * math.sin(mid)
        _text(cr, b.get("label", name), lx, ly, 40, (1, 1, 1) if sel else KEY_TEXT,
              0.9 if (hot or sel) else 0.55, bold=True)
        cr.restore()

    # étiquettes de rappel ----------------------------------------------------
    def _chip(self, cr, fg, name, rect):
        x, y, w, h = rect
        hot, sel = name == self._hover, name == self._selected
        virtual = name in self._virtual
        _rounded_rect(cr, x, y, w, h, 20)
        if sel:
            cr.set_source_rgba(*BLUE, 0.22)
        elif hot:
            cr.set_source_rgba(*BLUE, 0.12)
        else:
            cr.set_source_rgba(*fg, 0.05)
        cr.fill_preserve()
        if sel or hot:
            cr.set_source_rgba(*BLUE, 0.9)
            cr.set_line_width(4)
        else:
            cr.set_source_rgba(*fg, 0.22 if virtual else 0.18)
            cr.set_line_width(2)
        if virtual:
            cr.set_dash([10, 8])
        cr.stroke()
        cr.set_dash([])
        pad = 20
        tag = BUTTON_TAGS.get(name, name)
        nw, _ = _text(cr, tag, x + pad, y + h / 2, 36, BLUE if (sel or hot) else fg, 1.0, bold=True, align="left")
        lbl = self._labels.get(name, "")
        lx, lw = x + pad + nw + 16, w - 2 * pad - nw - 16
        if lbl and lbl != "—":
            _text(cr, lbl, lx, y + h / 2, 36, fg, 0.85, max_w=lw, align="left")
        else:
            _text(cr, self._virtual_hint.get(name, "—"), lx, y + h / 2, 32, fg, 0.4, max_w=lw, align="left")

    def _draw_callouts(self, cr, fg):
        if self._virtual:
            _text(cr, "Pointillés : appui long ou bouton virtuel, sans touche dédiée sur ce modèle",
                  self._W / 2, self._dev_h + LEGEND_H / 2 + 6, 30, fg, 0.5)
        for name, rect in self._callouts.items():
            if name in self._virtual:
                self._chip(cr, fg, name, rect)
                continue
            x, y, w, h = rect
            bx, by, bw, bh = self._phys[name]["rect"]
            left = x < DX
            # ligne de rappel : du bord de l'étiquette au bord de la touche
            x0, y0 = (x + w if left else x), y + h / 2
            x1, y1 = DX + (bx if left else bx + bw), by + bh / 2
            hot = name in (self._hover, self._selected)
            cr.set_source_rgba(*(BLUE if hot else fg), 0.9 if hot else 0.35)
            cr.set_line_width(4 if hot else 2)
            cr.move_to(x0, y0)
            xm = x0 + (x1 - x0) * 0.45
            cr.curve_to(xm, y0, xm, y1, x1, y1)
            cr.stroke()
            cr.arc(x1, y1, 7 if hot else 5, 0, 2 * math.pi)
            cr.fill()
            self._chip(cr, fg, name, rect)
