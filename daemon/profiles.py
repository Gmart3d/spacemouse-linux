"""Modèle de configuration : réglages du device, profils par application,
actions des boutons, menus radiaux. Fichier : ~/.config/spacemouse/config.json

Schéma (version 1) :
{
  "version": 1,
  "device": { "speed": 1.0, "deadzone": 0.04,
              "invert": {"tx":false,"ty":false,"tz":false,"rx":false,"ry":false,"rz":false},
              "axis_speed": {"tx":1.0, ...}, "swap_yz": false,
              "dominant": false, "lock_translation": false, "lock_rotation": false,
              "led": true, "longpress_ms": 700, "lcd": true,
              "radial_size": 420, "radial_opacity": 0.92, "radial_show_labels": true, "radial_show_icons": true,
              "macro_char_delay_ms": 3 },
  "profiles": [
    { "id": "rhino", "name": "Rhino 8", "match": ["Rhino.exe"], "icon": "rhino8",
      "buttons_mode": "driver",              # conservé pour compatibilité, ignoré par le daemon :
                                             # un bouton assigné est géré par le driver, les autres vont à l'appli
      "device": { ...surcharges des réglages device... },
      "buttons": { "MENU": {"type": "driver", "value": "open_settings", "label": "Réglages"},
                   "4": {"type": "radial", "value": "vues", "label": "Vues"},
                   "1": {"type": "key", "value": "ctrl+z", "label": "Annuler"},
                   "2": {"type": "macro", "value": ["escape", "text:Zoom", "enter"], "label": "Zoom"},
                   "FIT": {"type": "driver", "value": "fit"},
                   "ESC": {"type": "key", "value": "escape"} },
      "radial_menus": { "vues": {"title": "Vues", "items": [ {"label": "Vue Top", "type": "key", "value": "ctrl+t"}, ... ]} } }
  ]
}
Les menus radiaux par défaut (12 familles d'outils par application) sont définis dans
daemon/default_menus.py ; Config.load ajoute ceux qui manquent aux profils intégrés,
tools/merge_default_menus.py --refresh (refresh_default_menus) les remet à jour.
Types d'action : key, macro, text, command (shell), radial, driver, none.
Actions driver : fit, lock_rotation, lock_translation, dominant, speed_up, speed_down,
                 led_toggle, next_profile, open_settings.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

from daemon.default_menus import MENUS, MENU_BUTTONS, RETIRED_MENUS

log = logging.getLogger("spacemouse.profiles")

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "spacemouse")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
AXES = ("tx", "ty", "tz", "rx", "ry", "rz")
ACTION_TYPES = ("key", "macro", "text", "command", "radial", "driver", "none")
DRIVER_ACTIONS = ("fit", "lock_rotation", "lock_translation", "dominant", "speed_up", "speed_down",
                  "led_toggle", "next_profile", "open_settings")


@dataclass
class DeviceSettings:
    speed: float = 1.0
    deadzone: float = 0.04
    invert: dict = field(default_factory=lambda: {a: False for a in AXES})
    axis_speed: dict = field(default_factory=lambda: {a: 1.0 for a in AXES})
    swap_yz: bool = False
    dominant: bool = False
    lock_translation: bool = False
    lock_rotation: bool = False
    led: bool = True
    longpress_ms: int = 700
    lcd: bool = True
    radial_size: int = 420        # diamètre du menu radial en pixels (260..900)
    radial_opacity: float = 0.92  # opacité du fond du menu radial (0.0..1.0)
    radial_show_labels: bool = True   # afficher le nom des outils
    radial_show_icons: bool = True    # afficher les icônes des outils
    macro_char_delay_ms: int = 3  # délai entre deux caractères tapés

    def merged(self, override: dict) -> "DeviceSettings":
        d = asdict(self)
        for k, v in override.items():
            if isinstance(v, dict) and isinstance(d.get(k), dict):
                d[k] = {**d[k], **v}
            else:
                d[k] = v
        return DeviceSettings(**d)


@dataclass
class Action:
    type: str = "none"
    value: Any = None
    label: str = ""

    @staticmethod
    def from_dict(d: Optional[dict]) -> "Action":
        if not d:
            return Action()
        t = d.get("type", "none")
        if t not in ACTION_TYPES:
            log.warning("type d'action inconnu %r", t); t = "none"
        return Action(t, d.get("value"), d.get("label", ""))

    def to_dict(self) -> dict:
        return {"type": self.type, "value": self.value, "label": self.label}


@dataclass
class RadialMenu:
    items: list[Action] = field(default_factory=list)   # 4 ou 8 entrées, sens horaire depuis le haut
    title: str = ""                                     # titre affiché (sinon l'identifiant du menu)

    @staticmethod
    def from_dict(d: dict) -> "RadialMenu":
        return RadialMenu([Action.from_dict(i) for i in d.get("items", [])], d.get("title", ""))

    def to_dict(self) -> dict:
        return {"title": self.title, "items": [i.to_dict() for i in self.items]}


@dataclass
class Profile:
    id: str
    name: str
    match: list[str] = field(default_factory=list)      # sous-chaînes de wm_class / exe / titre
    icon: str = ""
    buttons_mode: str = "driver"                        # "driver" ou "app"
    motion_mode: str = "3d"                             # "3d", "scroll", "pan2d" (glisser 2D) ou "orbit"
    device: dict = field(default_factory=dict)          # surcharges de DeviceSettings
    buttons: dict[str, Action] = field(default_factory=dict)
    radial_menus: dict[str, RadialMenu] = field(default_factory=dict)

    @staticmethod
    def from_dict(d: dict) -> "Profile":
        p = Profile(d["id"], d.get("name", d["id"]), list(d.get("match", [])), d.get("icon", ""),
                    d.get("buttons_mode", "driver"), d.get("motion_mode", "3d"), dict(d.get("device", {})))
        p.buttons = {k: Action.from_dict(v) for k, v in d.get("buttons", {}).items()}
        p.radial_menus = {k: RadialMenu.from_dict(v) for k, v in d.get("radial_menus", {}).items()}
        return p

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "match": self.match, "icon": self.icon,
                "buttons_mode": self.buttons_mode, "motion_mode": self.motion_mode, "device": self.device,
                "buttons": {k: v.to_dict() for k, v in self.buttons.items()},
                "radial_menus": {k: v.to_dict() for k, v in self.radial_menus.items()}}


@dataclass
class Config:
    version: int = 1
    device: DeviceSettings = field(default_factory=DeviceSettings)
    profiles: list[Profile] = field(default_factory=list)
    merge_report: dict = field(default_factory=dict)    # {profile_id: {"menus": [...], "buttons": {bouton: menu}}}

    # ---- fichier -----------------------------------------------------------
    @staticmethod
    def load(path: str = CONFIG_PATH) -> "Config":
        if not os.path.exists(path):
            cfg = default_config(); cfg.save(path); return cfg
        with open(path) as f:
            d = json.load(f)
        cfg = Config(d.get("version", 1))
        cfg.device = DeviceSettings().merged(d.get("device", {}))
        cfg.profiles = [Profile.from_dict(p) for p in d.get("profiles", [])]
        if not any(p.id == "default" for p in cfg.profiles):
            cfg.profiles.insert(0, default_profile())
        # Menus radiaux par défaut apparus depuis la sauvegarde : ajoutés sans toucher
        # aux menus ni aux boutons déjà définis par l'utilisateur (en mémoire ; persistés
        # à la prochaine sauvegarde ou via tools/merge_default_menus.py).
        cfg.merge_report = merge_default_menus(cfg)
        return cfg

    def save(self, path: str = CONFIG_PATH):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"version": self.version, "device": asdict(self.device),
                       "profiles": [p.to_dict() for p in self.profiles]}, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)

    # ---- résolution --------------------------------------------------------
    def profile_for(self, focus) -> Profile:
        """focus : FocusInfo (appdetect) ou None. Le premier profil dont un motif
        correspond gagne ; sinon 'default'."""
        if focus is not None:
            for p in self.profiles:
                if p.id != "default" and any(focus.matches(m) for m in p.match):
                    return p
        return self.get("default")

    def get(self, pid: str) -> Profile:
        for p in self.profiles:
            if p.id == pid:
                return p
        return self.profiles[0]

    def settings_for(self, profile: Profile) -> DeviceSettings:
        return self.device.merged(profile.device)


# ---- profils par défaut ------------------------------------------------------
def _k(chord, label=""): return Action("key", chord, label)
def _d(name, label=""): return Action("driver", name, label)
def _r(menu, label="Menu"): return Action("radial", menu, label)

def default_menus_for(pid: str) -> dict[str, RadialMenu]:
    """Menus radiaux par défaut d'un profil intégré (copie fraîche)."""
    return {mid: RadialMenu.from_dict(m) for mid, m in MENUS.get(pid, {}).items()}

def _assign_default_menus(p: Profile):
    """Ajoute tous les menus par défaut du profil et les affecte à leurs boutons."""
    p.radial_menus.update(default_menus_for(p.id))
    for mid, btn in MENU_BUTTONS.get(p.id, {}).items():
        p.buttons[btn] = _r(mid, p.radial_menus[mid].title or mid)

def merge_default_menus(cfg_or_profile) -> dict:
    """Ajoute à chaque profil intégré (default, rhino, bricscad, blender) les menus par
    défaut qui lui manquent. Ne remplace jamais un menu existant, ne modifie jamais un
    bouton déjà assigné : un menu ajouté n'est affecté à son bouton par défaut que si
    ce bouton est libre. Renvoie {profile_id: {"menus": [ids], "buttons": {bouton: menu}}}."""
    profiles = cfg_or_profile.profiles if isinstance(cfg_or_profile, Config) else [cfg_or_profile]
    report: dict = {}
    for p in profiles:
        if p.id not in MENUS:
            continue
        added, buttons = [], {}
        for mid, menu in default_menus_for(p.id).items():
            if mid in p.radial_menus:
                continue
            p.radial_menus[mid] = menu
            added.append(mid)
            btn = MENU_BUTTONS[p.id].get(mid)
            cur = p.buttons.get(btn) if btn else None
            if btn and (cur is None or cur.type == "none"):
                p.buttons[btn] = _r(mid, menu.title or mid)
                buttons[btn] = mid
        if added:
            report[p.id] = {"menus": added, "buttons": buttons}
    return report

def refresh_default_menus(cfg_or_profile) -> dict:
    """Remet à jour les menus par défaut des profils intégrés :
      - chaque menu dont l'identifiant est un menu par défaut est remplacé par le contenu courant ;
      - les menus d'anciens identifiants par défaut (RETIRED_MENUS) sont supprimés, ainsi que les
        boutons qui pointaient vers eux ;
      - les boutons MENU_BUTTONS de l'application sont affectés, en n'écrasant que des boutons
        libres ou pointant vers un menu radial (jamais une touche/macro choisie par l'utilisateur).
    Les menus créés par l'utilisateur (identifiants non par défaut) sont conservés.
    Renvoie {profile_id: {"replaced": [ids], "added": [ids], "removed": [ids],
                          "buttons": {bouton: menu}, "unassigned": {bouton: menu}}}."""
    is_cfg = isinstance(cfg_or_profile, Config)
    profiles = cfg_or_profile.profiles if is_cfg else [cfg_or_profile]
    loaded = cfg_or_profile.merge_report if is_cfg else {}     # menus déjà ajoutés par Config.load
    report: dict = {}
    for p in profiles:
        if p.id not in MENUS:
            continue
        r = {"replaced": [], "added": list(loaded.get(p.id, {}).get("menus", [])),
             "removed": [], "buttons": {}, "unassigned": {}}
        for mid, menu in default_menus_for(p.id).items():
            cur = p.radial_menus.get(mid)
            if cur is None:
                r["added"].append(mid)
            elif cur.to_dict() != menu.to_dict():
                r["replaced"].append(mid)
            else:
                continue
            p.radial_menus[mid] = menu
        for mid in RETIRED_MENUS.get(p.id, ()):
            if p.radial_menus.pop(mid, None) is not None:
                r["removed"].append(mid)
            for btn in [b for b, a in p.buttons.items() if a.type == "radial" and a.value == mid]:
                del p.buttons[btn]
        for mid, btn in MENU_BUTTONS[p.id].items():
            cur = p.buttons.get(btn)
            if cur is not None and cur.type not in ("none", "radial"):
                r["unassigned"][btn] = mid          # touche/macro de l'utilisateur : on ne touche pas
                continue
            if cur is None or cur.type != "radial" or cur.value != mid:
                p.buttons[btn] = _r(mid, p.radial_menus[mid].title or mid)
                r["buttons"][btn] = mid
        if any(r.values()):
            report[p.id] = r
    return report

def default_profile() -> Profile:
    p = Profile("default", "Défaut (toutes applications)", [], "input-gaming")
    # Hors CAO, la plupart des applications n'ont pas de support 3D : le capteur
    # devient défilement + zoom (Scribus, navigateurs, PDF, GIMP…).
    p.motion_mode = "scroll"
    p.buttons = {"MENU": _d("open_settings", "Réglages"), "FIT": _d("fit", "Ajuster"), "ESC": _k("escape", "Échap"),
                 "ALT": _k("alt"), "SHIFT": _k("shift"), "CTRL": _k("ctrl"), "ENTER": _k("enter"),
                 "DELETE": _k("delete"), "TAB": _k("tab"), "SPACE": _k("space"),
                 "ROTATION": _d("lock_rotation", "Verrou rotation"), "PAN/ZOOM": _d("lock_translation", "Verrou pan/zoom"),
                 "1": _k("ctrl+z", "Annuler"), "2": _k("ctrl+shift+z", "Rétablir"), "3": _k("ctrl+s", "Enregistrer")}
    _assign_default_menus(p)   # menu système → bouton 12
    return p

def rhino_profile() -> Profile:
    # Le plugin 3dxrhino.rhp de Rhino lit le device HID virtuel (Raw Input via Wine).
    # Mode "driver" : les boutons auxquels une action est assignée sont capturés par le
    # driver, les autres (FIT, T, R, F…) sont transmis au plugin qui gère les vues.
    p = Profile("rhino", "Rhino 8", ["Rhino.exe", "rhino"], "rhino8", buttons_mode="driver")
    p.buttons = {"MENU": _d("open_settings", "Réglages")}
    _assign_default_menus(p)   # 12 familles d'outils → boutons 1..12
    return p

def blender_profile() -> Profile:
    p = Profile("blender", "Blender", ["blender"], "blender")
    # Blender reçoit axes ET boutons via le socket spacenavd (NDOF). Mode "driver" :
    # seuls les boutons avec une action sont capturés, les autres vont à Blender.
    p.buttons = {"MENU": _d("open_settings", "Réglages")}
    _assign_default_menus(p)
    return p

def bricscad_profile() -> Profile:
    p = Profile("bricscad", "BricsCAD", ["bricscad"], "bricscad")
    p.buttons = {"MENU": _d("open_settings", "Réglages"),
                 "FIT": Action("macro", ["text:zoom", "enter", "text:e", "enter"], "Zoom étendu"), "ESC": _k("escape"),
                 "T": Action("macro", ["text:-view", "enter", "text:top", "enter"], "Vue dessus"),
                 "F": Action("macro", ["text:-view", "enter", "text:front", "enter"], "Vue face"),
                 "R": Action("macro", ["text:-view", "enter", "text:right", "enter"], "Vue droite"),
                 "ISO1": Action("macro", ["text:-view", "enter", "text:swiso", "enter"], "Iso SO"),
                 "SHIFT": _k("shift"), "CTRL": _k("ctrl"), "ALT": _k("alt"), "ENTER": _k("enter"), "DELETE": _k("delete")}
    _assign_default_menus(p)
    return p

def default_config() -> Config:
    return Config(1, DeviceSettings(), [default_profile(), rhino_profile(), blender_profile(), bricscad_profile()])


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else CONFIG_PATH
    cfg = Config.load(path)
    print(f"{path} : {len(cfg.profiles)} profils")
    for p in cfg.profiles:
        print(f"  {p.id:10s} {p.name:32s} match={p.match} mode={p.buttons_mode} boutons={len(p.buttons)} menus={list(p.radial_menus)}")
    if cfg.merge_report:
        print("menus par défaut ajoutés (non sauvegardés) :", cfg.merge_report)
