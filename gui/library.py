"""Bibliothèque de commandes par application (data/commands.json) : dialogue de
recherche avec liste groupée par catégorie. `on_pick(entry)` reçoit le dict
{"label", "steps", "group"} choisi."""
from __future__ import annotations

import unicodedata
from typing import Callable, Optional

from common import LIBRARY_APPS, Profile, library_app_for, load_commands, macro_display_fr  # noqa: I001
from icon_loader import ICON_APPS, IconLoader, is_dark, macro_dict, set_image  # noqa: E402
from gi.repository import Adw, Gtk, Pango  # noqa: E402


def _fold(s: str) -> str:
    """Minuscules sans accents, pour une recherche tolérante."""
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


class LibraryDialog(Adw.Dialog):
    """Sélecteur de commande : sélecteur d'application, recherche, liste groupée."""

    def __init__(self, profile: Optional[Profile], on_pick: Callable[[dict], None], app: str | None = None):
        super().__init__(title="Bibliothèque de commandes", content_width=520, content_height=640)
        self._on_pick = on_pick
        data = load_commands()
        self._apps = [a for a in LIBRARY_APPS if a in data["commands"]] or list(data["commands"])
        self._app = app if app in self._apps else library_app_for(profile)
        if self._app not in self._apps and self._apps:
            self._app = self._apps[0]
        self._detected = library_app_for(profile)
        self._icon_loader = IconLoader()      # icônes d'outils de l'application (préfixe des lignes)

        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        tv.add_top_bar(hb)
        self.set_child(tv)

        # ---- sélecteur d'application + recherche ----
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=6, margin_bottom=8,
                      margin_start=12, margin_end=12)
        names = [data["apps"].get(a, {}).get("name", a) for a in self._apps]
        self._app_dd = Gtk.DropDown.new_from_strings(names)
        self._app_dd.set_selected(self._apps.index(self._app) if self._app in self._apps else 0)
        self._app_dd.connect("notify::selected", self._app_changed)
        approw = Gtk.Box(spacing=8)
        approw.append(Gtk.Label(label="Application", css_classes=["dim-label"]))
        approw.append(self._app_dd)
        self._app_hint = Gtk.Label(css_classes=["caption", "dim-label"], hexpand=True, xalign=1,
                                   ellipsize=Pango.EllipsizeMode.END)
        approw.append(self._app_hint)
        top.append(approw)
        self._search = Gtk.SearchEntry(placeholder_text="Rechercher une commande…")
        self._search.connect("search-changed", lambda *_: self._list.invalidate_filter())
        self._search.connect("activate", self._activate_first)
        top.append(self._search)
        tv.add_top_bar(top)

        # ---- liste ----
        self._list = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE,
                                 margin_start=12, margin_end=12, margin_bottom=12)
        self._list.set_header_func(self._header)
        self._list.set_filter_func(self._filter)
        self._list.connect("row-activated", self._row_activated)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(self._list)
        status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        status_box.append(sw)
        self._empty = Adw.StatusPage(title="Aucune commande", description="Essayez un autre mot-clé.",
                                     icon_name="system-search-symbolic", vexpand=True)
        self._empty.set_visible(False)
        status_box.append(self._empty)
        tv.set_content(status_box)
        self._fill()
        self.connect("map", lambda *_: self._search.grab_focus())

    # ---- construction --------------------------------------------------------------------
    def _fill(self):
        while (row := self._list.get_row_at_index(0)) is not None:
            self._list.remove(row)
        data = load_commands()
        entries = data["commands"].get(self._app, [])
        # regrouper par catégorie en conservant l'ordre d'apparition des groupes
        order: list[str] = []
        for e in entries:
            g = e.get("group", "Autres")
            if g not in order:
                order.append(g)
        for g in order:
            for e in entries:
                if e.get("group", "Autres") != g:
                    continue
                row = Adw.ActionRow(title=e.get("label", "?"), activatable=True,
                                    subtitle=macro_display_fr(e.get("steps", [])))
                row.icon_ = Gtk.Image(pixel_size=24, valign=Gtk.Align.CENTER)
                set_image(row.icon_, None, "input-keyboard-symbolic", 24)
                row.icon_.set_opacity(0.35)
                row.add_prefix(row.icon_)
                row.add_suffix(Gtk.Image.new_from_icon_name("list-add-symbolic"))
                row.entry_ = e
                row.group_ = g
                row.haystack_ = _fold(" ".join([e.get("label", ""), g] + [str(s) for s in e.get("steps", [])]))
                self._list.append(row)
        name = data["apps"].get(self._app, {}).get("name", self._app)
        if self._app == self._detected and self._app != "generic":
            self._app_hint.set_label(f"Profil détecté : {name}")
        elif self._detected == "generic":
            self._app_hint.set_label("Profil sans application connue")
        else:
            self._app_hint.set_label("")
        self._list.invalidate_filter()
        self._list.invalidate_headers()
        self._load_icons()

    def _load_icons(self):
        """Icônes des commandes (application courante), résolues en arrière-plan."""
        app = self._app if self._app in ICON_APPS else None
        rows, items = [], []
        i = 0
        while (row := self._list.get_row_at_index(i)) is not None:
            e = row.entry_
            rows.append(row)
            items.append((i, macro_dict(e.get("steps", []), e.get("label", ""))))
            i += 1

        def done(found: dict):
            for k, path in found.items():
                if k < len(rows) and rows[k].get_parent() is self._list:
                    set_image(rows[k].icon_, path, "input-keyboard-symbolic", 24)
                    rows[k].icon_.set_opacity(1.0)
        self._icon_loader.load(app, items, done, size=64, dark=is_dark())

    def _header(self, row, before):
        if before is not None and getattr(before, "group_", None) == row.group_:
            row.set_header(None)
            return
        lbl = Gtk.Label(label=row.group_, xalign=0, css_classes=["heading"], margin_top=12, margin_bottom=4,
                        margin_start=4)
        row.set_header(lbl)

    def _filter(self, row):
        q = _fold(self._search.get_text().strip())
        if not q:
            return True
        return all(tok in row.haystack_ for tok in q.split())

    def _visible_rows(self):
        i = 0
        out = []
        while (row := self._list.get_row_at_index(i)) is not None:
            if self._filter(row):
                out.append(row)
            i += 1
        return out

    # ---- interactions ----------------------------------------------------------------
    def _app_changed(self, *_):
        i = self._app_dd.get_selected()
        if 0 <= i < len(self._apps):
            self._app = self._apps[i]
            self._fill()

    def _activate_first(self, *_):
        rows = self._visible_rows()
        if rows:
            self._pick(rows[0].entry_)

    def _row_activated(self, _lb, row):
        self._pick(row.entry_)

    def _pick(self, entry: dict):
        self._on_pick({"label": entry.get("label", ""), "steps": [str(s) for s in entry.get("steps", [])],
                       "group": entry.get("group", ""), "app": self._app})
        self.close()
