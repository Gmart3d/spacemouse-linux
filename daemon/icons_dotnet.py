"""Lecteur minimal de métadonnées .NET (ECMA-335) : ressources embarquées d'un assembly.

Utilisé pour extraire les icônes SVG embarquées dans Rhino.UI.dll sans toucher au
prefix Wine. Chaîne : en-tête PE → répertoire CLI (data directory 14) → racine des
métadonnées → flux #~ (tables) et #Strings → table ManifestResource (0x28) → blobs
[longueur u32 LE][octets] à l'adresse Resources RVA + Offset.
"""
from __future__ import annotations

import struct
from typing import Iterator

# Tables ECMA-335 II.22 : (nom, colonnes). Types de colonne :
#   int:N       entier de N octets
#   S / G / B   index dans #Strings / #GUID / #Blob (taille selon HeapSizes)
#   idx:T       index simple vers la table T
#   c:NAME      index codé (voir _CODED)
_TABLES: dict[int, tuple[str, list[str]]] = {
    0x00: ("Module", ["int:2", "S", "G", "G", "G"]),
    0x01: ("TypeRef", ["c:ResolutionScope", "S", "S"]),
    0x02: ("TypeDef", ["int:4", "S", "S", "c:TypeDefOrRef", "idx:4", "idx:6"]),
    0x03: ("FieldPtr", ["idx:4"]),
    0x04: ("Field", ["int:2", "S", "B"]),
    0x05: ("MethodPtr", ["idx:6"]),
    0x06: ("MethodDef", ["int:4", "int:2", "int:2", "S", "B", "idx:8"]),
    0x07: ("ParamPtr", ["idx:8"]),
    0x08: ("Param", ["int:2", "int:2", "S"]),
    0x09: ("InterfaceImpl", ["idx:2", "c:TypeDefOrRef"]),
    0x0A: ("MemberRef", ["c:MemberRefParent", "S", "B"]),
    0x0B: ("Constant", ["int:1", "int:1", "c:HasConstant", "B"]),
    0x0C: ("CustomAttribute", ["c:HasCustomAttribute", "c:CustomAttributeType", "B"]),
    0x0D: ("FieldMarshal", ["c:HasFieldMarshal", "B"]),
    0x0E: ("DeclSecurity", ["int:2", "c:HasDeclSecurity", "B"]),
    0x0F: ("ClassLayout", ["int:2", "int:4", "idx:2"]),
    0x10: ("FieldLayout", ["int:4", "idx:4"]),
    0x11: ("StandAloneSig", ["B"]),
    0x12: ("EventMap", ["idx:2", "idx:20"]),
    0x13: ("EventPtr", ["idx:20"]),
    0x14: ("Event", ["int:2", "S", "c:TypeDefOrRef"]),
    0x15: ("PropertyMap", ["idx:2", "idx:23"]),
    0x16: ("PropertyPtr", ["idx:23"]),
    0x17: ("Property", ["int:2", "S", "B"]),
    0x18: ("MethodSemantics", ["int:2", "idx:6", "c:HasSemantics"]),
    0x19: ("MethodImpl", ["idx:2", "c:MethodDefOrRef", "c:MethodDefOrRef"]),
    0x1A: ("ModuleRef", ["S"]),
    0x1B: ("TypeSpec", ["B"]),
    0x1C: ("ImplMap", ["int:2", "c:MemberForwarded", "S", "idx:26"]),
    0x1D: ("FieldRVA", ["int:4", "idx:4"]),
    0x1E: ("EncLog", ["int:4", "int:4"]),
    0x1F: ("EncMap", ["int:4"]),
    0x20: ("Assembly", ["int:4", "int:2", "int:2", "int:2", "int:2", "int:4", "B", "S", "S"]),
    0x21: ("AssemblyProcessor", ["int:4"]),
    0x22: ("AssemblyOS", ["int:4", "int:4", "int:4"]),
    0x23: ("AssemblyRef", ["int:2", "int:2", "int:2", "int:2", "int:4", "B", "S", "S", "B"]),
    0x24: ("AssemblyRefProcessor", ["int:4", "idx:35"]),
    0x25: ("AssemblyRefOS", ["int:4", "int:4", "int:4", "idx:35"]),
    0x26: ("File", ["int:4", "S", "B"]),
    0x27: ("ExportedType", ["int:4", "int:4", "S", "S", "c:Implementation"]),
    0x28: ("ManifestResource", ["int:4", "int:4", "S", "c:Implementation"]),
    0x29: ("NestedClass", ["idx:2", "idx:2"]),
    0x2A: ("GenericParam", ["int:2", "int:2", "c:TypeOrMethodDef", "S"]),
    0x2B: ("MethodSpec", ["c:MethodDefOrRef", "B"]),
    0x2C: ("GenericParamConstraint", ["idx:42", "c:TypeDefOrRef"]),
}

# Index codés : (nb bits d'étiquette, tables référencées ; None = étiquette inutilisée)
_CODED: dict[str, tuple[int, list[int | None]]] = {
    "TypeDefOrRef": (2, [0x02, 0x01, 0x1B]),
    "HasConstant": (2, [0x04, 0x08, 0x17]),
    "HasCustomAttribute": (5, [0x06, 0x04, 0x01, 0x02, 0x08, 0x09, 0x0A, 0x00, 0x0E, 0x17, 0x14,
                               0x11, 0x1A, 0x1B, 0x20, 0x23, 0x26, 0x27, 0x28, 0x2A, 0x2C, 0x2B]),
    "HasFieldMarshal": (1, [0x04, 0x08]),
    "HasDeclSecurity": (2, [0x02, 0x06, 0x20]),
    "MemberRefParent": (3, [0x02, 0x01, 0x1A, 0x06, 0x1B]),
    "HasSemantics": (1, [0x14, 0x17]),
    "MethodDefOrRef": (1, [0x06, 0x0A]),
    "MemberForwarded": (1, [0x04, 0x06]),
    "Implementation": (2, [0x26, 0x23, 0x27]),
    "CustomAttributeType": (3, [None, None, 0x06, 0x0A]),
    "ResolutionScope": (2, [0x00, 0x1A, 0x23, 0x01]),
    "TypeOrMethodDef": (1, [0x02, 0x06]),
}

MANIFEST_RESOURCE = 0x28


class DotNetAssembly:
    """Accès aux ressources embarquées (ManifestResource) d'un assembly .NET."""

    def __init__(self, data: bytes):
        self.data = data
        self._sections: list[tuple[int, int, int, int]] = []
        self._parse_pe()
        self._parse_metadata()

    @classmethod
    def from_file(cls, path: str) -> "DotNetAssembly":
        with open(path, "rb") as f:
            return cls(f.read())

    # -- PE ----------------------------------------------------------------
    def _rva(self, rva: int) -> int:
        for va, vsz, rptr, rsz in self._sections:
            if va <= rva < va + max(vsz, rsz):
                return rva - va + rptr
        raise ValueError(f"RVA hors sections : {rva:#x}")

    def _parse_pe(self) -> None:
        d = self.data
        if d[:2] != b"MZ":
            raise ValueError("pas un fichier PE (MZ)")
        pe = struct.unpack_from("<I", d, 0x3C)[0]
        if d[pe:pe + 4] != b"PE\0\0":
            raise ValueError("signature PE absente")
        nsec = struct.unpack_from("<H", d, pe + 6)[0]
        optsz = struct.unpack_from("<H", d, pe + 20)[0]
        opt = pe + 24
        magic = struct.unpack_from("<H", d, opt)[0]
        if magic == 0x10B:      # PE32
            dd = opt + 96
        elif magic == 0x20B:    # PE32+
            dd = opt + 112
        else:
            raise ValueError(f"en-tête optionnel inconnu {magic:#x}")
        so = opt + optsz
        for i in range(nsec):
            _name, vsz, va, rsz, rptr = struct.unpack_from("<8sIIII", d, so + i * 40)
            self._sections.append((va, vsz, rptr, rsz))
        cli_rva, cli_sz = struct.unpack_from("<II", d, dd + 14 * 8)
        if not cli_rva:
            raise ValueError("pas de répertoire CLI : assembly non .NET")
        cli = self._rva(cli_rva)
        (_cb, _maj, _min, md_rva, _md_sz, _flags, _tok,
         res_rva, res_sz) = struct.unpack_from("<IHHIIIIII", d, cli)
        self._md = self._rva(md_rva)
        self._res_off = self._rva(res_rva) if res_rva else 0
        self._res_size = res_sz

    # -- Métadonnées ---------------------------------------------------------
    def _parse_metadata(self) -> None:
        d, md = self.data, self._md
        if struct.unpack_from("<I", d, md)[0] != 0x424A5342:
            raise ValueError("signature de métadonnées BSJB absente")
        vlen = struct.unpack_from("<I", d, md + 12)[0]
        p = md + 16 + vlen
        _flags, nstreams = struct.unpack_from("<HH", d, p)
        p += 4
        self.streams: dict[str, tuple[int, int]] = {}
        for _ in range(nstreams):
            off, sz = struct.unpack_from("<II", d, p)
            p += 8
            e = d.index(b"\0", p)
            name = d[p:e].decode("ascii", "replace")
            p = (e + 1 + 3) & ~3
            self.streams[name] = (md + off, sz)
        tbl = self.streams.get("#~") or self.streams.get("#-")
        if not tbl:
            raise ValueError("flux de tables #~ absent")
        self._strings = self.streams["#Strings"]
        self._parse_tables(tbl[0])

    def _parse_tables(self, base: int) -> None:
        d = self.data
        heap_sizes = d[base + 6]
        valid, _sorted = struct.unpack_from("<QQ", d, base + 8)
        p = base + 24
        rows: dict[int, int] = {}
        for t in range(64):
            if valid >> t & 1:
                rows[t] = struct.unpack_from("<I", d, p)[0]
                p += 4
        self.rows = rows
        s_sz = 4 if heap_sizes & 1 else 2
        g_sz = 4 if heap_sizes & 2 else 2
        b_sz = 4 if heap_sizes & 4 else 2

        def col_size(col: str) -> int:
            kind, _, arg = col.partition(":")
            if kind == "int":
                return int(arg)
            if kind == "S":
                return s_sz
            if kind == "G":
                return g_sz
            if kind == "B":
                return b_sz
            if kind == "idx":
                return 4 if rows.get(int(arg), 0) >= 1 << 16 else 2
            if kind == "c":
                bits, tables = _CODED[arg]
                mx = max((rows.get(t, 0) for t in tables if t is not None), default=0)
                return 4 if mx >= 1 << (16 - bits) else 2
            raise ValueError(col)

        self._table_off: dict[int, tuple[int, list[int]]] = {}
        for t in sorted(rows):
            if t not in _TABLES:
                # Table inconnue (PDB portable…) : on ne peut plus calculer les décalages
                # suivants ; ManifestResource (0x28) doit déjà avoir été vue.
                if t < MANIFEST_RESOURCE:
                    raise ValueError(f"table inconnue {t:#x} avant ManifestResource")
                break
            sizes = [col_size(c) for c in _TABLES[t][1]]
            self._table_off[t] = (p, sizes)
            p += sum(sizes) * rows[t]

    def string(self, idx: int) -> str:
        off, sz = self._strings
        d = self.data
        e = d.index(b"\0", off + idx, off + sz)
        return d[off + idx:e].decode("utf-8", "replace")

    def _read_col(self, p: int, size: int) -> int:
        return struct.unpack_from("<I" if size == 4 else "<H", self.data, p)[0]

    # -- Ressources -----------------------------------------------------------
    def manifest_resources(self) -> Iterator[tuple[str, int, int, int]]:
        """Itère (nom, offset, flags, implementation) pour chaque ManifestResource."""
        if MANIFEST_RESOURCE not in self._table_off:
            return
        p, sizes = self._table_off[MANIFEST_RESOURCE]
        rowsz = sum(sizes)
        for _ in range(self.rows[MANIFEST_RESOURCE]):
            off = self._read_col(p, 4)
            flags = self._read_col(p + 4, 4)
            name = self.string(self._read_col(p + 8, sizes[2]))
            impl = self._read_col(p + 8 + sizes[2], sizes[3])
            yield name, off, flags, impl
            p += rowsz

    def resource_offsets(self) -> dict[str, tuple[int, int]]:
        """{nom: (offset fichier des données, longueur)} pour les ressources internes."""
        out: dict[str, tuple[int, int]] = {}
        if not self._res_off:
            return out
        d = self.data
        for name, off, _flags, impl in self.manifest_resources():
            if impl != 0:           # ressource dans un autre fichier/assembly
                continue
            p = self._res_off + off
            if p + 4 > len(d):
                continue
            ln = struct.unpack_from("<I", d, p)[0]
            if p + 4 + ln > len(d):
                continue
            out[name] = (p + 4, ln)
        return out

    def resource(self, name: str) -> bytes | None:
        r = self.resource_offsets().get(name)
        if r is None:
            return None
        return self.data[r[0]:r[0] + r[1]]
