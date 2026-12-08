"""g915-tray: tray icon + settings window for g915-lights (GTK 3 + Ayatana AppIndicator).

  g915-tray              tray icon (autostarted at login)
  g915-tray --settings   just the settings window

The tray never talks to the keyboard itself: it edits the daemon's config and
tells the daemon to reload (SIGHUP), so there is only ever one program sending
commands to the keyboard.
"""
import fcntl
import json
import os
import signal
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402

from . import configio, daemon  # noqa: E402
from . import keys as K  # noqa: E402
from .focus import FocusTracker  # noqa: E402

ICON_DIR = os.path.expanduser("~/.cache/g915-lights/icons")
BIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/bin"

# ---------------------------------------------------------------- keyboard layout
# (zone or None, label, x, y, w, h) in key units. ISO, Swedish legends.
LAYOUT = [(210, "logo", 0, 0, 1, 1), (153, "☀", 2, 0, 1, 1),
          (158, "⏮", 14.25, 0, 1, 1), (155, "⏯", 15.25, 0, 1, 1), (157, "⏭", 16.25, 0, 1, 1),
          (156, "🔇", 17.25, 0, 1, 1)]
LAYOUT += [(38, "Esc", 0, 1.25, 1, 1)]
for i in range(12):
    LAYOUT.append((55 + i, f"F{i + 1}", 2 + i + (i // 4) * 0.5, 1.25, 1, 1))
LAYOUT += [(67, "PrtSc", 15.25, 1.25, 1, 1), (68, "ScrLk", 16.25, 1.25, 1, 1), (69, "Pause", 17.25, 1.25, 1, 1)]
y = 2.5
LAYOUT.append((50, "§", 0, y, 1, 1))
for i, ch in enumerate("1234567890"):
    LAYOUT.append((K.KEYS[ch], ch, 1 + i, y, 1, 1))
LAYOUT += [(42, "+", 11, y, 1, 1), (43, "´", 12, y, 1, 1), (39, "⌫", 13, y, 2, 1),
           (70, "Ins", 15.25, y, 1, 1), (71, "Home", 16.25, y, 1, 1), (72, "PgUp", 17.25, y, 1, 1)]
y = 3.5
LAYOUT.append((40, "Tab", 0, y, 1.5, 1))
for i, ch in enumerate("QWERTYUIOP"):
    LAYOUT.append((K.KEYS[ch], ch, 1.5 + i, y, 1, 1))
LAYOUT += [(44, "Å", 11.5, y, 1, 1), (45, "¨", 12.5, y, 1, 1), (37, "Enter", 13.75, y, 1.25, 2),
           (73, "Del", 15.25, y, 1, 1), (74, "End", 16.25, y, 1, 1), (75, "PgDn", 17.25, y, 1, 1)]
y = 4.5
LAYOUT.append((54, "Caps", 0, y, 1.75, 1))
for i, ch in enumerate("ASDFGHJKL"):
    LAYOUT.append((K.KEYS[ch], ch, 1.75 + i, y, 1, 1))
LAYOUT += [(48, "Ö", 10.75, y, 1, 1), (49, "Ä", 11.75, y, 1, 1), (47, "'", 12.75, y, 1, 1)]
y = 5.5
LAYOUT += [(105, "Shift", 0, y, 1.25, 1), (97, "<", 1.25, y, 1, 1)]
for i, ch in enumerate("ZXCVBNM"):
    LAYOUT.append((K.KEYS[ch], ch, 2.25 + i, y, 1, 1))
LAYOUT += [(51, ",", 9.25, y, 1, 1), (52, ".", 10.25, y, 1, 1), (53, "-", 11.25, y, 1, 1),
           (109, "Shift", 12.25, y, 2.75, 1), (79, "↑", 16.25, y, 1, 1)]
y = 6.5
LAYOUT += [(104, "Ctrl", 0, y, 1.25, 1), (107, "Super", 1.25, y, 1.25, 1), (106, "Alt", 2.5, y, 1.25, 1),
           (41, "", 3.75, y, 6.25, 1), (110, "AltGr", 10, y, 1.25, 1), (None, "Fn", 11.25, y, 1.25, 1),
           (98, "Menu", 12.5, y, 1.25, 1), (108, "Ctrl", 13.75, y, 1.25, 1),
           (77, "←", 15.25, y, 1, 1), (78, "↓", 16.25, y, 1, 1), (76, "→", 17.25, y, 1, 1)]
UNIT = 40
PAD = 8

STATE_LABELS = {
    "ready": "Potion ready", "active": "Potion active / cooldown", "empty": "Quick slot empty",
    "health_ready": "Health potion ready", "health_active": "Health potion cooldown",
    "power_ready": "Forsaken power ready", "power_cooldown": "Forsaken power cooldown",
    "rested": "Rested", "notrested": "Not rested",
}


def rgba(c):
    r = Gdk.RGBA()
    r.parse(configio.hexcolor(c))
    return r


def from_rgba(r):
    return (round(r.red * 255) << 16) | (round(r.green * 255) << 8) | round(r.blue * 255)


def luminance(c):
    return 0.299 * ((c >> 16) & 255) + 0.587 * ((c >> 8) & 255) + 0.114 * (c & 255)


def read_status():
    """Daemon status, or None when it is not running (missing or stale file)."""
    try:
        with open(daemon.STATUS) as f:
            s = json.load(f)
    except (OSError, ValueError):
        return None
    import time
    return s if time.time() - s.get("time", 0) < 10 else None


def tell_daemon_reload():
    s = read_status()
    try:
        if s and s.get("pid"):
            os.kill(s["pid"], signal.SIGHUP)
            return
    except OSError:
        pass
    subprocess.run(["systemctl", "--user", "kill", "-s", "HUP", "g915-lights.service"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- keyboard widget
class KeyboardView(Gtk.DrawingArea):
    """Clickable keyboard. Click / drag selects keys; right-click picks a key's colour."""

    def __init__(self, on_select_changed, on_pick):
        super().__init__()
        self.base = 0
        self.painted = {}
        self.selected = set()
        self.on_select_changed = on_select_changed
        self.on_pick = on_pick
        self._drag_mode = None
        w = max(x + w for _, _, x, _, w, _ in LAYOUT)
        h = max(y + h for _, _, _, y, _, h in LAYOUT)
        self.set_size_request(int(w * UNIT + 2 * PAD), int(h * UNIT + 2 * PAD))
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK)
        self.connect("draw", self._draw)
        self.connect("button-press-event", self._press)
        self.connect("button-release-event", lambda *a: setattr(self, "_drag_mode", None))
        self.connect("motion-notify-event", self._motion)

    def set_colors(self, base, painted):
        self.base, self.painted = base, painted
        self.queue_draw()

    def color_of(self, z):
        return self.painted.get(z, self.base)

    def _key_at(self, x, y):
        for z, _, kx, ky, kw, kh in LAYOUT:
            if z is None:
                continue
            if PAD + kx * UNIT <= x < PAD + (kx + kw) * UNIT and PAD + ky * UNIT <= y < PAD + (ky + kh) * UNIT:
                return z
        return None

    def _press(self, _w, ev):
        z = self._key_at(ev.x, ev.y)
        if z is None:
            return
        if ev.button == 3:
            self.on_pick(self.color_of(z))
            return
        self._drag_mode = "remove" if z in self.selected else "add"
        self._apply(z)

    def _motion(self, _w, ev):
        if self._drag_mode:
            z = self._key_at(ev.x, ev.y)
            if z is not None:
                self._apply(z)

    def _apply(self, z):
        before = len(self.selected)
        (self.selected.add if self._drag_mode == "add" else self.selected.discard)(z)
        if len(self.selected) != before:
            self.queue_draw()
            self.on_select_changed()

    def _draw(self, _w, cr):
        cr.set_source_rgb(0.12, 0.12, 0.13)
        cr.paint()
        layout = PangoCairo.create_layout(cr)
        for z, label, kx, ky, kw, kh in LAYOUT:
            x, y = PAD + kx * UNIT + 2, PAD + ky * UNIT + 2
            w, h = kw * UNIT - 4, kh * UNIT - 4
            self._rounded(cr, x, y, w, h, 5)
            if z is None:
                cr.set_source_rgb(0.2, 0.2, 0.22)
                cr.fill()
                c = 0x777777
            else:
                c = self.color_of(z)
                cr.set_source_rgb(((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255)
                cr.fill_preserve()
                cr.set_source_rgb(0.35, 0.35, 0.38)
                cr.set_line_width(1)
                cr.stroke()
                if z in self.selected:
                    self._rounded(cr, x - 1, y - 1, w + 2, h + 2, 6)
                    cr.set_source_rgb(1, 1, 1)
                    cr.set_line_width(3)
                    cr.stroke()
                    self._rounded(cr, x + 2, y + 2, w - 4, h - 4, 4)
                    cr.set_source_rgb(0, 0, 0)
                    cr.set_line_width(1.5)
                    cr.stroke()
            fg = 0.0 if luminance(c) > 110 else 1.0
            cr.set_source_rgb(fg, fg, fg)
            layout.set_font_description(Pango.FontDescription.from_string("Sans 8" if len(label) > 2 else "Sans 10"))
            layout.set_text(label, -1)
            tw, th = layout.get_pixel_size()
            cr.move_to(x + (w - tw) / 2, y + (min(h, UNIT - 4) - th) / 2)
            PangoCairo.show_layout(cr, layout)

    @staticmethod
    def _rounded(cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -1.5708, 0)
        cr.arc(x + w - r, y + h - r, r, 0, 1.5708)
        cr.arc(x + r, y + h - r, r, 1.5708, 3.1416)
        cr.arc(x + r, y + r, r, 3.1416, 4.7124)
        cr.close_path()


# ---------------------------------------------------------------- settings window
class SettingsWindow(Gtk.Window):
    def __init__(self, focus=None, on_close=None):
        super().__init__(title="Keyboard lighting – G915 X LS TKL")
        self.set_default_size(900, 640)
        self.focus = focus
        self.on_close = on_close
        self.dirty = False
        self.loading = False
        self.connect("delete-event", self._closing)

        self.cfg = configio.load()
        self.cfg.setdefault("default", {"base": "#ffffff"})
        self.cfg.setdefault("profile", [])
        self.cfg.setdefault("power", {"dim_percent": 50, "battery_idle": 60, "battery_off": 300,
                                      "plugged_idle": 0, "plugged_off": 0})
        # working colours per profile: list parallel to [default] + profiles
        self.work = [self._work_of(p) for p in self._profiles()]
        self.current = 0

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(outer)
        nb = Gtk.Notebook()
        outer.pack_start(nb, True, True, 0)
        nb.append_page(self._lighting_page(), Gtk.Label(label="Lighting & profiles"))
        nb.append_page(self._power_page(), Gtk.Label(label="Power"))
        nb.append_page(self._mouse_page(), Gtk.Label(label="Mouse"))

        bar = Gtk.Box(spacing=8, margin=10)
        self.status_label = Gtk.Label(xalign=0)
        bar.pack_start(self.status_label, True, True, 0)
        self.revert_btn = Gtk.Button(label="Revert")
        self.revert_btn.connect("clicked", self._revert)
        self.save_btn = Gtk.Button(label="Save & apply")
        self.save_btn.get_style_context().add_class("suggested-action")
        self.save_btn.connect("clicked", lambda *_: self.save())
        bar.pack_end(self.save_btn, False, False, 0)
        bar.pack_end(self.revert_btn, False, False, 0)
        outer.pack_start(bar, False, False, 0)

        self._rebuild_profile_list()
        self._show_profile(0)
        self._set_dirty(False)
        self.show_all()
        self._update_state_section()

    # -- model helpers
    def _profiles(self):
        return [self.cfg["default"]] + self.cfg["profile"]

    @staticmethod
    def _work_of(p):
        return {"base": configio.parse_color(p.get("base", "#000000")), "painted": configio.zone_colors(p)}

    def _set_dirty(self, d=True):
        if self.loading:
            return
        self.dirty = d
        self.save_btn.set_sensitive(d)
        self.revert_btn.set_sensitive(d)
        self.status_label.set_text("Unsaved changes" if d else "Saved – the keyboard shows these settings")

    # -- lighting page
    def _lighting_page(self):
        page = Gtk.Box(spacing=10, margin=10)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        left.pack_start(Gtk.Label(label="Profiles (top wins)", xalign=0), False, False, 0)
        self.plist = Gtk.ListBox()
        self.plist.connect("row-selected", self._row_selected)
        sw = Gtk.ScrolledWindow()
        sw.set_size_request(170, -1)
        sw.add(self.plist)
        left.pack_start(sw, True, True, 0)
        btns = Gtk.Box(spacing=4)
        for label, cb, tip in [("+", self._add_profile, "New profile"), ("−", self._del_profile, "Delete profile"),
                               ("↑", lambda *_: self._move(-1), "Higher priority"),
                               ("↓", lambda *_: self._move(1), "Lower priority")]:
            b = Gtk.Button(label=label, tooltip_text=tip)
            b.connect("clicked", cb)
            btns.pack_start(b, True, True, 0)
        left.pack_start(btns, False, False, 0)
        page.pack_start(left, False, False, 0)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.pack_start(right, True, True, 0)

        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        self.name_entry = Gtk.Entry(hexpand=True)
        self.name_entry.connect("changed", self._name_changed)
        grid.attach(Gtk.Label(label="Name", xalign=0), 0, 0, 1, 1)
        grid.attach(self.name_entry, 1, 0, 2, 1)
        self.run_entry = Gtk.Entry(hexpand=True, placeholder_text="e.g. valheim.x86_64")
        self.run_entry.connect("changed", self._match_changed)
        grid.attach(Gtk.Label(label="While program runs", xalign=0), 0, 1, 1, 1)
        grid.attach(self.run_entry, 1, 1, 2, 1)
        self.focus_entry = Gtk.Entry(hexpand=True, placeholder_text="e.g. firefox, steam_app_")
        self.focus_entry.connect("changed", self._match_changed)
        grid.attach(Gtk.Label(label="While app has focus", xalign=0), 0, 2, 1, 1)
        grid.attach(self.focus_entry, 1, 2, 1, 1)
        pick = Gtk.Button(label="Open apps ▾", tooltip_text="Add the app id of an open window")
        pick.connect("clicked", self._pick_app)
        grid.attach(pick, 2, 2, 1, 1)
        self.match_widgets = [self.run_entry, self.focus_entry, pick]
        self.match_hint = Gtk.Label(xalign=0)
        self.match_hint.get_style_context().add_class("dim-label")
        grid.attach(self.match_hint, 0, 3, 3, 1)
        right.pack_start(grid, False, False, 0)

        tools = Gtk.Box(spacing=6)
        tools.pack_start(Gtk.Label(label="Other keys"), False, False, 0)
        self.base_btn = Gtk.ColorButton(tooltip_text="Colour of every key you haven't painted")
        self.base_btn.connect("color-set", self._base_set)
        tools.pack_start(self.base_btn, False, False, 0)
        tools.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 6)
        tools.pack_start(Gtk.Label(label="Paint"), False, False, 0)
        self.paint_btn = Gtk.ColorButton.new_with_rgba(rgba(0xFF0000))
        tools.pack_start(self.paint_btn, False, False, 0)
        for label, cb in [("Paint selected", self._paint_selected), ("Off", self._off_selected),
                          ("Reset", self._reset_selected)]:
            b = Gtk.Button(label=label)
            b.connect("clicked", cb)
            tools.pack_start(b, False, False, 0)
        tools.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 6)
        for label, cb in [("All", lambda *_: self._select(set(z for z, *_ in LAYOUT if z))),
                          ("None", lambda *_: self._select(set()))]:
            b = Gtk.Button(label=label)
            b.connect("clicked", cb)
            tools.pack_start(b, False, False, 0)
        right.pack_start(tools, False, False, 0)

        self.kbd = KeyboardView(self._selection_changed, lambda c: self.paint_btn.set_rgba(rgba(c)))
        right.pack_start(self.kbd, False, False, 0)
        self.sel_label = Gtk.Label(xalign=0)
        self.sel_label.get_style_context().add_class("dim-label")
        right.pack_start(self.sel_label, False, False, 0)

        self.state_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        right.pack_start(self.state_box, False, False, 0)
        self._selection_changed()
        return page

    def _rebuild_profile_list(self):
        for row in self.plist.get_children():
            self.plist.remove(row)
        for i, p in enumerate(self._profiles()):
            name = "Default" if i == 0 else p.get("name", f"Profile {i}")
            self.plist.add(Gtk.Label(label=name, xalign=0, margin=6))
        self.plist.show_all()
        row = self.plist.get_row_at_index(self.current)
        if row:
            self.plist.select_row(row)

    def _row_selected(self, _lb, row):
        if row is not None and row.get_index() != self.current:
            self._show_profile(row.get_index())

    def _show_profile(self, i):
        self.loading = True
        self.current = i
        p = self._profiles()[i]
        w = self.work[i]
        is_default = i == 0
        self.name_entry.set_text("Default (when no profile matches)" if is_default else p.get("name", ""))
        self.name_entry.set_sensitive(not is_default)
        self.run_entry.set_text(", ".join(p.get("when_running", [])))
        self.focus_entry.set_text(", ".join(p.get("when_focused", [])))
        for wdg in self.match_widgets:
            wdg.set_sensitive(not is_default)
        self.match_hint.set_text("Used whenever no other profile matches." if is_default else
                                 "Comma separated. Focus matches when the app id contains the text.")
        self.base_btn.set_rgba(rgba(w["base"]))
        self.kbd.selected = set()
        self.kbd.set_colors(w["base"], w["painted"])
        self.loading = False
        self._selection_changed()
        self._update_state_section()

    def _update_state_section(self):
        for c in self.state_box.get_children():
            self.state_box.remove(c)
        p = self._profiles()[self.current]
        if not p.get("state_colors"):
            return
        self.state_box.pack_start(Gtk.Label(
            label=f"Live key colours from the game mod ({p.get('state_file', '')}):", xalign=0), False, False, 0)
        grid = Gtk.Grid(column_spacing=8, row_spacing=4)
        for n, (state, col) in enumerate(p["state_colors"].items()):
            btn = Gtk.ColorButton.new_with_rgba(rgba(configio.parse_color(col)))
            btn.connect("color-set", self._state_color_set, state)
            grid.attach(btn, (n % 3) * 2, n // 3, 1, 1)
            grid.attach(Gtk.Label(label=STATE_LABELS.get(state, state), xalign=0), (n % 3) * 2 + 1, n // 3, 1, 1)
        self.state_box.pack_start(grid, False, False, 0)
        self.state_box.show_all()

    def _state_color_set(self, btn, state):
        self._profiles()[self.current]["state_colors"][state] = configio.hexcolor(from_rgba(btn.get_rgba()))
        self._set_dirty()

    def _name_changed(self, e):
        if self.loading or self.current == 0:
            return
        self._profiles()[self.current]["name"] = e.get_text().strip() or f"Profile {self.current}"
        row = self.plist.get_row_at_index(self.current)
        row.get_child().set_text(self._profiles()[self.current]["name"])
        self._set_dirty()

    def _match_changed(self, _e):
        if self.loading or self.current == 0:
            return
        p = self._profiles()[self.current]
        for key, entry in (("when_running", self.run_entry), ("when_focused", self.focus_entry)):
            vals = [s.strip() for s in entry.get_text().split(",") if s.strip()]
            if vals:
                p[key] = vals
            else:
                p.pop(key, None)
        self._set_dirty()

    def _pick_app(self, btn):
        menu = Gtk.Menu()
        apps = sorted({h["app_id"] for h in self.focus.handles.values() if h["app_id"]}) if self.focus else []
        if not apps:
            item = Gtk.MenuItem(label="(no windows found)")
            item.set_sensitive(False)
            menu.append(item)
        for a in apps:
            item = Gtk.MenuItem(label=a)
            item.connect("activate", self._add_app, a)
            menu.append(item)
        menu.show_all()
        menu.popup_at_widget(btn, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)

    def _add_app(self, _item, app):
        cur = [s.strip() for s in self.focus_entry.get_text().split(",") if s.strip()]
        if app not in cur:
            self.focus_entry.set_text(", ".join(cur + [app]))

    # -- painting
    def _selection_changed(self):
        n = len(self.kbd.selected)
        self.sel_label.set_text(f"{n} key(s) selected" if n else
                                "Click or drag over keys to select them · right-click a key to pick its colour")

    def _select(self, s):
        self.kbd.selected = s
        self.kbd.queue_draw()
        self._selection_changed()

    def _paint(self, color):
        w = self.work[self.current]
        for z in self.kbd.selected:
            if color is None:
                w["painted"].pop(z, None)
            else:
                w["painted"][z] = color
        self.kbd.set_colors(w["base"], w["painted"])
        self._set_dirty()

    def _paint_selected(self, *_):
        self._paint(from_rgba(self.paint_btn.get_rgba()))

    def _off_selected(self, *_):
        self._paint(0)

    def _reset_selected(self, *_):
        self._paint(None)

    def _base_set(self, btn):
        w = self.work[self.current]
        w["base"] = from_rgba(btn.get_rgba())
        self.kbd.set_colors(w["base"], w["painted"])
        self._set_dirty()

    # -- profile list editing
    def _add_profile(self, *_):
        self.cfg["profile"].append({"name": "New profile", "when_focused": [], "base": "#ffffff"})
        self.work.append({"base": 0xFFFFFF, "painted": {}})
        self.current = len(self.work) - 1
        self._rebuild_profile_list()
        self._show_profile(self.current)
        self._set_dirty()

    def _del_profile(self, *_):
        if self.current == 0:
            return
        p = self._profiles()[self.current]
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.OK_CANCEL, text=f"Delete profile “{p.get('name')}”?")
        ok = d.run() == Gtk.ResponseType.OK
        d.destroy()
        if not ok:
            return
        del self.cfg["profile"][self.current - 1]
        del self.work[self.current]
        self.current -= 1
        self._rebuild_profile_list()
        self._show_profile(self.current)
        self._set_dirty()

    def _move(self, delta):
        i, j = self.current, self.current + delta
        if i == 0 or j < 1 or j >= len(self.work):
            return
        pr = self.cfg["profile"]
        pr[i - 1], pr[j - 1] = pr[j - 1], pr[i - 1]
        self.work[i], self.work[j] = self.work[j], self.work[i]
        self.current = j
        self._rebuild_profile_list()
        self._set_dirty()

    # -- power / mouse pages
    def _spin(self, grid, row, label, section, key, lo, hi, step, hint=""):
        grid.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
        adj = Gtk.Adjustment(value=self.cfg[section].get(key, 0), lower=lo, upper=hi, step_increment=step)
        sb = Gtk.SpinButton(adjustment=adj, numeric=True)
        sb.connect("value-changed", lambda s: (self.cfg[section].__setitem__(key, int(s.get_value())),
                                               self._set_dirty()))
        grid.attach(sb, 1, row, 1, 1)
        h = Gtk.Label(label=hint, xalign=0)
        h.get_style_context().add_class("dim-label")
        grid.attach(h, 2, row, 1, 1)
        return sb

    def _power_page(self):
        g = Gtk.Grid(column_spacing=12, row_spacing=8, margin=16)
        self._spin(g, 0, "Brightness when idle (%)", "power", "dim_percent", 0, 100, 5)
        g.attach(Gtk.Label(label="<b>On battery</b>", use_markup=True, xalign=0), 0, 1, 3, 1)
        self._spin(g, 2, "Dim after (seconds)", "power", "battery_idle", 0, 3600, 15, "0 = never")
        self._spin(g, 3, "Lights off after (seconds)", "power", "battery_off", 0, 36000, 30, "0 = never")
        g.attach(Gtk.Label(label="<b>Charging / on the cable</b>", use_markup=True, xalign=0), 0, 4, 3, 1)
        self._spin(g, 5, "Dim after (seconds)", "power", "plugged_idle", 0, 3600, 15, "0 = never")
        self._spin(g, 6, "Lights off after (seconds)", "power", "plugged_off", 0, 36000, 30, "0 = never")
        return g

    def _mouse_page(self):
        g = Gtk.Grid(column_spacing=12, row_spacing=8, margin=16)
        m = self.cfg.get("mouse") or {}
        self._mouse_saved = {"name": m.get("name", "MX Vertical"), "dpi": int(m.get("dpi", 1600))}
        sw = Gtk.Switch(active=bool(m), halign=Gtk.Align.START)
        g.attach(Gtk.Label(label="Keep mouse DPI", xalign=0), 0, 0, 1, 1)
        g.attach(sw, 1, 0, 1, 1)
        name = Gtk.Entry(text=self._mouse_saved["name"])
        g.attach(Gtk.Label(label="Mouse name contains", xalign=0), 0, 1, 1, 1)
        g.attach(name, 1, 1, 1, 1)
        adj = Gtk.Adjustment(value=self._mouse_saved["dpi"], lower=200, upper=8000, step_increment=50)
        dpi = Gtk.SpinButton(adjustment=adj, numeric=True)
        g.attach(Gtk.Label(label="DPI", xalign=0), 0, 2, 1, 1)
        g.attach(dpi, 1, 2, 1, 1)

        def changed(*_):
            name.set_sensitive(sw.get_active())
            dpi.set_sensitive(sw.get_active())
            if sw.get_active():
                self.cfg["mouse"] = {"name": name.get_text().strip() or "MX Vertical", "dpi": int(dpi.get_value())}
            else:
                self.cfg.pop("mouse", None)
            self._set_dirty()
        sw.connect("notify::active", changed)
        name.connect("changed", changed)
        dpi.connect("value-changed", changed)
        name.set_sensitive(bool(m))
        dpi.set_sensitive(bool(m))
        return g

    # -- save / revert / close
    def save(self):
        for p, w in zip(self._profiles(), self.work):
            p["base"] = configio.hexcolor(w["base"])
            p["paint"] = configio.paint_groups(w["base"], w["painted"])
            if not p["paint"]:
                p.pop("paint")
        try:
            configio.save(self.cfg)
        except Exception as e:
            self.status_label.set_text(f"Could not save: {e}")
            return False
        tell_daemon_reload()
        self._set_dirty(False)
        return True

    def _revert(self, *_):
        self.cfg = configio.load()
        self.cfg.setdefault("default", {"base": "#ffffff"})
        self.cfg.setdefault("profile", [])
        self.work = [self._work_of(p) for p in self._profiles()]
        self.current = min(self.current, len(self.work) - 1)
        self._rebuild_profile_list()
        self._show_profile(self.current)
        self._set_dirty(False)

    def _closing(self, *_):
        if self.dirty:
            d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                                  text="Save your lighting changes?")
            d.add_buttons("Don't save", Gtk.ResponseType.NO, "Cancel", Gtk.ResponseType.CANCEL,
                          "Save", Gtk.ResponseType.YES)
            r = d.run()
            d.destroy()
            if r == Gtk.ResponseType.CANCEL or r == Gtk.ResponseType.DELETE_EVENT:
                return True
            if r == Gtk.ResponseType.YES and not self.save():
                return True
        if self.on_close:
            self.on_close()
        return False


# ---------------------------------------------------------------- tray
def make_icon(color, off=False):
    """Small keyboard glyph in the current colour. Returns the icon name."""
    os.makedirs(ICON_DIR, exist_ok=True)
    name = "g915-off" if off else f"g915-{color:06x}"
    path = os.path.join(ICON_DIR, name + ".svg")
    if not os.path.exists(path):
        fill = "#777777" if off else configio.hexcolor(color)
        keys = "".join(f'<rect x="{3 + c * 4}" y="{7 + r * 4}" width="3" height="3" rx="0.6" fill="{fill}"/>'
                       for r in range(3) for c in range(7) if not (r == 2 and 1 < c < 5))
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32">'
               f'<rect x="1" y="5" width="30" height="16" rx="2.5" fill="#1e1e20" stroke="#c8c8c8" stroke-width="1.2"/>'
               f'{keys}<rect x="11" y="15" width="10" height="3" rx="0.6" fill="{fill}"/></svg>')
        with open(path, "w") as f:
            f.write(svg)
    return name


def icon_color(profile):
    """Representative colour of a profile: its base, or its most common painted colour if base is dark."""
    def lit(c):  # visibly on (pure blue counts, black does not)
        return max((c >> 16) & 255, (c >> 8) & 255, c & 255) > 40
    base = configio.parse_color(profile.get("base", "#000000"))
    if lit(base):
        return base
    counts = {}
    for z, c in configio.zone_colors(profile).items():
        if lit(c):
            counts[c] = counts.get(c, 0) + 1
    return max(counts, key=counts.get) if counts else base


class Tray:
    def __init__(self):
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3 as AI
        self.AI = AI
        self.window = None
        self.focus = None
        self._start_focus()
        self.ind = AI.Indicator.new("g915-lights", make_icon(0x99C1F1), AI.IndicatorCategory.HARDWARE)
        self.ind.set_icon_theme_path(ICON_DIR)
        self.ind.set_status(AI.IndicatorStatus.ACTIVE)
        self.ind.set_title("Keyboard lighting")

        m = Gtk.Menu()
        self.m_profile = Gtk.MenuItem(label="…")
        self.m_profile.set_sensitive(False)
        self.m_info = Gtk.MenuItem(label="…")
        self.m_info.set_sensitive(False)
        m.append(self.m_profile)
        m.append(self.m_info)
        m.append(Gtk.SeparatorMenuItem())
        s = Gtk.MenuItem(label="Settings…")
        s.connect("activate", lambda *_: self.open_settings())
        m.append(s)
        self.m_enabled = Gtk.CheckMenuItem(label="Lighting control on")
        self.enabled_handler = self.m_enabled.connect("toggled", self._toggle)
        m.append(self.m_enabled)
        r = Gtk.MenuItem(label="Restart lighting service")
        r.connect("activate", lambda *_: subprocess.Popen(["systemctl", "--user", "restart", "g915-lights.service"]))
        m.append(r)
        m.append(Gtk.SeparatorMenuItem())
        q = Gtk.MenuItem(label="Quit tray icon")
        q.connect("activate", lambda *_: Gtk.main_quit())
        m.append(q)
        m.show_all()
        self.ind.set_menu(m)
        self.ind.set_secondary_activate_target(s)  # middle click opens settings
        self.refresh()
        GLib.timeout_add_seconds(2, self.refresh)

    def _start_focus(self):
        try:
            self.focus = FocusTracker()
            self.focus.connect()
            GLib.io_add_watch(self.focus.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._focus_io)
        except OSError:
            self.focus = None

    def _focus_io(self, *_):
        try:
            self.focus.process()
            return True
        except OSError:
            self.focus = None
            return False

    def refresh(self):
        s = read_status()
        running = s is not None and s.get("connected") is not None
        self.m_enabled.handler_block(self.enabled_handler)
        self.m_enabled.set_active(running)
        self.m_enabled.handler_unblock(self.enabled_handler)
        if not running:
            self.m_profile.set_label("Lighting service not running")
            self.m_info.set_label("Keyboard shows its own default effect")
            self.ind.set_icon_full(make_icon(0, off=True), "off")
            return True
        prof = s.get("profile") or "default"
        self.m_profile.set_label(f"Profile: {'Default' if prof == 'default' else prof}")
        bits = [f"via {s['via'].upper() if s.get('via') == 'usb' else 'wireless'}" if s.get("connected")
                else "keyboard not connected",
                "charging" if s.get("power") == "plugged" else "on battery"]
        if s.get("state") != "active":
            bits.append("dimmed" if s.get("state") == "idle" else "lights off (idle)")
        if s.get("mouse") and s["mouse"] != "not managed":
            bits.append(f"mouse {s['mouse']}")
        self.m_info.set_label(" · ".join(bits))
        cfg = configio.load()
        p = cfg.get("default", {}) if prof == "default" else next(
            (x for x in cfg.get("profile", []) if x.get("name") == prof), cfg.get("default", {}))
        try:
            col = icon_color(p)
        except Exception:
            col = 0x99C1F1
        self.ind.set_icon_full(make_icon(col), prof)
        return True

    def _toggle(self, item):
        if item.get_active():
            subprocess.Popen(["systemctl", "--user", "start", "g915-lights.service"])
        else:
            subprocess.Popen([os.path.join(BIN, "g915ctl"), "release"])
        GLib.timeout_add(1500, lambda: self.refresh() and False)

    def open_settings(self):
        if self.window is None:
            self.window = SettingsWindow(self.focus, on_close=lambda: setattr(self, "window", None))
        self.window.present()


def main():
    if "--settings" in sys.argv:
        focus = None
        try:
            focus = FocusTracker()
            focus.connect()
            GLib.io_add_watch(focus.fileno(), GLib.IO_IN, lambda *_: (focus.process(), True)[1])
        except OSError:
            focus = None
        win = SettingsWindow(focus)
        win.connect("destroy", Gtk.main_quit)
        Gtk.main()
        return 0
    lock = open(os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "g915-tray.lock"), "w")
    try:
        fcntl.lockf(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("g915-tray is already running")
        return 0
    Tray()
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
