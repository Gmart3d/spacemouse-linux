"""Menus radiaux prêts à l'emploi, par application et par famille d'outils.

MENUS[app_id][menu_id] = {"title": str, "items": [action-dict, ...]}
    app_id  : "rhino", "bricscad", "blender", "default" (bureau générique)
    menu_id : identifiant stable (clé de Profile.radial_menus)
    items   : 8 à 12 entrées (secteurs du menu radial, sens horaire depuis le haut),
              chaque entrée est un dict Action {"type", "value", "label"}.

MENU_BUTTONS[app_id] = {menu_id: bouton} : affectation par défaut aux boutons
numérotés du SpaceMouse (1..12 pour les applications, 12 pour le profil défaut).
Les menus ne contiennent que des outils de conception CAO/DAO : pas de fonctions
génériques (fichier, édition, fenêtres, rendu, animation).

Conventions :
  Rhino    : commande neutre tapée sur la ligne de commande  ["text:_Move", "enter"]
  BricsCAD : commande AutoCAD tapée                         ["text:move", "enter"]
  Blender  : touche directe ("g", "ctrl+b", "kp1", "digit1") sinon recherche F3
             ["f3", "text:Shade Smooth", "enter"]
             "digitN" = touche physique de la rangée des chiffres (Ctrl+1/2/3 :
             niveaux de subdivision ; 1/2/3 : modes de sélection), voir keyinject.
Les libellés sont en français et font au plus 14 caractères.
"""
from __future__ import annotations

MAX_LABEL = 14
MIN_ITEMS, MAX_ITEMS = 8, 12
ITEMS_PER_MENU = MIN_ITEMS      # compatibilité : taille minimale/historique d'un menu


def _key(chord: str, label: str) -> dict:
    return {"type": "key", "value": chord, "label": label}

def _macro(steps: list[str], label: str) -> dict:
    return {"type": "macro", "value": list(steps), "label": label}

def _driver(name: str, label: str) -> dict:
    return {"type": "driver", "value": name, "label": label}

def _rh(cmd: str, label: str) -> dict:
    """Commande Rhino en forme neutre (préfixe _)."""
    return _macro([f"text:_{cmd}", "enter"], label)

def _rh_mode(mode: str, label: str) -> dict:
    """Mode d'affichage Rhino via la forme scriptée -_SetDisplayMode _Mode=_X."""
    return _macro([f"text:-_SetDisplayMode _Mode=_{mode}", "enter"], label)

def _rh_view(view: str, label: str) -> dict:
    return _macro(["text:_SetView", "enter", "text:_World", "enter", f"text:_{view}", "enter"], label)

def _rh_zoom(opt: str, label: str) -> dict:
    return _macro(["text:_Zoom", "enter", f"text:_{opt}", "enter"], label)

def _bc(cmd: str, label: str) -> dict:
    """Commande BricsCAD/AutoCAD tapée sur la ligne de commande."""
    return _macro([f"text:{cmd}", "enter"], label)

def _bc_view(view: str, label: str) -> dict:
    return _macro(["text:-view", "enter", f"text:{view}", "enter"], label)

def _bc_zoom(opt: str, label: str) -> dict:
    return _macro(["text:zoom", "enter", f"text:{opt}", "enter"], label)

def _bl_f3(search: str, label: str) -> dict:
    """Blender : recherche de menu F3 puis Entrée."""
    return _macro(["f3", f"text:{search}", "enter"], label)


def _menu(title: str, items: list[dict]) -> dict:
    assert MIN_ITEMS <= len(items) <= MAX_ITEMS, \
        f"{title}: {len(items)} entrées (attendu {MIN_ITEMS} à {MAX_ITEMS})"
    return {"title": title, "items": items}


# ---------------------------------------------------------------------------
# Rhino 8
# ---------------------------------------------------------------------------
_RHINO = {
    "transformer": _menu("Transformer", [
        _rh("Move", "Déplacer"), _rh("Copy", "Copier"), _rh("Rotate", "Pivoter"), _rh("Rotate3D", "Pivoter 3D"),
        _rh("Scale", "Échelle 3D"), _rh("Scale2D", "Échelle 2D"), _rh("Scale1D", "Échelle 1D"),
        _rh("Mirror", "Symétrie"), _rh("Array", "Réseau"), _rh("ArrayPolar", "Réseau polaire"),
        _rh("Orient", "Orienter"), _rh("Gumball", "Gumball")]),
    "modifier": _menu("Modifier", [
        _rh("Trim", "Limiter"), _rh("Split", "Diviser"), _rh("Join", "Joindre"), _rh("Explode", "Décomposer"),
        _rh("Extend", "Prolonger"), _rh("Fillet", "Congé"), _rh("FilletCorners", "Congé coins"),
        _rh("Chamfer", "Chanfrein"), _rh("Offset", "Décaler"), _rh("Match", "Ajuster crv")]),
    "courbes": _menu("Courbes", [
        _rh("Line", "Ligne"), _rh("Polyline", "Polyligne"), _rh("Curve", "Courbe"), _rh("InterpCrv", "Interpolée"),
        _rh("Circle", "Cercle"), _rh("Arc", "Arc"), _rh("Ellipse", "Ellipse"), _rh("Rectangle", "Rectangle"),
        _rh("Polygon", "Polygone"), _rh("Point", "Point"), _rh("Helix", "Hélice"), _rh("BlendCrv", "Raccord crv")]),
    "surfaces": _menu("Surfaces", [
        _rh("ExtrudeCrv", "Extruder"), _rh("Loft", "Loft"), _rh("Sweep1", "Balayage 1"), _rh("Sweep2", "Balayage 2"),
        _rh("Revolve", "Révolution"), _rh("RailRevolve", "Révol. rail"), _rh("NetworkSrf", "Réseau srf"),
        _rh("PlanarSrf", "Plane"), _rh("Patch", "Patch"), _rh("Pipe", "Tuyau"),
        _rh("SrfPt", "Srf par points"), _rh("EdgeSrf", "Srf par bords")]),
    "solides": _menu("Solides", [
        _rh("Box", "Boîte"), _rh("Sphere", "Sphère"), _rh("Cylinder", "Cylindre"), _rh("Cone", "Cône"),
        _rh("Torus", "Tore"), _rh("BooleanUnion", "Union"), _rh("BooleanDifference", "Différence"),
        _rh("BooleanIntersection", "Intersection"), _rh("BooleanSplit", "Division bool."),
        _rh("Cap", "Fermer"), _rh("Shell", "Coque")]),
    "editer_surfaces": _menu("Éditer surfaces", [
        _rh("OffsetSrf", "Décaler srf"), _rh("ExtrudeSrf", "Extruder srf"), _rh("ExtendSrf", "Prolonger srf"),
        _rh("FilletEdge", "Congé arêtes"), _rh("ChamferEdge", "Chanfr. arêtes"), _rh("BlendSrf", "Raccord"),
        _rh("MatchSrf", "Ajuster srf"), _rh("Rebuild", "Reconstruire"), _rh("Untrim", "Délimiter"),
        _rh("ShrinkTrimmedSrf", "Réduire srf"), _rh("MergeSrf", "Fusionner srf")]),
    "maillage": _menu("Maillage", [
        _rh("Mesh", "Mailler"), _rh("MeshBooleanUnion", "Union maill."),
        _rh("MeshBooleanDifference", "Différ. maill."), _rh("MeshBooleanIntersection", "Inters. maill."),
        _rh("MeshBooleanSplit", "Diviser maill."), _rh("ReduceMesh", "Réduire"), _rh("Weld", "Souder"),
        _rh("UnifyMeshNormals", "Unifier norm."), _rh("QuadRemesh", "QuadRemesh"), _rh("MeshRepair", "Réparer"),
        _rh("MeshToNURB", "Vers NURBS"), _rh("ExtractMeshFaces", "Extraire faces")]),
    "subd": _menu("SubD", [
        _rh("SubDBox", "Boîte SubD"), _rh("SubDSphere", "Sphère SubD"), _rh("ToSubD", "Vers SubD"),
        _rh("SubDDisplayToggle", "Lisse/Plat"), _rh("InsertEdge", "Insérer arête"), _rh("Bridge", "Pont"),
        _rh("Bevel", "Biseau"), _rh("Crease", "Pli"), _rh("Reflect", "Réfléchir"),
        # Rhino 8 : les booléens NURBS acceptent directement les objets SubD.
        _rh("BooleanUnion", "Union SubD"), _rh("BooleanDifference", "Différ. SubD"),
        _rh("BooleanIntersection", "Inters. SubD")]),
    "vues": _menu("Vues", [
        _rh_view("Top", "Dessus"), _rh_view("Front", "Face"), _rh_view("Right", "Droite"),
        _rh_view("Back", "Arrière"), _rh_view("Left", "Gauche"), _rh_view("Perspective", "Perspective"),
        _rh_zoom("Extents", "Zoom étendu"), _rh_zoom("Selected", "Zoom sélect."), _rh_zoom("Window", "Zoom fenêtre"),
        _rh("UndoView", "Vue précéd."), _rh("4View", "4 vues")]),
    "affichage": _menu("Affichage", [
        _rh_mode("Wireframe", "Filaire"), _rh_mode("Shaded", "Ombré"), _rh_mode("Rendered", "Rendu"),
        _rh_mode("Ghosted", "Fantôme"), _rh_mode("XRay", "Rayons X"), _rh_mode("Technical", "Technique"),
        _rh_mode("Arctic", "Arctique"), _rh_mode("Pen", "Stylo")]),
    "selection_calques": _menu("Sélection/Calques", [
        _rh("SelAll", "Tout sélect."), _rh("SelNone", "Désélect."), _rh("Invert", "Inverser"),
        _rh("SelCrv", "Sél. courbes"), _rh("SelSrf", "Sél. surfaces"), _rh("Hide", "Cacher"), _rh("Show", "Afficher"),
        _rh("Isolate", "Isoler"), _rh("Unisolate", "Désisoler"), _rh("Lock", "Verrouiller"),
        _rh("Unlock", "Déverrouiller"), _rh("Layer", "Calques")]),
    "cotation_analyse": _menu("Cotation/Analyse", [
        _rh("Dim", "Cote lin."), _rh("DimAligned", "Cote alignée"), _rh("DimAngle", "Cote angul."),
        _rh("DimRadius", "Cote rayon"), _rh("DimDiameter", "Cote diam."), _rh("Leader", "Ligne repère"),
        _rh("Text", "Texte"), _rh("Distance", "Distance"), _rh("Length", "Longueur"),
        _rh("Area", "Aire"), _rh("Volume", "Volume")]),
}

# ---------------------------------------------------------------------------
# BricsCAD (commandes AutoCAD)
# ---------------------------------------------------------------------------
_BRICSCAD = {
    "modifier": _menu("Modifier", [
        _bc("move", "Déplacer"), _bc("copy", "Copier"), _bc("rotate", "Rotation"), _bc("rotate3d", "Rotation 3D"),
        _bc("scale", "Échelle"), _bc("mirror", "Miroir"), _bc("mirror3d", "Miroir 3D"), _bc("array", "Réseau"),
        _bc("3darray", "Réseau 3D"), _bc("stretch", "Étirer"), _bc("align", "Aligner")]),
    "editer": _menu("Éditer", [
        _bc("trim", "Ajuster"), _bc("extend", "Prolonger"), _bc("lengthen", "Allonger"), _bc("break", "Couper"),
        _bc("fillet", "Raccord"), _bc("chamfer", "Chanfrein"), _bc("offset", "Décaler"), _bc("explode", "Décomposer"),
        _bc("join", "Joindre"), _bc("pedit", "Éditer polyl.")]),
    "dessiner": _menu("Dessiner", [
        _bc("line", "Ligne"), _bc("xline", "Droite"), _bc("pline", "Polyligne"), _bc("circle", "Cercle"),
        _bc("arc", "Arc"), _bc("rectangle", "Rectangle"), _bc("polygon", "Polygone"), _bc("ellipse", "Ellipse"),
        _bc("spline", "Spline"), _bc("point", "Point"), _bc("region", "Région"), _bc("boundary", "Contour")]),
    "solides": _menu("Solides", [
        _bc("box", "Boîte"), _bc("cylinder", "Cylindre"), _bc("sphere", "Sphère"), _bc("cone", "Cône"),
        _bc("torus", "Tore"), _bc("wedge", "Coin"), _bc("pyramid", "Pyramide"), _bc("polysolid", "Polysolide")]),
    "modeliser_3d": _menu("Modéliser 3D", [
        _bc("extrude", "Extruder"), _bc("presspull", "Presser/Tirer"), _bc("revolve", "Révolution"),
        _bc("loft", "Loft"), _bc("sweep", "Balayage"), _bc("thicken", "Épaissir srf"),
        _bc("union", "Union"), _bc("subtract", "Soustraction"), _bc("intersect", "Intersection"),
        _bc("slice", "Trancher"), _bc("convtosolid", "Vers solide")]),
    "editer_solides": _menu("Éditer solides", [
        _bc("dmpushpull", "Pousser/Tirer"), _bc("dmfillet", "Raccord 3D"), _bc("dmchamfer", "Chanfrein 3D"),
        _bc("dmmove", "Déplacer face"), _bc("dmrotate", "Pivoter face"), _bc("dmthicken", "Épaissir"),
        _bc("dmdelete", "Suppr. face"), _bc("dmsimplify", "Simplifier")]),
    "annotation": _menu("Annotation", [
        _bc("mtext", "Texte"), _bc("dimlinear", "Cote linéaire"), _bc("dimaligned", "Cote alignée"),
        _bc("dimcontinue", "Cote continue"), _bc("dimbaseline", "Cote base"),
        _bc("dimangular", "Cote angul."), _bc("dimradius", "Cote rayon"), _bc("dimdiameter", "Cote diam."),
        _bc("mleader", "Ligne repère"), _bc("hatch", "Hachures")]),
    "vues": _menu("Vues", [
        _bc_view("top", "Dessus"), _bc_view("front", "Face"), _bc_view("right", "Droite"),
        _bc_view("back", "Arrière"), _bc_view("left", "Gauche"), _bc_view("swiso", "Iso SO"), _bc_view("seiso", "Iso SE"),
        _bc_zoom("e", "Zoom étendu"), _bc_zoom("w", "Zoom fenêtre"), _bc_zoom("p", "Zoom précéd."),
        _bc("3dorbit", "Orbite 3D")]),
    "affichage": _menu("Affichage", [
        _macro(["text:-vscurrent", "enter", "text:2dwireframe", "enter"], "Filaire 2D"),
        _macro(["text:-vscurrent", "enter", "text:wireframe", "enter"], "Filaire"),
        _macro(["text:-vscurrent", "enter", "text:hidden", "enter"], "Lignes cachées"),
        _macro(["text:-vscurrent", "enter", "text:realistic", "enter"], "Réaliste"),
        _macro(["text:-vscurrent", "enter", "text:conceptual", "enter"], "Conceptuel"),
        _macro(["text:-vscurrent", "enter", "text:shaded", "enter"], "Ombré"),
        _macro(["text:-vscurrent", "enter", "text:x-ray", "enter"], "Rayons X"),
        _bc("regen", "Regen")]),
    "selection_calques": _menu("Sélection/Calques", [
        _key("ctrl+a", "Tout sélect."), _bc("isolateobjects", "Isoler"), _bc("unisolateobjects", "Tout afficher"),
        _bc("hideobjects", "Cacher"), _bc("layer", "Calques"), _bc("layiso", "Isoler calque"),
        _bc("layoff", "Calque off"), _bc("layfrz", "Geler calque"),
        _bc("layon", "Calques actifs"), _bc("laymcur", "Calque courant")]),
    "mesurer": _menu("Mesurer", [
        _bc("dist", "Distance"), _bc("area", "Aire"), _bc("massprop", "Prop. masse"), _bc("list", "Lister"),
        _bc("id", "Coordonnées"), _bc("properties", "Propriétés"), _bc("interfere", "Interférence"),
        _bc("measure", "Graduer")]),
    "blocs_groupes": _menu("Blocs/Groupes", [
        _bc("block", "Bloc"), _bc("insert", "Insérer"), _bc("bedit", "Éditer bloc"), _bc("explode", "Décomposer"),
        _bc("group", "Grouper"), _bc("ungroup", "Dégrouper"), _bc("purge", "Purger"), _bc("audit", "Vérifier")]),
}

# ---------------------------------------------------------------------------
# Blender (touches directes ; les chiffres passent par les touches physiques
# "digitN" car sur AZERTY les caractères 1..9 exigent Maj)
# ---------------------------------------------------------------------------
_BLENDER = {
    "transformer": _menu("Transformer", [
        _key("g", "Déplacer"), _key("r", "Pivoter"), _key("s", "Échelle"), _key("shift+d", "Dupliquer"),
        _key("alt+d", "Dupl. liée"), _key("ctrl+a", "Appliquer"), _key("alt+g", "Reset position"),
        _key("alt+r", "Reset rotation"), _key("alt+s", "Reset échelle")]),
    "selection": _menu("Sélection", [
        _key("tab", "Édition/Objet"), _key("digit1", "Mode sommets"), _key("digit2", "Mode arêtes"),
        _key("digit3", "Mode faces"), _key("a", "Tout sélect."), _key("alt+a", "Désélect."),
        _key("ctrl+i", "Inverser"), _key("ctrl+l", "Sélect. liés"), _key("b", "Sélect. boîte"),
        _key("ctrl+kpplus", "Étendre sél."), _key("ctrl+kpminus", "Réduire sél.")]),
    "modeliser": _menu("Modéliser", [
        _key("e", "Extruder"), _key("i", "Insérer faces"), _key("ctrl+b", "Biseau"), _key("ctrl+r", "Loop cut"),
        _key("k", "Couteau"), _key("f", "Face/Remplir"), _key("m", "Fusionner"), _bl_f3("Subdivide", "Subdiviser")]),
    "edition_avancee": _menu("Édition avancée", [
        _key("ctrl+e", "Menu arêtes"), _key("ctrl+f", "Menu faces"), _key("ctrl+v", "Menu sommets"),
        _macro(["g", "g"], "Glisser arête"), _key("alt+s", "Gonfler"), _key("shift+alt+s", "Sphériser"),
        _key("alt+e", "Menu extruder"), _key("ctrl+shift+b", "Biseau sommet")]),
    "maillage": _menu("Maillage", [
        _bl_f3("Shade Smooth", "Ombrage lisse"), _bl_f3("Shade Flat", "Ombrage plat"), _key("shift+n", "Normales"),
        _key("alt+n", "Menu normales"), _bl_f3("Merge by Distance", "Fusion dist."), _key("ctrl+t", "Trianguler"),
        _key("alt+j", "Tris → quads"), _bl_f3("Symmetrize", "Symétriser"), _key("p", "Séparer")]),
    "objets": _menu("Objets", [
        _key("shift+a", "Ajouter"), _macro(["x", "enter"], "Supprimer"), _key("h", "Cacher"), _key("alt+h", "Tout afficher"),
        _key("ctrl+j", "Joindre"), _key("ctrl+p", "Parent"), _key("alt+p", "Détach. parent"),
        _key("m", "Collection"), _key("shift+s", "Curseur 3D")]),
    "vues": _menu("Vues", [
        _key("kp1", "Face"), _key("ctrl+kp1", "Arrière"), _key("kp3", "Droite"), _key("ctrl+kp3", "Gauche"),
        _key("kp7", "Dessus"), _key("ctrl+kp7", "Dessous"), _key("kp5", "Persp./Ortho"), _key("kpdot", "Cadrer sélect.")]),
    "affichage": _menu("Affichage", [
        _key("z", "Ombrage"), _key("shift+z", "Filaire"), _key("alt+z", "Rayons X"), _key("shift+alt+z", "Overlays"),
        _key("kpslash", "Vue locale"), _key("alt+b", "Découpe vue"), _key("ctrl+alt+space", "Plein écran"),
        _key("home", "Cadrer tout")]),
    "precision": _menu("Précision", [
        _key("shift+tab", "Aimant on/off"), _key("shift+ctrl+tab", "Type aimant"), _key(",", "Orientation"),
        _key("o", "Proportionnel"), _bl_f3("Origin to Geometry", "Origine→géom."),
        _bl_f3("Origin to 3D Cursor", "Origine→curs."), _bl_f3("Cursor to Selected", "Curseur→sél."),
        _bl_f3("Selection to Cursor", "Sél.→curseur")]),
    "courbes": _menu("Courbes", [
        _bl_f3("Bezier", "Courbe Bézier"), _bl_f3("Bezier Circle", "Cercle Bézier"), _key("e", "Extruder"),
        _key("alt+c", "Cyclique"), _bl_f3("Subdivide", "Subdiviser"), _key("v", "Poignées"),
        _bl_f3("Smooth", "Lisser"), _bl_f3("Convert Mesh", "Vers maillage")]),
    "decoupe_booleens": _menu("Découpe/Booléens", [
        _bl_f3("Bisect", "Bissecter"), _bl_f3("Knife Project", "Couteau proj."),
        _bl_f3("Intersect (Boolean)", "Inters. bool."), _key("y", "Diviser"), _key("v", "Déchirer"),
        _key("p", "Séparer"), _key("x", "Menu suppr."), _key("ctrl+x", "Menu dissoudre")]),
    "topologie": _menu("Topologie/Modif.", [
        _bl_f3("Grid Fill", "Remplir grille"), _bl_f3("Bridge Edge Loops", "Pont"), _bl_f3("Solidify", "Solidifier"),
        _bl_f3("Poke Faces", "Piquer faces"), _bl_f3("Decimate Geometry", "Décimer"),
        _bl_f3("Smooth Vertices", "Lisser sommets"), _bl_f3("Shade Auto Smooth", "Auto-lissage"),
        # Modificateur Subdivision : Ctrl+1/2/3 = niveau (ajouté si absent), Ctrl+0 = niveau 0.
        _key("ctrl+digit1", "Subdiv. niv. 1"), _key("ctrl+digit2", "Subdiv. niv. 2"),
        _key("ctrl+digit3", "Subdiv. niv. 3"), _key("ctrl+digit0", "Subdiv. niv. 0")]),
}

# ---------------------------------------------------------------------------
# Profil défaut (bureau générique)
# ---------------------------------------------------------------------------
_DEFAULT = {
    "systeme": _menu("Système", [
        _driver("fit", "Ajuster"), _driver("lock_rotation", "Verrou rotat."), _driver("lock_translation", "Verrou pan"),
        _driver("dominant", "Axe dominant"), _driver("speed_up", "Vitesse +"), _driver("speed_down", "Vitesse -"),
        _driver("led_toggle", "LED"), _driver("next_profile", "Profil suiv.")]),
}

MENUS: dict[str, dict[str, dict]] = {
    "rhino": _RHINO, "bricscad": _BRICSCAD, "blender": _BLENDER, "default": _DEFAULT,
}

# Boutons par défaut : applications → 1..12 ; profil défaut → 12 (1..3 restent Annuler/Rétablir/Enregistrer).
MENU_BUTTONS: dict[str, dict[str, str]] = {
    app: {mid: str(i + 1) for i, mid in enumerate(menus)} for app, menus in MENUS.items() if app != "default"
}
MENU_BUTTONS["default"] = {"systeme": "12"}

# Anciens identifiants de menus par défaut, retirés (fonctions génériques hors CAO/DAO :
# annuler/rétablir/enregistrer/imprimer…) : tools/merge_default_menus.py --refresh les
# supprime des profils intégrés, ainsi que les boutons qui pointaient vers eux.
RETIRED_MENUS: dict[str, tuple[str, ...]] = {
    "rhino": ("analyse_rendu",),
    "bricscad": ("general", "principal"),
    "blender": ("animation", "rendu", "fenetres", "fichier"),
    "default": ("edition", "fichier", "fenetres", "principal"),
}

# Correspondance app_id → clé de gui/data/commands.json
COMMANDS_APP = {"rhino": "rhino", "bricscad": "bricscad", "blender": "blender", "default": "generic"}


def check() -> list[str]:
    """Vérifie la structure (8 à 12 entrées, libellés ≤ 14 caractères, accords valides).
    Renvoie la liste des problèmes (vide si tout va bien)."""
    from daemon.keyinject import parse_chord
    problems = []
    for app, menus in MENUS.items():
        for mid, m in menus.items():
            if not MIN_ITEMS <= len(m["items"]) <= MAX_ITEMS:
                problems.append(f"{app}/{mid}: {len(m['items'])} entrées (attendu {MIN_ITEMS} à {MAX_ITEMS})")
            if len(m["title"]) > 18:
                problems.append(f"{app}/{mid}: titre trop long")
            for it in m["items"]:
                lab = it.get("label", "")
                if not lab or len(lab) > MAX_LABEL:
                    problems.append(f"{app}/{mid}: libellé {lab!r} ({len(lab)} > {MAX_LABEL})")
                t, v = it["type"], it["value"]
                steps = [v] if t == "key" else (v if t == "macro" else [])
                for s in steps:
                    if s.startswith("text:") or s.startswith("wait:"):
                        continue
                    try:
                        parse_chord(s)
                    except Exception as ex:  # noqa: BLE001
                        problems.append(f"{app}/{mid}: {lab!r} accord {s!r} : {ex}")
        if len(MENU_BUTTONS[app]) != len(menus):
            problems.append(f"{app}: boutons/menus incohérents")
    return problems


if __name__ == "__main__":
    import sys
    for app, menus in MENUS.items():
        print(f"== {app} ({len(menus)} menus)")
        for mid, m in menus.items():
            print(f"  [{MENU_BUTTONS[app][mid]:>2}] {mid:18s} {m['title']:18s} ({len(m['items']):2d}) "
                  + " | ".join(i["label"] for i in m["items"]))
    pb = check()
    print("\n".join(pb) if pb else "OK : structure, libellés et accords valides")
    sys.exit(1 if pb else 0)
