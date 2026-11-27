"""Page « Menus radiaux » : liste des menus du profil, aperçu circulaire cairo
avec N secteurs cliquables (2 à 16), édition des actions via ActionEditor.

L'aperçu reproduit le rendu du daemon (daemon/radial.py) : mêmes couleurs de
fond (variante claire / sombre selon le thème, opacité `radial_opacity` du profil),
icône de l'outil de l'application au-dessus du libellé, titre au centre."""
from __future__ import annotations

import math

import cairo
from typing import Callable, Optional

from common import Action, Profile, RadialMenu, action_summary, slugify  # noqa: I001
from action_editor import ActionEditor  # noqa: E402
from icon_loader import IconLoader, app_for_profile, is_dark, paint_icon, surface_for  # noqa: E402
from gi.repository import Adw, Gdk, Gtk, Pango, PangoCairo  # noqa: E402

MIN_ITEMS, MAX_ITEMS, DEFAULT_ITEMS = 2, 16, 8
_WHITE = Gdk.RGBA()
_WHITE.parse("#ffffff")


class RadialPreview(Gtk.DrawingArea):
    """Aperçu circulaire d'un menu radial ; `on_sector(index)` au clic gauche,
    `on_sector_menu(index, x, y)` au clic droit (menu contextuel)."""

    def __init__(self, on_sector: Callable[[int], None],
                 on_sector_menu: Optional[Callable[[int, float, float], None]] = None):
        super().__init__(hexpand=True, vexpand=True)
        self._on_sector = on_sector
        self._on_sector_menu = on_sector_menu
        self._menu: Optional[RadialMenu] = None
        self._menu_name = ""
        self._app: Optional[str] = None
        self._icons: dict[int, str] = {}          # index de secteur -> chemin PNG
        self._opacity = 0.92
        self._show_labels = True
        self._show_icons = True
        self._hover = -1
        self._loader = IconLoader()
        self.set_content_width(360)
        self.set_content_height(360)
        self.set_draw_func(self._draw)
        # variante sombre / claire des icônes et du fond : suivre le thème (handler global,
        # détaché à la destruction du widget : la fenêtre peut être recréée)
        try:
            sm = Adw.StyleManager.get_default()
            hid = sm.connect("notify::dark", lambda *_: self._reload_icons())
            self.connect("destroy", lambda *_: (self._loader.cancel(), sm.disconnect(hid)))
        except Exception:  # pragma: no cover
            pass
        click = Gtk.GestureClick()
        click.connect("released", self._click)
        self.add_controller(click)
        right = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        right.connect("pressed", self._right_click)
        self.add_controller(right)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        motion.connect("leave", lambda *_: self._set_hover(-1))
        self.add_controller(motion)

    def set_menu(self, menu: Optional[RadialMenu], app: Optional[str] = None, name: str = ""):
        """Menu à afficher ; `app` = application des icônes (rhino / bricscad / blender ou None)."""
        self._menu, self._app, self._menu_name = menu, app, name
        self._hover = -1
        self._icons = {}
        self._reload_icons()
        self.queue_draw()

    def menu_changed(self):
        """Après modification des outils du menu courant : recharge les icônes et redessine."""
        self._reload_icons()
        self.queue_draw()

    def set_display(self, show_labels: bool, show_icons: bool):
        """Réglages radial_show_labels / radial_show_icons du profil."""
        if (show_labels, show_icons) != (self._show_labels, self._show_icons):
            self._show_labels, self._show_icons = show_labels, show_icons
            self.queue_draw()

    def set_opacity(self, opacity: float):
        """Opacité du fond (réglage `radial_opacity` du profil)."""
        op = max(0.0, min(1.0, float(opacity)))
        if op != self._opacity:
            self._opacity = op
            self.queue_draw()

    def _reload_icons(self):
        self._loader.cancel()
        if not self._menu or not self._app:
            if self._icons:
                self._icons = {}
                self.queue_draw()
            return
        items = [(i, act) for i, act in enumerate(self._menu.items)]
        self._loader.load(self._app, items, self._icons_loaded, size=64, dark=is_dark())

    def _icons_loaded(self, found: dict):
        self._icons = found
        self.queue_draw()

    def _geometry(self):
        w, h = self.get_width(), self.get_height()
        r = min(w, h) / 2 - 8
        return w / 2, h / 2, r

    def _sector_at(self, x, y) -> int:
        if not self._menu or not self._menu.items:
            return -1
        cx, cy, r = self._geometry()
        dx, dy = x - cx, y - cy
        d = math.hypot(dx, dy)
        if d > r or d < (r + 8) * 46 / 210:
            return -1
        n = len(self._menu.items)
        ang = (math.atan2(dx, -dy) + 2 * math.pi) % (2 * math.pi)  # 0 en haut, sens horaire
        return int(((ang + math.pi / n) % (2 * math.pi)) / (2 * math.pi / n)) % n

    def _set_hover(self, i):
        if i != self._hover:
            self._hover = i
            self.set_cursor_from_name("pointer" if i >= 0 else "default")
            self.queue_draw()

    def _motion(self, _c, x, y):
        self._set_hover(self._sector_at(x, y))

    def _click(self, _g, _n, x, y):
        i = self._sector_at(x, y)
        if i >= 0:
            self._on_sector(i)

    def _right_click(self, _g, _n, x, y):
        i = self._sector_at(x, y)
        if i >= 0 and self._on_sector_menu:
            self._set_hover(i)
            self._on_sector_menu(i, x, y)

    def _draw(self, _a, cr, w, h):
        fg = self.get_color()
        cx, cy, r_out = self._geometry()
        dark = is_dark()
        self._draw_backdrop(cr, w, h, dark)
        if not self._menu or not self._menu.items:
            self._text(cr, "Aucun menu sélectionné", cx, cy, 14, fg, 0.6)
            return
        # géométrie et couleurs identiques à daemon/radial.py (référence : 420 px)
        n = len(self._menu.items)
        k = min(w, h) / 420.0
        r_in = 46 * k
        op = self._opacity
        base = (0.13, 0.13, 0.14, op) if dark else (0.98, 0.98, 0.98, op)
        hi = (0.20, 0.52, 0.89, 0.95)
        step = 2 * math.pi / n
        fsize = (15 if n <= 8 else (12 if n <= 12 else 10)) * k
        isz = max(22.0, min(44.0, (40 if n <= 8 else (32 if n <= 12 else 26)) * k))
        rm = (r_out + r_in) / 2
        max_w = min(r_out * 0.6, max(rm * step * 0.92, isz * 1.6))
        for i, act in enumerate(self._menu.items):
            a0 = -math.pi / 2 + (i - 0.5) * step
            a1 = a0 + step
            sel = i == self._hover
            cr.new_path()
            cr.arc(cx, cy, r_out, a0, a1)
            cr.arc_negative(cx, cy, r_in + 4, a1, a0)
            cr.close_path()
            cr.set_source_rgba(*base)
            cr.fill()
            am = (a0 + a1) / 2
            tx, ty = cx + rm * math.cos(am), cy + rm * math.sin(am)
            surf = surface_for(self._icons.get(i)) if self._show_icons else None
            show_label = self._show_labels or surf is None
            sz = isz if show_label else isz * 1.3
            icy = ty - (fsize * 0.9 if show_label else 0)
            if sel:
                hc = icy if surf is not None else ty
                hr = (sz if surf is not None else fsize * 2.2) * 1.15
                grad = cairo.RadialGradient(tx, hc, 0, tx, hc, hr)
                grad.add_color_stop_rgba(0.0, hi[0], hi[1], hi[2], 0.85)
                grad.add_color_stop_rgba(0.55, hi[0], hi[1], hi[2], 0.45)
                grad.add_color_stop_rgba(1.0, hi[0], hi[1], hi[2], 0.0)
                cr.set_source(grad)
                cr.arc(tx, hc, hr, 0, 2 * math.pi)
                cr.fill()
            text_rgba = ((1.0, 1.0, 1.0, 1.0) if dark else (0.1, 0.1, 0.1, 1.0)) if sel else fg
            if surf is not None:
                paint_icon(cr, surf, tx, icy, sz * (1.12 if sel else 1.0))
                ty += sz / 2 + 2
            if show_label:
                self._text(cr, action_summary(act), tx, ty + fsize * 0.35, fsize, text_rgba, 1.0, bold=sel,
                           max_w=max_w, max_lines=1 if (surf is not None or n > 8) else 2)
            # numéro du secteur (aide à l'édition ; absent du menu réel)
            nx, ny = cx + (r_out - 9 * k) * math.cos(am), cy + (r_out - 9 * k) * math.sin(am)
            self._text(cr, str(i + 1), nx, ny, max(7.0, 8 * k), text_rgba, 0.45)
        # centre : titre du menu
        cr.new_path()
        cr.arc(cx, cy, r_in, 0, 2 * math.pi)
        cr.set_source_rgba(*base)
        cr.fill()
        title = (self._menu.title or self._menu_name or "Menu").strip()
        if 0 <= self._hover < len(self._menu.items):
            # comme le menu réel : le nom de l'outil survolé remplace le titre au centre
            title = action_summary(self._menu.items[self._hover]) or title
        self._text(cr, title, cx, cy, 12 * k, fg, 1.0, bold=True, max_w=r_in * 1.8, max_lines=2)

    @staticmethod
    def _draw_backdrop(cr, w, h, dark):
        """Fond d'application simulé (grille de fenêtre CAO) pour rendre l'opacité perceptible."""
        cr.save()
        cr.rectangle(0, 0, w, h)
        cr.clip()
        if dark:
            cr.set_source_rgb(0.24, 0.25, 0.27)
        else:
            cr.set_source_rgb(0.87, 0.89, 0.91)
        cr.paint()
        cr.set_line_width(1)
        cr.set_source_rgba(1, 1, 1, 0.10) if dark else cr.set_source_rgba(0, 0, 0, 0.09)
        stepg = 24
        for x in range(0, int(w) + stepg, stepg):
            cr.move_to(x + 0.5, 0); cr.line_to(x + 0.5, h)
        for y in range(0, int(h) + stepg, stepg):
            cr.move_to(0, y + 0.5); cr.line_to(w, y + 0.5)
        cr.stroke()
        # axes de la fenêtre CAO
        cr.set_line_width(1.5)
        cr.set_source_rgba(0.85, 0.30, 0.30, 0.55)
        cr.move_to(w / 2, h / 2); cr.line_to(w, h / 2); cr.stroke()
        cr.set_source_rgba(0.30, 0.70, 0.35, 0.55)
        cr.move_to(w / 2, h / 2); cr.line_to(w / 2, 0); cr.stroke()
        cr.restore()

    @staticmethod
    def _text(cr, text, cx, cy, size, rgba, alpha, bold=False, max_w=None, max_lines=2):
        layout = PangoCairo.create_layout(cr)
        fd = Pango.FontDescription()
        fd.set_family("Cantarell, Sans")
        fd.set_absolute_size(size * Pango.SCALE)
        if bold:
            fd.set_weight(Pango.Weight.BOLD)
        layout.set_font_description(fd)
        layout.set_text(text, -1)
        if max_w:
            layout.set_width(int(max_w * Pango.SCALE))
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            layout.set_height(-max_lines)
            layout.set_alignment(Pango.Alignment.CENTER)
        _ink, logical = layout.get_pixel_extents()
        cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, alpha)
        if max_w:
            cr.move_to(cx - max_w / 2, cy - logical.height / 2)
        else:
            cr.move_to(cx - logical.width / 2, cy - logical.height / 2)
        PangoCairo.show_layout(cr, layout)


class RadialPage(Gtk.Box):
    """Contenu de l'onglet Menus radiaux pour un profil donné."""

    def __init__(self, on_change: Callable[[], None], settings_for: Optional[Callable[[Profile], object]] = None):
        """`settings_for(profile)` renvoie les réglages effectifs (DeviceSettings) du profil ;
        l'aperçu en tire l'opacité du fond du menu radial."""
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._on_change = on_change
        self._settings_for = settings_for
        self._profile: Optional[Profile] = None
        self._current: Optional[str] = None
        self._app: Optional[str] = None

        # ---- colonne gauche : liste des menus ----
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12,
                       margin_start=12, margin_end=6, width_request=220)
        head = Gtk.Box(spacing=6)
        head.append(Gtk.Label(label="Menus du profil", css_classes=["heading"], hexpand=True, xalign=0))
        add = Gtk.Button(icon_name="list-add-symbolic", css_classes=["flat"], tooltip_text="Nouveau menu")
        add.connect("clicked", self._add_menu)
        head.append(add)
        left.append(head)
        self._list = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.SINGLE)
        self._list.connect("row-selected", self._row_selected)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(self._list)
        left.append(sw)
        self.append(left)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        # ---- droite : aperçu + outils ----
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                        margin_start=12, margin_end=12, hexpand=True)
        tools = Gtk.Box(spacing=6)
        self._title = Gtk.Label(css_classes=["title-3"], hexpand=True, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        tools.append(self._title)
        ren = Gtk.Button(icon_name="document-edit-symbolic", css_classes=["flat"], tooltip_text="Renommer")
        ren.connect("clicked", self._rename_menu)
        rm = Gtk.Button(icon_name="user-trash-symbolic", css_classes=["flat"], tooltip_text="Supprimer le menu")
        rm.connect("clicked", self._remove_menu)
        tools.append(ren); tools.append(rm)
        right.append(tools)

        # nombre d'outils : ajouter / supprimer / valeur directe
        items = Gtk.Box(spacing=6)
        items.append(Gtk.Label(label="Outils du menu", css_classes=["heading"], xalign=0))
        self._count = Gtk.SpinButton.new_with_range(MIN_ITEMS, MAX_ITEMS, 1)
        self._count.set_tooltip_text(f"Nombre d'outils ({MIN_ITEMS} à {MAX_ITEMS})")
        self._count.set_valign(Gtk.Align.CENTER)
        self._count.connect("value-changed", self._count_changed)
        items.append(self._count)
        spacer = Gtk.Box(hexpand=True)
        items.append(spacer)
        self._add_item = Gtk.Button(tooltip_text=f"Ajouter un outil vide à la fin du menu (max. {MAX_ITEMS})")
        self._add_item.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label="Ajouter un outil"))
        self._add_item.connect("clicked", lambda *_: self._insert_item(None))
        self._rm_item = Gtk.Button(tooltip_text=f"Supprimer le dernier outil (min. {MIN_ITEMS})")
        self._rm_item.set_child(Adw.ButtonContent(icon_name="list-remove-symbolic", label="Supprimer"))
        self._rm_item.connect("clicked", lambda *_: self._remove_item(None))
        items.append(self._add_item); items.append(self._rm_item)
        right.append(items)

        self._tools = [self._count, ren, rm, self._add_item, self._rm_item]
        self._preview = RadialPreview(self._edit_sector, self._sector_menu)
        right.append(self._preview)
        right.append(Gtk.Label(label="Clic gauche sur un secteur : modifier son action. Clic droit : insérer ou "
                                     "supprimer ce secteur. Les secteurs sont numérotés dans le sens horaire "
                                     "à partir du haut.", css_classes=["dim-label", "caption"],
                               wrap=True, justify=Gtk.Justification.CENTER))
        self.append(right)

        # popover contextuel d'un secteur
        self._popover = Gtk.Popover(has_arrow=True)
        self._popover.set_parent(self._preview)
        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._pop_title = Gtk.Label(css_classes=["heading"], xalign=0, margin_bottom=4)
        pbox.append(self._pop_title)
        for label, icon, cb in (("Modifier l'action…", "document-edit-symbolic", self._pop_edit),
                                ("Insérer un outil avant", "go-up-symbolic", self._pop_insert_before),
                                ("Insérer un outil après", "go-down-symbolic", self._pop_insert_after),
                                ("Vider ce secteur", "edit-clear-symbolic", self._pop_clear),
                                ("Supprimer ce secteur", "list-remove-symbolic", self._pop_remove)):
            b = Gtk.Button(css_classes=["flat"], halign=Gtk.Align.FILL)
            b.set_child(Adw.ButtonContent(icon_name=icon, label=label, halign=Gtk.Align.START))
            b.connect("clicked", cb)
            pbox.append(b)
            if label.startswith("Supprimer"):
                self._pop_remove_btn = b
            if label.startswith("Insérer"):
                setattr(self, "_pop_insert_btn_" + ("before" if "avant" in label else "after"), b)
        self._popover.set_child(pbox)
        self._pop_index = -1
        # le popover est parenté manuellement : le détacher quand l'aperçu disparaît
        self._preview.connect("destroy", lambda *_: self._popover.unparent())

    # ---- API ------------------------------------------------------------------
    def set_profile(self, profile: Profile):
        self._profile = profile
        self._current = None
        self._app = app_for_profile(profile)
        self.refresh_settings()
        self._refresh_list()

    def refresh(self):
        self._refresh_list(keep=True)

    def refresh_settings(self):
        """Réglages effectifs du profil modifiés (page Réglages avancés) : opacité de l'aperçu."""
        if self._profile is None or self._settings_for is None:
            return
        try:
            eff = self._settings_for(self._profile)
            self._preview.set_opacity(getattr(eff, "radial_opacity", 0.92))
            self._preview.set_display(getattr(eff, "radial_show_labels", True), getattr(eff, "radial_show_icons", True))
        except Exception:  # pragma: no cover
            pass

    @property
    def current_menu(self) -> Optional[RadialMenu]:
        if self._profile and self._current:
            return self._profile.radial_menus.get(self._current)
        return None

    # ---- liste ------------------------------------------------------------------
    def _refresh_list(self, keep=False):
        prev = self._current if keep else None
        while (row := self._list.get_row_at_index(0)) is not None:
            self._list.remove(row)
        names = list(self._profile.radial_menus) if self._profile else []
        for name in names:
            menu = self._profile.radial_menus[name]
            row = Adw.ActionRow(title=name, subtitle=f"{len(menu.items)} outils", activatable=True)
            row.add_prefix(Gtk.Image.new_from_icon_name("view-more-symbolic"))
            row.name_ = name
            self._list.append(row)
        target = prev if prev in names else (names[0] if names else None)
        if target is not None:
            i = names.index(target)
            self._list.select_row(self._list.get_row_at_index(i))
        else:
            self._show_menu(None)

    def _row_selected(self, _lb, row):
        self._show_menu(getattr(row, "name_", None) if row else None)

    def _show_menu(self, name):
        self._current = name
        menu = self._profile.radial_menus.get(name) if (self._profile and name) else None
        self._preview.set_menu(menu, self._app, name or "")
        self._title.set_label(name or "Aucun menu")
        for t in self._tools:
            t.set_sensitive(menu is not None)
        if menu is not None:
            self._sync_count_widgets(len(menu.items))

    def _sync_count_widgets(self, n: int):
        self._count.handler_block_by_func(self._count_changed)
        self._count.set_value(n)
        self._count.handler_unblock_by_func(self._count_changed)
        self._add_item.set_sensitive(n < MAX_ITEMS)
        self._rm_item.set_sensitive(n > MIN_ITEMS)

    # ---- nombre d'outils ---------------------------------------------------------
    def _items_changed(self):
        """Après toute modification de la liste d'outils du menu courant."""
        menu = self.current_menu
        if menu is not None:
            self._sync_count_widgets(len(menu.items))
        self._preview.menu_changed()
        self._on_change()
        # mettre à jour le sous-titre « N outils » sans reconstruire la liste
        i = 0
        while (row := self._list.get_row_at_index(i)) is not None:
            m = self._profile.radial_menus.get(getattr(row, "name_", ""))
            if m is not None:
                row.set_subtitle(f"{len(m.items)} outils")
            i += 1

    def set_count(self, n: int):
        """Fixe le nombre d'outils du menu courant (tronque ou complète par des actions vides)."""
        menu = self.current_menu
        if menu is None:
            return
        n = max(MIN_ITEMS, min(MAX_ITEMS, int(n)))
        if len(menu.items) == n:
            self._sync_count_widgets(n)
            return
        if len(menu.items) > n:
            menu.items = menu.items[:n]
        else:
            menu.items = menu.items + [Action() for _ in range(n - len(menu.items))]
        self._items_changed()

    def _count_changed(self, spin):
        self.set_count(int(spin.get_value()))

    def _insert_item(self, index: Optional[int], action: Optional[Action] = None):
        """Insère un outil (vide par défaut) à `index` (None = à la fin)."""
        menu = self.current_menu
        if menu is None or len(menu.items) >= MAX_ITEMS:
            return
        if index is None or index > len(menu.items):
            index = len(menu.items)
        menu.items.insert(index, action or Action())
        self._items_changed()

    def _remove_item(self, index: Optional[int]):
        """Supprime l'outil `index` (None = le dernier) ; le secteur disparaît."""
        menu = self.current_menu
        if menu is None or len(menu.items) <= MIN_ITEMS:
            return
        if index is None:
            index = len(menu.items) - 1
        if 0 <= index < len(menu.items):
            del menu.items[index]
            self._items_changed()

    # ---- secteurs ----------------------------------------------------------------
    def _edit_sector(self, i):
        menu = self.current_menu
        if menu is None or i >= len(menu.items):
            return

        def apply(a):
            if i < len(menu.items):
                menu.items[i] = a
            self._preview.menu_changed()
            self._on_change()
        ActionEditor(menu.items[i], self._profile, f"Secteur {i + 1} — {self._current}", apply).present(self)

    def _sector_menu(self, i, x, y):
        menu = self.current_menu
        if menu is None or i >= len(menu.items):
            return
        self._pop_index = i
        self._pop_title.set_label(f"Secteur {i + 1} : {action_summary(menu.items[i])}")
        n = len(menu.items)
        self._pop_remove_btn.set_sensitive(n > MIN_ITEMS)
        self._pop_insert_btn_before.set_sensitive(n < MAX_ITEMS)
        self._pop_insert_btn_after.set_sensitive(n < MAX_ITEMS)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self._popover.set_pointing_to(rect)
        self._popover.popup()

    def _pop_edit(self, *_):
        self._popover.popdown()
        self._edit_sector(self._pop_index)

    def _pop_insert_before(self, *_):
        self._popover.popdown()
        self._insert_item(self._pop_index)

    def _pop_insert_after(self, *_):
        self._popover.popdown()
        self._insert_item(self._pop_index + 1)

    def _pop_clear(self, *_):
        self._popover.popdown()
        menu = self.current_menu
        if menu is not None and 0 <= self._pop_index < len(menu.items):
            menu.items[self._pop_index] = Action()
            self._preview.menu_changed()
            self._on_change()

    def _pop_remove(self, *_):
        self._popover.popdown()
        self._remove_item(self._pop_index)

    # ---- menus -------------------------------------------------------------------
    def _add_menu(self, *_):
        self._name_dialog("Nouveau menu radial", "", self._create_menu)

    def _create_menu(self, name):
        base = slugify(name) if name else "menu"
        uid, k = base, 2
        while uid in self._profile.radial_menus:
            uid, k = f"{base}_{k}", k + 1
        self._profile.radial_menus[uid] = RadialMenu([Action() for _ in range(DEFAULT_ITEMS)])
        self._current = uid
        self._on_change()
        self.refresh()

    def _rename_menu(self, *_):
        if not self._current:
            return
        self._name_dialog("Renommer le menu", self._current, self._do_rename)

    def _do_rename(self, name):
        new = slugify(name)
        old = self._current
        if not new or new == old or new in self._profile.radial_menus:
            return
        menus = self._profile.radial_menus
        self._profile.radial_menus = {(new if k == old else k): v for k, v in menus.items()}
        for act in self._profile.buttons.values():   # garder les références des boutons
            if act.type == "radial" and act.value == old:
                act.value = new
        self._current = new
        self._on_change()
        self.refresh()

    def _remove_menu(self, *_):
        if not self._current:
            return
        d = Adw.AlertDialog(heading=f"Supprimer le menu « {self._current} » ?",
                            body="Les boutons qui l'utilisent n'ouvriront plus rien.")
        d.add_response("cancel", "Annuler")
        d.add_response("delete", "Supprimer")
        d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        d.connect("response", self._remove_response)
        d.present(self)

    def _remove_response(self, _d, resp):
        if resp == "delete" and self._current in self._profile.radial_menus:
            del self._profile.radial_menus[self._current]
            self._current = None
            self._on_change()
            self.refresh()

    def _name_dialog(self, heading, initial, cb):
        d = Adw.AlertDialog(heading=heading, body="Le nom sert d'identifiant (lettres, chiffres, _).")
        entry = Gtk.Entry(text=initial, activates_default=True, placeholder_text="ex. vues")
        d.set_extra_child(entry)
        d.add_response("cancel", "Annuler")
        d.add_response("ok", "Valider")
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")
        d.connect("response", lambda _d, r: cb(entry.get_text().strip()) if r == "ok" else None)
        d.present(self)
        entry.grab_focus()
