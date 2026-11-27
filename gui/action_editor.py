"""Éditeur d'action (boutons et secteurs de menu radial) : type, valeur, libellé.

ActionEditor est une Adw.Dialog ; `on_apply(action)` est appelé à la validation.
KeyCaptureDialog capture une ou plusieurs touches ; LibraryDialog (library.py)
propose les commandes de data/commands.json.
"""
from __future__ import annotations

from typing import Callable, Optional

from common import (ACTION_TYPE_ICONS, ACTION_TYPE_LABELS, ACTION_TYPES, DRIVER_ACTION_LABELS,  # noqa: I001
                    DRIVER_ACTIONS, Action, Profile, chord_display, key_event_to_chord, library_app_for,
                    load_commands, step_display_fr, validate_chord)
from library import LibraryDialog  # noqa: E402
from icon_loader import IconLoader, app_for_profile, is_dark, macro_dict, set_image  # noqa: E402
from gi.repository import Adw, Gdk, Gtk  # noqa: E402


# =============================================================================
# Capture clavier
# =============================================================================
class KeyCaptureDialog(Adw.Dialog):
    """Fenêtre de capture : chaque touche pressée (Entrée, Échap, Tab, Espace, flèches,
    F1-F12, combinaisons avec Ctrl/Maj/Alt/Super…) est mémorisée sous forme d'accord.

    En mode simple (`multi=False`), la dernière combinaison est retenue et validée
    par le bouton « Valider » ; en mode multiple, chaque touche ajoute une étape et
    « Terminer » renvoie la liste. Le contrôleur clavier fonctionne en phase CAPTURE
    et revendique tous les évènements : Entrée et Échap ne ferment jamais la fenêtre.
    """

    def __init__(self, on_capture: Callable[[list[str]], None], multi: bool = False):
        super().__init__(title="Capture de touches" if multi else "Capture du raccourci", content_width=420)
        self._on_capture = on_capture
        self._multi = multi
        self._chords: list[str] = []
        self._pressed: set[int] = set()
        self._root_ctl: Optional[Gtk.EventControllerKey] = None
        self.set_can_close(True)

        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label="Annuler")
        cancel.connect("clicked", lambda *_: self.close())
        self._done = Gtk.Button(label="Terminer" if multi else "Valider", css_classes=["suggested-action"])
        self._done.connect("clicked", self._finish)
        self._done.set_sensitive(False)
        hb.pack_start(cancel)
        hb.pack_end(self._done)
        tv.add_top_bar(hb)
        self.set_child(tv)

        # zone focalisable : les évènements clavier lui sont adressés et interceptés
        # en phase CAPTURE par le contrôleur du dialogue (aucun bouton ne reçoit Entrée/Espace).
        self._focus = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=18,
                              margin_bottom=18, margin_start=24, margin_end=24, focusable=True, can_focus=True)
        tv.set_content(self._focus)
        icon = Gtk.Image.new_from_icon_name("input-keyboard-symbolic")
        icon.set_pixel_size(48)
        self._focus.append(icon)
        self._focus.append(Gtk.Label(label="Appuyez sur une touche ou une combinaison…", css_classes=["title-3"],
                                     wrap=True, justify=Gtk.Justification.CENTER))
        self._preview = Gtk.Label(label="…", css_classes=["title-1"], wrap=True, justify=Gtk.Justification.CENTER)
        self._focus.append(self._preview)
        if multi:
            self._steps_lbl = Gtk.Label(label="Aucune étape pour l'instant", css_classes=["dim-label"], wrap=True,
                                        justify=Gtk.Justification.CENTER)
            self._focus.append(self._steps_lbl)
            undo = Gtk.Button(halign=Gtk.Align.CENTER, css_classes=["flat"], focusable=False, can_focus=False)
            undo.set_child(Adw.ButtonContent(icon_name="edit-undo-symbolic", label="Retirer la dernière"))
            undo.connect("clicked", self._undo_last)
            self._focus.append(undo)
        hint = ("Chaque touche pressée ajoute une étape : Entrée, Échap, Tab, Espace, flèches, F1-F12 et les "
                "combinaisons avec Ctrl / Maj / Alt / Super sont toutes capturées. Cliquez sur « Terminer » pour finir."
                if multi else
                "Maintenez Ctrl / Maj / Alt / Super puis appuyez sur la touche finale, y compris Entrée, Échap, "
                "Tab ou Espace. La touche logique est mémorisée (Ctrl+A en AZERTY donne bien « ctrl+a »). "
                "Cliquez sur « Valider » pour confirmer.")
        self._focus.append(Gtk.Label(label=hint, justify=Gtk.Justification.CENTER, wrap=True,
                                     css_classes=["dim-label", "caption"]))

        ctl = Gtk.EventControllerKey()
        ctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        ctl.connect("key-pressed", self._on_key)
        ctl.connect("key-released", self._on_release)
        self.add_controller(ctl)
        self.set_focus(self._focus)
        self.connect("map", self._mapped)
        self.connect("closed", self._unmapped)

    # ---- routage des évènements ---------------------------------------------------
    def _mapped(self, *_):
        self._focus.grab_focus()
        # Second filet : un contrôleur en phase CAPTURE sur la fenêtre racine, pour
        # intercepter les touches même si le focus n'est pas dans le dialogue.
        root = self.get_root()
        if isinstance(root, Gtk.Widget) and self._root_ctl is None:
            ctl = Gtk.EventControllerKey()
            ctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            ctl.connect("key-pressed", self._on_key)
            ctl.connect("key-released", self._on_release)
            root.add_controller(ctl)
            self._root_ctl = ctl
            self._root = root

    def _unmapped(self, *_):
        if self._root_ctl is not None:
            try:
                self._root.remove_controller(self._root_ctl)
            except Exception:
                pass
            self._root_ctl = None

    def _mods_text(self, state) -> str:
        mods = []
        if state & Gdk.ModifierType.CONTROL_MASK: mods.append("Ctrl")
        if state & Gdk.ModifierType.SHIFT_MASK: mods.append("Maj")
        if state & Gdk.ModifierType.ALT_MASK: mods.append("Alt")
        if state & Gdk.ModifierType.SUPER_MASK: mods.append("Super")
        return "+".join(mods) + ("+…" if mods else "…")

    def _on_key(self, ctl, keyval, keycode, state):
        if keycode in self._pressed:          # répétition automatique : ignorer
            return True
        self._pressed.add(keycode)
        group = 0
        try:
            if ctl.get_current_event() is not None:
                group = ctl.get_group()
        except Exception:
            pass
        chord = key_event_to_chord(keyval, keycode, state, group)
        if chord is None:
            self._preview.set_label(self._mods_text(state))
            return True
        self._preview.set_label(chord_display(chord))
        if self._multi:
            self._chords.append(chord)
            self._refresh_steps()
        else:
            self._chords = [chord]
        self._done.set_sensitive(True)
        return True

    def _on_release(self, _ctl, keyval, keycode, state):
        self._pressed.discard(keycode)
        return True

    def _refresh_steps(self):
        if not self._multi:
            return
        if self._chords:
            self._steps_lbl.set_label(" → ".join(chord_display(c) for c in self._chords))
        else:
            self._steps_lbl.set_label("Aucune étape pour l'instant")
        self._done.set_sensitive(bool(self._chords))

    def _undo_last(self, *_):
        if self._chords:
            self._chords.pop()
        self._preview.set_label("…")
        self._refresh_steps()
        self._focus.grab_focus()

    def _finish(self, *_):
        chords = list(self._chords)
        self.close()
        if chords:
            self._on_capture(chords)


# =============================================================================
# Petits dialogues de saisie (texte, attente)
# =============================================================================
def prompt_text(parent: Gtk.Widget, heading: str, initial: str, on_ok: Callable[[str], None],
                body: str = "", placeholder: str = ""):
    d = Adw.AlertDialog(heading=heading, body=body)
    entry = Gtk.Entry(text=initial, activates_default=True, placeholder_text=placeholder)
    d.set_extra_child(entry)
    d.add_response("cancel", "Annuler")
    d.add_response("ok", "Valider")
    d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    d.set_default_response("ok")
    d.connect("response", lambda _d, r: on_ok(entry.get_text()) if r == "ok" else None)
    d.present(parent)
    entry.grab_focus()
    return d


def prompt_wait(parent: Gtk.Widget, initial_ms: int, on_ok: Callable[[int], None]):
    d = Adw.AlertDialog(heading="Durée de l'attente", body="En millisecondes.")
    spin = Gtk.SpinButton.new_with_range(10, 10000, 10)
    spin.set_value(initial_ms)
    spin.set_activates_default(True)
    d.set_extra_child(spin)
    d.add_response("cancel", "Annuler")
    d.add_response("ok", "Valider")
    d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    d.set_default_response("ok")
    d.connect("response", lambda _d, r: on_ok(int(spin.get_value())) if r == "ok" else None)
    d.present(parent)
    spin.grab_focus()
    return d


# =============================================================================
# Étape de macro
# =============================================================================
class MacroStepRow(Adw.ActionRow):
    """Une étape de macro affichée en français (« Texte : move », « Touche : Entrée »,
    « Attendre 200 ms ») ; la syntaxe du daemon (« text:move », « enter », « wait:200 »)
    est conservée dans `step`. Cliquer sur la ligne modifie l'étape."""

    def __init__(self, step: str, on_change: Callable[[], None], on_remove: Callable[["MacroStepRow"], None],
                 on_move: Callable[["MacroStepRow", int], None]):
        super().__init__(activatable=True)
        self._on_change = on_change
        self.step = step
        self._icon = Gtk.Image()
        self.add_prefix(self._icon)
        self._err = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        self._err.set_visible(False)
        self.add_suffix(self._err)
        up = Gtk.Button(icon_name="go-up-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"], tooltip_text="Monter")
        up.connect("clicked", lambda *_: on_move(self, -1))
        down = Gtk.Button(icon_name="go-down-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"], tooltip_text="Descendre")
        down.connect("clicked", lambda *_: on_move(self, 1))
        rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"], tooltip_text="Supprimer")
        rm.connect("clicked", lambda *_: on_remove(self))
        for b in (up, down, rm):
            self.add_suffix(b)
        self.add_suffix(Gtk.Image.new_from_icon_name("document-edit-symbolic"))
        self.connect("activated", self._edit)
        self.set_step(step, notify=False)

    # ---- modèle ----
    def set_step(self, step: str, notify: bool = True):
        self.step = step
        self.set_title(step_display_fr(step))
        self.set_subtitle(step)
        err = None
        if step.startswith("text:"):
            self._icon.set_from_icon_name("insert-text-symbolic")
            if not step[5:]:
                err = "Texte vide"
        elif step.startswith("wait:"):
            self._icon.set_from_icon_name("alarm-symbolic")
            if not step[5:].isdigit():
                err = "Durée invalide"
        else:
            self._icon.set_from_icon_name("input-keyboard-symbolic")
            err = validate_chord(step)
        self._err.set_visible(err is not None)
        if err:
            self.add_css_class("error"); self.set_tooltip_text(err)
        else:
            self.remove_css_class("error"); self.set_tooltip_text("Cliquer pour modifier")
        if notify:
            self._on_change()

    @property
    def has_error(self) -> bool:
        return self._err.get_visible()

    # ---- édition ----
    def _edit(self, *_):
        s = self.step
        if s.startswith("text:"):
            prompt_text(self, "Texte à frapper", s[5:], lambda t: self.set_step("text:" + t),
                        body="Le texte est saisi touche par touche (disposition clavier de la session).")
        elif s.startswith("wait:"):
            try:
                ms = int(s[5:])
            except ValueError:
                ms = 200
            prompt_wait(self, ms, lambda v: self.set_step(f"wait:{v}"))
        else:
            KeyCaptureDialog(lambda chords: self.set_step(chords[-1])).present(self)


# =============================================================================
# Éditeur d'action
# =============================================================================
class ActionEditor(Adw.Dialog):
    """Dialogue d'édition d'une Action."""

    QUICK_STEPS = (("Entrée", "keyboard-enter-symbolic", "enter"), ("Échap", None, "esc"),
                   ("Tab", None, "tab"), ("Espace", None, "space"))

    def __init__(self, action: Action, profile: Profile, title: str, on_apply: Callable[[Action], None],
                 subtitle: str = ""):
        super().__init__(title=title, content_width=580, content_height=680)
        self._profile = profile
        self._on_apply = on_apply
        self._icon_app = app_for_profile(profile)         # application des icônes d'outils
        self._icon_loader = IconLoader()
        self._type = action.type if action.type in ACTION_TYPES else "none"
        # valeurs par type, initialisées depuis l'action courante
        self._values = {"key": "", "macro": [], "text": "", "command": "", "radial": "", "driver": "fit"}
        if self._type in self._values:
            v = action.value
            if self._type == "macro":
                self._values["macro"] = [str(s) for s in v] if isinstance(v, list) else ([str(v)] if v else [])
            elif v is not None:
                self._values[self._type] = str(v)

        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label="Annuler")
        cancel.connect("clicked", lambda *_: self.close())
        apply = Gtk.Button(label="Appliquer", css_classes=["suggested-action"])
        apply.connect("clicked", self._apply)
        hb.pack_start(cancel)
        hb.pack_end(apply)
        tv.add_top_bar(hb)
        self.set_child(tv)
        self.set_default_widget(apply)

        page = Adw.PreferencesPage()
        tv.set_content(page)
        if subtitle:
            g0 = Adw.PreferencesGroup()
            g0.add(Gtk.Label(label=subtitle, css_classes=["dim-label"], wrap=True, xalign=0))
            page.add(g0)

        # ---- bibliothèque de commandes ------------------------------------------
        glib_ = Adw.PreferencesGroup()
        app = library_app_for(profile)
        appname = load_commands()["apps"].get(app, {}).get("name", app)
        lib_lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        self._lib_row = Adw.ActionRow(title="Bibliothèque de commandes",
                                      subtitle=f"Choisir une commande prête à l'emploi ({appname})", activatable=True)
        self._lib_row.add_prefix(Gtk.Image.new_from_icon_name("view-list-symbolic"))
        self._lib_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self._lib_row.connect("activated", self._open_library)
        lib_lb.append(self._lib_row)
        glib_.add(lib_lb)
        page.add(glib_)

        # ---- type d'action : boutons à bascule avec icône --------------------
        gtype = Adw.PreferencesGroup(title="Type d'action")
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4,
                           min_children_per_line=3, row_spacing=6, column_spacing=6, homogeneous=True)
        self._type_buttons: dict[str, Gtk.ToggleButton] = {}
        first = None
        for t in ACTION_TYPES:
            b = Gtk.ToggleButton(css_classes=["flat", "type-choice"])
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=6, margin_bottom=6)
            img = Gtk.Image.new_from_icon_name(ACTION_TYPE_ICONS[t]); img.set_pixel_size(24)
            content.append(img)
            lbl = Gtk.Label(label=ACTION_TYPE_LABELS[t], css_classes=["caption"], wrap=True,
                            justify=Gtk.Justification.CENTER)
            content.append(lbl)
            b.set_child(content)
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.set_active(t == self._type)
            b.connect("toggled", self._type_toggled, t)
            self._type_buttons[t] = b
            flow.append(b)
        for child in flow:
            child.set_focusable(False)
        gtype.add(flow)
        page.add(gtype)

        # ---- éditeur de valeur par type ---------------------------------------
        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vhomogeneous=False)
        gval = Adw.PreferencesGroup(title="Paramètres")
        gval.add(self._stack)
        page.add(gval)
        self._build_key_page()
        self._build_macro_page()
        self._build_text_page()
        self._build_command_page()
        self._build_radial_page()
        self._build_driver_page()
        none_lbl = Gtk.Label(label="Aucune action : le bouton ne fait rien.", css_classes=["dim-label"],
                             margin_top=12, margin_bottom=12)
        self._stack.add_named(none_lbl, "none")
        self._stack.set_visible_child_name(self._type)

        # ---- libellé -----------------------------------------------------------
        glab = Adw.PreferencesGroup(title="Libellé", description="Affiché sur le schéma, dans les menus radiaux et sur l'écran LCD.")
        self._label_row = Adw.EntryRow(title="Libellé (facultatif)")
        self._label_row.set_text(action.label or "")
        self._label_row.connect("changed", lambda *_: self._macro_icon_refresh())
        glab.add(self._label_row)
        page.add(glab)
        self._macro_icon_refresh()

    # ---- bibliothèque -----------------------------------------------------------
    def _open_library(self, *_):
        LibraryDialog(self._profile, self._library_picked).present(self)

    def _library_picked(self, entry: dict):
        """Remplit la macro (étapes + libellé) depuis une entrée de la bibliothèque."""
        steps = list(entry.get("steps", []))
        self._type_buttons["macro"].set_active(True)
        self._type = "macro"
        self._stack.set_visible_child_name("macro")
        for r in list(self._macro_rows):
            self._macro_list.remove(r)
        self._macro_rows.clear()
        for s in steps:
            self._macro_add_row(s)
        self._macro_sync()
        if entry.get("label"):
            self._label_row.set_text(entry["label"])

    # ---- pages ----------------------------------------------------------------
    def _build_key_page(self):
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        self._key_row = Adw.EntryRow(title="Raccourci (ex. ctrl+shift+z, f5, esc)")
        self._key_row.set_text(self._values["key"])
        cap = Gtk.Button(label="Capturer", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        cap.connect("clicked", lambda *_: KeyCaptureDialog(self._key_captured).present(self))
        self._key_row.add_suffix(cap)
        self._key_row.connect("changed", self._key_changed)
        lb.append(self._key_row)
        self._key_preview = Adw.ActionRow(title="Aperçu", subtitle=chord_display(self._values["key"]))
        lb.append(self._key_preview)
        lb.append(Adw.ActionRow(title="Touche logique", css_classes=["dim-label"],
                                subtitle="Une lettre ou un caractère seul est résolu selon la disposition du clavier "
                                         "(ctrl+a = Ctrl+A en AZERTY comme en QWERTY) ; les autres noms (enter, esc, "
                                         "f5, kp1, left…) sont des touches physiques."))
        self._stack.add_named(lb, "key")
        self._key_changed()

    def _key_captured(self, chords):
        if chords:
            self._key_row.set_text(chords[-1])

    def _key_changed(self, *_):
        t = self._key_row.get_text().strip()
        self._values["key"] = t
        err = validate_chord(t) if t else None
        if err:
            self._key_row.add_css_class("error"); self._key_preview.set_subtitle(err)
        else:
            self._key_row.remove_css_class("error"); self._key_preview.set_subtitle(chord_display(t) or "—")

    def _build_macro_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        # en-tête : icône de l'outil de l'application quand les étapes en désignent un
        self._macro_head = Gtk.Box(spacing=10, margin_bottom=2, visible=False)
        self._macro_icon = Gtk.Image(pixel_size=32, valign=Gtk.Align.CENTER)
        self._macro_head.append(self._macro_icon)
        self._macro_head_lbl = Gtk.Label(xalign=0, css_classes=["dim-label"], hexpand=True, wrap=True)
        self._macro_head.append(self._macro_head_lbl)
        box.append(self._macro_head)
        self._macro_list = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        self._macro_rows: list[MacroStepRow] = []
        self._macro_placeholder = Gtk.Label(label="Aucune étape : utilisez les boutons ci-dessous ou la bibliothèque.",
                                            css_classes=["dim-label"], margin_top=10, margin_bottom=10, wrap=True)
        self._macro_list.set_placeholder(self._macro_placeholder)
        for s in self._values["macro"]:
            self._macro_add_row(s)
        box.append(self._macro_list)

        # ---- ajout rapide ----
        box.append(Gtk.Label(label="Ajouter une étape", css_classes=["caption", "dim-label"], xalign=0, margin_top=4))
        bar = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=8, min_children_per_line=3,
                          row_spacing=6, column_spacing=6, homogeneous=False, halign=Gtk.Align.CENTER)
        buttons = [("Entrée", "keyboard-enter-symbolic", lambda: self._macro_add_row("enter")),
                   ("Échap", None, lambda: self._macro_add_row("esc")),
                   ("Tab", None, lambda: self._macro_add_row("tab")),
                   ("Espace", None, lambda: self._macro_add_row("space")),
                   ("Attendre", "alarm-symbolic", lambda: self._macro_add_row("wait:200")),
                   ("Texte…", "insert-text-symbolic", self._macro_prompt_text),
                   ("Touche…", "input-keyboard-symbolic", self._macro_capture),
                   ("Bibliothèque…", "view-list-symbolic", self._open_library)]
        for label, icon, cb in buttons:
            b = Gtk.Button(css_classes=["pill"], tooltip_text=f"Ajouter : {label}")
            if icon:
                b.set_child(Adw.ButtonContent(icon_name=icon, label=label))
            else:
                b.set_label(label)
            b.connect("clicked", lambda _b, f=cb: f())
            bar.append(b)
        for child in bar:
            child.set_focusable(False)
        box.append(bar)
        box.append(Gtk.Label(label="Les étapes sont exécutées dans l'ordre. Cliquez sur une étape pour la modifier ; "
                                   "« Touche… » capture n'importe quelle touche ou combinaison (Entrée, Échap, "
                                   "flèches, Ctrl+…). Syntaxe enregistrée : accord clavier, « text:… », « wait:ms ».",
                             css_classes=["dim-label", "caption"], wrap=True, justify=Gtk.Justification.CENTER))
        self._stack.add_named(box, "macro")

    def _macro_prompt_text(self):
        prompt_text(self, "Texte à frapper", "", lambda t: self._macro_add_row("text:" + t) if t else None,
                    body="Le texte est saisi touche par touche ; ajoutez ensuite « Entrée » pour valider une commande.",
                    placeholder="ex. _Move")

    def _macro_capture(self):
        KeyCaptureDialog(lambda chords: [self._macro_add_row(c) for c in chords], multi=True).present(self)

    def _macro_add_row(self, step):
        row = MacroStepRow(step, self._macro_sync, self._macro_remove, self._macro_move)
        self._macro_rows.append(row)
        self._macro_list.append(row)
        self._macro_sync()
        return row

    def _macro_remove(self, row):
        self._macro_rows.remove(row)
        self._macro_list.remove(row)
        self._macro_sync()

    def _macro_move(self, row, delta):
        i = self._macro_rows.index(row)
        j = i + delta
        if not 0 <= j < len(self._macro_rows):
            return
        self._macro_rows.remove(row)
        self._macro_rows.insert(j, row)
        self._macro_list.remove(row)
        self._macro_list.insert(row, j)
        self._macro_sync()

    def _macro_sync(self):
        self._values["macro"] = [r.step for r in self._macro_rows]
        self._macro_icon_refresh()

    def _macro_icon_refresh(self):
        """Recherche (en arrière-plan) l'icône de l'outil correspondant aux étapes courantes."""
        head = getattr(self, "_macro_head", None)
        if head is None:
            return
        steps = self._values["macro"]
        label = self._label_row.get_text().strip() if hasattr(self, "_label_row") else ""
        if not steps or not self._icon_app:
            head.set_visible(False)
            self._icon_loader.cancel()
            return
        self._icon_loader.load(self._icon_app, [("m", macro_dict(steps, label))], self._macro_icon_loaded,
                               size=64, dark=is_dark())

    def _macro_icon_loaded(self, found: dict):
        path = found.get("m")
        if not path:
            self._macro_head.set_visible(False)
            return
        set_image(self._macro_icon, path, "media-playback-start-symbolic", 32)
        appname = load_commands()["apps"].get(self._icon_app, {}).get("name", self._icon_app)
        self._macro_head_lbl.set_label(f"Outil reconnu : icône de {appname}, affichée dans le menu radial et sur le schéma.")
        self._macro_head.set_visible(True)

    def _build_text_page(self):
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        self._text_row = Adw.EntryRow(title="Texte à frapper")
        self._text_row.set_text(self._values["text"])
        self._text_row.connect("changed", lambda r: self._values.__setitem__("text", r.get_text()))
        lb.append(self._text_row)
        lb.append(Adw.ActionRow(title="Frappé touche par touche", css_classes=["dim-label"],
                                subtitle="Selon la disposition du clavier de la session (AZERTY, QWERTY…). "
                                         "Pour ajouter Entrée à la fin, utilisez une macro."))
        self._stack.add_named(lb, "text")

    def _build_command_page(self):
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        self._cmd_row = Adw.EntryRow(title="Commande shell (ex. xdg-open ~)")
        self._cmd_row.set_text(self._values["command"])
        self._cmd_row.connect("changed", lambda r: self._values.__setitem__("command", r.get_text()))
        lb.append(self._cmd_row)
        self._stack.add_named(lb, "command")

    def _build_radial_page(self):
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        names = list(self._profile.radial_menus.keys())
        self._radial_names = names
        model = Gtk.StringList.new(names or ["(aucun menu radial dans ce profil)"])
        self._radial_row = Adw.ComboRow(title="Menu radial", model=model)
        self._radial_row.set_sensitive(bool(names))
        if self._values["radial"] in names:
            self._radial_row.set_selected(names.index(self._values["radial"]))
        elif names:
            self._values["radial"] = names[0]
        self._radial_row.connect("notify::selected", self._radial_changed)
        lb.append(self._radial_row)
        lb.append(Adw.ActionRow(title="Le menu s'affiche à l'appui, le secteur est choisi avec le capuchon.",
                                subtitle="Les menus se créent dans l'onglet « Menus radiaux »."))
        self._stack.add_named(lb, "radial")

    def _radial_changed(self, *_):
        i = self._radial_row.get_selected()
        if 0 <= i < len(self._radial_names):
            self._values["radial"] = self._radial_names[i]

    def _build_driver_page(self):
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        model = Gtk.StringList.new([DRIVER_ACTION_LABELS.get(d, d) for d in DRIVER_ACTIONS])
        self._driver_row = Adw.ComboRow(title="Fonction", model=model)
        if self._values["driver"] in DRIVER_ACTIONS:
            self._driver_row.set_selected(DRIVER_ACTIONS.index(self._values["driver"]))
        self._driver_row.connect("notify::selected",
                                 lambda r, _p: self._values.__setitem__("driver", DRIVER_ACTIONS[r.get_selected()]))
        lb.append(self._driver_row)
        self._stack.add_named(lb, "driver")

    # ---- logique ----------------------------------------------------------------
    def _type_toggled(self, btn, t):
        if btn.get_active():
            self._type = t
            self._stack.set_visible_child_name(t)

    def result(self) -> Action:
        t = self._type
        value = None
        if t == "key":
            value = self._values["key"].strip()
        elif t == "macro":
            value = [s for s in self._values["macro"] if s.strip()]
        elif t in ("text", "command", "radial", "driver"):
            value = self._values[t]
        return Action(t, value, self._label_row.get_text().strip())

    def _apply(self, *_):
        a = self.result()
        if a.type == "key":
            err = validate_chord(a.value)
            if err:
                self._key_row.grab_focus()
                self._key_preview.set_subtitle(err)
                return
        if a.type == "macro":
            for r in self._macro_rows:
                if r.has_error:
                    r.grab_focus(); return
        if a.type == "radial" and not a.value:
            return
        self._on_apply(a)
        self.close()
