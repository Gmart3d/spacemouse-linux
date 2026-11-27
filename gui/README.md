# Réglages SpaceMouse — interface graphique

Application GTK4 / libadwaita (Python 3, PyGObject) qui reproduit le
fonctionnement de « 3Dconnexion Settings » (3DxWare 10) pour le driver open
source du SpaceMouse Enterprise. Interface en français, thème clair/sombre
suivi automatiquement.

## Lancer
```bash
python3 gui/spacemouse_settings.py
# ou, contre un fichier de configuration de test :
SPACEMOUSE_CONFIG=/tmp/config-test.json python3 gui/spacemouse_settings.py
```
Raccourci bureau : copier `gui/data/spacemouse-settings.desktop` dans
`~/.local/share/applications/` (le champ `Exec` contient le chemin absolu du projet).

## Ce que fait l'application
- **Barre latérale** : état du device (détection via `/sys/class/hidraw`, même
  logique que `daemon/device.enumerate_devices`), liste des profils
  d'application (Défaut, Rhino 8, Blender, BricsCAD + profils ajoutés avec « + »).
- **Réglages avancés** : vitesse générale, zone morte, vitesse et inversion par
  axe, échange Y/Z, axe dominant, verrous translation/rotation, LED, LCD, durée
  d'appui long, taille (`radial_size`, px) et opacité du fond (`radial_opacity`)
  du menu radial, délai entre caractères des macros (`macro_char_delay_ms`). Le
  commutateur « Utiliser les réglages globaux » bascule entre les réglages
  globaux (`device`) et une surcharge propre au profil (`profiles[].device`).
- **Boutons** : schéma vue de dessus du SpaceMouse Enterprise (cairo) avec un
  hotspot par bouton et le libellé de l'action assignée ; liste de tous les
  boutons ; éditeur d'action (raccourci clavier avec capture, macro pas à pas,
  texte, commande shell, menu radial, fonction du driver, aucune). Sélecteur
  « Mode boutons » : gérés par le driver ou laissés à l'application (Rhino,
  Blender ont leur propre plugin 3Dconnexion).
- **Menus radiaux** : menus du profil, aperçu circulaire à N secteurs (2 à 16,
  nouveau menu : 8 outils vides) cliquables ; nombre d'outils réglable (compteur,
  « Ajouter un outil » / « Supprimer »), clic droit sur un secteur pour insérer,
  vider ou supprimer ce secteur ; ajout / renommage / suppression des menus.
  L'aperçu reproduit le rendu du daemon (`daemon/radial.py`) : couleurs et opacité
  du fond (réglage `radial_opacity` effectif du profil), icône de l'outil, titre au centre.
- **Icônes d'outils** (`icon_loader.py`, via `daemon/icons.py`) : pour les profils
  Rhino 8, BricsCAD et Blender (identifiant du profil, sinon application détectée par
  `library_app_for`), l'icône propre à l'application est affichée dans l'aperçu radial,
  dans les cases LCD du schéma (touches 1 à 12 ; pictogramme « menu radial » pour les
  actions de type radial), dans la carte de détail, en préfixe des lignes de la
  bibliothèque et en en-tête de l'éditeur de macro. Les recherches s'exécutent dans un
  thread (`IconLoader`) et reviennent sur le thread GTK ; sans `daemon.icons`, l'interface
  fonctionne sans icônes.
- **Instance unique** : relancer `spacemouse_settings.py` (le daemon le fait sur le
  bouton MENU) n'ouvre pas de seconde fenêtre : l'instance existante recrée sa
  fenêtre (profil et onglet conservés) car, sous GNOME Wayland, `present()` sur une
  fenêtre déjà ouverte est bloqué par la prévention du vol de focus.
- **Enregistrement automatique** (300 ms après chaque modification) dans
  `~/.config/spacemouse/config.json` via `daemon/profiles.Config.save()` ; le
  daemon recharge le fichier de lui-même. Menu : réinitialiser / modifier /
  supprimer le profil, ouvrir le dossier de configuration, à propos.

## Fichiers
- `spacemouse_settings.py` : application, fenêtre, page Réglages, page Boutons, dialogue profil.
- `action_editor.py` : dialogue d'édition d'une action, éditeur de macro (étapes en
  français, ajout rapide Entrée / Échap / Tab / Espace / Attendre / Texte / Touche) et
  capture clavier (`KeyCaptureDialog`).
- `library.py` : bibliothèque de commandes (recherche, liste groupée par catégorie).
- `icon_loader.py` : icônes d'outils des applications (chargement asynchrone, cache des surfaces cairo).
- `data/commands.json` : commandes par application (`rhino`, `bricscad`, `blender`,
  `generic`) : `{"label", "steps", "group"}` avec `steps` en syntaxe macro du daemon.
- `schematic.py` : schéma du device (Gtk.DrawingArea + cairo).
- `radial_editor.py` : page et aperçu des menus radiaux.
- `common.py` : accès au modèle `daemon/profiles.py`, libellés français, conversion touche → accord.
- `data/spacemouse-settings.desktop` : lanceur.

## Macros et bibliothèque
- Une macro est une liste d'étapes en syntaxe du daemon (`daemon/keyinject.py`) :
  accord clavier (`enter`, `esc`, `f5`, `ctrl+shift+z`, `kp1`…), `text:…` (frappe
  d'un texte) ou `wait:ms` (pause). L'éditeur les affiche en français
  (« Texte : _Move », « Touche : Entrée », « Attendre 200 ms ») ; cliquer sur une
  étape la modifie.
- « Touche… » ouvre la capture multiple : chaque touche pressée (Entrée, Échap,
  Tab, Espace, flèches, F1-F12, combinaisons Ctrl/Maj/Alt/Super) ajoute une étape ;
  le contrôleur clavier travaille en phase CAPTURE et revendique tous les
  évènements, la fenêtre ne se ferme que par « Terminer » / « Annuler ».
- « Bibliothèque de commandes » (dans l'éditeur d'action, pour les boutons comme
  pour les secteurs radiaux) : liste filtrable des commandes de `data/commands.json`
  pour l'application du profil (Rhino 8 en forme neutre `_Move` + Entrée, BricsCAD,
  Blender via F3 ou touches directes, sinon générique + sélecteur d'application).
  Choisir une entrée remplit les étapes et le libellé.

## Notes
- La capture clavier mémorise la **touche logique** : si la touche produit un
  caractère imprimable à son niveau de base, c'est ce caractère qui est enregistré
  (« Ctrl+A » en AZERTY donne `ctrl+a`), car `daemon/keyinject.parse_chord` résout
  un nom d'un seul caractère à travers la disposition XKB réelle de la session
  (libxkbcommon). Les touches non imprimables (`enter`, `esc`, `tab`, `f5`, `kp1`,
  `left`, `delete`…) gardent leur nom évdev physique. La table de conversion est
  la même que celle du daemon (`keyinject.CharTable`), avec repli sur le keymap GDK.
- Les accords sont validés avec `daemon/keyinject.parse_chord` quand `evdev` est installé.
