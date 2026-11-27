#!/usr/bin/env python3
"""Réglages SpaceMouse — interface graphique GTK4 / libadwaita du driver open
source pour le SpaceMouse Enterprise, dans l'esprit de « 3Dconnexion Settings ».

Lit et écrit ~/.config/spacemouse/config.json (ou $SPACEMOUSE_CONFIG) via
daemon/profiles.py ; le daemon recharge le fichier automatiquement.
"""
from __future__ import annotations

import os
import sys
from dataclasses import asdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from common import (ACTION_TYPE_ICONS, ACTION_TYPE_LABELS, AXES, AXIS_LABELS, CONFIG_DIR,  # noqa: I001
                    DRIVER_ACTION_LABELS, Action, Config, Profile, action_summary, adapt_new_config,
                    button_label, chord_display, config_path_for_model, known_models, load_gui_state,
                    macro_display_fr, model_buttons, models, profiles, resolve_icon, save_gui_state, slugify)
from action_editor import ActionEditor  # noqa: E402
from radial_editor import RadialPage  # noqa: E402
from schematic import NUMBERED, Schematic  # noqa: E402
from icon_loader import ICON_TYPES, RADIAL_GLYPH, IconLoader, app_for_profile, is_dark, set_image  # noqa: E402
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

try:
    from daemon.device import enumerate_devices
except Exception:  # pragma: no cover
    enumerate_devices = None


def detect_model() -> models.Model | None:
    """Modèle du premier SpaceMouse connecté (None si aucun device / pas d'accès)."""
    if enumerate_devices is None:
        return None
    try:
        devs = enumerate_devices()
    except Exception:
        return None
    return devs[0].model if devs else None

APP_ID = "org.spacemouse.Settings"
BUILTIN = {"default": profiles.default_profile, "rhino": profiles.rhino_profile,
           "blender": profiles.blender_profile, "bricscad": profiles.bricscad_profile}

# Modes de mouvement du capuchon (profile.motion_mode) : identifiant, libellé, explication.
MOTION_MODES = [
    ("3d", "3D (natif)", "L'application reçoit les 6 axes (Rhino, Blender, FreeCAD…)"),
    ("scroll", "Défilement 2D", "Le capteur fait défiler et zoomer (Ctrl+molette) : documents, navigateurs…"),
    ("pan2d", "Panoramique 2D", "Déplacement continu par glisser du bouton du milieu, zoom Ctrl+molette : "
                                "canevas 2D (Scribus, GIMP, Inkscape…), plus fluide que le défilement"),
    ("orbit", "Orbite souris", "Pour les logiciels 3D sans support SpaceMouse (BricsCAD…) : le driver émule l'orbite "
                               "(Shift+clic molette), le panoramique (clic molette) et le zoom à la molette"),
]
MODE_BADGES = {"3d": "3D", "scroll": "2D", "pan2d": "Pan 2D", "orbit": "Orbite"}

CSS = """
.type-choice { border-radius: 12px; border: 1px solid alpha(currentColor, 0.15); }
.type-choice:checked { background-color: alpha(@accent_bg_color, 0.3); border-color: @accent_bg_color; color: @accent_color; }
.detail-card { border-radius: 12px; background: alpha(currentColor, 0.05); padding: 12px 16px; }
.status-dot { border-radius: 999px; min-width: 10px; min-height: 10px; }
.status-on { background: @success_color; }
.status-off { background: alpha(currentColor, 0.3); }
.device-card { border-radius: 12px; background: alpha(currentColor, 0.06); }
scale.setting { min-width: 180px; }
.mode-badge { border-radius: 999px; background: alpha(currentColor, 0.09); padding: 2px 8px; font-size: 0.72em; }
"""


# =============================================================================
# Page « Réglages avancés »
# =============================================================================
class DevicePage(Adw.PreferencesPage):
    def __init__(self, cfg: Config, on_change, on_mode_change=None):
        super().__init__()
        self._cfg = cfg
        self._on_change = on_change
        self._on_mode_change = on_mode_change
        self._profile: Profile | None = None
        self._loading = False
        self._scales: dict[str, Gtk.Scale] = {}
        self._switches: dict[str, Gtk.Switch] = {}
        self._spins: dict[str, Adw.SpinRow] = {}

        # ---- mode de mouvement (par profil) ---------------------------------
        g = Adw.PreferencesGroup(title="Mouvement",
                                 description="Comment ce profil traduit les mouvements du capuchon.")
        self._mode_row = Adw.ComboRow(title="Mode de mouvement",
                                      model=Gtk.StringList.new([lab for _m, lab, _d in MOTION_MODES]))
        self._mode_row.connect("notify::selected", self._mode_changed)
        g.add(self._mode_row)
        self.add(g)

        # ---- portée des réglages -------------------------------------------
        g = Adw.PreferencesGroup(title="Portée")
        self._global_row = Adw.SwitchRow(title="Utiliser les réglages globaux",
                                         subtitle="Désactivez pour donner à ce profil ses propres réglages de mouvement.")
        self._global_row.connect("notify::active", self._global_toggled)
        g.add(self._global_row)
        self.add(g)

        # ---- vitesse -------------------------------------------------------------
        g = Adw.PreferencesGroup(title="Vitesse", description="Sensibilité globale et par axe du capuchon.")
        g.add(self._scale_row("speed", "Vitesse générale", 0.1, 3.0, 0.05, fmt=lambda v: f"×{v:.2f}"))
        g.add(self._scale_row("deadzone", "Zone morte", 0.0, 0.3, 0.01, fmt=lambda v: f"{v * 100:.0f} %",
                              subtitle="Mouvement ignoré autour du repos"))
        self.add(g)

        g = Adw.PreferencesGroup(title="Axes", description="Vitesse et inversion de chaque axe.")
        for a in AXES:
            row = self._scale_row("axis_speed." + a, AXIS_LABELS[a], 0.1, 3.0, 0.05, fmt=lambda v: f"×{v:.2f}")
            sw = Gtk.Switch(valign=Gtk.Align.CENTER, tooltip_text="Inverser")
            sw.connect("notify::active", self._switch_changed, "invert." + a)
            self._switches["invert." + a] = sw
            lab = Gtk.Label(label="Inverser", css_classes=["caption", "dim-label"])
            row.add_suffix(lab)
            row.add_suffix(sw)
            g.add(row)
        self.add(g)

        # ---- comportement ----------------------------------------------------------
        g = Adw.PreferencesGroup(title="Comportement")
        for key, title, sub in (
            ("swap_yz", "Échanger les axes Y et Z", "Pour les applications où « avant » signifie « haut »"),
            ("dominant", "Axe dominant", "Seul l'axe le plus sollicité est transmis"),
            ("lock_translation", "Verrouiller la translation", "Seules les rotations sont transmises"),
            ("lock_rotation", "Verrouiller la rotation", "Seules les translations sont transmises"),
        ):
            g.add(self._switch_row(key, title, sub))
        self.add(g)

        # ---- device ----------------------------------------------------------------
        g = Adw.PreferencesGroup(title="Périphérique")
        g.add(self._switch_row("led", "Éclairage LED", "Anneau lumineux autour du capuchon"))
        g.add(self._switch_row("lcd", "Écran LCD", "Afficher les libellés des boutons 1 à 12"))
        g.add(self._spin_row("longpress_ms", "Durée d'un appui long", 200, 3000, 50,
                             subtitle="En millisecondes, pour les touches à double fonction"))
        self.add(g)

        # ---- menu radial ---------------------------------------------------------------
        g = Adw.PreferencesGroup(title="Menu radial",
                                 description="Apparence du menu à l'écran ; l'aperçu de l'onglet « Menus radiaux » en tient compte.")
        g.add(self._spin_row("radial_size", "Taille du menu radial", 260, 900, 10, suffix="px",
                             subtitle="Diamètre du menu à l'écran (agrandi de 20 % au-delà de 8 outils)"))
        g.add(self._scale_row("radial_opacity", "Opacité du fond du menu radial", 0.0, 1.0, 0.01,
                              fmt=lambda v: f"{v * 100:.0f} %", mark=0.92,
                              subtitle="Transparence des secteurs au-dessus de l'application (0 % = fond invisible)"))
        g.add(self._switch_row("radial_show_icons", "Afficher les icônes des outils", "Icône de l'application au-dessus du nom"))
        g.add(self._switch_row("radial_show_labels", "Afficher le nom des outils", "Décoché : icônes seules, plus grandes"))
        self.add(g)

        # ---- macros ----------------------------------------------------------------------
        g = Adw.PreferencesGroup(title="Macros")
        g.add(self._spin_row("macro_char_delay_ms", "Délai entre caractères des macros (ms)", 0, 30, 1,
                             subtitle="Pause entre deux touches frappées ; à augmenter si l'application perd des caractères"))
        self.add(g)

    # ---- fabrique de lignes -------------------------------------------------------
    def _scale_row(self, key, title, lo, hi, step, fmt, subtitle=None, mark=None):
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        scale.set_valign(Gtk.Align.CENTER)
        scale.add_css_class("setting")
        scale.set_draw_value(False)
        scale.set_hexpand(True)
        scale.add_mark((1.0 if hi > 1 else 0.0) if mark is None else mark, Gtk.PositionType.BOTTOM, None)
        value_lbl = Gtk.Label(width_chars=6, xalign=1, css_classes=["numeric"])
        scale.connect("value-changed", lambda s: value_lbl.set_label(fmt(s.get_value())))
        scale.connect("value-changed", self._scale_changed, key)
        row.add_suffix(scale)
        row.add_suffix(value_lbl)
        self._scales[key] = scale
        return row

    def _switch_row(self, key, title, subtitle):
        row = Adw.SwitchRow(title=title, subtitle=subtitle)
        row.connect("notify::active", self._switch_changed, key)
        self._switches[key] = row
        return row

    def _spin_row(self, key, title, lo, hi, step, subtitle=None, suffix=None):
        """Ligne à valeur entière (Adw.SpinRow) ; `suffix` = unité affichée après le compteur."""
        row = Adw.SpinRow.new_with_range(lo, hi, step)
        row.set_title(title)
        if subtitle:
            row.set_subtitle(subtitle)
        if suffix:
            row.add_suffix(Gtk.Label(label=suffix, css_classes=["dim-label"]))
        row.connect("notify::value", self._spin_changed, key)
        self._spins[key] = row
        return row

    # ---- modèle ---------------------------------------------------------------------
    def set_profile(self, profile: Profile):
        self._profile = profile
        self._load()

    def _load(self):
        self._loading = True
        try:
            p = self._profile
            ids = [m for m, _l, _d in MOTION_MODES]
            i = ids.index(p.motion_mode) if p.motion_mode in ids else 0
            self._mode_row.set_selected(i)
            self._mode_row.set_subtitle(MOTION_MODES[i][2])
            self._global_row.set_active(not p.device)
            eff = self._cfg.settings_for(p)
            self._scales["speed"].set_value(eff.speed)
            self._scales["deadzone"].set_value(eff.deadzone)
            for a in AXES:
                self._scales["axis_speed." + a].set_value(eff.axis_speed.get(a, 1.0))
                self._switches["invert." + a].set_active(bool(eff.invert.get(a, False)))
            for k in ("swap_yz", "dominant", "lock_translation", "lock_rotation", "led", "lcd"):
                self._switches[k].set_active(bool(getattr(eff, k)))
            for k in ("longpress_ms", "radial_size", "macro_char_delay_ms"):
                self._spins[k].set_value(int(getattr(eff, k)))
            self._scales["radial_opacity"].set_value(float(eff.radial_opacity))
        finally:
            self._loading = False

    def _store(self, key, value):
        if self._loading or self._profile is None:
            return
        if self._profile.device:            # surcharge du profil
            target = self._profile.device
            if "." in key:
                k1, k2 = key.split(".")
                target.setdefault(k1, {})[k2] = value
            else:
                target[key] = value
        else:                               # réglages globaux
            if "." in key:
                k1, k2 = key.split(".")
                getattr(self._cfg.device, k1)[k2] = value
            else:
                setattr(self._cfg.device, key, value)
        self._on_change()

    def _scale_changed(self, scale, key):
        self._store(key, round(scale.get_value(), 3))

    def _switch_changed(self, sw, _p, key):
        self._store(key, bool(sw.get_active()))

    def _spin_changed(self, spin, _p, key):
        self._store(key, int(spin.get_value()))

    def _mode_changed(self, row, _p):
        i = row.get_selected()
        if i == Gtk.INVALID_LIST_POSITION or i >= len(MOTION_MODES):
            return
        row.set_subtitle(MOTION_MODES[i][2])
        if self._loading or self._profile is None:
            return
        self._profile.motion_mode = MOTION_MODES[i][0]
        self._on_change()
        if self._on_mode_change is not None:
            self._on_mode_change()

    def _global_toggled(self, row, _p):
        if self._loading or self._profile is None:
            return
        if row.get_active():
            self._profile.device = {}
        else:
            # Découpler : le profil part d'une copie des réglages effectifs.
            self._profile.device = asdict(self._cfg.settings_for(self._profile))
        self._on_change()
        self._load()


# =============================================================================
# Page « Boutons »
# =============================================================================
class ButtonsPage(Gtk.Box):
    def __init__(self, on_change, model: models.Model):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_change = on_change
        self._model = model
        self._buttons = model_buttons(model)            # boutons du modèle + appuis longs
        self._profile: Profile | None = None
        self._loading = False
        self._app: str | None = None                    # application des icônes d'outils
        self._icon_loader = IconLoader()                # icônes du schéma (variante claire : LCD clair)
        self._detail_loader = IconLoader()              # icône de la carte de détail (suit le thème)
        try:
            sm = Adw.StyleManager.get_default()
            hid = sm.connect("notify::dark", self._theme_changed)
            self.connect("destroy", lambda *_: (self._icon_loader.cancel(), self._detail_loader.cancel(),
                                                sm.disconnect(hid)))
        except Exception:  # pragma: no cover
            pass

        # Note : un bouton avec une action assignée est géré par le driver, les autres
        # sont transmis à l'application (plugin Rhino, Blender…). Pas de mode à choisir.
        hint = Gtk.Label(label="Un bouton avec une action est géré par le driver ; les autres sont transmis à l'application.",
                         css_classes=["dim-label", "caption"], margin_top=8, margin_start=12, margin_end=12, xalign=0, wrap=True)
        self.append(hint)

        # ---- schéma + liste ----
        self._body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0, vexpand=True)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        self._schematic = Schematic(self._edit, self._hovered, model=model)
        self._schematic.set_margin_top(6); self._schematic.set_margin_bottom(6)
        self._schematic.set_margin_start(6); self._schematic.set_margin_end(6)
        left.append(self._schematic)
        left.append(self._build_detail_card())
        self._body.append(left)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=250)
        side.append(Gtk.Label(label="Tous les boutons", css_classes=["heading"], xalign=0, margin_start=12, margin_top=8, margin_bottom=4))
        self._list = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.NONE)
        self._list.connect("row-activated", lambda _l, r: self._edit(r.button_))
        self._rows: dict[str, Adw.ActionRow] = {}
        for n in self._buttons:
            row = Adw.ActionRow(title=button_label(n), activatable=True)
            row.button_ = n
            tag = Gtk.Label(label=n, css_classes=["caption", "dim-label"], width_chars=6, xalign=0)
            row.add_prefix(tag)
            row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            self._rows[n] = row
            self._list.append(row)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(self._list)
        side.append(sw)
        self._body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self._body.append(side)
        self.append(self._body)

    def _build_detail_card(self):
        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14, css_classes=["detail-card"],
                       margin_start=12, margin_end=12, margin_bottom=12, valign=Gtk.Align.END)
        self._d_icon = Gtk.Image.new_from_icon_name("input-gaming-symbolic")
        self._d_icon.set_pixel_size(36)
        card.append(self._d_icon)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
        self._d_title = Gtk.Label(label="Survolez un bouton du schéma", xalign=0, css_classes=["heading"],
                                  ellipsize=Pango.EllipsizeMode.END)
        self._d_type = Gtk.Label(label="Cliquez pour modifier son action.", xalign=0, css_classes=["dim-label"],
                                 ellipsize=Pango.EllipsizeMode.END)
        self._d_value = Gtk.Label(label="", xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["caption"])
        text.append(self._d_title); text.append(self._d_type); text.append(self._d_value)
        card.append(text)
        self._d_edit = Gtk.Button(label="Modifier…", valign=Gtk.Align.CENTER, css_classes=["suggested-action"],
                                  sensitive=False)
        self._d_edit.connect("clicked", lambda *_: self._edit(self._detail_name) if self._detail_name else None)
        card.append(self._d_edit)
        self._detail_name = None
        return card

    def _hovered(self, name):
        if name is not None:
            self._show_detail(name)

    def _show_detail(self, name):
        self._detail_name = name
        a = self._profile.buttons.get(name) if self._profile else None
        self._d_title.set_label(f"{button_label(name)}  ·  {name}")
        t = a.type if a else "none"
        set_image(self._d_icon, None, ACTION_TYPE_ICONS.get(t, "input-gaming-symbolic"), 36)
        # icône de l'outil de l'application (chargée en arrière-plan)
        self._detail_loader.load(self._app if (a and t in ICON_TYPES) else None, [(name, a)],
                                 lambda found: self._detail_icon_loaded(name, found), size=64, dark=is_dark())
        self._d_type.set_label(ACTION_TYPE_LABELS.get(t, t) + (f" — {a.label}" if a and a.label else ""))
        if a is None or a.type == "none":
            self._d_value.set_label("Aucune action assignée")
        elif a.type == "macro":
            self._d_value.set_label(macro_display_fr(a.value))
        elif a.type == "key":
            self._d_value.set_label(f"{chord_display(a.value or '')}   ({a.value})")
        elif a.type == "driver":
            self._d_value.set_label(DRIVER_ACTION_LABELS.get(a.value, str(a.value)))
        else:
            self._d_value.set_label(str(a.value))
        self._d_edit.set_sensitive(True)

    def _detail_icon_loaded(self, name, found: dict):
        if self._detail_name == name and found.get(name):
            set_image(self._d_icon, found[name], "input-gaming-symbolic", 36)

    def _theme_changed(self, *_):
        if self._detail_name:
            self._show_detail(self._detail_name)

    @property
    def body(self):
        return self._body

    def set_profile(self, profile: Profile):
        self._profile = profile
        self._app = app_for_profile(profile)
        self._schematic.set_lcd_title(profile.name)
        self.refresh()
        if self._detail_name:
            self._show_detail(self._detail_name)

    def refresh(self):
        labels = {n: action_summary(self._profile.buttons.get(n)) for n in self._buttons}
        self._schematic.set_labels(labels)
        for n, row in self._rows.items():
            row.set_subtitle(labels[n])
        if not self._model.has_lcd:
            return                      # pas d'écran LCD : pas d'icônes dans le schéma
        # icônes des cases LCD (1 à 12) : pictogramme pour les menus radiaux, icône de
        # l'application pour les autres actions (résolue en arrière-plan)
        base = {n: RADIAL_GLYPH for n in NUMBERED
                if (a := self._profile.buttons.get(n)) is not None and a.type == "radial"}
        self._schematic.set_icons(base)
        items = [(n, a) for n in NUMBERED if (a := self._profile.buttons.get(n)) is not None and a.type in ICON_TYPES]
        self._icon_loader.load(self._app, items, lambda found: self._schematic.set_icons({**base, **found}),
                               size=64, dark=False)

    def _edit(self, name):
        self._schematic.set_selected(name)
        cur = self._profile.buttons.get(name, Action())

        def apply(a: Action):
            if a.type == "none":
                self._profile.buttons.pop(name, None)
            else:
                self._profile.buttons[name] = a
            self.refresh()
            self._show_detail(name)
            self._on_change()
        self._show_detail(name)
        ActionEditor(cur, self._profile, f"Bouton {name}", apply, subtitle=button_label(name)).present(self)


# =============================================================================
# Sélecteur d'application installée (Gio.AppInfo)
# =============================================================================
def _app_desktop_stem(app: Gio.AppInfo) -> str:
    """Identifiant du fichier .desktop sans son extension (« org.blender.Blender »)."""
    did = app.get_id() or ""
    return did[:-8] if did.endswith(".desktop") else did


def _app_match_patterns(app: Gio.AppInfo) -> list[str]:
    """Motifs de correspondance raisonnables pour une application installée :
    StartupWMClass, nom de l'exécutable (identifiant de l'appli pour un flatpak),
    identifiant du .desktop. Dédoublonnés ; la comparaison du daemon
    (appdetect.FocusInfo.matches) est une sous-chaîne insensible à la casse."""
    pats: list[str] = []
    stem = _app_desktop_stem(app)
    if isinstance(app, Gio.DesktopAppInfo):
        wm = app.get_startup_wm_class()
        if wm:
            pats.append(wm)
    exe = os.path.basename(app.get_executable() or "")
    cmd = app.get_commandline() or ""
    if exe in ("flatpak", "snap") or "flatpak run" in cmd:
        pass                              # lanceur générique : l'identifiant suffit
    elif exe and exe not in ("env", "sh", "bash"):
        pats.append(exe)
    if stem:
        pats.append(stem)
    out: list[str] = []
    for p in pats:
        if p and p not in out:
            out.append(p)
    return out


def _app_icon_name(app: Gio.AppInfo) -> str:
    """Nom d'icône de l'application : le premier nom résoluble dans le thème
    (resolve_icon), sinon le premier nom déclaré."""
    icon = app.get_icon()
    names: list[str] = []
    if isinstance(icon, Gio.ThemedIcon):
        names = [n for n in icon.get_names() if n]
    elif icon is not None:
        s = icon.to_string()
        if s:
            names = [s]
    for n in names:
        if resolve_icon(n):
            return n
    return names[0] if names else ""


class AppPickerDialog(Adw.Dialog):
    """Liste cherchable des applications installées (icône + nom). `on_pick`
    reçoit (nom affiché, nom d'icône, motifs de correspondance)."""

    def __init__(self, on_pick):
        super().__init__(title="Choisir une application", content_width=440, content_height=560)
        self._on_pick = on_pick
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._search = Gtk.SearchEntry(placeholder_text="Rechercher une application…",
                                       margin_start=12, margin_end=12)
        self._search.connect("search-changed", lambda *_: self._list.invalidate_filter())
        box.append(self._search)
        self._list = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.NONE)
        self._list.set_filter_func(self._filter)
        self._list.connect("row-activated", self._activated)
        apps = [a for a in Gio.AppInfo.get_all() if a.should_show()]   # should_show : ignore NoDisplay/Hidden
        apps.sort(key=lambda a: (a.get_display_name() or "").casefold())
        for a in apps:
            row = Adw.ActionRow(title=a.get_display_name() or _app_desktop_stem(a) or "?",
                                subtitle=_app_desktop_stem(a), activatable=True, use_markup=False)
            img = Gtk.Image(pixel_size=24)
            gicon = a.get_icon()
            if gicon is not None:
                img.set_from_gicon(gicon)
            else:
                img.set_from_icon_name("application-x-executable-symbolic")
            row.add_prefix(img)
            row.app_ = a
            self._list.append(row)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(self._list)
        box.append(sw)
        tv.set_content(box)
        self.set_child(tv)
        self.connect("map", lambda *_: self._search.grab_focus())

    def _filter(self, row) -> bool:
        text = self._search.get_text().strip().casefold()
        return (not text or text in (row.get_title() or "").casefold()
                or text in (row.get_subtitle() or "").casefold())

    def _activated(self, _list, row):
        a = row.app_
        self._on_pick(a.get_display_name() or _app_desktop_stem(a),
                      _app_icon_name(a), _app_match_patterns(a))
        self.close()


# =============================================================================
# Dialogue profil (création / édition)
# =============================================================================
class ProfileDialog(Adw.Dialog):
    def __init__(self, cfg: Config, profile: Profile | None, on_done):
        super().__init__(title="Nouveau profil" if profile is None else "Modifier le profil", content_width=460)
        self._cfg, self._profile, self._on_done = cfg, profile, on_done
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label="Annuler"); cancel.connect("clicked", lambda *_: self.close())
        ok = Gtk.Button(label="Créer" if profile is None else "Enregistrer", css_classes=["suggested-action"])
        ok.connect("clicked", self._ok)
        hb.pack_start(cancel); hb.pack_end(ok)
        tv.add_top_bar(hb)
        self.set_child(tv)
        self.set_default_widget(ok)
        page = Adw.PreferencesPage()
        tv.set_content(page)
        g0 = Adw.PreferencesGroup()
        pick = Adw.ActionRow(title="Choisir une application…",
                             subtitle="Remplit le nom, l'icône et les motifs depuis une application installée",
                             activatable=True)
        pick.add_prefix(Gtk.Image.new_from_icon_name("system-search-symbolic"))
        pick.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        pick.connect("activated", lambda *_: AppPickerDialog(self._app_picked).present(self))
        g0.add(pick)
        page.add(g0)
        g = Adw.PreferencesGroup()
        self._name = Adw.EntryRow(title="Nom du profil")
        self._match = Adw.EntryRow(title="Applications (motifs séparés par des virgules)")
        self._icon = Adw.EntryRow(title="Icône (nom d'icône, facultatif)")
        self._icon_preview = Gtk.Image(valign=Gtk.Align.CENTER)
        self._icon.add_suffix(self._icon_preview)
        self._icon.connect("changed", self._icon_changed)
        g.add(self._name); g.add(self._match); g.add(self._icon)
        page.add(g)
        g2 = Adw.PreferencesGroup(description="Les motifs sont comparés à la classe de fenêtre, à l'exécutable et au titre "
                                              "de l'application active (ex. « Rhino.exe », « blender »). Les applications "
                                              "Wine lancées par script n'apparaissent pas dans la liste : saisissez leur "
                                              "motif à la main.")
        page.add(g2)
        gm = Adw.PreferencesGroup(title="Mouvement du capuchon")
        self._mode_checks: dict[str, Gtk.CheckButton] = {}
        anchor = None
        for mid, label, desc in MOTION_MODES:
            row = Adw.ActionRow(title=label, subtitle=desc)
            chk = Gtk.CheckButton(valign=Gtk.Align.CENTER, group=anchor)
            anchor = anchor or chk
            row.add_prefix(chk)
            row.set_activatable_widget(chk)
            self._mode_checks[mid] = chk
            gm.add(row)
        page.add(gm)
        mode0 = profile.motion_mode if profile is not None else "3d"
        (self._mode_checks.get(mode0) or self._mode_checks["3d"]).set_active(True)
        if profile is not None:
            self._name.set_text(profile.name)
            self._match.set_text(", ".join(profile.match))
            self._icon.set_text(profile.icon)
            if profile.id == "default":
                self._match.set_sensitive(False)
                pick.set_sensitive(False)
        self._icon_changed()

    def _app_picked(self, name: str, icon: str, patterns: list[str]):
        if name:
            self._name.set_text(name)
        if self._match.get_sensitive():
            self._match.set_text(", ".join(patterns))
        self._icon.set_text(icon)

    def _icon_changed(self, *_):
        name = resolve_icon(self._icon.get_text().strip())
        self._icon_preview.set_from_icon_name(name or "image-missing-symbolic")

    def _ok(self, *_):
        name = self._name.get_text().strip()
        if not name:
            self._name.grab_focus(); return
        match = [m.strip() for m in self._match.get_text().split(",") if m.strip()]
        icon = self._icon.get_text().strip()
        mode = "driver"
        motion = next((m for m, c in self._mode_checks.items() if c.get_active()), "3d")
        if self._profile is None:
            base = slugify(name)
            uid, k = base, 2
            while any(p.id == uid for p in self._cfg.profiles):
                uid, k = f"{base}_{k}", k + 1
            p = Profile(uid, name, match, icon, mode, motion)
            # tout nouveau profil naît avec les boutons essentiels : sans eux, MENU
            # ne ferait plus rien dès que ce profil devient actif
            p.buttons = {"MENU": Action("driver", "open_settings", "Réglages"),
                         "FIT": Action("driver", "fit", "Ajuster"),
                         "ESC": Action("key", "escape", "Échap")}
            self._cfg.profiles.append(p)
        else:
            p = self._profile
            p.name, p.icon, p.buttons_mode, p.motion_mode = name, icon, mode, motion
            if p.id != "default":
                p.match = match
        self._on_done(p)
        self.close()


# =============================================================================
# Fenêtre principale
# =============================================================================
class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app, cfg: Config, model: models.Model, config_path: str):
        super().__init__(application=app, title=f"Réglages SpaceMouse — {model.name}",
                         default_width=1180, default_height=760, width_request=360, height_request=420)
        self._cfg = cfg
        self._model = model
        self._config_path = config_path
        self._profile: Profile | None = None
        self._save_source = 0
        self._status_source = 0
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        self._split = Adw.NavigationSplitView(min_sidebar_width=240, max_sidebar_width=320, sidebar_width_fraction=0.24)
        self._toast_overlay.set_child(self._split)

        # ---- barre latérale ----
        side_tv = Adw.ToolbarView()
        side_hb = Adw.HeaderBar()
        side_hb.set_title_widget(Adw.WindowTitle(title="Profils", subtitle=model.name))
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Nouveau profil d'application")
        add.connect("clicked", lambda *_: ProfileDialog(self._cfg, None, self._profile_added).present(self))
        side_hb.pack_end(add)
        side_tv.add_top_bar(side_hb)
        side_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side_box.append(self._build_device_card())
        self._plist = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.SINGLE)
        self._plist.connect("row-selected", self._profile_selected)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(self._plist)
        side_box.append(sw)
        side_tv.set_content(side_box)
        self._split.set_sidebar(Adw.NavigationPage(title="Profils", child=side_tv))

        # ---- contenu ----
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        self._stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(stack=self._stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        hb.set_title_widget(switcher)
        menu = Gio.Menu()
        s1 = Gio.Menu()
        s1.append("Modifier le profil…", "win.edit-profile")
        s1.append("Réinitialiser le profil", "win.reset-profile")
        s1.append("Supprimer le profil", "win.delete-profile")
        menu.append_section(None, s1)
        s2 = Gio.Menu()
        s2.append("Ouvrir le dossier de configuration", "win.open-config")
        s2.append("À propos", "win.about")
        menu.append_section(None, s2)
        mb = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu")
        hb.pack_end(mb)
        tv.add_top_bar(hb)
        self._switcher_bar = Adw.ViewSwitcherBar(stack=self._stack)
        tv.add_bottom_bar(self._switcher_bar)
        tv.set_content(self._stack)
        self._content_page = Adw.NavigationPage(title="Profil", child=tv)
        self._split.set_content(self._content_page)

        self._device_page = DevicePage(cfg, self._changed, self._refresh_mode_badge)
        self._buttons_page = ButtonsPage(self._changed, model)
        self._radial_page = RadialPage(self._changed, settings_for=cfg.settings_for)
        self._stack.add_titled_with_icon(self._device_page, "device", "Réglages avancés", "preferences-system-symbolic")
        self._stack.add_titled_with_icon(self._buttons_page, "buttons", "Boutons", "input-gaming-symbolic")
        self._stack.add_titled_with_icon(self._radial_page, "radial", "Menus radiaux", "view-more-symbolic")
        self._stack.set_visible_child_name("buttons")

        # ---- actions ----
        for name, cb in (("edit-profile", self._edit_profile), ("reset-profile", self._reset_profile),
                         ("delete-profile", self._delete_profile), ("open-config", self._open_config),
                         ("about", self._about)):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)
        self._delete_action = self.lookup_action("delete-profile")

        # ---- réactivité ----
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.new_length(Adw.BreakpointConditionLengthType.MAX_WIDTH, 980, Adw.LengthUnit.SP))
        bp.add_setter(self._switcher_bar, "reveal", True)
        bp.add_setter(switcher, "policy", Adw.ViewSwitcherPolicy.NARROW)
        bp.add_setter(self._buttons_page.body, "orientation", Gtk.Orientation.VERTICAL)
        bp.add_setter(self._radial_page, "orientation", Gtk.Orientation.VERTICAL)
        self.add_breakpoint(bp)
        bp2 = Adw.Breakpoint.new(Adw.BreakpointCondition.new_length(Adw.BreakpointConditionLengthType.MAX_WIDTH, 700, Adw.LengthUnit.SP))
        bp2.add_setter(self._split, "collapsed", True)
        bp2.add_setter(self._switcher_bar, "reveal", True)
        bp2.add_setter(switcher, "policy", Adw.ViewSwitcherPolicy.NARROW)
        bp2.add_setter(self._buttons_page.body, "orientation", Gtk.Orientation.VERTICAL)
        bp2.add_setter(self._radial_page, "orientation", Gtk.Orientation.VERTICAL)
        self.add_breakpoint(bp2)

        self._rebuild_profiles()
        self._update_device_status()
        self._status_source = GLib.timeout_add_seconds(3, self._update_device_status)

    # ---- carte device ----------------------------------------------------------------
    def _build_device_card(self):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=["device-card"],
                       margin_start=8, margin_end=8, margin_top=8, margin_bottom=6)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        icon = Gtk.Image.new_from_icon_name("input-gaming-symbolic")
        icon.set_pixel_size(32)
        icon.set_margin_start(12); icon.set_margin_top(10); icon.set_margin_bottom(4)
        top.append(icon)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True,
                       margin_top=10, margin_end=10)
        self._dev_name = Gtk.Label(label=self._model.name, xalign=0, css_classes=["heading"],
                                   ellipsize=Pango.EllipsizeMode.END)
        status = Gtk.Box(spacing=6)
        self._dev_dot = Gtk.Box(css_classes=["status-dot", "status-off"], valign=Gtk.Align.CENTER)
        self._dev_status = Gtk.Label(label="Non connecté", xalign=0, css_classes=["caption", "dim-label"],
                                     ellipsize=Pango.EllipsizeMode.END)
        status.append(self._dev_dot); status.append(self._dev_status)
        text.append(self._dev_name); text.append(status)
        top.append(text)
        card.append(top)
        # liste déroulante des modèles : active quand aucun device n'est détecté
        self._known_models = list(known_models().values())
        self._model_drop = Gtk.DropDown.new_from_strings([m.name for m in self._known_models])
        self._model_drop.set_margin_start(12); self._model_drop.set_margin_end(12)
        self._model_drop.set_margin_bottom(10)
        self._drop_loading = True
        try:
            for i, m in enumerate(self._known_models):
                if m.id == self._model.id:
                    self._model_drop.set_selected(i)
                    break
        finally:
            self._drop_loading = False
        self._model_drop.connect("notify::selected", self._model_chosen)
        card.append(self._model_drop)
        return card

    def _model_chosen(self, drop, _p):
        """Choix manuel du modèle (uniquement quand aucun device n'est détecté)."""
        if self._drop_loading:
            return
        i = drop.get_selected()
        if i == Gtk.INVALID_LIST_POSITION or i >= len(self._known_models):
            return
        m = self._known_models[i]
        if m.id != self._model.id:
            self.get_application().switch_model(m, announce=False)

    def _update_device_status(self):
        devs = []
        if enumerate_devices is not None:
            try:
                devs = enumerate_devices()
            except Exception:
                devs = []
        app = self.get_application()
        if devs:
            d = devs[0]
            m = d.model
            link = "Bluetooth" if d.usb_path is None else "USB"
            self._dev_name.set_label(m.name)
            self._dev_status.set_label(f"Connecté · {link} · {os.path.basename(d.hidraw)}")
            self._dev_dot.remove_css_class("status-off"); self._dev_dot.add_css_class("status-on")
            self._model_drop.set_sensitive(False)
            self._model_drop.set_tooltip_text("détecté automatiquement")
            # hotplug : le modèle détecté a changé -> rebascule l'interface sur son fichier
            if m.id != self._model.id and app is not None and not getattr(app, "model_locked", False):
                self._status_source = 0          # ce minuteur se termine ici
                GLib.idle_add(app.switch_model, m, True)
                return False                     # la fenêtre va être remplacée
        else:
            self._dev_name.set_label(self._model.name)
            self._dev_status.set_label("Non connecté")
            self._dev_dot.remove_css_class("status-on"); self._dev_dot.add_css_class("status-off")
            self._model_drop.set_sensitive(True)
            self._model_drop.set_tooltip_text("Modèle affiché quand aucune SpaceMouse n'est connectée")
        return True

    # ---- profils --------------------------------------------------------------------------
    def _rebuild_profiles(self, select_id: str | None = None):
        cur = select_id or (self._profile.id if self._profile else "default")
        while (row := self._plist.get_row_at_index(0)) is not None:
            self._plist.remove(row)
        self._badges: dict[str, Gtk.Label] = {}
        for p in self._cfg.profiles:
            row = Adw.ActionRow(title=p.name, activatable=True)
            sub = ", ".join(p.match) if p.match else ("toutes les applications" if p.id == "default" else "aucun motif")
            row.set_subtitle(sub)
            icon = resolve_icon(p.icon)
            if icon:
                img = Gtk.Image.new_from_icon_name(icon); img.set_pixel_size(28)
                row.add_prefix(img)
            else:
                row.add_prefix(Adw.Avatar(size=28, text=p.name, show_initials=True))
            badge = Gtk.Label(label=MODE_BADGES.get(p.motion_mode, ""), valign=Gtk.Align.CENTER,
                              css_classes=["mode-badge", "dim-label"])
            row.add_suffix(badge)
            self._badges[p.id] = badge
            row.profile_ = p
            self._plist.append(row)
        for i, p in enumerate(self._cfg.profiles):
            if p.id == cur:
                self._plist.select_row(self._plist.get_row_at_index(i))
                break

    def _profile_selected(self, _lb, row):
        if row is None:
            return
        p = row.profile_
        self._profile = p
        self._content_page.set_title(p.name)
        self._device_page.set_profile(p)
        self._buttons_page.set_profile(p)
        self._radial_page.set_profile(p)
        self._delete_action.set_enabled(p.id != "default")
        if self._split.get_collapsed():
            self._split.set_show_content(True)

    def _refresh_mode_badge(self):
        """Badge de mode (« 3D », « 2D », « Orbite ») du profil courant dans la barre latérale."""
        p = self._profile
        if p is not None and p.id in getattr(self, "_badges", {}):
            self._badges[p.id].set_label(MODE_BADGES.get(p.motion_mode, ""))

    def _profile_added(self, p: Profile):
        self._changed()
        self._rebuild_profiles(p.id)

    def _edit_profile(self, *_):
        if self._profile:
            ProfileDialog(self._cfg, self._profile, self._profile_added).present(self)

    def _reset_profile(self, *_):
        p = self._profile
        if p is None:
            return
        d = Adw.AlertDialog(heading=f"Réinitialiser « {p.name} » ?",
                            body="Les boutons, menus radiaux et réglages de ce profil reviennent à leur valeur d'origine.")
        d.add_response("cancel", "Annuler"); d.add_response("reset", "Réinitialiser")
        d.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)

        def resp(_d, r):
            if r != "reset":
                return
            if p.id in BUILTIN:
                fresh = BUILTIN[p.id]()
                p.buttons, p.radial_menus, p.device, p.buttons_mode = fresh.buttons, fresh.radial_menus, fresh.device, fresh.buttons_mode
            else:
                p.buttons, p.radial_menus, p.device = {}, {}, {}
            self._changed()
            self._rebuild_profiles(p.id)
        d.connect("response", resp)
        d.present(self)

    def _delete_profile(self, *_):
        p = self._profile
        if p is None or p.id == "default":
            return
        d = Adw.AlertDialog(heading=f"Supprimer le profil « {p.name} » ?", body="Cette action est irréversible.")
        d.add_response("cancel", "Annuler"); d.add_response("delete", "Supprimer")
        d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def resp(_d, r):
            if r == "delete":
                self._cfg.profiles = [q for q in self._cfg.profiles if q.id != p.id]
                self._profile = None
                self._changed()
                self._rebuild_profiles("default")
        d.connect("response", resp)
        d.present(self)

    def _open_config(self, *_):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        Gtk.FileLauncher.new(Gio.File.new_for_path(CONFIG_DIR)).launch(self, None, None)

    def _about(self, *_):
        about = Adw.AboutDialog(application_name="Réglages SpaceMouse", application_icon="input-gaming",
                                developer_name="Driver open source SpaceMouse pour Linux", version="0.1",
                                comments=f"Profils par application, boutons, macros et menus radiaux ({self._model.name}).\n"
                                         f"Configuration : {self._config_path}",
                                license_type=Gtk.License.MIT_X11)
        about.present(self)

    # ---- enregistrement -------------------------------------------------------------------
    def _changed(self):
        if self._save_source:
            GLib.source_remove(self._save_source)
        self._save_source = GLib.timeout_add(300, self._save_now)
        self._radial_page.refresh_settings()       # opacité de l'aperçu radial

    def _save_now(self):
        self._save_source = 0
        try:
            self._cfg.save(self._config_path)
            self._toast_overlay.add_toast(Adw.Toast(title="Enregistré", timeout=1))
        except OSError as exc:
            self._toast_overlay.add_toast(Adw.Toast(title=f"Erreur d'enregistrement : {exc}", timeout=5))
        return False

    def flush(self):
        if self._save_source:
            GLib.source_remove(self._save_source)
            self._save_now()

    def show_toast(self, text: str):
        self._toast_overlay.add_toast(Adw.Toast(title=text, timeout=3))

    def teardown(self):
        """Avant fermeture ou remplacement de la fenêtre : enregistrer, arrêter le minuteur d'état."""
        self.flush()
        if self._status_source:
            GLib.source_remove(self._status_source)
            self._status_source = 0

    # ---- état de navigation (restauré quand la fenêtre est recréée) ------------------------
    def get_state(self) -> dict:
        return {"profile": self._profile.id if self._profile else "default",
                "page": self._stack.get_visible_child_name() or "buttons"}

    def restore_state(self, state: dict | None):
        if not state:
            return
        pid = state.get("profile")
        if pid and any(p.id == pid for p in self._cfg.profiles):
            self._rebuild_profiles(pid)
        page = state.get("page")
        if page and self._stack.get_child_by_name(page) is not None:
            self._stack.set_visible_child_name(page)


class SettingsApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self._win = None
        self._model: models.Model | None = None     # modèle courant (détecté ou choisi)
        self._pending_toast: str | None = None
        self.model_locked = False                   # True : ne jamais suivre le device détecté (captures)

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    # ---- modèle actif ---------------------------------------------------------
    def _pick_model(self) -> models.Model:
        """Modèle à afficher : le device connecté, sinon le dernier modèle utilisé
        (gui-state.json), sinon l'Enterprise."""
        if not self.model_locked:
            detected = detect_model()
            if detected is not None:
                return detected
        if self._model is not None:
            return self._model
        mid = load_gui_state().get("model")
        km = known_models()
        if mid in km:
            return km[mid]
        return models.for_usb(0x256F, 0xC633)       # SpaceMouse Enterprise (défaut historique)

    @staticmethod
    def _load_config(model: models.Model) -> tuple[Config, str]:
        """Fichier de réglages du modèle ; s'il vient d'être créé, ses profils sont
        filtrés sur les boutons du modèle (comme daemon/main._adapt_new_config)."""
        path = config_path_for_model(model)
        fresh = not os.path.exists(path)
        cfg = Config.load(path)
        if fresh:
            adapt_new_config(cfg, model)
            cfg.save(path)
        return cfg, path

    def switch_model(self, model: models.Model, announce: bool = False):
        """Bascule l'interface sur un autre modèle (hotplug ou choix manuel) :
        la fenêtre est recréée sur le fichier de configuration du modèle, après
        enregistrement des modifications en attente (teardown de l'ancienne)."""
        self._model = model
        if announce:
            self._pending_toast = f"{model.name} détectée"
        self.activate()

    def do_activate(self):
        """Première activation : créer la fenêtre. Activations suivantes (le daemon relance
        `spacemouse_settings.py` sur le bouton MENU et l'instance secondaire ne fait qu'activer
        celle-ci) : sous GNOME Wayland, `present()` sur une fenêtre déjà ouverte est bloqué par
        la prévention du vol de focus ; on remplace donc la fenêtre par une neuve — un toplevel
        fraîchement mappé reçoit le focus — en conservant le profil, la page et le modèle."""
        old, state = self._win, None
        if old is not None:
            try:
                old.teardown()                  # enregistrements en attente
                state = old.get_state()
            except Exception as exc:          # pragma: no cover - ne jamais bloquer l'activation
                print(f"spacemouse-settings: état de l'ancienne fenêtre non récupéré : {exc}", file=sys.stderr)
        model = self._pick_model()
        self._model = model
        save_gui_state({"model": model.id})
        cfg, path = self._load_config(model)
        win = MainWindow(self, cfg, model, path)
        win.connect("close-request", self._close_request)
        win.restore_state(state)
        self._win = win
        if old is not None:
            old.destroy()                     # après la création : l'application garde une fenêtre
        win.present()
        if self._pending_toast:
            win.show_toast(self._pending_toast)
            self._pending_toast = None

    def _close_request(self, win):
        win.teardown()
        if self._win is win:
            self._win = None
        return False


def main(argv=None):
    app = SettingsApp()
    return app.run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    sys.exit(main())
