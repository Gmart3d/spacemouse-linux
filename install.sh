#!/usr/bin/env bash
# Installation de spacemouse-linux pour l'utilisateur courant.
# Usage : ./install.sh            (installe)
#         ./install.sh --uninstall
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UID_NUM="$(id -u)"
EXT_UUID="spacemouse-focus@gmart3d.github.io"
OLD_EXT_UUID="spacemouse-focus@3dconnexion.local"   # ancien identifiant (avant 2026-11)

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

if [[ "${1:-}" == "--uninstall" ]]; then
    say "Arrêt et suppression du service utilisateur"
    systemctl --user disable --now spacemouse.service 2>/dev/null || true
    rm -f ~/.config/systemd/user/spacemouse.service ~/.local/share/applications/spacemouse-settings.desktop
    rm -rf ~/.local/share/gnome-shell/extensions/"$EXT_UUID" ~/.local/share/gnome-shell/extensions/"$OLD_EXT_UUID"
    systemctl --user daemon-reload
    say "Fichiers système (sudo)"
    sudo rm -f /etc/udev/rules.d/70-spacemouse.rules /etc/modules-load.d/uhid.conf \
               /etc/tmpfiles.d/spacemouse-tmpfiles.conf /run/spnav.sock
    sudo udevadm control --reload-rules
    echo "Désinstallé. Vos réglages restent dans ~/.config/spacemouse/."
    exit 0
fi

say "Dépendances (sudo apt)"
sudo apt install -y python3-evdev python3-usb python3-pyudev python3-xlib \
    python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-rsvg-2.0

say "Règle udev, module uhid et lien du socket spacenavd (sudo)"
sudo install -m 644 "$DIR/udev/70-spacemouse.rules" /etc/udev/rules.d/
sudo install -m 644 "$DIR/systemd/uhid.conf" /etc/modules-load.d/uhid.conf
sudo modprobe uhid
sed "s|@UID@|$UID_NUM|g" "$DIR/systemd/spacemouse-tmpfiles.conf" \
    | sudo tee /etc/tmpfiles.d/spacemouse-tmpfiles.conf >/dev/null
sudo systemd-tmpfiles --create /etc/tmpfiles.d/spacemouse-tmpfiles.conf
sudo udevadm control --reload-rules
sudo udevadm trigger

say "Service utilisateur (démarre avec la session)"
mkdir -p ~/.config/systemd/user
sed "s|@INSTALL_DIR@|$DIR|g" "$DIR/systemd/spacemouse.service" > ~/.config/systemd/user/spacemouse.service
systemctl --user daemon-reload
systemctl --user enable --now spacemouse.service

say "Lanceur de l'interface de réglages"
mkdir -p ~/.local/share/applications
sed "s|@INSTALL_DIR@|$DIR|g" "$DIR/gui/data/spacemouse-settings.desktop" \
    > ~/.local/share/applications/spacemouse-settings.desktop

if [[ "${XDG_CURRENT_DESKTOP:-}" == *GNOME* ]]; then
    say "Extension GNOME (application active + menus radiaux sous le curseur)"
    mkdir -p ~/.local/share/gnome-shell/extensions
    # Migration depuis l'ancien identifiant : ses fichiers sont supprimés, mais son
    # entrée dans enabled-extensions est laissée. La retirer désactiverait tout de
    # suite l'extension encore chargée ; sans fichiers, elle est ignorée à la reconnexion.
    rm -rf ~/.local/share/gnome-shell/extensions/"$OLD_EXT_UUID" ~/.local/share/gnome-shell/extensions/"$EXT_UUID"
    python3 - "$EXT_UUID" <<'PY'
import ast, subprocess, sys
new = sys.argv[1]
cur = subprocess.run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"],
                     capture_output=True, text=True).stdout.strip()
lst = list(ast.literal_eval(cur)) if cur.startswith("[") else []
if new not in lst:
    lst.append(new)
subprocess.run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", str(lst)], check=True)
PY
    cp -r "$DIR/gnome-extension/$EXT_UUID" ~/.local/share/gnome-shell/extensions/
    gnome-extensions enable "$EXT_UUID" 2>/dev/null \
        || echo "L'extension sera active après une déconnexion/reconnexion de la session."
fi

say "Terminé"
echo "Débranchez/rebranchez la SpaceMouse. Journal : journalctl --user -u spacemouse -f"
echo "Sous GNOME Wayland, reconnectez la session une fois pour activer l'extension."
