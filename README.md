# spacemouse-linux

An open-source driver and settings app for 3Dconnexion SpaceMouse devices on Linux,
aiming at what 3DxWare offers on Windows and macOS: per-application profiles,
button mapping, macros, radial menus with the applications' own tool icons, and a
graphical settings app that shows your actual device.

![SpaceMouse Enterprise in the settings app](docs/images/schematic_enterprise.png)

> **Not affiliated with 3Dconnexion.** SpaceMouse and 3Dconnexion are trademarks of
> 3Dconnexion. This is an independent, community project.

*Version française plus bas.*

## Features

- **Per-application profiles**, switched automatically with the focused window
  (GNOME Wayland via a small Shell extension, X11 via xdotool).
- **Button actions**: keyboard shortcuts, macros, typed text, shell commands, driver
  functions, radial menus. Key injection follows your real keyboard layout (AZERTY, QWERTY…).
- **Radial menus**: 2 to 12 tools each, drawn under the mouse pointer, with the tool icons
  extracted from Rhino, BricsCAD and Blender themselves. Ready-made CAD menus for each app.
- **Four motion modes per profile**:
  - *3D native*: 6-axis motion to the application (Rhino, Blender, FreeCAD…).
  - *2D pan*: drift-free middle-button drag through an absolute virtual pointer, plus
    Ctrl+wheel zoom. Best for canvases (Scribus, GIMP, Inkscape).
  - *2D scroll*: smooth high-resolution wheel scrolling and zoom (browsers, documents).
  - *Mouse orbit*: emulates orbit, pan and zoom for 3D apps without SpaceMouse support
    (BricsCAD on Linux).
- **Multiple devices**: the model is detected automatically, and each model keeps its own
  settings file, so switching devices loses nothing.
- **Settings app** (GTK4/libadwaita) with a faithful drawing of the connected device.

## Supported hardware

| Model | Connection | Status |
|---|---|---|
| SpaceMouse Enterprise | USB | Full support |
| SpaceMouse Pro / Pro Wireless | USB, Bluetooth, Universal Receiver | Full support |
| SpaceMouse Compact, SpaceNavigator, SpaceMouse Wireless | USB, receiver | Supported |

The Enterprise LCD is not driven yet; its protocol is documented in
[docs/lcd-protocol.md](docs/lcd-protocol.md).

## How applications get the motion

| Application | Path |
|---|---|
| Blender, FreeCAD, OpenSCAD (libspnav) | Built-in spacenavd-compatible socket server |
| Rhino 8 under Wine | The Windows plugin reads a virtual HID SpaceMouse through Wine's Raw Input. Run `tools/wine-setup.sh <prefix>` once. See [docs/rhino-wine.md](docs/rhino-wine.md). |
| Legacy X11 apps (Magellan protocol) | Built-in X11 Magellan server |
| BricsCAD on Linux | No native 3D mouse support: use the *mouse orbit* mode |
| Everything else | *2D scroll* or *2D pan* modes |

## Installation

Tested on Linux Mint 22 with GNOME 46 on Wayland. Requires Python 3.12 and systemd.

```bash
git clone https://github.com/Gmart3d/spacemouse-linux.git
cd spacemouse-linux
./install.sh
```

The script installs the dependencies, the udev rule, the `uhid` module, the user service
and the settings launcher, then enables the GNOME extension. Under Wayland, log out and
back in once so the extension loads. Uninstall with `./install.sh --uninstall`.

Daemon log: `journalctl --user -u spacemouse -f`. Settings live in `~/.config/spacemouse/`.

## Architecture

| Path | Role |
|---|---|
| `daemon/main.py` | Daemon: device, profiles, motion modes, buttons, radial menus |
| `daemon/device.py`, `models.py`, `keymap.py` | HID reading, model registry, button codes |
| `daemon/spnav_server.py` | spacenavd-compatible protocol (v0/v1), with tests |
| `daemon/x11magellan.py` | X11 Magellan protocol server |
| `daemon/vhid.py` | Virtual HID SpaceMouse (uhid) for Wine applications |
| `daemon/scrollemu.py` | 2D scroll, 2D pan and orbit emulation |
| `daemon/icons*.py` | Tool icon extraction (.NET resources, Qt rcc, Blender SVG) |
| `gui/` | Settings app |
| `gnome-extension/` | Focused window and pointer position over D-Bus |

Run the tests with `python3 -m unittest discover -s tests`.

## Credits

- [spacenavd](https://github.com/FreeSpacenav/spacenavd) and
  [libspnav](https://github.com/FreeSpacenav/libspnav): protocol references for the
  socket and X11 servers.
- [SpaceLCD](https://github.com/TheHoodedFoot/SpaceLCD): the Enterprise LCD protocol.
- [openantz wiki](https://github.com/openantz/antz/wiki/3D-Mouse): HID report details.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).

---

## Français

Driver et application de réglages open source pour les SpaceMouse de 3Dconnexion sous
Linux. L'objectif est l'équivalent de 3DxWare : profils par application, boutons, macros,
menus radiaux avec les icônes des logiciels, et une interface qui dessine votre modèle.

- **Rhino 8 sous Wine** : le plugin Windows lit un SpaceMouse virtuel. Lancez une fois
  `tools/wine-setup.sh <préfixe>`.
- **Blender, FreeCAD** : serveur compatible spacenavd intégré.
- **BricsCAD** : pas de support 3D natif sous Linux, utilisez le mode *Orbite souris*.
- **Scribus, GIMP, Inkscape** : mode *Panoramique 2D*, sans dérive du curseur.
- Plusieurs modèles : détection automatique, un fichier de réglages par modèle.

Installation : `./install.sh`, puis déconnexion et reconnexion de la session GNOME.
