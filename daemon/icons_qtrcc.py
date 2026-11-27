"""Lecteur des ressources Qt (rcc) compilées dans un binaire ELF.

Les plugins de ressources Qt embarquent trois tableaux statiques par fichier .qrc :
qt_resource_struct (arbre), qt_resource_name (noms UTF-16BE) et qt_resource_data
(données). On les localise via la table de symboles ELF (.symtab, symboles locaux
`_ZL18qt_resource_struct` etc.) puis on parcourt l'arbre :

  nœud (version 1 : 14 octets, version 2 : 22 octets, big-endian)
    u32 name_offset  u16 flags
    répertoire (flags & 2) : u32 child_count  u32 first_child
    fichier                 : u32 country/lang  u32 data_offset
    version 2               : u64 last_modified
  nom : u16 longueur  u32 hash  UTF-16BE[longueur]
  donnée : u32 longueur  octets ; flags & 1 = zlib (préfixé d'un u32 taille
  décompressée), flags & 4 = zstd.

La version n'est pas stockée dans le binaire (elle est passée à
qRegisterResourceData) : on la déduit de la taille du tableau struct et de la
cohérence de l'arbre.
"""
from __future__ import annotations

import struct
import subprocess
import zlib
from dataclasses import dataclass


@dataclass
class QtResource:
    path: str
    flags: int
    data_off: int       # offset absolu (fichier) du u32 longueur
    length: int


def _elf_sections(d: bytes) -> list[dict]:
    if d[:4] != b"\x7fELF" or d[4] != 2:
        raise ValueError("pas un ELF 64 bits")
    shoff = struct.unpack_from("<Q", d, 0x28)[0]
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", d, 0x3A)
    secs = []
    for i in range(shnum):
        name, typ, _flags, addr, off, size, link, _info, _align, entsize = \
            struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shentsize)
        secs.append(dict(name=name, type=typ, addr=addr, off=off, size=size, link=link, entsize=entsize))
    strs = secs[shstrndx]
    for s in secs:
        o = strs["off"] + s["name"]
        s["sname"] = d[o:d.index(b"\0", o)].decode("ascii", "replace")
    return secs


def _addr_to_off(secs: list[dict], addr: int) -> int:
    for s in secs:
        if s["type"] != 8 and s["size"] and s["addr"] <= addr < s["addr"] + s["size"]:
            return addr - s["addr"] + s["off"]
    raise ValueError(f"adresse hors sections : {addr:#x}")


def _symbols(d: bytes, secs: list[dict], needle: str) -> dict[str, list[tuple[int, int]]]:
    out: dict[str, list[tuple[int, int]]] = {}
    for st in secs:
        if st["type"] not in (2, 11):       # SYMTAB, DYNSYM
            continue
        strtab = secs[st["link"]]
        for i in range(st["size"] // 24):
            nm, _info, _other, _shndx, value, size = struct.unpack_from("<IBBHQQ", d, st["off"] + i * 24)
            o = strtab["off"] + nm
            name = d[o:d.index(b"\0", o)].decode("ascii", "replace")
            if needle in name and size:
                out.setdefault(name, []).append((value, size))
    return out


class QtRccFile:
    """Ensemble des ressources Qt d'un binaire ELF : {chemin: QtResource}."""

    def __init__(self, path: str):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        self.resources: dict[str, QtResource] = {}
        self._parse()

    def _parse(self) -> None:
        d = self.data
        secs = _elf_sections(d)
        syms = _symbols(d, secs, "qt_resource_")
        structs = sorted(a for n, v in syms.items() if n.endswith("qt_resource_struct") for a in v)
        names = sorted(a for n, v in syms.items() if n.endswith("qt_resource_name") for a in v)
        datas = sorted(a for n, v in syms.items() if n.endswith("qt_resource_data") for a in v)
        if not (structs and len(structs) == len(names) == len(datas)):
            raise ValueError(f"symboles qt_resource_* incohérents ({len(structs)}/{len(names)}/{len(datas)})")
        for (sa, ssz), (na, _nsz), (da, _dsz) in zip(structs, names, datas):
            so, no, do = _addr_to_off(secs, sa), _addr_to_off(secs, na), _addr_to_off(secs, da)
            self._walk_tree(so, ssz, no, do)

    def _name(self, no: int, off: int) -> str:
        ln = struct.unpack_from(">H", self.data, no + off)[0]
        p = no + off + 6
        return self.data[p:p + ln * 2].decode("utf-16-be", "replace")

    def _walk_tree(self, so: int, ssz: int, no: int, do: int) -> None:
        d = self.data
        # version 2 (22 octets) si la taille tombe juste et que l'arbre est cohérent, sinon 14
        candidates = [22, 14] if ssz % 22 == 0 else [14]
        for nsz in candidates:
            nnodes = ssz // nsz
            try:
                found = self._walk(so, nsz, nnodes, no, do)
            except (ValueError, struct.error, UnicodeDecodeError):
                continue
            if found:
                self.resources.update(found)
                return
        raise ValueError("arbre rcc illisible")

    def _walk(self, so: int, nsz: int, nnodes: int, no: int, do: int) -> dict[str, QtResource]:
        d = self.data
        out: dict[str, QtResource] = {}

        def node(i: int) -> tuple[int, int, int, int]:
            if i >= nnodes:
                raise ValueError("index de nœud hors table")
            p = so + i * nsz
            name_off, flags, a, b = struct.unpack_from(">IHII", d, p)
            return name_off, flags, a, b

        stack = [(0, "")]
        while stack:
            i, prefix = stack.pop()
            name_off, flags, a, b = node(i)
            name = self._name(no, name_off) if i else ""
            path = f"{prefix}/{name}" if i else ""
            if flags & 2:               # répertoire : a = nb enfants, b = premier enfant
                if a > nnodes:
                    raise ValueError("répertoire incohérent")
                for c in range(b, b + a):
                    stack.append((c, path))
            else:                       # fichier : a = pays/langue, b = offset données
                p = do + b
                ln = struct.unpack_from(">I", d, p)[0]
                if p + 4 + ln > len(d):
                    raise ValueError("donnée hors fichier")
                out[path] = QtResource(path, flags, p, ln)
        return out

    def read(self, path: str) -> bytes | None:
        r = self.resources.get(path)
        if r is None:
            return None
        raw = self.data[r.data_off + 4:r.data_off + 4 + r.length]
        if r.flags & 1:             # zlib : u32 BE taille décompressée + flux zlib
            return zlib.decompress(raw[4:])
        if r.flags & 4:             # zstd
            try:
                import zstandard  # type: ignore
                return zstandard.ZstdDecompressor().decompress(raw)
            except ImportError:
                return subprocess.run(["zstd", "-d", "-q", "-c"], input=raw,
                                      capture_output=True, check=True).stdout
        return raw
