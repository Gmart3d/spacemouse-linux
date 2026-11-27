"""Registre des modèles 3Dconnexion pris en charge.

Chaque modèle décrit : ses identifiants USB, la liste de ses boutons physiques
(noms canoniques utilisés dans les profils), la façon dont ses boutons arrivent
(rapport 0x1C « V3 » pour l'Enterprise, bitmap 0x03 pour les autres), le fichier
de schéma de l'interface et le type spacenavd à annoncer aux clients libspnav.

Les réglages sont stockés dans un fichier par modèle
(~/.config/spacemouse/config.json pour l'Enterprise — héritage —,
config-<id>.json pour les autres), donc rien ne se perd en changeant de device.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

# codes V3DK -> nom canonique : voir daemon/keymap.py (règle : bit du rapport 0x03 = code - 1)

ENTERPRISE_BUTTONS = ["MENU", "FIT", "T", "R", "F", "ROLL+", "ISO1",
                      "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12",
                      "ESC", "ALT", "SHIFT", "CTRL", "LOCK", "ENTER", "DELETE", "TAB", "SPACE",
                      "V1", "V2", "V3", "ROTATION"]
PRO_BUTTONS = ["MENU", "FIT", "T", "R", "F", "ROLL+",
               "1", "2", "3", "4", "ESC", "ALT", "SHIFT", "CTRL", "ROTATION"]
TWO_BUTTONS = ["1", "2"]


@dataclass(frozen=True)
class Model:
    id: str                      # identifiant court (nom du fichier de config et de schéma)
    name: str                    # nom commercial
    buttons: tuple               # noms canoniques des boutons physiques
    v3_reports: bool = False     # True : boutons via rapport 0x1C (Enterprise) ; False : bitmap 0x03
    layout: str = ""             # fichier de schéma dans gui/data/ (vide : générique)
    spnav_type: int = 0x210      # DEV_* de spacenavd (défaut DEV_SMENT)
    name_override: dict = field(default_factory=dict)   # code V3DK -> nom, quand le modèle diffère
    has_lcd: bool = False
    max_menus: int = 12          # boutons numériques disponibles pour les menus radiaux

    def button_name(self, code: int) -> Optional[str]:
        from daemon import keymap
        name = self.name_override.get(code) or keymap.name_for(code)
        return name if name in self.buttons else None


# DEV_* (spacenavd proto.h) : SNAV=0x206, SMW=0x20C, SMPROW=0x20D, SMENT=0x20E, SMCOMP=0x20F
_ENTERPRISE = Model("enterprise", "SpaceMouse Enterprise", tuple(ENTERPRISE_BUTTONS),
                    v3_reports=True, layout="enterprise_layout.json", spnav_type=0x20E,
                    has_lcd=True, max_menus=12)
_PRO = Model("pro", "SpaceMouse Pro", tuple(PRO_BUTTONS),
             layout="pro_layout.json", spnav_type=0x20A, max_menus=4)
_PRO_W = Model("pro", "SpaceMouse Pro Wireless", tuple(PRO_BUTTONS),
               layout="pro_layout.json", spnav_type=0x20D, max_menus=4)
# Compact / Navigator / Wireless : deux boutons sans nom, appelés 1 et 2
_TWOBTN_OVERRIDE = {1: "1", 2: "2"}
_COMPACT = Model("compact", "SpaceMouse Compact", tuple(TWO_BUTTONS),
                 layout="compact_layout.json", spnav_type=0x20F,
                 name_override=_TWOBTN_OVERRIDE, max_menus=1)
_NAV = Model("compact", "SpaceNavigator", tuple(TWO_BUTTONS),
             layout="compact_layout.json", spnav_type=0x206,
             name_override=_TWOBTN_OVERRIDE, max_menus=1)
_SMW = Model("compact", "SpaceMouse Wireless", tuple(TWO_BUTTONS),
             layout="compact_layout.json", spnav_type=0x20C,
             name_override=_TWOBTN_OVERRIDE, max_menus=1)

_BY_PID = {
    0xC633: _ENTERPRISE,
    0xC62B: _PRO,
    # Pro Wireless : câble/récepteur dédié c631, Bluetooth c632/c63a, récepteur universel c652
    0xC631: _PRO_W, 0xC632: _PRO_W, 0xC638: _PRO_W, 0xC63A: _PRO_W,
    # c652 (Universal Receiver) relaie la souris associée ; le plus répandu est le Pro Wireless.
    0xC652: _PRO_W,
    0xC635: _COMPACT,
    0xC626: _NAV, 0xC628: _NAV,
    0xC62E: _SMW, 0xC62F: _SMW,
}
_GENERIC = Model("generic", "SpaceMouse", tuple(ENTERPRISE_BUTTONS), max_menus=12)


def for_usb(vendor: int, product: int) -> Model:
    if vendor == 0x046D:   # anciens produits sous l'ID Logitech
        return {0xC626: _NAV, 0xC628: _NAV, 0xC62B: _PRO}.get(product, _GENERIC)
    return _BY_PID.get(product, _GENERIC)


def config_path_for(model: Model, base_path: str) -> str:
    """Fichier de réglages du modèle. L'Enterprise garde le chemin historique
    (config.json) ; les autres modèles ont config-<id>.json à côté."""
    d, base = os.path.split(base_path)
    stem = base[:-5] if base.endswith(".json") else base
    # chemin déjà spécifique à un modèle (ex. relancé avec SPACEMOUSE_CONFIG=config-pro.json) :
    # ne pas empiler les suffixes — config-pro-pro.json a déjà été vu dans la nature.
    for known in ("enterprise", "pro", "compact", "generic"):
        if stem.endswith("-" + known):
            stem = stem[: -len(known) - 1]
            break
    if model.id == "enterprise":
        return os.path.join(d, f"{stem}.json")
    return os.path.join(d, f"{stem}-{model.id}.json")
