#!/usr/bin/env bash
# Prépare un préfixe Wine pour qu'un plugin 3Dconnexion (ex. Rhino 8) lise le
# SpaceMouse virtuel du daemon, et seulement lui.
# Usage : tools/wine-setup.sh "/chemin/vers/le/prefix"
set -euo pipefail
PREFIX="${1:?usage: $0 /chemin/vers/le/prefix-wine}"
export WINEPREFIX="$PREFIX" WINEDEBUG=-all
K='HKLM\System\CurrentControlSet\Services\WineBus'

# Pas de doublon evdev : winebus ne passe que par hidraw
wine reg add "$K" /v DisableInput /t REG_DWORD /d 1 /f
# Ignorer les vrais SpaceMouse (le daemon les lit) ...
for pid in C633 C62B C631 C632 C635 C638 C63A C652 C626 C628 C62E C62F; do
    wine reg add "$K\\Devices\\256F/$pid" /v Hidraw /t REG_DWORD /d 0 /f
done
# ... et exposer uniquement le SpaceMouse virtuel (boutons non capturés + axes)
wine reg add "$K\\Devices\\256F/C6FF" /v Hidraw /t REG_DWORD /d 1 /f

wineserver -k 2>/dev/null || true
echo "OK. Relancez l'application Windows : elle verra « 3Dconnexion SpaceMouse » (virtuel)."
