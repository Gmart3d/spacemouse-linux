#!/usr/bin/env python3
"""Rapport de couverture des icônes : pour chaque entrée de chaque menu radial de
daemon/default_menus.MENUS, indique si une icône a été trouvée et sa source, puis
donne les pourcentages de couverture par application.

Usage : python3 tools/icon_report.py [--size 64] [--light] [--no-render] [--offline]
                                     [--app rhino|bricscad|blender] [--verbose]
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from daemon import icons  # noqa: E402
from daemon.default_menus import MENUS  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--size", type=int, default=icons.DEFAULT_SIZE, help="taille du PNG (défaut 64)")
    ap.add_argument("--light", action="store_true", help="variante claire (défaut : sombre)")
    ap.add_argument("--no-render", action="store_true", help="ne pas rastériser, seulement chercher")
    ap.add_argument("--offline", action="store_true", help="Blender : pas de téléchargement des SVG")
    ap.add_argument("--app", action="append", help="limiter à une application (répétable)")
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    dark = not args.light

    apps = args.app or [a for a in MENUS if a != "default"]
    totals: dict[str, list[int]] = {}
    missing: list[tuple[str, str, str, str]] = []
    partial: list[tuple[str, str, str, str]] = []
    t_start = time.monotonic()
    for app in apps:
        menus = MENUS.get(app, {})
        prov = icons.provider_for(app)
        if prov is not None and app == "blender" and args.offline:
            prov.offline = True
        print(f"\n=== {app} ===")
        if prov is None:
            print("  (pas de fournisseur d'icônes)")
        else:
            t0 = time.monotonic()
            ok = prov.available()
            print(f"  fournisseur {type(prov).__name__} : {'disponible' if ok else 'INDISPONIBLE'}"
                  f" (index en {time.monotonic() - t0:.1f} s)")
        found = total = 0
        for mid, menu in menus.items():
            print(f"  -- {menu['title']} ({mid})")
            for it in menu["items"]:
                total += 1
                text = icons.command_text(it) or ""
                label = it.get("label", "")
                src = None
                path = None
                if prov is not None and text:
                    try:
                        src = prov.lookup(text, size=args.size, dark=dark, label=label)
                    except Exception as ex:  # noqa: BLE001
                        print(f"     !! {label}: erreur de recherche {ex}")
                    if src is not None and not args.no_render:
                        try:
                            path = prov.icon_for_text(text, size=args.size, dark=dark, label=label)
                        except Exception as ex:  # noqa: BLE001
                            print(f"     !! {label}: erreur de rendu {ex}")
                status = "OK " if (src and (args.no_render or path)) else "-- "
                if src and not src.exact:
                    status = "~  "
                if src and not args.no_render and not path:
                    status = "!! "
                if src and (args.no_render or path):
                    found += 1
                    if not src.exact:
                        partial.append((app, mid, label, src.source))
                else:
                    missing.append((app, mid, label, text + (f" → {src.source} (rendu impossible)" if src else "")))
                where = src.source if src else "aucune icône"
                if path and args.verbose:
                    where += f" -> {path}"
                print(f"     {status}{label:16s} {text:34s} {where}")
        totals[app] = [found, total]

    print("\n=== Couverture ===")
    gf = gt = 0
    for app, (f, t) in totals.items():
        gf += f
        gt += t
        print(f"  {app:10s} {f:3d}/{t:<3d} {100.0 * f / t if t else 0:5.1f} %")
    print(f"  {'total':10s} {gf:3d}/{gt:<3d} {100.0 * gf / gt if gt else 0:5.1f} %"
          f"   ({time.monotonic() - t_start:.1f} s)")
    if partial:
        print(f"\n=== Correspondances partielles ({len(partial)}) ===")
        for app, mid, label, src in partial:
            print(f"  {app}/{mid}: {label} → {src}")
    if missing:
        print(f"\n=== Sans icône ({len(missing)}) ===")
        for app, mid, label, text in missing:
            print(f"  {app}/{mid}: {label} ({text})")
    print(f"\nCache : {icons.CACHE_ROOT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
