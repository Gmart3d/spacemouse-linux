// SpaceMouse Focus : publie la fenêtre active sur le bus de session.
// Interface : org.spacemouse.Focus sur /org/spacemouse/Focus
//   propriétés : WmClass (s), Title (s), Pid (i)
//   signal     : FocusChanged(s wm_class, s title, i pid)
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const IFACE = `
<node>
  <interface name="org.spacemouse.Focus">
    <property name="WmClass" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Pid" type="i" access="read"/>
    <method name="Get">
      <arg type="s" name="wm_class" direction="out"/>
      <arg type="s" name="title" direction="out"/>
      <arg type="i" name="pid" direction="out"/>
    </method>
    <method name="GetPointer">
      <arg type="i" name="x" direction="out"/>
      <arg type="i" name="y" direction="out"/>
    </method>
    <method name="MoveWindowToPointer">
      <arg type="s" name="title_prefix" direction="in"/>
      <arg type="b" name="done" direction="out"/>
    </method>
    <signal name="FocusChanged">
      <arg type="s" name="wm_class"/>
      <arg type="s" name="title"/>
      <arg type="i" name="pid"/>
    </signal>
  </interface>
</node>`;

export default class SpaceMouseFocus extends Extension {
    enable() {
        this._wmClass = ''; this._title = ''; this._pid = 0;
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE, this);
        this._dbus.export(Gio.DBus.session, '/org/spacemouse/Focus');
        this._nameId = Gio.bus_own_name(Gio.BusType.SESSION, 'org.spacemouse.Focus',
            Gio.BusNameOwnerFlags.NONE, null, null, null);
        this._focusId = global.display.connect('notify::focus-window', () => this._update());
        this._titleId = 0;
        this._update();
    }

    disable() {
        if (this._focusId) { global.display.disconnect(this._focusId); this._focusId = 0; }
        this._disconnectTitle();
        if (this._nameId) { Gio.bus_unown_name(this._nameId); this._nameId = 0; }
        if (this._dbus) { this._dbus.unexport(); this._dbus = null; }
    }

    _disconnectTitle() {
        if (this._titleId && this._titleWin) {
            try { this._titleWin.disconnect(this._titleId); } catch (e) {}
        }
        this._titleId = 0; this._titleWin = null;
    }

    _update() {
        const win = global.display.focus_window;
        this._disconnectTitle();
        let wmClass = '', title = '', pid = 0;
        if (win) {
            wmClass = win.get_wm_class() ?? '';
            title = win.get_title() ?? '';
            pid = win.get_pid?.() ?? 0;
            this._titleWin = win;
            this._titleId = win.connect('notify::title', () => this._update());
        }
        if (wmClass === this._wmClass && title === this._title && pid === this._pid) return;
        this._wmClass = wmClass; this._title = title; this._pid = pid;
        this._dbus.emit_property_changed('WmClass', new GLib.Variant('s', wmClass));
        this._dbus.emit_property_changed('Title', new GLib.Variant('s', title));
        this._dbus.emit_property_changed('Pid', new GLib.Variant('i', pid));
        this._dbus.emit_signal('FocusChanged', new GLib.Variant('(ssi)', [wmClass, title, pid]));
    }

    get WmClass() { return this._wmClass; }
    get Title() { return this._title; }
    get Pid() { return this._pid; }
    Get() { return [this._wmClass, this._title, this._pid]; }

    GetPointer() {
        const [x, y] = global.get_pointer();
        return [x, y];
    }

    // Centre sous le pointeur la fenêtre dont le titre commence par title_prefix
    // (utilisé pour les menus radiaux du SpaceMouse : sous Wayland, seule la
    // coquille GNOME peut positionner une fenêtre).
    MoveWindowToPointer(titlePrefix) {
        const [px, py] = global.get_pointer();
        const wins = global.get_window_actors().map(a => a.meta_window);
        for (const w of wins) {
            const t = w.get_title() ?? '';
            if (!t.startsWith(titlePrefix)) continue;
            const r = w.get_frame_rect();
            const mon = w.get_work_area_current_monitor();
            let x = px - r.width / 2, y = py - r.height / 2;
            x = Math.max(mon.x, Math.min(x, mon.x + mon.width - r.width));
            y = Math.max(mon.y, Math.min(y, mon.y + mon.height - r.height));
            w.move_frame(true, Math.round(x), Math.round(y));
            return true;
        }
        return false;
    }
}
