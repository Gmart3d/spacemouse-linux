"""Icônes des menus radiaux : retrouve, pour chaque entrée (une commande Rhino 8,
BricsCAD V26 ou Blender 5.1), l'icône d'outil de l'application elle-même et la met
en cache sous forme de PNG.

API :
    icon_for(app, action, size=64, dark=True)        -> chemin PNG ou None
    icon_for_command(app, command_text, size=64, dark=True) -> chemin PNG ou None
    provider_for(app) -> IconProvider (available(), lookup(), render())

Sources :
    rhino    : Rhino.UI.dll (assembly .NET) → ressource default.rui (macro_item →
               bitmap_id) + icon_ids.txt (bitmap_id → nom .svg) + ressources SVG.
    bricscad : default.cui (MenuMacro → Image ID) + plugin de ressources Qt
               libqt_plugin_api_resources.so (/svg/<thème>/<id>.svg, /toolicons/<px>/…).
    blender  : table de correspondance manuelle touche/recherche F3 → icône SVG
               (release/datafiles/icons_svg sur GitHub, téléchargée à la demande)
               ou icône d'outil VCO (datafiles/icons/ops.*.dat).

Cache : ~/.cache/spacemouse/icons/<app>/<taille>/<dark|light>/<slug>.png ;
index d'extraction dans ~/.cache/spacemouse/icons/<app>/index.json.
Rien n'est jamais écrit dans le prefix Wine ni dans /opt.
"""
from __future__ import annotations

import glob
import hashlib
import io
import json
import logging
import os
import re
import struct
import subprocess
import threading
import time
import urllib.request
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("spacemouse.icons")

CACHE_ROOT = Path(os.environ.get("XDG_CACHE_HOME", "~/.cache")).expanduser() / "spacemouse" / "icons"
DEFAULT_SIZE = 64

# ---------------------------------------------------------------------------
# Utilitaires
# ---------------------------------------------------------------------------

def slugify(text: str, maxlen: int = 48) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "x"
    if len(s) > maxlen:
        s = s[:maxlen].rstrip("_") + "_" + hashlib.sha1(text.encode()).hexdigest()[:6]
    return s


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _file_stamp(path: str) -> list:
    st = os.stat(path)
    return [path, int(st.st_mtime), st.st_size]


def command_text(action: dict | Any) -> Optional[str]:
    """Texte de recherche d'icône dérivé d'une action de menu.

    macro ["text:_Move", "enter"]                -> "_Move"
    macro ["text:_Zoom", "enter", "text:_Extents"] -> "_Zoom _Extents"
    macro ["f3", "text:Shade Smooth", "enter"]   -> "f3:Shade Smooth"
    macro ["g", "g"]                             -> "g g"
    key   "ctrl+b"                               -> "ctrl+b"
    """
    if action is None:
        return None
    if not isinstance(action, dict):
        action = {"type": getattr(action, "type", None), "value": getattr(action, "value", None),
                  "label": getattr(action, "label", "")}
    t, v = action.get("type"), action.get("value")
    if t == "key" and isinstance(v, str):
        return v.strip()
    if t in ("text", "command") and isinstance(v, str):
        return v.strip()
    if t == "macro" and isinstance(v, (list, tuple)):
        steps = [str(s) for s in v]
        texts = [s[5:].strip() for s in steps if s.startswith("text:")]
        if texts:
            joined = " ".join(x for x in texts if x)
            if steps and steps[0].lower() == "f3":
                return "f3:" + joined
            return joined
        chords = [s for s in steps if not s.startswith("wait:") and s.lower() not in ("enter", "escape")]
        return " ".join(chords) if chords else None
    return None


# ---------------------------------------------------------------------------
# Rastérisation
# ---------------------------------------------------------------------------

_RSVG: Any = None      # module gi Rsvg, False si indisponible


def _load_rsvg():
    global _RSVG
    if _RSVG is None:
        try:
            import gi
            gi.require_version("Rsvg", "2.0")
            from gi.repository import Rsvg  # type: ignore
            import cairo  # noqa: F401
            _RSVG = Rsvg
        except Exception as ex:  # noqa: BLE001
            log.info("PyGObject Rsvg indisponible (%s) : repli rsvg-convert/cairosvg", ex)
            _RSVG = False
    return _RSVG


def svg_to_png(svg: bytes, size: int) -> Optional[bytes]:
    """Rastérise un SVG en PNG carré de `size` px (librsvg via PyGObject, sinon
    rsvg-convert, sinon cairosvg)."""
    rsvg = _load_rsvg()
    if rsvg:
        try:
            import cairo
            handle = rsvg.Handle.new_from_data(svg)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
            cr = cairo.Context(surf)
            rect = rsvg.Rectangle()
            rect.x, rect.y, rect.width, rect.height = 0, 0, size, size
            if handle.render_document(cr, rect):
                buf = io.BytesIO()
                surf.write_to_png(buf)
                return buf.getvalue()
        except Exception as ex:  # noqa: BLE001
            log.debug("Rsvg a échoué : %s", ex)
    try:
        r = subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size), "-f", "png"],
                           input=svg, capture_output=True, timeout=20)
        if r.returncode == 0 and r.stdout.startswith(b"\x89PNG"):
            return r.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        import cairosvg  # type: ignore
        return cairosvg.svg2png(bytestring=svg, output_width=size, output_height=size)
    except Exception:  # noqa: BLE001
        return None


def png_resize(png: bytes, size: int) -> bytes:
    """Redimensionne un PNG (Pillow) ; renvoie l'original si Pillow manque."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(png)).convert("RGBA")
        if im.size == (size, size):
            return png
        # conserve les proportions, centre sur un carré transparent
        im.thumbnail((size, size), Image.LANCZOS)
        out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        out.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        return png


def vco_to_png(data: bytes, size: int) -> Optional[bytes]:
    """Rend une icône Blender au format VCO (icon_geom) en PNG.

    Disposition (BKE_icon_geom_from_memory, blenkernel/intern/icons.cc) :
      "VCO\\0", u8 range_x, u8 range_y, 2 octets ignorés, puis N triangles :
      d'abord toutes les coordonnées (u8 x, u8 y × 3 sommets), puis toutes les
      couleurs (u8 r,g,b,a × 3 sommets). L'axe y pointe vers le haut (OpenGL).
    """
    if len(data) <= 8 or data[:4] != b"VCO\0":
        return None
    rx, ry = data[4], data[5]
    body = data[8:]
    n, rem = divmod(len(body), 18)
    if rem or n == 0:
        return None
    coords, colors = body[:n * 6], body[n * 6:]
    try:
        import cairo
    except ImportError:
        return None
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surf)
    cr.scale(size / (rx + 1), size / (ry + 1))
    cr.set_antialias(cairo.ANTIALIAS_BEST)
    for i in range(n):
        c = coords[i * 6:i * 6 + 6]
        col = colors[i * 12:i * 12 + 4]        # couleur du premier sommet (aplat)
        cr.set_source_rgba(col[0] / 255, col[1] / 255, col[2] / 255, col[3] / 255)
        cr.move_to(c[0] + 0.5, ry - c[1] + 0.5)
        cr.line_to(c[2] + 0.5, ry - c[3] + 0.5)
        cr.line_to(c[4] + 0.5, ry - c[5] + 0.5)
        cr.close_path()
        cr.fill()
    buf = io.BytesIO()
    surf.write_to_png(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Modèle
# ---------------------------------------------------------------------------

@dataclass
class IconSource:
    """Résultat d'une recherche : où se trouve l'icône et comment la nommer en cache."""
    kind: str                 # "svg" | "png" | "vco" | "web-svg"
    name: str                 # nom de ressource / chemin / fichier
    cache_key: str            # nom de fichier PNG (sans extension) dans le cache
    exact: bool = True        # False : correspondance partielle (icône générique de la commande)
    detail: str = ""          # script / macro ayant servi à la correspondance
    extra: dict = field(default_factory=dict)

    @property
    def source(self) -> str:
        s = f"{self.kind}:{self.name}"
        if self.detail:
            s += f" ({self.detail})"
        if not self.exact:
            s += " [partiel]"
        return s


def _tokens(text: str, strip: str = "!'.", lead: str = "-_") -> list[str]:
    """Découpe un script de commande en jetons normalisés (minuscules, sans
    préfixes !, ', -, _ ni séparateurs ;, =, retours à la ligne)."""
    text = text.replace("^c^c", " ").replace("^C^C", " ").replace("^c", " ").replace("^C", " ")
    text = re.sub(r"[;=\r\n\t]+", " ", text)
    out = []
    for w in text.split():
        w = w.strip(strip)
        while w and w[0] in lead:
            w = w[1:]
        w = w.lower()
        if w and w not in ("pause", "enter", "\\"):
            out.append(w)
    return out


def _ranked_matches(cmd: list[str], entries: list, key=lambda e: e[0]) -> list:
    """Entrées dont les jetons commencent par cmd[0] et contiennent cmd en
    sous-séquence, de la meilleure à la pire : le moins de jetons superflus
    d'abord, puis la plus courte (ordre d'origine à égalité)."""
    if not cmd:
        return []
    scored = []
    for n, e in enumerate(entries):
        st = key(e)
        if not st or st[0] != cmd[0]:
            continue
        i = 0
        for t in st:
            if i < len(cmd) and t == cmd[i]:
                i += 1
        if i < len(cmd):
            continue
        scored.append(((len(st) - len(cmd), len(st), n), e))
    scored.sort(key=lambda x: x[0])
    return [e for _, e in scored]


def _best_match(cmd: list[str], entries: list, key=lambda e: e[0]) -> Optional[tuple]:
    r = _ranked_matches(cmd, entries, key)
    return r[0] if r else None


class IconProvider:
    """Fournisseur d'icônes pour une application."""
    app = ""
    KEY_ALIASES: dict[str, str] = {}      # accord clavier → texte de commande équivalent

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._index: Optional[dict] = None
        self._index_failed = False

    # -- à surcharger ---------------------------------------------------------
    def available(self) -> bool:
        return self._load_index() is not None

    def lookup(self, text: str, *, size: int = DEFAULT_SIZE, dark: bool = True,
               label: str = "") -> Optional[IconSource]:
        raise NotImplementedError

    def render(self, src: IconSource, size: int, dark: bool) -> Optional[bytes]:
        raise NotImplementedError

    # -- index en cache --------------------------------------------------------
    @property
    def cache_dir(self) -> Path:
        return CACHE_ROOT / self.app

    @property
    def index_path(self) -> Path:
        return self.cache_dir / "index.json"

    def _build_index(self) -> Optional[dict]:
        return None

    def _index_valid(self, idx: dict) -> bool:
        for stamp in idx.get("sources", []):
            try:
                if _file_stamp(stamp[0]) != stamp:
                    return False
            except OSError:
                return False
        return True

    def _load_index(self) -> Optional[dict]:
        with self._lock:
            if self._index is not None:
                return self._index
            if self._index_failed:
                return None
            idx = None
            try:
                if self.index_path.exists():
                    idx = json.loads(self.index_path.read_text("utf-8"))
                    if idx.get("version") != self.INDEX_VERSION or not self._index_valid(idx):
                        idx = None
            except (OSError, ValueError) as ex:
                log.warning("%s : index illisible (%s)", self.app, ex)
                idx = None
            if idx is None:
                t0 = time.monotonic()
                try:
                    idx = self._build_index()
                except Exception as ex:  # noqa: BLE001
                    log.warning("%s : construction de l'index impossible : %s", self.app, ex)
                    idx = None
                if idx is not None:
                    idx["version"] = self.INDEX_VERSION
                    try:
                        _atomic_write(self.index_path, json.dumps(idx, ensure_ascii=False).encode("utf-8"))
                    except OSError as ex:
                        log.warning("%s : écriture de l'index impossible : %s", self.app, ex)
                    log.info("%s : index construit en %.1f s", self.app, time.monotonic() - t0)
            if idx is None:
                self._index_failed = True
            self._index = idx
            return idx

    INDEX_VERSION = 1

    # -- interface commune ------------------------------------------------------
    def icon_path(self, src: IconSource, size: int, dark: bool) -> Path:
        return self.cache_dir / str(size) / ("dark" if dark else "light") / f"{src.cache_key}.png"

    def icon_for_text(self, text: str, *, size: int = DEFAULT_SIZE, dark: bool = True,
                      label: str = "") -> Optional[str]:
        src = self.lookup(text, size=size, dark=dark, label=label)
        if src is None:
            return None
        path = self.icon_path(src, size, dark)
        if path.exists():
            return str(path)
        try:
            png = self.render(src, size, dark)
        except Exception as ex:  # noqa: BLE001
            log.warning("%s : rendu de %s impossible : %s", self.app, src.source, ex)
            return None
        if not png:
            return None
        try:
            _atomic_write(path, png)
        except OSError as ex:
            log.warning("%s : écriture de %s impossible : %s", self.app, path, ex)
            return None
        return str(path)


# ---------------------------------------------------------------------------
# Rhino 8 : Rhino.UI.dll
# ---------------------------------------------------------------------------

RHINO_DLL_GLOBS = [
    "~/.wine*/drive_c/Program Files/Rhino 8/System/Rhino.UI.dll",
    "~/*/drive_c/Program Files/Rhino 8/System/Rhino.UI.dll",
    "~/*/*/drive_c/Program Files/Rhino 8/System/Rhino.UI.dll",
    "~/*/*/*/drive_c/Program Files/Rhino 8/System/Rhino.UI.dll",
    "~/.local/share/wineprefixes/*/drive_c/Program Files/Rhino 8/System/Rhino.UI.dll",
    "~/.local/share/bottles/bottles/*/drive_c/Program Files/Rhino 8/System/Rhino.UI.dll",
    "~/.var/app/com.usebottles.bottles/data/bottles/bottles/*/drive_c/Program Files/Rhino 8/System/Rhino.UI.dll",
]
_RHINO_SVG_PREFIX = "Rhino.UI.Resources.svg."


def find_rhino_dll() -> Optional[str]:
    env = os.environ.get("SPACEMOUSE_RHINO_UI_DLL")
    if env and os.path.isfile(env):
        return env
    for pat in RHINO_DLL_GLOBS:
        hits = sorted(glob.glob(os.path.expanduser(pat)))
        if hits:
            return hits[0]
    return None


class RhinoIcons(IconProvider):
    app = "rhino"
    INDEX_VERSION = 2
    # commandes sans bouton dans default.rui → commande voisine
    # commande → autre commande, ou "svg:<nom de ressource>" (variante sombre déduite)
    ALIASES = {"meshtonurb": "svg:Mesh_ToNurbs.svg", "meshtonurbs": "svg:Mesh_ToNurbs.svg"}
    KEY_ALIASES = {"ctrl+z": "_Undo", "ctrl+y": "_Redo", "ctrl+a": "_SelAll", "delete": "_Delete",
                   "ctrl+c": "_CopyToClipboard", "ctrl+v": "_Paste", "ctrl+x": "_Cut",
                   "ctrl+s": "_Save", "ctrl+o": "_Open", "ctrl+n": "_New", "ctrl+p": "_Print",
                   "ctrl+g": "_Group", "ctrl+shift+g": "_Ungroup", "ctrl+h": "_Hide",
                   "ctrl+alt+h": "_Show", "ctrl+l": "_Lock", "ctrl+alt+l": "_Unlock",
                   "escape": "_Cancel", "f1": "_Help", "f7": "_Grid", "f8": "_Ortho", "f9": "_Snap",
                   "f10": "_PointsOn", "f11": "_PointsOff", "ctrl+f": "_ShowToolbar"}

    def __init__(self, dll: Optional[str] = None) -> None:
        super().__init__()
        self._dll = dll

    @property
    def dll(self) -> Optional[str]:
        if self._dll is None:
            self._dll = find_rhino_dll() or ""
        return self._dll or None

    def _build_index(self) -> Optional[dict]:
        dll = self.dll
        if not dll:
            log.info("rhino : Rhino.UI.dll introuvable")
            return None
        from daemon.icons_dotnet import DotNetAssembly
        asm = DotNetAssembly.from_file(dll)
        res = asm.resource_offsets()
        svg = {n[len(_RHINO_SVG_PREFIX):]: list(v) for n, v in res.items()
               if n.startswith(_RHINO_SVG_PREFIX) and n.lower().endswith(".svg")}
        # bitmap_id → (svg clair, svg sombre)
        bitmaps: dict[str, list] = {}
        ids = asm.resource("Rhino.UI.Resources.icon_ids.txt")
        if ids:
            for line in ids.decode("utf-8", "replace").splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 2 and parts[0] and parts[1]:
                    bitmaps[parts[0].lower()] = [parts[1], parts[2] if len(parts) > 2 else ""]
        rui = asm.resource("Rhino.UI.Resources.rui.default.rui")
        if not rui:
            raise ValueError("ressource default.rui absente")
        text = rui.decode("utf-8", "replace")
        scripts = []
        for m in re.finditer(r"<macro_item([^>]*)>(.*?)</macro_item>", text, re.S):
            attrs, body = m.group(1), m.group(2)
            bid = re.search(r'bitmap_id="([^"]+)"', attrs)
            sc = re.search(r"<script>(.*?)</script>", body, re.S)
            if not (bid and sc):
                continue
            toks = _tokens(sc.group(1))
            if not toks:
                continue
            en = re.search(r"<locale_1033>(.*?)</locale_1033>", body, re.S)
            raw = " ".join(sc.group(1).split())
            scripts.append([toks, bid.group(1).lower(), raw, (en.group(1).strip() if en else "")])
        log.info("rhino : %d macros, %d bitmaps, %d svg", len(scripts), len(bitmaps), len(svg))
        return {"sources": [_file_stamp(dll)], "scripts": scripts, "bitmaps": bitmaps, "svg": svg}

    def _svg_name(self, idx: dict, bitmap_id: str, dark: bool) -> Optional[str]:
        names = idx["bitmaps"].get(bitmap_id)
        if not names:
            return None
        light, darkn = names
        svg = idx["svg"]
        if dark:
            stem = light[:-4] if light.lower().endswith(".svg") else light
            for cand in (darkn, stem + "_darkmode.svg", stem + "_auto-darkmode.svg"):
                if cand and cand in svg:
                    return cand
        return light if light in svg else None

    def lookup(self, text: str, *, size: int = DEFAULT_SIZE, dark: bool = True,
               label: str = "") -> Optional[IconSource]:
        idx = self._load_index()
        if idx is None or not text:
            return None
        text = self.KEY_ALIASES.get(text.lower(), text)
        cmd = _tokens(text)
        if not cmd:
            return None
        key = slugify(" ".join(cmd))
        alias = self.ALIASES.get(cmd[0])
        if alias and alias.startswith("svg:"):
            name = alias[4:]
            if dark:
                stem = name[:-4]
                for cand in (stem + "_darkmode.svg", stem + "_auto-darkmode.svg"):
                    if cand in idx["svg"]:
                        name = cand
                        break
            if name in idx["svg"]:
                return IconSource("svg", name, key, len(cmd) == 1, "alias")
        elif alias:
            cmd[0] = _tokens(alias)[0]
        # plusieurs macros peuvent partager un script : on garde la première dont
        # le bitmap se résout en SVG (certains bitmap_id manquent dans icon_ids.txt)
        for exact, c in ((True, cmd), (False, cmd[:1])):
            if not exact and len(cmd) == 1:
                break
            for m in _ranked_matches(c, idx["scripts"]):
                name = self._svg_name(idx, m[1], dark)
                if name:
                    detail = m[2] + (f" — {m[3]}" if m[3] else "")
                    return IconSource("svg", name, key, exact, detail)
        # repli : une ressource SVG portant le nom de la commande
        for n in idx["svg"]:
            stem = n[:-4].lower()
            if stem == cmd[0] or (dark and stem in (cmd[0] + "_darkmode", cmd[0] + "_auto-darkmode")):
                return IconSource("svg", n, slugify(" ".join(cmd)), len(cmd) == 1, "nom de ressource")
        return None

    def render(self, src: IconSource, size: int, dark: bool) -> Optional[bytes]:
        idx = self._load_index()
        dll = self.dll
        if idx is None or not dll:
            return None
        off, ln = idx["svg"][src.name]
        with open(dll, "rb") as f:
            f.seek(off)
            data = f.read(ln)
        return svg_to_png(data, size)


# ---------------------------------------------------------------------------
# BricsCAD V26 : default.cui + plugin de ressources Qt
# ---------------------------------------------------------------------------

BRICSCAD_ROOTS = ["/opt/bricsys/bricscad/v26", "/opt/bricsys/bricscad/*"]


def find_bricscad() -> Optional[tuple[str, str]]:
    """(default.cui, libqt_plugin_api_resources.so) ou None."""
    env = os.environ.get("SPACEMOUSE_BRICSCAD_ROOT")
    roots = ([env] if env else []) + BRICSCAD_ROOTS
    for pat in roots:
        for root in sorted(glob.glob(os.path.expanduser(pat)), reverse=True):
            so = os.path.join(root, "imports/BricsCAD/API/Resources/libqt_plugin_api_resources.so")
            if not os.path.isfile(so):
                continue
            cuis = (sorted(glob.glob(os.path.join(root, "UserDataCache/Support/fr_*/default.cui")))
                    + sorted(glob.glob(os.path.join(root, "UserDataCache/Support/en_*/default.cui")))
                    + sorted(glob.glob(os.path.join(root, "UserDataCache/Support/*/default.cui")))
                    + sorted(glob.glob(os.path.join(root, "Support/*/default.cui"))))
            if cuis:
                return cuis[0], so
    return None


class BricscadIcons(IconProvider):
    app = "bricscad"
    INDEX_VERSION = 2
    PNG_SIZES = (16, 20, 32, 40, 64)
    # texte de commande normalisé → commande du cui ou "id:<image id>"
    ALIASES = {
        "rectangle": "rectang", "presspull": "dmpushpull", "thicken": "dmthicken",
        "dmdelete": "id:acis_face_delete", "3dorbit": "rtrot", "layer": "id:layers",
        "vscurrent 2dwireframe": "id:visual_style_2dwireframe", "vscurrent wireframe": "id:visual_style_wireframe",
        "vscurrent hidden": "id:visual_style_hidden", "vscurrent realistic": "id:visual_style_realistic",
        "vscurrent conceptual": "id:visual_style_conceptual", "vscurrent shaded": "id:shademode_gouraud",
        "vscurrent x-ray": "id:visual_style_xray", "vscurrent xray": "id:visual_style_xray",
        "vscurrent modeling": "id:visual_style_modeling", "vscurrent sketchy": "id:visual_style_sketchy",
        "vscurrent shadesofgray": "id:visual_style_shades_of_grey",
        "zoom e": "zoom e", "zoom extents": "zoom e", "zoom w": "zoom w", "zoom window": "zoom w",
        "zoom p": "zoom p", "zoom previous": "zoom p", "zoom a": "zoom a", "zoom all": "zoom a",
        "view swiso": "view sw", "view seiso": "view se", "view neiso": "view ne", "view nwiso": "view nw",
    }
    KEY_ALIASES = {"ctrl+a": "id:select_all", "ctrl+z": "undo", "ctrl+y": "redo", "ctrl+c": "copyclip",
                   "ctrl+v": "pasteclip", "ctrl+x": "cutclip", "ctrl+s": "qsave", "ctrl+o": "open",
                   "ctrl+n": "new", "ctrl+p": "print", "delete": "erase", "escape": "id:cancel",
                   "ctrl+shift+a": "group", "ctrl+shift+u": "ungroup"}

    def __init__(self, cui: Optional[str] = None, so: Optional[str] = None) -> None:
        super().__init__()
        self._paths = (cui, so) if cui and so else None

    @property
    def paths(self) -> Optional[tuple[str, str]]:
        if self._paths is None:
            self._paths = find_bricscad() or ("", "")
        return self._paths if self._paths[0] else None

    def _build_index(self) -> Optional[dict]:
        p = self.paths
        if not p:
            log.info("bricscad : installation introuvable")
            return None
        cui, so = p
        import xml.etree.ElementTree as ET
        from daemon.icons_qtrcc import QtRccFile
        macros = []
        for mm in ET.parse(cui).getroot().iter("MenuMacro"):
            m = mm.find("Macro")
            if m is None:
                continue
            img = m.find("Image")
            iid = (img.get("ID") or "").strip().lower() if img is not None else ""
            cmd = m.findtext("Command") or ""
            if not iid or not cmd:
                continue
            toks = _tokens(cmd)
            if not toks:
                continue
            macros.append([toks, iid, " ".join(cmd.split()), (m.findtext("Name") or "").strip()])
        rcc = QtRccFile(so)
        resources = {}
        for path, r in rcc.resources.items():
            if path.startswith("/toolicons/") or path.startswith("/svg/"):
                resources[path] = [r.flags, r.data_off, r.length]
        log.info("bricscad : %d macros, %d ressources", len(macros), len(resources))
        return {"sources": [_file_stamp(cui), _file_stamp(so)], "macros": macros, "resources": resources}

    def _resource_for_id(self, idx: dict, iid: str, size: int, dark: bool) -> Optional[tuple[str, str]]:
        res = idx["resources"]
        theme = "dark" if dark else "light"
        for cand in (f"/svg/{theme}/{iid}.svg", f"/svg/{iid}.svg"):
            if cand in res:
                return "svg", cand
        sizes = sorted(self.PNG_SIZES)
        order = [s for s in sizes if s >= size] + [s for s in reversed(sizes) if s < size]
        for s in order:
            for cand in (f"/toolicons/{s}/{theme}/{iid}.png", f"/toolicons/{s}/{iid}.png"):
                if cand in res:
                    return "png", cand
        return None

    def lookup(self, text: str, *, size: int = DEFAULT_SIZE, dark: bool = True,
               label: str = "") -> Optional[IconSource]:
        idx = self._load_index()
        if idx is None or not text:
            return None
        text = self.KEY_ALIASES.get(text.lower(), text)
        cmd = _tokens(text)
        if not cmd:
            return None
        key = " ".join(cmd)
        alias = self.ALIASES.get(key)
        if text.lower().startswith("id:"):
            alias = text.lower()
        iid, detail, exact = None, "", True
        if alias and alias.startswith("id:"):
            iid, detail = alias[3:], "alias"
        else:
            if alias:
                cmd, detail = _tokens(alias), "alias"
            m = _best_match(cmd, idx["macros"])
            if m is None and len(cmd) > 1:
                m = _best_match(cmd[:1], idx["macros"])
                exact = False
            if m is not None:
                iid = m[1]
                detail = (detail + " " if detail else "") + f"{m[2]} — {m[3]}"
            else:
                # repli : le nom de la commande est lui-même un identifiant d'image
                probe = self._resource_for_id(idx, cmd[0], size, dark)
                if probe:
                    iid, detail, exact = cmd[0], "identifiant d'image", len(cmd) == 1
        if not iid:
            return None
        r = self._resource_for_id(idx, iid, size, dark)
        if not r:
            return None
        kind, path = r
        return IconSource(kind, path, slugify(key), exact, detail, {"id": iid})

    def render(self, src: IconSource, size: int, dark: bool) -> Optional[bytes]:
        idx = self._load_index()
        p = self.paths
        if idx is None or not p:
            return None
        flags, off, ln = idx["resources"][src.name]
        with open(p[1], "rb") as f:
            f.seek(off + 4)
            raw = f.read(ln)
        if flags & 1:
            raw = zlib.decompress(raw[4:])
        elif flags & 4:
            try:
                import zstandard  # type: ignore
                raw = zstandard.ZstdDecompressor().decompress(raw)
            except ImportError:
                raw = subprocess.run(["zstd", "-d", "-q", "-c"], input=raw, capture_output=True, check=True).stdout
        if src.kind == "svg":
            return svg_to_png(raw, size)
        return png_resize(raw, size)


# ---------------------------------------------------------------------------
# Blender 5.1 : table manuelle → SVG GitHub ou icône d'outil VCO
# ---------------------------------------------------------------------------

BLENDER_ICON_GLOBS = ["/opt/blender*/*/datafiles/icons", "/usr/share/blender/*/datafiles/icons",
                      "/usr/lib/blender/*/datafiles/icons", "~/.local/share/blender*/*/datafiles/icons",
                      "/snap/blender/current/*/datafiles/icons", "/var/lib/flatpak/app/org.blender.Blender/current/active/files/blender/*/datafiles/icons"]
BLENDER_SVG_URL = "https://raw.githubusercontent.com/blender/blender/main/release/datafiles/icons_svg/{name}.svg"
BLENDER_LIGHT_FILL = "#3c3c3c"

# Correspondance texte de commande → icône : "svg:<nom>" (icons_svg) ou "ops:<fichier .dat>".
BLENDER_ICONS: dict[str, str] = {
    # Transformer
    "g": "ops:ops.transform.translate", "r": "ops:ops.transform.rotate", "s": "ops:ops.transform.resize",
    "shift+d": "svg:duplicate", "alt+d": "svg:linked", "ctrl+a": "svg:checkmark",
    "alt+g": "svg:con_loclimit", "alt+r": "svg:con_rotlimit", "alt+s": "svg:con_sizelimit",
    # Sélection
    "tab": "svg:editmode_hlt", "digit1": "svg:vertexsel", "digit2": "svg:edgesel", "digit3": "svg:facesel",
    "a": "svg:select_set", "alt+a": "svg:select_subtract", "ctrl+i": "svg:select_difference",
    "ctrl+l": "svg:linked", "b": "ops:ops.generic.select_box", "ctrl+kpplus": "svg:select_extend",
    "ctrl+kpminus": "svg:remove", "c": "ops:ops.generic.select_circle",
    # Modéliser
    "e": "ops:ops.mesh.extrude_region_move", "i": "ops:ops.mesh.inset", "ctrl+b": "ops:ops.mesh.bevel",
    "ctrl+r": "ops:ops.mesh.loopcut_slide", "k": "ops:ops.mesh.knife_tool", "f": "svg:facesel",
    "m": "svg:automerge_on", "f3:Subdivide": "svg:mod_subsurf",
    # Édition avancée
    "ctrl+e": "svg:edgesel", "ctrl+f": "svg:facesel", "ctrl+v": "svg:vertexsel",
    "g g": "ops:ops.transform.edge_slide", "shift+alt+s": "ops:ops.transform.tosphere",
    "alt+e": "ops:ops.mesh.extrude_faces_move", "ctrl+shift+b": "svg:vertex_crease",
    "shift+ctrl+b": "svg:vertex_crease",
    # Maillage
    "f3:Shade Smooth": "svg:mod_smooth", "f3:Shade Flat": "svg:mesh_icosphere", "shift+n": "svg:normals_face",
    "alt+n": "svg:normals_vertex_face", "f3:Merge by Distance": "svg:automerge_on", "ctrl+t": "svg:mod_triangulate",
    "alt+j": "svg:mesh_plane", "f3:Symmetrize": "svg:mod_mirror", "p": "svg:mod_explode",
    "f3:Shade Auto Smooth": "svg:normals_vertex",
    # Objets
    "shift+a": "svg:add", "x enter": "svg:trash", "x": "svg:trash", "h": "svg:hide_on", "alt+h": "svg:hide_off",
    "ctrl+j": "svg:group", "ctrl+p": "svg:con_childof", "alt+p": "svg:unlinked", "shift+s": "svg:pivot_cursor",
    # Vues
    "kp1": "svg:axis_front", "ctrl+kp1": "svg:axis_front", "kp3": "svg:axis_side", "ctrl+kp3": "svg:axis_side",
    "kp7": "svg:axis_top", "ctrl+kp7": "svg:axis_top", "kp5": "svg:view_perspective", "kpdot": "svg:zoom_selected",
    "home": "svg:zoom_all", "kp0": "svg:view_camera", "kp9": "svg:file_refresh",
    # Affichage
    "z": "svg:shading_solid", "shift+z": "svg:shading_wire", "alt+z": "svg:xray", "shift+alt+z": "svg:overlay",
    "kpslash": "svg:view_locked", "alt+b": "svg:clipuv_hlt", "ctrl+alt+space": "svg:fullscreen_enter",
    "ctrl+space": "svg:fullscreen_enter", "n": "svg:menu_panel", "t": "svg:tool_settings",
    # Précision
    "shift+tab": "svg:snap_on", "shift+ctrl+tab": "svg:snap_vertex", "ctrl+shift+tab": "svg:snap_vertex",
    ",": "svg:orientation_global", ".": "svg:pivot_median", "o": "svg:prop_on",
    "f3:Origin to Geometry": "svg:object_origin", "f3:Origin to 3D Cursor": "svg:object_origin",
    "f3:Cursor to Selected": "svg:pivot_cursor", "f3:Selection to Cursor": "svg:cursor",
    "shift+c": "svg:cursor",
    # Courbes
    "f3:Bezier": "svg:curve_bezcurve", "f3:Bezier Circle": "svg:curve_bezcircle", "alt+c": "svg:curve_ncircle",
    "v": "svg:handle_auto", "f3:Smooth": "svg:smoothcurve", "f3:Convert Mesh": "svg:outliner_data_mesh",
    # Découpe / booléens
    "f3:Bisect": "ops:ops.mesh.bisect", "f3:Knife Project": "ops:ops.mesh.knife_tool",
    "f3:Intersect (Boolean)": "svg:mod_boolean", "y": "svg:mod_edgesplit", "ctrl+x": "svg:mod_decim",
    # Topologie / modificateurs
    "f3:Grid Fill": "svg:mesh_grid", "f3:Bridge Edge Loops": "svg:mod_curve_to_tube", "f3:Solidify": "svg:mod_solidify",
    "f3:Poke Faces": "svg:mod_normaledit", "f3:Decimate Geometry": "svg:mod_decim",
    "f3:Smooth Vertices": "ops:ops.mesh.vertices_smooth",
    "ctrl+digit0": "svg:mod_subsurf", "ctrl+digit1": "svg:mod_subsurf", "ctrl+digit2": "svg:mod_subsurf",
    "ctrl+digit3": "svg:mod_subsurf", "ctrl+digit4": "svg:mod_subsurf", "ctrl+digit5": "svg:mod_subsurf",
    # Divers
    "ctrl+z": "svg:loop_back", "ctrl+shift+z": "svg:loop_forwards", "f12": "svg:render_still",
    "ctrl+f12": "svg:render_animation", "ctrl+s": "svg:file_tick", "space": "svg:play",
}
# Même accord, sens différent selon le libellé (français) de l'entrée de menu.
BLENDER_ICONS_BY_LABEL: dict[tuple[str, str], str] = {
    ("alt+s", "Gonfler"): "ops:ops.transform.shrink_fatten",
    ("m", "Collection"): "svg:outliner_collection",
    ("v", "Déchirer"): "ops:ops.mesh.rip",
    ("x", "Menu suppr."): "svg:trash",
    ("e", "Extruder"): "ops:ops.mesh.extrude_region_move",
    ("p", "Séparer"): "svg:mod_explode",
}


def find_blender_icons_dir() -> Optional[str]:
    env = os.environ.get("SPACEMOUSE_BLENDER_ICONS")
    if env and os.path.isdir(env):
        return env
    for pat in BLENDER_ICON_GLOBS:
        hits = sorted(glob.glob(os.path.expanduser(pat)), reverse=True)
        if hits:
            return hits[0]
    return None


class BlenderIcons(IconProvider):
    app = "blender"
    INDEX_VERSION = 1
    ICONS = BLENDER_ICONS
    ICONS_BY_LABEL = BLENDER_ICONS_BY_LABEL
    DOWNLOAD_TIMEOUT = 10.0

    def __init__(self, icons_dir: Optional[str] = None, offline: bool = False) -> None:
        super().__init__()
        self._dir = icons_dir
        self.offline = offline
        self._download_failed: set[str] = set()

    @property
    def icons_dir(self) -> Optional[str]:
        if self._dir is None:
            self._dir = find_blender_icons_dir() or ""
        return self._dir or None

    @property
    def svg_dir(self) -> Path:
        return self.cache_dir / "svg"

    def available(self) -> bool:
        return True     # la table est embarquée ; les icônes SVG se téléchargent à la demande

    def _spec(self, text: str, label: str) -> Optional[str]:
        if label and (text, label) in self.ICONS_BY_LABEL:
            return self.ICONS_BY_LABEL[(text, label)]
        spec = self.ICONS.get(text)
        if spec is None and text.startswith("f3:"):
            # recherche F3 : insensible à la casse
            low = text.lower()
            for k, v in self.ICONS.items():
                if k.lower() == low:
                    return v
        if spec is None and text.lower() in self.ICONS:
            spec = self.ICONS[text.lower()]
        return spec

    def lookup(self, text: str, *, size: int = DEFAULT_SIZE, dark: bool = True,
               label: str = "") -> Optional[IconSource]:
        if not text:
            return None
        text = text.strip()
        spec = self._spec(text, label)
        if spec is None:
            return None
        kind, _, name = spec.partition(":")
        key = slugify(text if (text, label) not in self.ICONS_BY_LABEL else f"{text} {label}")
        if kind == "ops":
            d = self.icons_dir
            if not d:
                return None
            path = os.path.join(d, name + ".dat")
            if not os.path.isfile(path):
                return None
            return IconSource("vco", path, key, True, name)
        if kind == "svg":
            return IconSource("web-svg", name, key, True, f"icons_svg/{name}.svg")
        return None

    def _svg_bytes(self, name: str) -> Optional[bytes]:
        p = self.svg_dir / f"{name}.svg"
        if p.exists():
            return p.read_bytes()
        if self.offline or name in self._download_failed:
            return None
        url = BLENDER_SVG_URL.format(name=name)
        try:
            with urllib.request.urlopen(url, timeout=self.DOWNLOAD_TIMEOUT) as r:
                data = r.read()
            if b"<svg" not in data[:2000]:
                raise ValueError("réponse non SVG")
            _atomic_write(p, data)
            return data
        except Exception as ex:  # noqa: BLE001
            log.info("blender : téléchargement de %s impossible : %s", url, ex)
            self._download_failed.add(name)
            return None

    def render(self, src: IconSource, size: int, dark: bool) -> Optional[bytes]:
        if src.kind == "vco":
            with open(src.name, "rb") as f:
                return vco_to_png(f.read(), size)
        data = self._svg_bytes(src.name)
        if not data:
            return None
        if not dark:
            # les icônes de Blender sont blanches : version sombre pour fond clair
            data = re.sub(rb'fill="(#fff|#ffffff|white)"', b'fill="' + BLENDER_LIGHT_FILL.encode() + b'"', data, flags=re.I)
        return svg_to_png(data, size)


# ---------------------------------------------------------------------------
# Registre et API
# ---------------------------------------------------------------------------

_PROVIDER_CLASSES: dict[str, type[IconProvider]] = {
    "rhino": RhinoIcons, "bricscad": BricscadIcons, "blender": BlenderIcons,
}
_providers: dict[str, IconProvider] = {}
_providers_lock = threading.Lock()


def provider_for(app: str) -> Optional[IconProvider]:
    """Fournisseur d'icônes de l'application (None si inconnue, ex. "default")."""
    app = (app or "").lower()
    cls = _PROVIDER_CLASSES.get(app)
    if cls is None:
        return None
    with _providers_lock:
        p = _providers.get(app)
        if p is None:
            p = _providers[app] = cls()
        return p


def icon_for_command(app: str, command_text: str, *, size: int = DEFAULT_SIZE, dark: bool = True,
                     label: str = "") -> Optional[str]:
    """Chemin d'un PNG en cache pour ce texte de commande (voir command_text()), ou None."""
    p = provider_for(app)
    if p is None or not command_text:
        return None
    try:
        if not p.available():
            return None
        return p.icon_for_text(command_text, size=size, dark=dark, label=label)
    except Exception as ex:  # noqa: BLE001
        log.warning("%s : icône de %r impossible : %s", app, command_text, ex)
        return None


def icon_for(app: str, action: dict | Any, *, size: int = DEFAULT_SIZE, dark: bool = True) -> Optional[str]:
    """Chemin d'un PNG en cache pour cette entrée de menu (dict Action), ou None."""
    text = command_text(action)
    if not text:
        return None
    label = action.get("label", "") if isinstance(action, dict) else getattr(action, "label", "")
    return icon_for_command(app, text, size=size, dark=dark, label=label or "")


def warm_cache(app: str, actions: list, *, size: int = DEFAULT_SIZE, dark: bool = True) -> int:
    """Pré-calcule les icônes d'une liste d'actions ; renvoie le nombre trouvé."""
    return sum(1 for a in actions if icon_for(app, a, size=size, dark=dark))
