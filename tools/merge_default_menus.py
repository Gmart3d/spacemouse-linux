#!/usr/bin/env python3
"""Ajoute aux profils existants les menus radiaux par défaut qui leur manquent, ou les remet à jour.

Usage : tools/merge_default_menus.py [--refresh] [chemin/config.json]
        (défaut : ~/.config/spacemouse/config.json)

Sans option : un menu déjà présent (même identifiant) n'est jamais remplacé ; un bouton
déjà assigné n'est jamais modifié ; un menu ajouté n'est affecté à son bouton par
défaut que si ce bouton est libre.

--refresh : pour les profils intégrés (default, rhino, bricscad, blender), remplace
chaque menu d'identifiant par défaut par son contenu courant, supprime les menus des
anciens identifiants par défaut (et leurs boutons), puis affecte les boutons par défaut
en n'écrasant que des boutons libres ou pointant vers un menu radial — jamais une
touche ou macro choisie par l'utilisateur. Les menus propres à l'utilisateur sont conservés.

Le fichier n'est réécrit que si quelque chose a changé.
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from daemon.profiles import Config, CONFIG_PATH, refresh_default_menus  # noqa: E402
from daemon.default_menus import MENUS  # noqa: E402


def _merge(cfg: Config, path: str) -> bool:
    report = cfg.merge_report          # Config.load applique la fusion en mémoire
    if not report:
        print(f"{path} : tous les menus par défaut sont déjà présents, rien à faire")
        return False
    for pid, r in report.items():
        p = cfg.get(pid)
        print(f"  profil {pid} ({p.name}) :")
        for mid in r["menus"]:
            btn = next((b for b, m in r["buttons"].items() if m == mid), None)
            where = f"bouton {btn}" if btn else "aucun bouton libre, menu ajouté sans affectation"
            print(f"    + menu {mid:18s} « {p.radial_menus[mid].title} »  → {where}")
    return True


def _refresh(cfg: Config, path: str) -> bool:
    report = refresh_default_menus(cfg)
    if not report:
        print(f"{path} : menus par défaut déjà à jour, rien à faire")
        return False
    for pid, r in report.items():
        p = cfg.get(pid)
        print(f"  profil {pid} ({p.name}) :")
        for mid in r["replaced"]:
            print(f"    = menu {mid:18s} « {p.radial_menus[mid].title} » remplacé par la version par défaut")
        for mid in r["added"]:
            print(f"    + menu {mid:18s} « {p.radial_menus[mid].title} » ajouté")
        for mid in r["removed"]:
            print(f"    - menu {mid:18s} supprimé (ancien menu par défaut)")
        for btn, mid in r["buttons"].items():
            print(f"    bouton {btn:>2} → menu {mid}")
        for btn, mid in r["unassigned"].items():
            print(f"    bouton {btn:>2} conservé (touche/macro de l'utilisateur) ; menu {mid} sans bouton")
        extra = [m for m in p.radial_menus if m not in MENUS[pid]]
        if extra:
            print(f"    menus de l'utilisateur conservés : {', '.join(extra)}")
    return True


def main() -> int:
    args = sys.argv[1:]
    refresh = "--refresh" in args
    args = [a for a in args if a != "--refresh"]
    path = args[0] if args else CONFIG_PATH
    if not os.path.exists(path):
        print(f"{path} : introuvable, rien à fusionner")
        return 1
    cfg = Config.load(path)
    changed = _refresh(cfg, path) if refresh else _merge(cfg, path)
    if changed:
        cfg.save(path)
        print(f"{path} : mis à jour")
    return 0


if __name__ == "__main__":
    sys.exit(main())
