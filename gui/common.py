"""Éléments partagés par les modules de l'interface : accès au modèle de
configuration du daemon, libellés français, conversion des touches GTK vers la
syntaxe des accords du daemon (keyinject)."""
from __future__ import annotations

import os
import re
import sys
import unicodedata

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from daemon import keymap, models, profiles  # noqa: E402
from daemon.profiles import (ACTION_TYPES, AXES, DRIVER_ACTIONS, Action, Config,  # noqa: E402,F401
                             DeviceSettings, Profile, RadialMenu)

import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

# ---- chemin du fichier de configuration -------------------------------------
CONFIG_PATH = os.environ.get("SPACEMOUSE_CONFIG") or profiles.CONFIG_PATH
CONFIG_DIR = os.path.dirname(CONFIG_PATH)
GUI_STATE_PATH = os.path.join(CONFIG_DIR, "gui-state.json")


# ---- modèles de SpaceMouse ----------------------------------------------------
def config_path_for_model(model) -> str:
    """Fichier de réglages propre au modèle (config.json pour l'Enterprise,
    config-<id>.json pour les autres)."""
    return models.config_path_for(model, CONFIG_PATH)


def known_models() -> dict[str, "models.Model"]:
    """Modèles proposés dans la liste déroulante : Enterprise, Pro (Wireless),
    Compact, plus tout modèle dont un fichier de configuration existe déjà."""
    out: dict = {}
    for pid in (0xC633, 0xC631, 0xC635):      # Enterprise, Pro Wireless, Compact
        m = models.for_usb(0x256F, pid)
        out[m.id] = m
    generic = models.for_usb(0x256F, 0x0000)
    if os.path.exists(models.config_path_for(generic, CONFIG_PATH)):
        out.setdefault(generic.id, generic)
    return out


def load_gui_state() -> dict:
    import json
    try:
        with open(GUI_STATE_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_gui_state(state: dict):
    import json
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        tmp = GUI_STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        os.replace(tmp, GUI_STATE_PATH)
    except OSError:
        pass


def adapt_new_config(cfg: Config, model) -> None:
    """Config fraîchement créée pour un modèle : même filtrage que le daemon
    (daemon/main._adapt_new_config), avec repli local si le module ne s'importe pas."""
    try:
        from daemon.main import _adapt_new_config
        _adapt_new_config(cfg, model)
        return
    except Exception:
        pass
    allowed = set(model.buttons)
    for p in cfg.profiles:
        p.buttons = {k: v for k, v in p.buttons.items() if k in allowed}
        if len(model.buttons) <= 2:
            first_menu = next(iter(p.radial_menus), None)
            if first_menu and "1" not in p.buttons:
                p.buttons["1"] = Action("radial", first_menu, "Menu radial")
            if "2" not in p.buttons:
                p.buttons["2"] = Action("driver", "fit", "Ajuster")

# ---- boutons du SpaceMouse Enterprise ---------------------------------------
try:
    from tools.mapwizard import BUTTONS as _WIZ_BUTTONS
    BUTTONS = [b.split(" (")[0] for b in _WIZ_BUTTONS]
except Exception:  # pragma: no cover - repli si tools/ indisponible
    BUTTONS = ["MENU", "FIT", "T", "R", "F", "B", "ROLL+", "ROLL-", "ISO1", "ISO2",
               "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12",
               "ESC", "ALT", "SHIFT", "CTRL", "LOCK", "ENTER", "DELETE", "TAB", "SPACE",
               "V1", "V2", "V3", "ROTATION", "PAN/ZOOM"]

BUTTON_LABELS = {
    "MENU": "Menu", "FIT": "Ajuster (Fit)", "T": "Vue dessus (T)", "R": "Vue droite (R)",
    "F": "Vue face (F)", "B": "Vue arrière (B)", "ROLL+": "Roulis +", "ROLL-": "Roulis -",
    "ISO1": "Iso 1", "ISO2": "Iso 2", "ESC": "Échap", "ALT": "Alt", "SHIFT": "Maj",
    "CTRL": "Ctrl", "LOCK": "Verrou (cadenas)", "ENTER": "Entrée", "DELETE": "Suppr",
    "TAB": "Tab", "SPACE": "Espace", "V1": "Vue 1", "V2": "Vue 2", "V3": "Vue 3",
    "ROTATION": "Verrou rotation", "PAN/ZOOM": "Verrou pan/zoom",
    "L": "Vue gauche (L)", "BACK": "Vue arrière (BK)",
}
for _i in range(1, 13):
    BUTTON_LABELS[str(_i)] = f"Bouton {_i}"

# nom canonique -> marquage court sur le device (étiquettes du schéma)
BUTTON_TAGS = {"BACK": "BK"}


def button_label(name: str) -> str:
    return BUTTON_LABELS.get(name, name)


def model_buttons(model) -> list[str]:
    """Liste ordonnée des boutons assignables du modèle : boutons physiques +
    fonctions alternatives (appui long) juste après leur touche. L'Enterprise
    garde la liste historique complète (BUTTONS)."""
    if model is None or model.id in ("enterprise", "generic"):
        return list(BUTTONS)
    out: list[str] = []
    for n in model.buttons:
        if n not in out:
            out.append(n)
        alt = keymap.LONGPRESS_ALT.get(n)
        if alt and not alt.startswith("SAVE_") and alt not in out:
            out.append(alt)
    return out


# ---- libellés français ------------------------------------------------------
ACTION_TYPE_LABELS = {
    "key": "Raccourci clavier", "macro": "Macro", "text": "Texte", "command": "Commande shell",
    "radial": "Menu radial", "driver": "Fonction du driver", "none": "Aucune",
}
ACTION_TYPE_ICONS = {
    "key": "input-keyboard-symbolic", "macro": "media-playback-start-symbolic",
    "text": "insert-text-symbolic", "command": "utilities-terminal-symbolic",
    "radial": "view-more-symbolic", "driver": "emblem-system-symbolic", "none": "edit-clear-symbolic",
}
DRIVER_ACTION_LABELS = {
    "fit": "Ajuster la vue (Fit)", "lock_rotation": "Verrouiller la rotation",
    "lock_translation": "Verrouiller la translation", "dominant": "Axe dominant (bascule)",
    "speed_up": "Vitesse +", "speed_down": "Vitesse -", "led_toggle": "LED (bascule)",
    "next_profile": "Profil suivant", "open_settings": "Ouvrir les réglages",
}
AXIS_LABELS = {
    "tx": "Translation X (gauche / droite)", "ty": "Translation Y (avant / arrière)",
    "tz": "Translation Z (haut / bas)", "rx": "Rotation X (tilt)",
    "ry": "Rotation Y (roll)", "rz": "Rotation Z (spin)",
}
KEY_DISPLAY = {"ctrl": "Ctrl", "shift": "Maj", "alt": "Alt", "super": "Super", "meta": "Super",
               "win": "Super", "altgr": "AltGr", "escape": "Échap", "esc": "Échap", "enter": "Entrée",
               "return": "Entrée", "delete": "Suppr", "del": "Suppr", "space": "Espace", "tab": "Tab",
               "backspace": "Retour arr.", "pageup": "Page ↑", "pagedown": "Page ↓", "up": "↑",
               "down": "↓", "left": "←", "right": "→", "kpplus": "+", "minus": "-", "home": "Début",
               "end": "Fin", "insert": "Inser", "kpenter": "Entrée (pavé)", "kpdot": "Pavé .",
               "kpminus": "Pavé -", "kpasterisk": "Pavé *", "kpslash": "Pavé /", "kpcomma": "Pavé ,",
               "sysrq": "Impr. écran", "compose": "Menu", "capslock": "Verr. maj", "numlock": "Verr. num",
               "scrolllock": "Arrêt défil.", "pause": "Pause"}
for _i in range(10):
    KEY_DISPLAY[f"kp{_i}"] = f"Pavé {_i}"


def chord_display(chord: str) -> str:
    if not isinstance(chord, str) or not chord:
        return ""
    parts = [p for p in chord.split("+") if p] or ["+"]
    return "+".join(KEY_DISPLAY.get(p.lower(), p.upper() if len(p) == 1 else p.capitalize()) for p in parts)


def action_summary(a: Action | None, profile: Profile | None = None) -> str:
    """Résumé court d'une action pour les listes et le schéma."""
    if a is None or a.type == "none":
        return "—"
    if a.label:
        return a.label
    v = a.value
    if a.type == "key":
        return chord_display(v or "")
    if a.type == "macro":
        steps = v if isinstance(v, list) else []
        return "Macro (" + ", ".join(step_display(s) for s in steps[:3]) + ("…" if len(steps) > 3 else "") + ")"
    if a.type == "text":
        return f"Texte « {str(v or '')[:18]} »"
    if a.type == "command":
        return f"$ {str(v or '')[:24]}"
    if a.type == "radial":
        return f"Menu « {v} »"
    if a.type == "driver":
        return DRIVER_ACTION_LABELS.get(v, str(v))
    return str(v)


def step_display(step: str) -> str:
    """Forme compacte d'une étape de macro (résumés, schéma)."""
    if step.startswith("text:"):
        return f"« {step[5:]} »"
    if step.startswith("wait:"):
        return f"pause {step[5:]} ms"
    return chord_display(step)


def step_display_fr(step: str) -> str:
    """Forme lisible en français : « Texte : move », « Touche : Entrée », « Attendre 200 ms »."""
    if step.startswith("text:"):
        return f"Texte : {step[5:]}"
    if step.startswith("wait:"):
        return f"Attendre {step[5:]} ms"
    return f"Touche : {chord_display(step)}"


def macro_display_fr(steps) -> str:
    return " → ".join(step_display_fr(str(s)) for s in (steps or [])) or "—"


# ---- validation des accords via keyinject (si evdev est disponible) ---------
try:
    from daemon import keyinject as _keyinject
except Exception:  # evdev absent : pas de validation stricte
    _keyinject = None


def validate_chord(chord: str) -> str | None:
    """Retourne None si l'accord est valide, sinon un message d'erreur."""
    if not chord:
        return "Accord vide"
    if _keyinject is None:
        return None
    try:
        _keyinject.parse_chord(chord)
        return None
    except Exception as exc:  # ValueError : touche inconnue
        return str(exc)


# ---- conversion évènement clavier GTK -> accord -----------------------------
# Noms evdev (daemon/keyinject) des touches non imprimables, d'après le nom du keyval GTK.
_KEYVAL_NAMES = {
    "Escape": "esc", "Return": "enter", "KP_Enter": "kpenter", "space": "space", "Tab": "tab",
    "ISO_Left_Tab": "tab", "Delete": "delete", "BackSpace": "backspace", "Insert": "insert",
    "Home": "home", "End": "end", "Page_Up": "pageup", "Page_Down": "pagedown", "Up": "up",
    "Down": "down", "Left": "left", "Right": "right", "Print": "sysrq", "Menu": "compose",
    "Pause": "pause", "Scroll_Lock": "scrolllock", "KP_Add": "kpplus", "KP_Subtract": "kpminus",
    "KP_Multiply": "kpasterisk", "KP_Divide": "kpslash", "KP_Decimal": "kpdot", "KP_Delete": "kpdot",
    "KP_Separator": "kpcomma", "KP_Insert": "kp0", "KP_End": "kp1", "KP_Down": "kp2", "KP_Page_Down": "kp3",
    "KP_Left": "kp4", "KP_Begin": "kp5", "KP_Right": "kp6", "KP_Home": "kp7", "KP_Up": "kp8", "KP_Page_Up": "kp9",
}
for _i in range(10):
    _KEYVAL_NAMES[f"KP_{_i}"] = f"kp{_i}"
_MODIFIER_KEYVALS = {"Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R", "Meta_L",
                     "Meta_R", "Super_L", "Super_R", "ISO_Level3_Shift", "Caps_Lock", "Num_Lock",
                     "ISO_Level5_Shift", "Hyper_L", "Hyper_R"}
_base_chars: dict[int, str] | None = None


def _base_char_table() -> dict[int, str]:
    """code evdev -> caractère produit au niveau de base (sans Maj/AltGr), d'après la
    disposition réelle de la session, via la même table que le daemon (keyinject.CharTable)."""
    global _base_chars
    if _base_chars is None:
        _base_chars = {}
        if _keyinject is not None:
            try:
                for ch, (code, level) in _keyinject.CharTable.get().table.items():
                    if level == 0 and ch.isprintable() and not ch.isspace():
                        _base_chars.setdefault(code, ch)
            except Exception:
                _base_chars = {}
    return _base_chars


def _evdev_name(keycode: int) -> str | None:
    """Nom evdev (« q », « f5 », « kp1 »…) de la touche physique, ou None."""
    if keycode < 8:
        return None
    try:
        from evdev import ecodes
    except Exception:
        return None
    ev = ecodes.KEY.get(keycode - 8)
    if isinstance(ev, list):
        ev = ev[0]
    if isinstance(ev, str) and ev.startswith("KEY_"):
        return ev[4:].lower()
    return None


def key_event_to_chord(keyval: int, keycode: int, state: Gdk.ModifierType, group: int = 0) -> str | None:
    """Convertit un évènement clavier en accord « ctrl+shift+z » (syntaxe du daemon).

    La touche finale est LOGIQUE : si la touche produit un caractère imprimable à
    son niveau de base (sans Maj), c'est ce caractère qui est mémorisé — Ctrl+A en
    AZERTY donne « ctrl+a » — car le daemon résout un nom d'un seul caractère à
    travers la disposition XKB de la session. Les touches non imprimables (Entrée,
    F5, flèches, pavé numérique…) gardent leur nom evdev physique.
    Retourne None si seule une touche de modification est enfoncée.
    """
    name = Gdk.keyval_name(keyval) or ""
    if name in _MODIFIER_KEYVALS:
        return None
    mods = []
    if state & Gdk.ModifierType.CONTROL_MASK:
        mods.append("ctrl")
    if state & Gdk.ModifierType.SHIFT_MASK:
        mods.append("shift")
    if state & Gdk.ModifierType.ALT_MASK:
        mods.append("alt")
    if state & Gdk.ModifierType.SUPER_MASK:
        mods.append("super")

    key = None
    is_kp = name.startswith("KP_")
    if re.fullmatch(r"F[0-9]{1,2}", name):
        key = name.lower()
    elif name in _KEYVAL_NAMES:
        key = _KEYVAL_NAMES[name]
    if key is None and not is_kp:
        # 1) caractère de base d'après la table du daemon (même disposition que l'injection)
        ch = _base_char_table().get(keycode - 8) if keycode >= 8 else None
        # 2) repli : keymap GDK au niveau 0
        if ch is None:
            try:
                disp = Gdk.Display.get_default()
                res = disp.translate_key(keycode, Gdk.ModifierType(0), group) if disp else None
                if res and res[0]:
                    cp = Gdk.keyval_to_unicode(res[1])
                    if cp and chr(cp).isprintable() and not chr(cp).isspace():
                        ch = chr(cp)
            except Exception:
                ch = None
        # 3) repli : caractère du keyval lui-même, en minuscule
        if ch is None:
            cp = Gdk.keyval_to_unicode(Gdk.keyval_to_lower(keyval))
            if cp and chr(cp).isprintable() and not chr(cp).isspace():
                ch = chr(cp)
        if ch is not None and ch != "+" and validate_chord(ch) is None:
            key = ch
    if key is None:
        key = _evdev_name(keycode) or name.lower()
    if key in ("ctrl", "shift", "alt", "super", "leftctrl", "rightctrl", "leftshift", "rightshift",
               "leftalt", "rightalt", "leftmeta", "rightmeta"):
        return None
    return "+".join(mods + [key])


# ---- bibliothèque de commandes ------------------------------------------------
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
LIBRARY_APPS = ("rhino", "bricscad", "blender", "generic")
_commands_cache: dict | None = None


def load_commands() -> dict:
    """Contenu de data/commands.json : {"apps": {id: {name, icon}}, "commands": {id: [ {label, steps, group} ]}}."""
    global _commands_cache
    if _commands_cache is None:
        import json
        try:
            with open(os.path.join(DATA_DIR, "commands.json"), encoding="utf-8") as f:
                _commands_cache = json.load(f)
        except (OSError, ValueError):
            _commands_cache = {"apps": {}, "commands": {}}
        _commands_cache.setdefault("apps", {}); _commands_cache.setdefault("commands", {})
    return _commands_cache


def library_app_for(profile: Profile | None) -> str:
    """Identifiant d'application de la bibliothèque correspondant au profil (sinon « generic »)."""
    if profile is None:
        return "generic"
    hay = " ".join([profile.id, profile.name, profile.icon] + list(profile.match)).lower()
    for app, needles in (("rhino", ("rhino",)), ("bricscad", ("brics",)), ("blender", ("blender",))):
        if profile.id == app or any(n in hay for n in needles):
            return app
    return "generic"


# ---- divers -----------------------------------------------------------------
def slugify(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-zA-Z0-9]+", "_", s).strip("_").lower()
    return s or "profil"


def icon_exists(name: str) -> bool:
    if not name:
        return False
    disp = Gdk.Display.get_default()
    if disp is None:
        return False
    return Gtk.IconTheme.get_for_display(disp).has_icon(name)


ICON_ALIASES = {"bricscad": ["bricscad", "bricscadv26", "bricscadv25"], "blender": ["blender", "org.blender.Blender"],
                "rhino8": ["rhino8", "rhino"]}


def resolve_icon(name: str) -> str | None:
    for cand in ICON_ALIASES.get(name, [name]):
        if icon_exists(cand):
            return cand
    return None
