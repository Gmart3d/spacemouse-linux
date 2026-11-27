"""Injection de raccourcis clavier via uinput (fonctionne sous Wayland et X11).

Une macro est une liste de chaînes de type "ctrl+shift+z", "F5", "escape",
"text:Hello" (frappe d'une chaîne ASCII), "wait:200" (pause en ms).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Iterable

import evdev
from evdev import ecodes as e

log = logging.getLogger("spacemouse.keyinject")

_MODIFIERS = {
    "ctrl": e.KEY_LEFTCTRL, "control": e.KEY_LEFTCTRL,
    "shift": e.KEY_LEFTSHIFT, "alt": e.KEY_LEFTALT,
    "super": e.KEY_LEFTMETA, "meta": e.KEY_LEFTMETA, "win": e.KEY_LEFTMETA,
    "altgr": e.KEY_RIGHTALT,
}
# Touches physiques de la rangée des chiffres (indépendantes de la disposition) :
# "digit1".."digit0". Utile pour les applications qui lisent la touche physique
# (Blender : Ctrl+1/2/3 = niveaux de subdivision, 1/2/3 = modes de sélection).
_PHYSICAL_DIGITS = {f"digit{i}": getattr(e, f"KEY_{i}") for i in range(10)}
_ALIASES = {
    "escape": "esc", "return": "enter", "del": "delete", "ins": "insert",
    "pgup": "pageup", "pgdn": "pagedown", "space": "space", "tab": "tab",
    "plus": "kpplus", "minus": "minus", "+": "kpplus", "-": "minus",
    "left": "left", "right": "right", "up": "up", "down": "down",
}

# ---------------------------------------------------------------------------
# Table caractère -> (code evdev, niveau) construite depuis la disposition clavier
# réelle de la session (libxkbcommon via ctypes). Niveau 0 = base, 1 = Maj,
# 2 = AltGr, 3 = Maj+AltGr. Ainsi "text:move" et "ctrl+z" produisent bien
# « move » et Ctrl+Z tels que l'application les voit, en AZERTY comme en QWERTY.
# ---------------------------------------------------------------------------
import ctypes, ctypes.util, subprocess

class _XkbNames(ctypes.Structure):
    _fields_ = [("rules", ctypes.c_char_p), ("model", ctypes.c_char_p), ("layout", ctypes.c_char_p),
                ("variant", ctypes.c_char_p), ("options", ctypes.c_char_p)]

def current_layout() -> tuple[str, str]:
    """(layout, variant) de la session : gsettings GNOME, sinon setxkbmap, sinon us."""
    try:
        out = subprocess.run(["gsettings", "get", "org.gnome.desktop.input-sources", "sources"],
                             capture_output=True, text=True, timeout=2).stdout
        import ast
        for typ, val in ast.literal_eval(out.strip() or "[]"):
            if typ == "xkb":
                lay, _, var = val.partition("+")
                return lay, var
    except Exception:  # noqa: BLE001
        pass
    try:
        out = subprocess.run(["setxkbmap", "-query"], capture_output=True, text=True, timeout=2).stdout
        kv = dict(l.split(":", 1) for l in out.splitlines() if ":" in l)
        return kv.get("layout", "us").strip().split(",")[0], kv.get("variant", "").strip().split(",")[0]
    except Exception:  # noqa: BLE001
        return "us", ""

_LEVEL_MODS = {1: [e.KEY_LEFTSHIFT], 2: [e.KEY_RIGHTALT], 3: [e.KEY_LEFTSHIFT, e.KEY_RIGHTALT]}

class CharTable:
    """char -> (keycode evdev, niveau)."""
    _instance = None

    def __init__(self, layout: str | None = None, variant: str | None = None):
        if layout is None:
            layout, variant = current_layout()
        self.layout, self.variant = layout, variant or ""
        self.table: dict[str, tuple[int, int]] = {}
        try:
            self._build()
        except Exception as ex:  # noqa: BLE001
            log.warning("libxkbcommon indisponible (%s) : table QWERTY de secours", ex)
            self._fallback()

    @classmethod
    def get(cls) -> "CharTable":
        if cls._instance is None:
            cls._instance = CharTable()
        return cls._instance

    def _build(self):
        lib = ctypes.CDLL(ctypes.util.find_library("xkbcommon") or "libxkbcommon.so.0")
        lib.xkb_context_new.restype = ctypes.c_void_p
        lib.xkb_keymap_new_from_names.restype = ctypes.c_void_p
        lib.xkb_keymap_new_from_names.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XkbNames), ctypes.c_int]
        lib.xkb_keymap_key_get_syms_by_level.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                                                         ctypes.c_uint, ctypes.POINTER(ctypes.POINTER(ctypes.c_uint))]
        lib.xkb_keysym_to_utf32.argtypes = [ctypes.c_uint]; lib.xkb_keysym_to_utf32.restype = ctypes.c_uint
        lib.xkb_keymap_unref.argtypes = [ctypes.c_void_p]; lib.xkb_context_unref.argtypes = [ctypes.c_void_p]
        ctx = lib.xkb_context_new(0)
        names = _XkbNames(None, None, self.layout.encode(), self.variant.encode() or None, None)
        km = lib.xkb_keymap_new_from_names(ctx, ctypes.byref(names), 0)
        if not km:
            raise RuntimeError(f"keymap {self.layout}/{self.variant} introuvable")
        syms = ctypes.POINTER(ctypes.c_uint)()
        for code in range(1, 256):
            for level in range(4):
                n = lib.xkb_keymap_key_get_syms_by_level(km, code + 8, 0, level, ctypes.byref(syms))
                if n <= 0:
                    continue
                cp = lib.xkb_keysym_to_utf32(syms[0])
                if cp and cp >= 32:
                    self.table.setdefault(chr(cp), (code, level))
        self.table.setdefault(" ", (e.KEY_SPACE, 0)); self.table.setdefault("\n", (e.KEY_ENTER, 0)); self.table.setdefault("\t", (e.KEY_TAB, 0))
        lib.xkb_keymap_unref(km); lib.xkb_context_unref(ctx)
        log.info("disposition clavier %s %s : %d caractères", self.layout, self.variant, len(self.table))

    def _fallback(self):
        for c in "abcdefghijklmnopqrstuvwxyz":
            self.table[c] = (getattr(e, "KEY_" + c.upper()), 0); self.table[c.upper()] = (getattr(e, "KEY_" + c.upper()), 1)
        for c in "0123456789":
            self.table[c] = (getattr(e, "KEY_" + c), 0)
        self.table.update({" ": (e.KEY_SPACE, 0), "\n": (e.KEY_ENTER, 0), "\t": (e.KEY_TAB, 0), "-": (e.KEY_MINUS, 0),
                           "=": (e.KEY_EQUAL, 0), ".": (e.KEY_DOT, 0), ",": (e.KEY_COMMA, 0), "/": (e.KEY_SLASH, 0), "_": (e.KEY_MINUS, 1)})

    def lookup(self, ch: str):
        return self.table.get(ch)


def keycode(name: str) -> tuple[int, int]:
    """Nom de touche -> (code evdev, niveau). Un caractère seul est résolu via la
    disposition clavier (logique) ; les autres noms sont des touches physiques evdev."""
    n = name.strip()
    low = n.lower()
    low = _ALIASES.get(low, low)
    if low in _MODIFIERS:
        return _MODIFIERS[low], 0
    if low in _PHYSICAL_DIGITS:
        return _PHYSICAL_DIGITS[low], 0
    if len(n) == 1:
        hit = CharTable.get().lookup(n)
        if hit:
            return hit
    code = getattr(e, "KEY_" + low.upper(), None)
    if code is None:
        raise ValueError(f"touche inconnue : {name!r}")
    return code, 0


def parse_chord(chord: str) -> tuple[list[int], int]:
    """'ctrl+shift+z' -> ([KEY_LEFTCTRL, KEY_LEFTSHIFT], code de la touche produisant 'z')
    Les modificateurs de niveau (Maj, AltGr) nécessaires au caractère sont ajoutés."""
    parts = [p for p in chord.split("+") if p != ""] or ["+"]
    mods = [keycode(p)[0] for p in parts[:-1]]
    key, level = keycode(parts[-1])
    for m in _LEVEL_MODS.get(level, []):
        if m not in mods:
            mods.append(m)
    return mods, key


class KeyInjector:
    def __init__(self, name: str = "SpaceMouse virtual keyboard"):
        caps = {e.EV_KEY: sorted(set(v for v in e.keys.keys() if isinstance(v, int) and v < 0x300))}
        self.ui = evdev.UInput(caps, name=name, vendor=0x256F, product=0x0001, version=1)
        log.info("clavier virtuel créé : %s", getattr(self.ui, "devnode", None) or "(noeud non lisible par l'utilisateur, normal)")

    def close(self):
        self.ui.close()

    def _key(self, code: int, value: int):
        self.ui.write(e.EV_KEY, code, value)

    def _syn(self):
        self.ui.syn()

    async def tap(self, chord: str, hold_ms: int = 12):
        mods, key = parse_chord(chord)
        for m in mods:
            self._key(m, 1)
        self._key(key, 1); self._syn()
        await asyncio.sleep(hold_ms / 1000)
        self._key(key, 0)
        for m in reversed(mods):
            self._key(m, 0)
        self._syn()

    def press(self, chord: str):
        """Maintien (pour les boutons Shift/Ctrl/Alt du SpaceMouse)."""
        mods, key = parse_chord(chord)
        for c in mods + [key]:
            self._key(c, 1)
        self._syn()

    def release(self, chord: str):
        mods, key = parse_chord(chord)
        for c in [key] + list(reversed(mods)):
            self._key(c, 0)
        self._syn()

    async def type_text(self, text: str, delay_ms: int = 3):
        table = CharTable.get()
        for ch in text:
            hit = table.lookup(ch)
            if not hit:
                log.warning("caractère non injectable sur cette disposition : %r", ch); continue
            code, level = hit
            mods = _LEVEL_MODS.get(level, [])
            for m in mods: self._key(m, 1)
            self._key(code, 1); self._syn()
            await asyncio.sleep(delay_ms / 1000)
            self._key(code, 0)
            for m in reversed(mods): self._key(m, 0)
            self._syn()
            await asyncio.sleep(delay_ms / 1000)

    async def run_macro(self, steps: Iterable[str], char_delay_ms: int = 3):
        for step in steps:
            if step.startswith("text:"):
                await self.type_text(step[5:], delay_ms=char_delay_ms)
            elif step.startswith("wait:"):
                await asyncio.sleep(int(step[5:]) / 1000)
            else:
                await self.tap(step)
                await asyncio.sleep(0.01)


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)
    async def main():
        ki = KeyInjector()
        await asyncio.sleep(0.5)  # laisser le compositeur découvrir le clavier
        await ki.run_macro(sys.argv[1:] or ["text:spacemouse ok", "enter"])
        ki.close()
    asyncio.run(main())
