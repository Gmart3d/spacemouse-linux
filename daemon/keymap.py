"""Table des boutons du SpaceMouse Enterprise.

Le rapport HID 0x1C transporte des codes de touche « V3DK » (nomenclature 3Dconnexion,
cf. docs/3dxware-protocol-research.md). Le noyau les expose en evdev comme
BTN_MISC + code - 1 (256 + code - 1), ce qui permet de retrouver la table de
spacenavd (dev.c, bnhack_sment) et donc les index de bouton que Blender attend.

Vérifié sur la capture du 2026-09-17 : 1=MENU, 2=FIT, 11=ISO1, 27=LOCK, 103=V1, 104=V2.
"""

# code V3DK -> nom canonique (celui utilisé dans les profils)
CODE_TO_NAME = {
    1: "MENU", 2: "FIT", 3: "T", 4: "L", 5: "R", 6: "F", 7: "B", 8: "BACK",
    9: "ROLL+", 10: "ROLL-", 11: "ISO1", 12: "ISO2",
    13: "1", 14: "2", 15: "3", 16: "4", 17: "5", 18: "6", 19: "7", 20: "8", 21: "9", 22: "10",
    23: "ESC", 24: "ALT", 25: "SHIFT", 26: "CTRL", 27: "LOCK", 28: "PAN/ZOOM", 29: "DOMINANT",
    30: "PLUS", 31: "MINUS", 32: "SPIN+", 33: "SPIN-", 34: "TILT+", 35: "TILT-",
    36: "ENTER", 37: "DELETE",
    77: "11", 78: "12",
    103: "V1", 104: "V2", 105: "V3",
    175: "TAB", 176: "SPACE",
}
# F1..F24 = 41..64 (claviers 3Dconnexion)
CODE_TO_NAME.update({40 + i: f"F{i}" for i in range(1, 25)})
NAME_TO_CODE = {v: k for k, v in CODE_TO_NAME.items()}

# code V3DK -> index de bouton spacenavd (0..30) pour les clients libspnav (Blender…)
# Source : spacenavd/src/dev.c, bnhack_sment (codes evdev 256+code-1).
CODE_TO_SPNAV_INDEX = {
    1: 12, 2: 13, 3: 14, 5: 15, 6: 16, 9: 17, 11: 30,
    13: 0, 14: 1, 15: 2, 16: 3, 17: 4, 18: 5, 19: 6, 20: 7, 21: 8, 22: 9,
    23: 18, 24: 19, 25: 20, 26: 21, 27: 22, 36: 23, 37: 24,
    77: 10, 78: 11, 103: 27, 104: 28, 105: 29, 175: 25, 176: 26,
}

# Boutons physiques du SpaceMouse Enterprise, dans l'ordre d'affichage
ENTERPRISE_BUTTONS = ["MENU", "FIT", "T", "R", "F", "ROLL+", "ISO1",
                      "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12",
                      "ESC", "ALT", "SHIFT", "CTRL", "LOCK", "ENTER", "DELETE", "TAB", "SPACE",
                      "V1", "V2", "V3"]

# Touches « double fonction » (appui long, rapport 0x1D) : nom -> nom de la fonction alternative
LONGPRESS_ALT = {"T": "B", "R": "L", "F": "BACK", "ROLL+": "ROLL-", "ISO1": "ISO2",
                 "V1": "SAVE_V1", "V2": "SAVE_V2", "V3": "SAVE_V3"}


def name_for(code: int) -> str:
    return CODE_TO_NAME.get(code, f"BTN{code}")
