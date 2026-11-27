"""Icônes d'outils des applications (daemon/icons.py) pour l'interface : chargement
en arrière-plan, cache des surfaces cairo, choix de la variante sombre/claire.

`daemon.icons` retrouve l'icône propre à l'application (Rhino 8, BricsCAD, Blender)
d'une action (macro « _Move » + Entrée, touche « g »…) et la met en cache en PNG.
Un appel déjà en cache prend ~1 ms, mais le premier rendu d'une icône (SVG) prend
~30 ms et Blender peut télécharger depuis GitHub : tout passe donc par un thread et
le résultat revient sur le thread GTK via GLib.idle_add. Si `daemon.icons` est
indisponible, tout reste fonctionnel : aucune icône n'est affichée.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional

import cairo

from common import Action, Profile, library_app_for  # noqa: I001
from gi.repository import Adw, GLib, Gtk  # noqa: E402

try:
    from daemon import icons as _icons
except Exception:  # pragma: no cover - daemon/icons.py absent ou dépendance manquante
    _icons = None

ICON_APPS = ("rhino", "bricscad", "blender")
ICON_TYPES = ("key", "macro", "text", "command")      # types d'action pouvant avoir une icône
RADIAL_GLYPH = "@radial"                              # valeur spéciale : pictogramme « menu radial »


def available() -> bool:
    return _icons is not None


def app_for_profile(profile: Optional[Profile]) -> Optional[str]:
    """Identifiant d'application des icônes pour un profil : son id s'il est rhino /
    bricscad / blender, sinon l'application de la bibliothèque, sinon None."""
    if profile is None:
        return None
    if profile.id in ICON_APPS:
        return profile.id
    app = library_app_for(profile)
    return app if app in ICON_APPS else None


def is_dark() -> bool:
    try:
        return bool(Adw.StyleManager.get_default().get_dark())
    except Exception:  # pragma: no cover
        return False


def action_dict(a: Any) -> Optional[dict]:
    """Dict {"type", "value", "label"} d'une Action (ou d'un dict déjà formé), None si vide."""
    if a is None:
        return None
    if isinstance(a, dict):
        return a
    if isinstance(a, Action):
        return a.to_dict()
    return {"type": getattr(a, "type", None), "value": getattr(a, "value", None), "label": getattr(a, "label", "")}


def macro_dict(steps: list, label: str = "") -> dict:
    return {"type": "macro", "value": [str(s) for s in steps], "label": label or ""}


def icon_path_sync(app: Optional[str], action: Any, *, size: int = 64, dark: bool = True) -> Optional[str]:
    """Recherche synchrone (à n'appeler que depuis un thread de travail)."""
    if _icons is None or not app:
        return None
    d = action_dict(action)
    if not d or d.get("type") not in ICON_TYPES:
        return None
    try:
        return _icons.icon_for(app, d, size=size, dark=dark)
    except Exception:  # noqa: BLE001
        return None


class IconLoader:
    """Charge en arrière-plan les icônes d'une série d'actions.

    `load(app, items, callback)` : `items` est une liste de (clé, action) ; `callback(dict)`
    reçoit {clé: chemin PNG} pour les actions résolues, sur le thread GTK. Chaque nouvel
    appel invalide les précédents : seul le résultat du dernier `load` est livré.
    """

    def __init__(self) -> None:
        self._gen = 0

    def cancel(self) -> None:
        self._gen += 1

    def load(self, app: Optional[str], items: list, callback: Callable[[dict], None], *,
             size: int = 64, dark: Optional[bool] = None) -> None:
        self._gen += 1
        gen = self._gen
        if dark is None:
            dark = is_dark()
        todo = []
        for key, a in items:
            d = action_dict(a)
            if d and d.get("type") in ICON_TYPES:
                todo.append((key, d))
        if _icons is None or not app or not todo:
            callback({})
            return

        def work():
            out: dict = {}
            for key, d in todo:
                if gen != self._gen:
                    return
                path = icon_path_sync(app, d, size=size, dark=dark)
                if path:
                    out[key] = path

            def deliver():
                if gen == self._gen:
                    callback(out)
                return False
            GLib.idle_add(deliver)

        threading.Thread(target=work, name="spacemouse-icons", daemon=True).start()


# ---- surfaces cairo (schéma, aperçu radial) ------------------------------------
_surfaces: dict[str, Optional[cairo.ImageSurface]] = {}
_surfaces_lock = threading.Lock()
_SURFACE_CACHE_MAX = 400


def surface_for(path: Optional[str]) -> Optional[cairo.ImageSurface]:
    """Surface cairo d'un PNG en cache (None si absent ou illisible)."""
    if not path:
        return None
    with _surfaces_lock:
        if path in _surfaces:
            return _surfaces[path]
        if len(_surfaces) >= _SURFACE_CACHE_MAX:
            _surfaces.clear()
        try:
            surf: Optional[cairo.ImageSurface] = cairo.ImageSurface.create_from_png(path)
        except Exception:  # noqa: BLE001
            surf = None
        _surfaces[path] = surf
        return surf


def paint_icon(cr: cairo.Context, surf: cairo.ImageSurface, cx: float, cy: float, size: float,
               alpha: float = 1.0) -> None:
    """Dessine `surf` centrée en (cx, cy), mise à l'échelle dans un carré de `size`."""
    iw, ih = surf.get_width(), surf.get_height()
    if iw <= 0 or ih <= 0:
        return
    k = size / max(iw, ih)
    cr.save()
    cr.translate(cx - iw * k / 2, cy - ih * k / 2)
    cr.scale(k, k)
    cr.set_source_surface(surf, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BEST)
    if alpha >= 1.0:
        cr.paint()
    else:
        cr.paint_with_alpha(alpha)
    cr.restore()


def set_image(image: Gtk.Image, path: Optional[str], fallback_icon: str, pixel_size: int) -> None:
    """Affiche le PNG `path` dans une Gtk.Image (sinon l'icône symbolique `fallback_icon`)."""
    image.set_pixel_size(pixel_size)
    if path:
        try:
            from gi.repository import Gdk
            image.set_from_paintable(Gdk.Texture.new_from_filename(path))
            return
        except Exception:  # noqa: BLE001
            pass
    image.set_from_icon_name(fallback_icon)
