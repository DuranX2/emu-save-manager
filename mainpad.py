"""mainpad.py - controller navigation for the Emulator Save Manager's main window.

The console-style managers already work with a controller (ui_console + gamepad). This gives the
main window the same: no extra packages, the same XInput / joystick backends.

  Up / Down      move in the focused list (emulators, saves, backups)
  Left / Right   switch between those lists
  A              emulators: go to the saves · saves: back up the selected · backups: restore
  B              back to the emulators list
  X              saves: add or remove the current save from the selection
  Y (menu)       an action menu: sync, back up, restore, Save History, Cloud Sync, the managers …,
                 and "Saves and backups" for the window's other buttons (Locations, delete / export /
                 import a backup, the backup folder, custom emulators)
  LB / RB        previous / next emulator, from anywhere
  View           group saves by game on / off
  Right stick    scroll the focused list, text or covers up / down (in any of the app's windows)

The app's other windows and questions (backup note, "Restore … Continue?") work too: the
D-pad moves between their buttons and fields, A presses, B cancels; Left / Right change a
dropdown's or number box's value; in Tk's file and folder pickers the D-pad moves through the
list and LB / RB move on to the other fields. A question box works even when the window system
hasn't given it the keyboard focus (Steam Deck Game Mode). A window with its own controller
handling (the console-style views) is left to that handling.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import gamepad

ZONES = ("emulators", "saves", "backups")


class AppPad(gamepad.Navigator):
    """A Navigator that follows focus across the app's windows instead of one window."""

    def __init__(self, app, callback, backend="auto"):
        self.app = app
        super().__init__(app, callback, backend=backend, keys=False)

    def _focused(self):
        return focus_window(self.app) is not None


def focus_path(app) -> str:
    """The Tk path of the focused window in this app ('' if none). Works for Tk's own question
    boxes too, which aren't Python widgets.
    A question box or other modal window doesn't always get the keyboard focus from the window
    system (Steam Deck Game Mode, or no window manager at all): Tk then reports no focus, and the
    controller did nothing until the box went away. A window that holds the grab is modal and in
    front, so it counts as focused, at the widget Tk last focused in it."""
    try:
        f = str(app.tk.call("focus"))
        if f:
            return f
        grab = str(app.tk.eval("grab current"))         # eval: a plain string, not a Tcl object
        if grab:
            top = str(app.tk.call("winfo", "toplevel", grab))
            return str(app.tk.call("focus", "-lastfor", top)) or top
    except tk.TclError:
        pass
    return ""


def focus_window(app):
    """The path of the app's toplevel that has focus ('.' is the main window), or None when no
    window of the app has focus or another Navigator handles that window."""
    f = focus_path(app)
    if not f:
        return None
    try:
        top = str(app.tk.call("winfo", "toplevel", f))
    except tk.TclError:
        return None
    for nav in list(gamepad.Navigator.active):
        if isinstance(nav, AppPad) or not nav.running:
            continue
        try:
            if str(nav.widget.winfo_toplevel()) == top:
                return None
        except tk.TclError:
            continue
    return top


class PadBase:
    """Controller handling for one app window: other windows and questions get dialog_action,
    an open ActionMenu gets the presses, and everything else goes to self._<action>()."""
    HINTS = {}

    def __init__(self, app, zone, backend="auto"):
        self.app = app
        self.zone = zone
        self.menu = None                      # ActionMenu while open
        self.marking = False
        self.nav = AppPad(app, self.act, backend=backend)
        self.hint = None

    def show_hint(self):
        if self.hint is not None and self.zone in self.HINTS:
            self.hint.config(text="🎮 " + self.HINTS[self.zone])

    def open_menu(self, title, items):
        self.menu = ActionMenu(self.app, items, on_close=self._menu_closed, title=title)

    def _menu_closed(self):
        self.menu = None
        self.focus(self.zone)

    def focus(self, zone):
        self.zone = zone
        self.show_hint()

    @property
    def connected(self):
        """A controller is plugged in (or, for a backend that can't tell, could be)."""
        b = self.nav.backend
        if b is None:
            return False
        present = getattr(b, "present", None)
        return bool(present()) if present else True

    def watch_hint(self, label, every_ms=2000, **pack):
        """Show the controller hints in `label` while a controller is connected."""
        self.hint = label
        shown = False

        def check():
            nonlocal shown
            if not self.nav.running:
                return
            now = self.connected
            try:
                if now and not shown:
                    label.pack(**(pack or {"side": "left", "padx": (16, 0)}))
                    self.show_hint()
                elif shown and not now:
                    label.pack_forget()
                shown = now
                self.app.after(every_ms, check)
            except tk.TclError:
                pass                                  # window closed
        check()

    def stop(self):
        self.nav.stop()

    # ---- dispatch ---------------------------------------------------------------
    def act(self, action):
        top = focus_window(self.app)
        if top is None:
            return
        if action in ("scroll_up", "scroll_down"):
            scroll_window(self.app, top, -1 if action == "scroll_up" else 1)
            return
        if top != str(self.app):
            dialog_action(self.app, top, action)
            return
        if self.menu is not None:
            while getattr(self.menu, "next", None) is not None:   # a submenu took the menu's place
                self.menu = self.menu.next
            self.menu.act(action)
            return
        getattr(self, "_" + action, lambda: None)()


class MainPad(PadBase):
    """Attach to the main window: MainPad(app). app needs emu_list, save_tree, backup_tree,
    on_select_emulator, backup_selected, backup_all, restore_selected and the open_* methods."""
    HINTS = {"emulators": "A: saves   LB/RB: emulator   Y: menu",
             "saves": "A: back up selected   X: select   B: emulators   Y: menu",
             "backups": "A: restore   B: emulators   Y: menu"}

    def __init__(self, app, backend="auto"):
        super().__init__(app, "emulators", backend=backend)

    def widget(self, zone=None):
        return {"emulators": self.app.emu_list, "saves": self.app.save_tree,
                "backups": self.app.backup_tree}[zone or self.zone]

    def focus(self, zone):
        if zone != self.zone:
            self.marking = False
        self.zone = zone
        w = self.widget()
        w.focus_set()
        if zone != "emulators" and not w.selection():
            kids = w.get_children()
            if kids:
                w.selection_set(kids[0])
                w.focus(kids[0])
                w.see(kids[0])
        self.show_hint()

    # ---- actions ----------------------------------------------------------------
    def _up(self):
        self._move(-1)

    def _down(self):
        self._move(1)

    def _move(self, step):
        w = self.widget()
        if self.zone == "emulators":
            n = w.size()
            if not n:
                return
            cur = (w.curselection() or (0,))[0]
            new = max(0, min(n - 1, cur + step))
            if new != cur:
                w.selection_clear(0, "end")
                w.selection_set(new)
                w.activate(new)
                w.see(new)
                self.app.on_select_emulator()
            return
        rows = visible_rows(w)
        if not rows:
            return
        cur = w.focus() or (w.selection() or (rows[0],))[0]
        i = rows.index(cur) if cur in rows else 0
        new = rows[max(0, min(len(rows) - 1, i + step))]
        if not (self.zone == "saves" and self.marking):
            w.selection_set(new)
        w.focus(new)
        w.see(new)
        if self.zone == "saves" and self.marking:
            self._mark_status()

    def _left(self):
        i = ZONES.index(self.zone)
        self.focus(ZONES[max(0, i - 1)])

    def _right(self):
        i = ZONES.index(self.zone)
        self.focus(ZONES[min(len(ZONES) - 1, i + 1)])

    def _back(self):
        self.focus("emulators")

    def _ok(self):
        if self.zone == "emulators":
            self.focus("saves")
        elif self.zone == "saves":
            self.app.backup_selected()
        else:
            self.app.restore_selected()

    def _mark(self):
        if self.zone != "saves":
            return
        w = self.widget()
        cur = w.focus()
        if not cur:
            return
        if not self.marking:                      # the first X keeps the save it's on and starts marking
            w.selection_set(cur)
        elif cur in w.selection():
            w.selection_remove(cur)
        else:
            w.selection_add(cur)
        self.marking = bool(w.selection())
        self._mark_status()

    def _mark_status(self):
        w = self.widget("saves")
        n = len(w.selection())
        here = w.item(w.focus(), "text") or (w.item(w.focus(), "values") or [""])[0] if w.focus() else ""
        if hasattr(self.app, "set_status"):
            self.app.set_status(f"{n} selected · at: {here}   (X: select/unselect, A: back up the selected)"
                                if n else "Nothing selected")

    def _prev(self):
        self._switch_emulator(-1)

    def _next(self):
        self._switch_emulator(1)

    def _switch_emulator(self, step):
        zone = self.zone
        self.zone = "emulators"
        self._move(step)
        self.zone = zone
        if zone != "emulators":
            self.focus(zone)

    def _view(self):
        sl = getattr(self.app, "save_list", None)
        if sl is not None:
            sl.grouped.set(not sl.grouped.get())
            self.app._toggle_grouping()

    def _menu(self):
        self.open_menu("Actions", self.menu_items())

    def menu_items(self):
        a = self.app
        emu = a.current or "this emulator"
        items = [("Sync now (both ways)", self.sync_now),
                 ("Refresh", getattr(a, "refresh_all", None)),
                 (f"Back up all {emu} saves", a.backup_all),
                 ("Back up the selected saves", a.backup_selected),
                 ("Restore the selected backup", a.restore_selected),
                 ("Save History…", a.open_history),
                 ("Find empty saves…", getattr(a, "open_empty_saves", None)),
                 ("Cloud Sync…", a.open_cloud),
                 ("Cloud Sync conflicts…", getattr(a, "open_conflicts", None)),
                 ("PS2 Card Manager…", a.open_ps2_cards),
                 ("PS1 Card Manager…", a.open_ps1_cards),
                 ("GameCube Card Manager…", a.open_gc_cards),
                 ("Wii Save Manager…", a.open_wii_saves),
                 ("PSP Save Manager…", a.open_psp_saves),
                 ("RetroArch Save Manager…", a.open_ra_saves),
                 ("ROM Library…", getattr(a, "open_library", None)),
                 ("BIOS Vault…", a.open_bios_vault),
                 ("Check for updates…", getattr(a, "open_updates", None)),
                 ("Send logs to the cloud", getattr(a, "send_logs", None))]
        # the main window's other buttons, so the controller reaches all of them
        more = [("Locations…", getattr(a, "edit_locations", None)),
                ("Open the save folder", getattr(a, "open_save_folder", None)),
                ("Delete the selected backup", getattr(a, "delete_selected", None)),
                ("Export a copy of the selected backup…", getattr(a, "export_selected", None)),
                ("Import a backup…", getattr(a, "import_backup", None)),
                ("Change the backup folder…", getattr(a, "change_backup_dir", None)),
                ("Open the backup folder", getattr(a, "open_backup_dir", None)),
                ("Add a custom emulator…", getattr(a, "add_custom", None)),
                ("Remove the selected custom emulator", getattr(a, "remove_custom", None))]
        more = [(t, f) for t, f in more if f is not None]
        if more:
            items.insert(5, ("Saves and backups", more))
        return [(t, f) for t, f in items if f is not None]

    def sync_now(self):
        d = self.app.open_cloud()
        if d is not None:
            d.after(300, lambda: d.start("both"))


def visible_rows(tree):
    """Treeview rows in display order, children of open items included."""
    out = []

    def walk(parent):
        for iid in tree.get_children(parent):
            out.append(iid)
            if tree.item(iid, "open"):
                walk(iid)
    walk("")
    return out


# ---------------------------------------------------------------------------
# Scrolling (the right stick)
# ---------------------------------------------------------------------------
SCROLLABLE = {"Text", "Listbox", "Treeview", "Canvas"}
SCROLL_UNITS = {"Text": 3, "Listbox": 3, "Treeview": 3, "Canvas": 1}
SCROLLERS = {}            # widget path -> function(step); for widgets that draw as they scroll


def register_scroll(widget, func):
    """Scroll `widget` with func(step) (step -1 up, 1 down) instead of a plain yview."""
    SCROLLERS[str(widget)] = func


def _is_scroller(call, w, cls) -> bool:
    """A widget that scrolls (whether or not its content fits right now)."""
    if w in SCROLLERS:
        return True
    if cls not in SCROLLABLE:
        return False
    return cls != "Canvas" or bool(str(call(w, "cget", "-scrollregion")))   # else a drawing


def _can_scroll(call, w, cls) -> bool:
    """A scrolling widget whose content doesn't fit, so scrolling moves it."""
    if not _is_scroller(call, w, cls):
        return False
    if w in SCROLLERS:
        return True
    try:
        first, last = (float(x) for x in call(w, "yview"))
    except (tk.TclError, ValueError):
        return False
    return (first, last) != (0.0, 1.0)


def _scroll(call, w, step):
    if w in SCROLLERS:
        SCROLLERS[w](step)
    else:
        cls = str(call("winfo", "class", w))
        call(w, "yview", "scroll", step * SCROLL_UNITS.get(cls, 1), "units")


def scroll_window(app, top: str, step: int) -> bool:
    """Scroll what has focus in window `top` (or the widget it's inside); failing that, the largest
    scrolling area in the window. The selection doesn't move. True if something scrolled."""
    call = app.tk.call
    try:
        w = focus_path(app)
        while w and str(call("winfo", "toplevel", w)) == top:
            if _is_scroller(call, w, str(call("winfo", "class", w))):
                _scroll(call, w, step)                # a list that fits just doesn't move
                return True
            if w == top:
                break
            w = str(call("winfo", "parent", w))
        best, area = "", 0
        queue = [top]
        while queue:
            w = queue.pop(0)
            try:
                if str(call("winfo", "viewable", w)) != "1":
                    continue
                if _can_scroll(call, w, str(call("winfo", "class", w))):
                    a = int(call("winfo", "width", w)) * int(call("winfo", "height", w))
                    if a > area:
                        best, area = w, a
                queue.extend(str(c) for c in call("winfo", "children", w)
                             if str(call("winfo", "toplevel", c)) == top)
            except tk.TclError:
                continue
        if best:
            _scroll(call, best, step)
            return True
    except tk.TclError:
        pass                                          # the window went away meanwhile
    return False


# ---------------------------------------------------------------------------
# Other windows and questions
# ---------------------------------------------------------------------------
FOCUSABLE = {"Button", "TButton", "Checkbutton", "TCheckbutton", "Radiobutton", "TRadiobutton",
             "Entry", "TEntry", "TCombobox", "TSpinbox", "Spinbox", "Listbox", "Treeview"}
PRESSABLE = {"Button", "TButton", "Checkbutton", "TCheckbutton", "Radiobutton", "TRadiobutton"}


ARROWS = {"up": "<<PrevLine>>", "down": "<<NextLine>>", "left": "<<PrevChar>>", "right": "<<NextChar>>"}


def _step_value(app, f: str, cls: str, step: int) -> bool:
    """Left/Right on a dropdown or a number box: the previous / next value. True if handled."""
    call = app.tk.call
    if cls == "TCombobox":
        values = [str(v) for v in app.tk.splitlist(call(f, "cget", "-values"))]
        if not values or str(call(f, "cget", "-state")) == "disabled":
            return True
        cur = str(call(f, "get"))
        i = values.index(cur) if cur in values else (-1 if step > 0 else len(values))
        new = values[max(0, min(len(values) - 1, i + step))]
        if new != cur:
            call(f, "set", new)
            call("event", "generate", f, "<<ComboboxSelected>>")
        return True
    if cls == "TSpinbox":
        call("ttk::spinbox::Spin", f, step)
        return True
    if cls == "Spinbox":
        call(f, "invoke", "buttonup" if step > 0 else "buttondown")
        return True
    return False


def dialog_action(app, top: str, action: str):
    """In another window or question: D-pad moves between its buttons and fields, A presses,
    B cancels; Left/Right change a dropdown's or number box's value; lists that handle the arrow
    keys themselves (Tk's file and folder lists) get them, and LB/RB move on from there.
    Paths are used throughout (Tk's question boxes aren't Python widgets)."""
    call = app.tk.call
    f = focus_path(app)
    try:
        if not f or str(call("winfo", "toplevel", f)) != top or f == top:
            f = first_focusable(app, top)
            if not f:
                return
            call("focus", f)
            if action in ("up", "down", "left", "right", "prev", "next"):
                return
        cls = str(call("winfo", "class", f))
        # Tk's file / folder lists move on the virtual line / char events (sent straight to the
        # widget, so they work without the keyboard focus too)
        own_arrows = cls not in ("Listbox", "Treeview") and bool(str(call("bind", f, "<<NextLine>>")))
        if action in ("up", "down") and cls in ("Listbox", "Treeview"):
            call("event", "generate", f, "<Up>" if action == "up" else "<Down>")
        elif action in ARROWS and own_arrows:          # e.g. the folder list in Tk's folder picker
            call("event", "generate", f, ARROWS[action])
        elif action in ("left", "right") and _step_value(app, f, cls, -1 if action == "left" else 1):
            pass
        elif action in ("up", "left", "prev"):
            nxt = str(call("tk_focusPrev", f))
            if nxt:
                call("focus", nxt)
        elif action in ("down", "right", "next"):
            nxt = str(call("tk_focusNext", f))
            if nxt:
                call("focus", nxt)
        elif action == "ok":
            if cls in PRESSABLE:
                call(f, "invoke")
            else:
                call("event", "generate", f, "<Return>")
        elif action == "back":
            close_window(app, top, f)
    except tk.TclError:
        pass                                          # the window went away meanwhile


def first_focusable(app, top: str) -> str:
    call = app.tk.call
    queue = [top]
    while queue:
        w = queue.pop(0)
        try:
            cls = str(call("winfo", "class", w))
            if cls in FOCUSABLE and str(call("winfo", "viewable", w)) == "1":
                try:
                    state = str(call(w, "cget", "-state"))
                except tk.TclError:
                    state = "normal"
                if state != "disabled":
                    return w
            queue.extend(str(c) for c in call("winfo", "children", w))
        except tk.TclError:
            continue
    return ""


def close_window(app, top: str, focused: str = ""):
    """Escape where the window handles it (Tk's question boxes do), else its close button."""
    call = app.tk.call
    for w in (focused, top):
        script = str(call("bind", w, "<Escape>")) if w else ""
        if script and "%" not in script:
            # run what Escape does (e.g. ".__tk__messagebox.cancel invoke"): a generated key press
            # is lost when the window system hasn't given the window the keyboard focus
            app.tk.eval(script)
            return
        if script and str(call("focus")):              # a Python handler: needs a real key press,
            call("event", "generate", w, "<Escape>")   # which only arrives with the keyboard focus
            return
        if script:
            break                                      # no focus: close it as its close button would
    cmd = str(call("wm", "protocol", top, "WM_DELETE_WINDOW"))
    if cmd:
        app.tk.eval(cmd)
    else:
        call("destroy", top)


# ---------------------------------------------------------------------------
# The Y menu
# ---------------------------------------------------------------------------
class ActionMenu(tk.Frame):
    """A list of actions drawn over the main window (it stays in the window, so the controller
    keeps working): Up/Down choose, A runs, B or Y closes."""

    def __init__(self, app, items, on_close=None, title="Actions"):
        import apptheme
        dark = apptheme.is_library(app)
        edge, bg, fg, dim, sel = (("#2fb9a3", apptheme.PANEL, apptheme.TEXT, apptheme.DIM, apptheme.ACCENT_DARK)
                                  if dark else ("#1f2a44", "#f4f6fb", "#000000", "#555555", "#2f6fd6"))
        super().__init__(app, background=edge, padx=2, pady=2, highlightthickness=0)
        self.items = items
        self.on_close = on_close
        inner = tk.Frame(self, background=bg, padx=14, pady=10)
        inner.pack(fill="both", expand=True)
        tk.Label(inner, text=title, font=("TkDefaultFont", 13, "bold"), background=bg, foreground=fg,
                 anchor="w").pack(fill="x")
        self.lb = tk.Listbox(inner, height=min(len(items), 14), width=36, activestyle="none",
                             font=("TkDefaultFont", 12), exportselection=False, relief="flat",
                             highlightthickness=0, background=bg, foreground=fg,
                             selectbackground=sel, selectforeground="#fff")
        for t, f in items:
            self.lb.insert("end", t + ("  ▸" if isinstance(f, list) else ""))
        self.lb.pack(fill="both", expand=True, pady=(6, 6))
        self.lb.selection_set(0)
        self.lb.bind("<Double-1>", lambda e: self.act("ok"))
        self.lb.bind("<Return>", lambda e: self.act("ok"))
        self.lb.bind("<Escape>", lambda e: self.act("back"))
        tk.Label(inner, text="A: choose   B: close", background=bg, foreground=dim,
                 anchor="w").pack(fill="x")
        self.place(relx=0.5, rely=0.5, anchor="center")
        self.lift()
        self.lb.focus_set()

    def index(self):
        sel = self.lb.curselection()
        return sel[0] if sel else 0

    def act(self, action):
        n = len(self.items)
        if action in ("up", "down"):
            i = max(0, min(n - 1, self.index() + (-1 if action == "up" else 1)))
            self.lb.selection_clear(0, "end")
            self.lb.selection_set(i)
            self.lb.see(i)
        elif action == "ok":
            title, func = self.items[self.index()]
            if isinstance(func, list):                # a submenu: open it in this one's place
                cb, self.on_close = self.on_close, None
                master = self.master
                if self.winfo_exists():
                    self.destroy()
                self.next = ActionMenu(master, func, on_close=cb, title=title)   # the controller follows it
                return
            self.close()
            func()
        elif action in ("back", "menu", "context"):
            self.close()

    def close(self):
        if self.winfo_exists():
            self.destroy()
        if self.on_close:
            cb, self.on_close = self.on_close, None
            cb()
