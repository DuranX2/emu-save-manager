"""ROM Library window: browse a central ROM library, check games out to this machine and back in."""
from __future__ import annotations

import os
import platform
import sys
import queue as pyqueue
import logging
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import apptheme
import cloudsync
import libmeta as M
import libqueue as Q
import marquee
import romlibrary as L
import ui_covers as C

APP_NAME = "ROM Library"
SYSTEM = platform.system()
ALL = "__all__"
PART = "part:"                 # list rows for one disc or version inside a stack

FILTERS = ("All games", "On this machine", "Not on this machine", "Checked out elsewhere", "Favourites",
           "Only on this machine", "Missing cover", "Missing information", "Hidden")
ART_FILTERS = ("Missing cover", "Missing information")     # change as artwork is found or added
COLORS = dict(apptheme.STATUS)        # readable on the ROM Library's dark theme


def fmt_eta(sec):
    if sec is None:
        return ""
    sec = int(sec)
    if sec >= 3600:
        return f"{sec // 3600}h {sec % 3600 // 60:02d}m left"
    return f"{sec // 60}:{sec % 60:02d} left"


class TouchScroll:
    """Dragging a finger over a list scrolls it (touchscreens send no wheel events).  A tap that
    doesn't move still selects as usual; on_tap(event) is called for taps if given."""
    STEP = 24

    def __init__(self, tree, on_tap=None):
        self.tree, self.on_tap, self.d = tree, on_tap, None
        tree.bind("<ButtonPress-1>", self._press, add="+")
        tree.bind("<B1-Motion>", self._drag, add="+")
        tree.bind("<ButtonRelease-1>", self._release, add="+")
        for seq, step in (("<Button-4>", -1), ("<Button-5>", 1)):
            tree.bind(seq, lambda e, s=step: (tree.yview_scroll(s, "units"), "break")[1])
        tree.bind("<MouseWheel>", lambda e: (tree.yview_scroll(-1 if e.delta > 0 else 1, "units"), "break")[1])

    def _press(self, e):
        self.d = {"y": e.y, "moved": False, "heading": self.tree.identify_region(e.x, e.y) == "heading"}

    def _drag(self, e):
        d = self.d
        if not d or d["heading"]:
            return
        dy = e.y - d["y"]
        if abs(dy) >= self.STEP:
            rows = int(dy / self.STEP)
            self.tree.yview_scroll(-rows, "units")
            d["y"] += rows * self.STEP
            d["moved"] = True
        if d["moved"]:
            return "break"

    def _release(self, e):
        if self.d and not self.d["moved"] and not self.d["heading"] and self.on_tap:
            self.on_tap(e)

    @property
    def dragged(self):
        return bool(self.d and self.d["moved"])


class SaveManagerLink:
    """What the BIOS Vault needs from the Emulator Save Manager - its settings (the vault and its
    cloud sync live there), the emulators' folders and the backup folder - without its window."""

    def __init__(self):
        import autosync
        self.cfg, self.profiles, self._resolve = autosync.load_app()

    @property
    def backup_dir(self):
        return Path(self.cfg["backup_dir"])

    def resolve(self, emu):
        return self._resolve(emu)

    def save_cfg(self):
        import emu_save_manager as esm
        esm.save_config(self.cfg)

    def open_folder(self, path):
        import emu_save_manager as esm
        esm.open_folder(path)


class LibraryApp(tk.Tk):
    def __init__(self, cfg=None, autostart=True):
        super().__init__()
        self.title(APP_NAME)
        self.cfg = cfg if cfg is not None else L.load_config()
        import applog
        applog.setup(L.APP_DIR, "library")
        import updater
        applog.log.info("ROM Library %s starting on %s", updater.current_version() or "(dev)", SYSTEM)
        applog.catch_crashes(self)                  # errors in the window go to the log too
        self.watchdog = applog.Watchdog(self)
        self.watchdog.extra = self._health_extra         # Library numbers in the health line
        self.watchdog.start()
        try:
            import logsend                              # logs from a recent crash go to the cloud
            logsend.send_soon(self)
        except Exception:  # noqa
            pass
        self._draw_pending = None
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.compact = sh < 900
        self.geometry(f"{min(1180, sw - 20)}x{min(760, sh - 70)}")
        self.minsize(min(900, sw - 20), min(560, sh - 70))
        if self.compact and SYSTEM == "Linux":
            try:
                self.attributes("-zoomed", True)
            except tk.TclError:
                pass
        apptheme.apply_library(self)
        self._set_icon()
        self.lib = None
        self.q = None
        self.events = pyqueue.Queue()        # work done in threads -> handled on the Tk thread
        self.sort_col, self.sort_rev = "system", False
        self.system_sel = ALL
        self._q_seen = -1
        self._job_states = {}
        self._indexing = False
        self.meta = None                     # game information and artwork (libmeta.MetaStore)
        self.view = self.cfg.get("view", "covers")
        self.stacking = bool(self.cfg.get("stack", True))   # discs, regions and variants as one entry
        self.stacks = {}           # row key (a stack's lead) -> romlibrary.Stack, for stacks of 2+
        self.stack_of = {}         # member key -> its stack's row key
        self._override_keys = None  # set while a submenu acts on one disc or version
        self.tile_w = 140 if self.compact else 150
        self.images = C.ImageCache(self, self.tile_w, int(self.tile_w * 1.4))
        self.cover_shapes = C.CoverShapes(L.APP_DIR / "cover_shapes.json")
        self.scraper = None
        self.scrape_status = ""
        self.artwork_dialog = None
        self._esde = None
        self.bios = {}                       # system -> libbios.SystemBios
        self._bios_data = None               # (vault entries, emulator targets) on this machine
        self._bios_loading = False
        self._build()
        self.pad = None
        self._start_controller()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(200, self._poll)
        if autostart:
            self.after(100, self.start_library)
            self.after(1500, self._steam_art)

    def _steam_art(self):
        """Give the Steam shortcuts (this one and the Save Manager's) their artwork."""
        try:
            import steamshortcut
            if steamshortcut.refresh_art():
                self.set_status("Added the ROM Library's artwork to its Steam shortcut "
                                "(it shows in the library after Steam restarts).")
        except Exception:  # noqa - artwork must never get in the way
            pass

    def open_bios(self):
        """The BIOS Vault (moved here from the Save Manager; its settings stay in the Save Manager's)."""
        try:
            link = SaveManagerLink()
        except Exception as ex:  # noqa
            messagebox.showerror("BIOS", f"Couldn't read the Save Manager's settings: {ex}", parent=self)
            return None
        from ui_biosvault import BiosVaultDialog
        return BiosVaultDialog(link, master=self)

    def _start_controller(self):
        """Controller navigation in this window (and its questions). Off with "controller": false."""
        if not self.cfg.get("controller", True):
            return
        try:
            import libpad
            self.pad = libpad.LibraryPad(self)
        except Exception as ex:  # noqa - a controller problem must never stop the app
            print("Controller:", ex)
            self.pad = None
            return
        self.pad.watch_hint(self.pad_hint, side="right", padx=(0, 14))

    def open_checkup(self):
        """A report of entries that aren't games, duplicates and formats to convert (changes nothing)."""
        if not self.lib:
            messagebox.showinfo("Check-up", "Set up the library first (Settings…).", parent=self)
            return None
        from ui_libcheck import CheckupDialog
        return CheckupDialog(self)

    def show_keys(self, keys):
        """Show these entries in the main list: every system, no search or filter, selected."""
        self.v_search.set("")
        self.v_filter.set(FILTERS[0])
        systems = {self.lib.get(k).system for k in keys if self.lib.get(k)}
        self.system_sel = systems.pop() if len(systems) == 1 else ALL
        if self.sys_tree.exists(self.system_sel):
            self.sys_tree.selection_set(self.system_sel)
        self.fill_games()
        self._select([k for k in keys if self.lib.get(k)])
        self.lift()

    # ------------------------------------------------------------------ BIOS status
    def load_bios(self, then=None):
        """Read the BIOS Vault and this machine's emulators in the background, then show each
        system's BIOS status in the systems list."""
        if self._bios_loading or not self.lib:
            return
        self._bios_loading = True
        systems = {it.system for it in list(self.lib.items.values()) + list(self.lib.local.values())}

        def work():
            data, statuses = None, {}
            try:
                import libbios
                data = libbios.load(SaveManagerLink())
                statuses = libbios.status(systems, *data)
            except Exception as ex:  # noqa - BIOS status is extra information only
                print("BIOS status:", ex)
            self.events.put(("call", lambda: self._bios_ready(data, statuses, then)))
        threading.Thread(target=work, daemon=True).start()

    def _bios_ready(self, data, statuses, then=None):
        self._bios_loading = False
        if data is not None:
            self._bios_data, self.bios = data, statuses
            if self.lib:
                self.fill_systems()
        if then:
            then()

    def bios_after_checkout(self, systems):
        """A game was checked out: copy its system's BIOS from the vault if this machine lacks it."""
        if not self.cfg.get("bios_on_checkout", True):
            return
        want = [s for s in systems if self.bios.get(s) and self.bios[s].state == "copy"]
        if not want or not self._bios_data:
            return
        entries, targets = self._bios_data

        def work():
            import libbios
            done = []
            for s in want:
                try:
                    c = libbios.install_for(s, entries, targets, log=lambda m: None)
                except Exception as ex:  # noqa
                    self.events.put(("log", f"Couldn't copy the {L.system_name(s)} BIOS: {ex}"))
                    continue
                if c["installed"]:
                    done.append(f"{L.system_name(s)} ({c['installed']} file(s))")
            if done:
                self.events.put(("log", "Copied the BIOS from your BIOS Vault for " + ", ".join(done) + "."))
            self.events.put(("call", self.load_bios))
        threading.Thread(target=work, daemon=True).start()

    def _set_icon(self):
        try:
            import steamshortcut
            art = steamshortcut.art_dir("library")
            self._icons = [tk.PhotoImage(file=str(art / f"icon-{n}.png")) for n in (256, 64, 32, 16)
                           if (art / f"icon-{n}.png").is_file()]
            if self._icons:
                self.iconphoto(True, *self._icons)
        except Exception:  # noqa
            pass

    # ------------------------------------------------------------------ layout
    def _build(self):
        style = ttk.Style(self)
        rowh = 30 if self.compact else 22
        style.configure("Lib.Treeview", rowheight=rowh)
        if self.compact:              # thin: lists are dragged with a finger (TouchScroll) or the pad
            style.configure("Lib.Vertical.TScrollbar", arrowsize=16, width=16)
        sbstyle = "Lib.Vertical.TScrollbar" if self.compact else "Vertical.TScrollbar"

        top = ttk.Frame(self, padding=(10, 8, 10, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Library:").pack(side="left")
        self.loc_label = ttk.Label(top, text="(not set)", foreground=apptheme.DIM)
        self.loc_label.pack(side="left", padx=(4, 12))
        ttk.Button(top, text="Settings…", command=self.open_settings).pack(side="right")
        ttk.Button(top, text="BIOS…", command=self.open_bios).pack(side="right", padx=(0, 8))
        ttk.Button(top, text="Check-up…", command=self.open_checkup).pack(side="right", padx=(0, 8))
        ttk.Button(top, text="Artwork…", command=self.open_artwork).pack(side="right", padx=(0, 8))
        self.refresh_btn = ttk.Button(top, text="Refresh", command=self.refresh)
        self.refresh_btn.pack(side="right", padx=(0, 8))

        bar = ttk.Frame(self, padding=(10, 0, 10, 6))
        bar.pack(fill="x")
        ttk.Label(bar, text="Search:").pack(side="left")
        self.v_search = tk.StringVar()
        self.v_search.trace_add("write", lambda *a: self._schedule_fill())
        e = ttk.Entry(bar, textvariable=self.v_search, width=26)
        e.pack(side="left", padx=(4, 14))
        ttk.Label(bar, text="Show:").pack(side="left")
        self.v_filter = tk.StringVar(value=FILTERS[0])
        cb = ttk.Combobox(bar, textvariable=self.v_filter, values=FILTERS, state="readonly", width=22)
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.fill_games())
        ttk.Label(bar, text="View:").pack(side="left", padx=(14, 4))
        self.v_view = tk.StringVar(value=self.view)
        for val, text in (("covers", "Covers"), ("list", "List")):
            ttk.Radiobutton(bar, text=text, value=val, variable=self.v_view, style="Toolbutton",
                            command=lambda: self.set_view(self.v_view.get())).pack(side="left")
        self.v_stack = tk.BooleanVar(value=self.stacking)
        ttk.Checkbutton(bar, text="Stack discs & regions", variable=self.v_stack,
                        command=lambda: self.set_stacking(self.v_stack.get())).pack(side="left", padx=(10, 0))
        self.count_label = ttk.Label(bar, text="", foreground=apptheme.DIM)
        self.count_label.pack(side="right")
        self.pad_hint = ttk.Label(bar, text="", foreground=apptheme.ACCENT)   # shown with a controller

        pane = ttk.PanedWindow(self, orient="horizontal")
        pane.pack(fill="both", expand=True, padx=10)
        left = ttk.Frame(pane)
        self.sys_tree = ttk.Treeview(left, columns=("name", "count", "bios"), show="headings",
                                     selectmode="browse", style="Lib.Treeview")
        self.sys_tree.heading("name", text="System")
        self.sys_tree.heading("count", text="Games")
        self.sys_tree.heading("bios", text="BIOS")
        self.sys_tree.column("name", width=110, minwidth=80, stretch=True)
        self.sys_tree.column("count", width=56, anchor="e", stretch=False)
        self.sys_tree.column("bios", width=46, anchor="center", stretch=False)
        self.sys_tree.tag_configure("bios_missing", foreground=apptheme.AMBER)
        ssb = ttk.Scrollbar(left, orient="vertical", command=self.sys_tree.yview, style=sbstyle)
        self.sys_tree.configure(yscrollcommand=ssb.set)
        ssb.pack(side="right", fill="y")
        self.sys_tree.pack(side="left", fill="both", expand=True)
        self.sys_tree.bind("<<TreeviewSelect>>", self._on_system)
        self.sys_marquee = marquee.TreeMarquee(self.sys_tree, "name", ellipsize=True)   # names that don't fit
        self.sys_tree.bind("<Button-3>", self._system_context)
        TouchScroll(self.sys_tree)
        pane.add(left, weight=1)

        right = ttk.Frame(pane)
        self.list_frame = ttk.Frame(right)
        cols = ("fav", "title", "system", "size", "status")
        self.tree = ttk.Treeview(self.list_frame, columns=cols, show="tree headings", selectmode="extended",
                                 style="Lib.Treeview")
        self.tree.column("#0", width=24, minwidth=24, stretch=False)    # ▸ opens a stack
        widths = ({"title": 300, "system": 100, "size": 76, "status": 150} if self.compact else
                  {"title": 360, "system": 130, "size": 90, "status": 260})     # all fit on 1280 px
        for c, text, w, anchor in (("fav", "★", 34, "center"), ("title", "Game", widths["title"], "w"),
                                   ("system", "System", widths["system"], "w"), ("size", "Size", widths["size"], "e"),
                                   ("status", "Status", widths["status"], "w")):
            self.tree.heading(c, text=text, command=lambda c=c: self._sort(c))
            self.tree.column(c, width=w, anchor=anchor, stretch=c in ("title", "status"))
        for tag, color in COLORS.items():
            self.tree.tag_configure(tag, foreground=color)
        gsb = ttk.Scrollbar(self.list_frame, orient="vertical", command=self.tree.yview, style=sbstyle)
        self.tree.configure(yscrollcommand=gsb.set)
        gsb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._update_selection())
        self.title_marquee = marquee.TreeMarquee(self.tree, "title")     # the selected title, if cut
        self.tree.bind("<Configure>", lambda e: self._fit_list_columns(), add="+")
        self.tree.bind("<Double-1>", lambda e: self.show_details())
        self.tree.bind("<Return>", lambda e: self.show_details())      # a keyboard; A opens the action menu
        self.tree.bind("<Button-3>", self._games_context)
        self.games_touch = TouchScroll(self.tree)
        self.grid_view = C.CoverGrid(right, self, self.tile_w)
        self.grid_view.canvas.bind("<Button-3>", self._games_context)
        pane.add(right, weight=4)
        self.details_w = 300 if self.compact else 340
        self.details = C.DetailsPanel(pane, self, width=self.details_w)
        pane.add(self.details, weight=0)
        self.pane = pane
        self.set_view(self.view, refill=False)
        self.after(150, self._place_sashes)

        act = ttk.Frame(self, padding=(10, 6))
        act.pack(fill="x")
        self.act = act
        self.btn_out = ttk.Button(act, text="⬇ Check out", command=self.check_out)
        self.btn_in = ttk.Button(act, text="⬆ Check in", command=self.check_in)
        self.btn_add = ttk.Button(act, text="Add to library", command=self.add_to_library)
        self.btn_fav = ttk.Button(act, text="★ Favourite", command=self.toggle_favourite)
        self.btn_info = ttk.Button(act, text="Details…", command=self.show_details)
        for b in (self.btn_out, self.btn_in, self.btn_add, self.btn_fav, self.btn_info):
            b.pack(side="left", padx=(0, 8))
        self.sel_label = ttk.Label(act, text="", foreground=apptheme.DIM)
        self.sel_label.pack(side="left", padx=8)

        tf = ttk.LabelFrame(self, text="Transfers", padding=6)
        tf.pack(fill="x", padx=10)
        self.tf = tf
        qcols = ("game", "action", "progress", "status")
        self.qtree = ttk.Treeview(tf, columns=qcols, show="headings", height=3 if self.compact else 4,
                                  selectmode="browse", style="Lib.Treeview")
        for c, text, w in (("game", "Game", 360), ("action", "Action", 120), ("progress", "Progress", 90),
                           ("status", "Status", 360)):
            self.qtree.heading(c, text=text)
            self.qtree.column(c, width=w, anchor="e" if c == "progress" else "w", stretch=c in ("game", "status"))
        for tag, color in (("done", COLORS["here"]), ("failed", COLORS["failed"]), ("running", COLORS["busy"]),
                           ("cancelled", COLORS["elsewhere"])):
            self.qtree.tag_configure(tag, foreground=color)
        qsb = ttk.Scrollbar(tf, orient="vertical", command=self.qtree.yview, style=sbstyle)
        self.qtree.configure(yscrollcommand=qsb.set)
        qbtn = ttk.Frame(tf)
        qbtn.pack(side="right", fill="y", padx=(8, 0))
        ttk.Button(qbtn, text="Cancel", command=self.cancel_job).pack(fill="x")
        ttk.Button(qbtn, text="Cancel all", command=lambda: self.q and self.q.cancel_all()).pack(fill="x", pady=4)
        ttk.Button(qbtn, text="Clear finished", command=lambda: self.q and self.q.clear_finished()).pack(fill="x")
        qsb.pack(side="right", fill="y")
        self.qtree.pack(side="left", fill="x", expand=True)
        self.qtree.bind("<Double-1>", self._job_details)
        self.qtree.bind("<Return>", self._job_details)
        TouchScroll(self.qtree)

        bottom = ttk.Frame(self, padding=(10, 6, 10, 8))
        bottom.pack(fill="x")
        self.bottom = bottom
        self.space_bar = ttk.Progressbar(bottom, length=180, maximum=100)
        self.space_bar.pack(side="left")
        self.space_label = ttk.Label(bottom, text="")
        self.space_label.pack(side="left", padx=8)
        self.status = ttk.Label(bottom, text="", foreground=apptheme.DIM, anchor="e")
        self.status.pack(side="right", fill="x", expand=True)        # the room that's left, no more
        self.status_marquee = marquee.LabelMarquee(self.status)
        self._update_selection()
        self._arrange()

    def _arrange(self):
        """Hide what isn't needed: the button row in the cover view (the details panel has the buttons),
        and the transfers panel while nothing is queued."""
        busy = bool(self.q and self.q.snapshot())
        for w in (self.act, self.tf):
            w.pack_forget()
        if self.view == "list":
            self.act.pack(fill="x", before=self.bottom)
        if busy:
            self.tf.pack(fill="x", padx=10, before=self.bottom)

    COUNT_W = 56                  # the Games column's usual width; wider when the numbers need it
                                  # (on the Deck the counts are "12/345", so it stays narrow)

    def _place_sashes(self):
        try:
            self.pane.sashpos(0, (230 if self.compact else 260) + getattr(self, "_count_extra", 0))
            w = self.pane.winfo_width()
            if w > 600:
                self.pane.sashpos(1, w - self.details_w - 20)
                self._fit_grid_column()
        except tk.TclError:
            pass

    DETAILS_MIN = 260             # the details pane gives up to this much width to fit one more cover

    def _fit_list_columns(self):
        """The Game column takes what the others leave, so the shown columns fill the list exactly
        (hiding System on the Deck left a gap; on a narrow window Status was pushed off the edge)."""
        try:
            total = self.tree.winfo_width()
            if total < 200:
                return
            shown = [c for c in self.tree.cget("displaycolumns") if c != "#all"] or list(self.tree.cget("columns"))
            others = int(self.tree.column("#0", "width")) + sum(
                int(self.tree.column(c, "width")) for c in shown if c != "title")
            want = max(140, total - others - 4)
            if abs(int(self.tree.column("title", "width")) - want) > 2:
                self.tree.column("title", width=want)
        except tk.TclError:
            pass

    def _fit_grid_column(self):
        """If the covers fall a little short of one more column, take that from the details pane
        (down to DETAILS_MIN) rather than leaving a wide gap with only two covers across."""
        g = self.grid_view
        self.pane.update_idletasks()
        canvas_w = g.canvas.winfo_width()
        if canvas_w < 50:
            return
        step = g.tw + g.GAP
        cols = max(1, (canvas_w - g.GAP) // step)
        need = (cols + 1) * step + g.GAP - canvas_w
        details_now = self.pane.winfo_width() - self.pane.sashpos(1)
        if 0 < need <= details_now - self.DETAILS_MIN:
            self.pane.sashpos(1, self.pane.sashpos(1) + need)

    def set_view(self, view, refill=True):
        keep = self.selected() if refill else []
        self.view = view
        self.v_view.set(view)
        if view == "covers":
            self.list_frame.pack_forget()
            self.grid_view.pack(fill="both", expand=True)
        else:
            self.grid_view.pack_forget()
            self.list_frame.pack(fill="both", expand=True)
        if self.cfg.get("view") != view:
            self.cfg["view"] = view
            try:
                L.save_config(self.cfg)
            except OSError:
                pass
        if hasattr(self, "bottom"):
            self._arrange()
        if refill:
            self.fill_games()
            self._select(keep)

    def _select(self, keys):
        if self.view == "covers":
            keys = list(dict.fromkeys(self.stack_of.get(k, k) for k in keys))   # a disc selects its stack
            self.grid_view.set_selection(keys)
            if keys:
                self.grid_view.see(keys[0])
        else:
            rows = []
            for k in keys:
                lead = self.stack_of.get(k)
                if lead and not (k == lead and self.stacks[lead].versions[0] == [k]):
                    self.tree.item(lead, open=True)
                    k = PART + k
                rows.append(k)
            keys = [k for k in rows if self.tree.exists(k)]
            self.tree.selection_set(keys)
            if keys:
                self.tree.see(keys[0])
        self._update_selection()

    # ------------------------------------------------------------------ artwork
    def display_title(self, key):
        rec = self.meta.get(key) if self.meta else {}
        if rec.get("title"):
            return rec["title"]
        title = self.lib.get(key).title
        return L.version_label(title) if key in self.stacks else title    # a stack: no disc number

    def active_job(self, key):
        return self._active_job(key)

    def on_image(self, key):
        if self.view == "covers":
            self.draw_soon()
        if self.details.key == key:
            self.details_soon()

    def draw_soon(self):
        """One redraw of the covers for many pictures arriving together."""
        if self._draw_pending is None:
            def go():
                self._draw_pending = None
                if self.view == "covers":
                    self.grid_view.draw()
            self._draw_pending = self.after(60, go)

    def on_grid_select(self):
        self._update_selection()

    def on_grid_double(self):
        keys = self.selected()
        if len(keys) == 1:
            self.show_details()

    def esde_source(self):
        if self._esde is None:
            self._esde = M.EsdeSource()
        return self._esde

    def can_match(self):
        return M.ScreenScraperSource(M.load_ss_creds()).available

    def _health_extra(self):
        """A few numbers for the log's health line (read from the profiler's thread: no Tk calls)."""
        parts = []
        if self.lib:
            parts.append(f"{len(self.lib.items)} games, {len(self.lib.local)} here")
        if getattr(self, "images", None) is not None:
            parts.append(f"{len(self.images.images)} pictures cached, {len(self.images.pending)} waiting")
        if self.q:
            jobs = self.q.snapshot()
            parts.append(f"{len(jobs)} transfers listed")
        parts.append(f"{self.events.qsize()} events waiting")
        return ", ".join(parts)

    def open_updates(self):
        """Check for and install updates from here too (one install updates both apps)."""
        if getattr(self, "updates", None) is None:
            import ui_update
            self.updates = ui_update.UpdateController(self, lambda: L.save_config(self.cfg), first_check=False)
        self.updates.open_dialog()

    def quit_for_update(self):
        self.destroy()

    def send_logs(self):
        """Both apps' logs (credentials removed) to Cloud Sync's storage, readable on another machine."""
        import logsend
        self.set_status("Sending the logs…")

        def done(ok, msg):
            self.set_status("Logs sent." if ok else "The logs weren't sent.")
            (messagebox.showinfo if ok else messagebox.showwarning)("Send logs", msg, parent=self)
        logsend.send_in_background(self, None, done)

    def open_log(self):
        """The folder with the log file (what the Library did, and any freeze it noticed)."""
        import applog
        path = applog.log_path()
        if path:
            self.open_folder(path.parent)

    def open_artwork(self):
        if not self.lib:
            return
        if self.artwork_dialog and self.artwork_dialog.winfo_exists():
            self.artwork_dialog.lift()
            return
        C.ArtworkDialog(self)

    # ------------------------------------------------------------------ right-click menus
    def popup(self, event, items, title=""):
        """A right-click menu of [(label, function)] at the mouse."""
        if not items:
            return None
        m = tk.Menu(self, tearoff=False, background=apptheme.PANEL, foreground=apptheme.TEXT,
                    activebackground=apptheme.ACCENT_DARK, activeforeground="#ffffff",
                    disabledforeground=apptheme.DIM, relief="flat", borderwidth=1)
        if title:
            m.add_command(label=title, state="disabled")
            m.add_separator()
        self._fill_menu(m, items)
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()
        return m

    def _fill_menu(self, m, items):
        for label, func in items:
            if isinstance(func, list):           # a submenu: [(label, function or list)]
                sub = tk.Menu(m, tearoff=False, background=apptheme.PANEL, foreground=apptheme.TEXT,
                              activebackground=apptheme.ACCENT_DARK, activeforeground="#ffffff",
                              relief="flat", borderwidth=1)
                self._fill_menu(sub, func)
                m.add_cascade(label=label, menu=sub)
            else:
                m.add_command(label=label, command=func)

    def _games_context(self, event):
        """Right-click on a game: select it (unless it's already among the selected), then its menu."""
        import libpad
        if not self.lib:
            return "break"
        if self.view == "covers":
            g = self.grid_view
            key = g._tile_at(event.x, event.y)
            if key is None:
                return "break"
            if key not in g.sel:
                g.set_selection([key])
            g.anchor = key
            self.on_grid_select()
        else:
            key = self.tree.identify_row(event.y)
            if not key:
                return "break"
            if key not in self.tree.selection():
                self.tree.selection_set(key)
            self.tree.focus(key)
        keys = self.selected()
        if keys:
            self.popup(event, libpad.game_items(self, keys), libpad.game_title(self, keys))
        return "break"

    def _system_context(self, event):
        import libpad
        row = self.sys_tree.identify_row(event.y)
        if not row:
            return "break"
        if row not in self.sys_tree.selection():
            self.sys_tree.selection_set(row)
            self._on_system()
        self.popup(event, libpad.system_items(self, row), libpad.system_title(row) if row != ALL else "")
        return "break"

    # ------------------------------------------------------------------ artwork
    def scrape_skip(self) -> set:
        """Systems left out when looking up artwork for all games."""
        return set(self.cfg.get("artwork", {}).get("skip_systems", []))

    def set_scrape_skip(self, systems):
        self.cfg.setdefault("artwork", {})["skip_systems"] = sorted(set(systems))
        L.save_config(self.cfg)

    def toggle_scrape_skip(self, system):
        skip = self.scrape_skip()
        skip ^= {system}
        self.set_scrape_skip(skip)
        name = L.system_name(system)
        self.set_status(f"{name} is left out of artwork look-ups for all games." if system in skip
                        else f"{name} is included in artwork look-ups again.")

    def scrape_system(self, system):
        """Look up what's missing for one system, with the sources chosen in Artwork…"""
        if self.scraping():
            self.set_status("Artwork is already being looked up; wait for it or stop it in Artwork…")
            return
        cfg = self.cfg.get("artwork", {})
        keys = [k for k in self.lib.all_keys() if self.lib.get(k).system == system]
        self.start_scrape(keys, esde=cfg.get("esde", True), ss=cfg.get("screenscraper", True),
                          lr=cfg.get("libretro", True))

    def choose_picture(self, key, kind="cover"):
        """Use a picture file from this machine as a game's cover (or screenshot), for every machine."""
        it = self.lib.get(key) if self.lib else None
        if not it or not self.meta:
            return
        what = "cover" if kind == "cover" else "screenshot"
        path = filedialog.askopenfilename(
            parent=self, title=f"Choose a {what} picture for {it.title}",
            filetypes=[("Pictures", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"), ("All files", "*.*")])
        if not path:
            return
        try:
            data = Path(path).read_bytes()
        except OSError as ex:
            messagebox.showerror(APP_NAME, f"Couldn't read the picture: {ex}", parent=self)
            return
        if M.normalise_image(data, kind)[0] is None:
            messagebox.showerror(APP_NAME, "That file isn't a picture this app can read.", parent=self)
            return
        self.set_status(f"Saving the new {what} for {it.title}…")

        def work():
            mine = sorted(set(self.meta.get(key).get("custom", [])) | {kind})
            self.meta.put(key, {"custom": mine}, {kind: data}, replace=True)   # only "custom" and the picture
            self.meta.flush_async(info_systems=[it.system])
            self.meta.wait()
            ok = self.meta.write_ok

            def done():
                self.images.forget(key)
                self.refresh_meta_views([key])
                self.set_status(f"New {what} saved for {it.title}." if ok else
                                f"The new {what} shows here; it couldn't be saved to the library yet "
                                "(it will be with the next artwork save).")
            self.events.put(("call", done))
        threading.Thread(target=work, daemon=True).start()

    def scraping(self):
        return bool(self.scraper and self.scraper.thread and self.scraper.thread.is_alive())

    def start_scrape(self, keys, esde=True, ss=True, lr=True, refresh=False):
        if self.scraping() or not self.meta:
            return
        self._esde = None                      # look again: the user may have just scraped in ES-DE
        sources = []
        if esde:
            sources.append(self.esde_source())
        if ss:
            sources.append(M.ScreenScraperSource(M.load_ss_creds()))
        if lr:
            sources.append(M.LibretroSource())
        if not any(src.available for src in sources):
            messagebox.showinfo(APP_NAME, "No source is available: switch one on, or enter your ScreenScraper "
                                "details.", parent=self)
            return

        def progress(done, total, msg):
            self.events.put(("scrape", done, total, msg))
        self.scraper = M.Scraper(self.meta, sources, keys, progress=progress, refresh=refresh).start()

    def stop_scrape(self):
        if self.scraper:
            self.scraper.cancel()

    def _scrape_progress(self, done, total, msg):
        self.scrape_status = f"Artwork: {done} of {total} · {msg}" if done < total else msg
        self.set_status(self.scrape_status)
        if self.artwork_dialog and self.artwork_dialog.winfo_exists():
            self.artwork_dialog.update_progress(done, total, msg)
        if done == total or done % 10 == 0:
            self.images.forget_missing()          # covers found meanwhile show; the rest stay loaded
            self.refresh_meta_views()

    def refresh_meta_views(self, keys=None):
        if self.v_filter.get() in ART_FILTERS:
            self._schedule_fill()                 # games that got their artwork leave the list
        if self.view == "covers":
            self.draw_soon()
        else:
            self.refresh_rows(keys)
        self.details.show(self.selected())

    # ------------------------------------------------------------------ library
    def start_library(self):
        if self.q:
            self.q.stop(wait=3)
            self.q = None
        loc = self.cfg.get("library", "")
        self.loc_label.config(text=loc or "(not set: choose one in Settings)")
        if not loc:
            self.set_status("Choose where your ROM library is.")
            self.after(50, self.open_settings)
            return
        exe = cloudsync.find_rclone(self.cfg.get("rclone", ""))
        if not exe:
            self.set_status("rclone wasn't found. Open Settings to download it.")
            self.after(50, self.open_settings)
            return
        runner = cloudsync.RcloneRunner(exe, L.rclone_conf(), lambda m: None)
        local = self.cfg.get("local_roms") or L.default_local_roms()
        self.lib = L.Library(runner, loc, local, label=self.cfg.get("machine_label") or "",
                             system_folders=self.cfg.get("system_folders") or {})
        self.meta = M.MetaStore(self.lib)
        self.meta.load_local_copy()
        self.images.forget()
        cached = self.lib.load_cache()
        if cached:
            # this machine's games from the last scan (never scanned here: the window thread would
            # freeze on a big ROM folder); the refresh below scans again in the background
            self.lib.load_local_cache()
            self.fill_all()
            self.set_status(f"Showing the library as of {self._as_of()}; checking what's on this machine…")
        self.q = Q.TransferQueue(self.lib, log=lambda m: self.events.put(("log", m)))
        self.refresh(full=not (cached and self._index_is_fresh()))
        self.after(600, self.check_connection)

    CONNECT_RETRY = 6            # seconds before a second try (Game Mode can start us before Wi-Fi is up)

    def check_connection(self, retry=True):
        """Can the library be reached? A short message either way; while it can't, a note stays in
        the bottom row (browsing the saved list still works)."""
        lib = self.lib
        if not lib:
            return

        def work():
            ok, why = L.check_connection(lib.runner, lib.location)
            if not ok and retry:
                time.sleep(self.CONNECT_RETRY)
                ok, why = L.check_connection(lib.runner, lib.location)
            logging.getLogger("esm").info("Library connection: %s", "OK" if ok else f"not connected: {why}")
            self.events.put(("conn", lib, ok, why))
        threading.Thread(target=work, name="library-check", daemon=True).start()

    def _on_conn(self, lib, ok, why):
        if lib is not self.lib:
            return
        self.connected = ok
        if ok:
            self.toast("Library connected", good=True)
            self._conn_note("")
        else:
            self.toast(f"Library not connected: {why}", good=False, seconds=7)
            self._conn_note(f"Not connected to the library ({why}). Showing the saved list; Refresh tries again.")

    def _conn_note(self, text):
        lbl = getattr(self, "conn_label", None)
        if not text:
            if lbl is not None and lbl.winfo_manager():
                lbl.pack_forget()
            return
        if lbl is None:
            self.conn_label = lbl = ttk.Label(self.bottom, foreground=apptheme.AMBER, wraplength=520)
        lbl.config(text=text)
        if not lbl.winfo_manager():
            lbl.pack(side="left", padx=(8, 0), after=self.space_label)

    def toast(self, text, good=True, seconds=3.5):
        """A short message over the bottom of the window that goes away by itself (inside the window:
        gamescope shows one window per app, so a separate one would take over the screen)."""
        old = getattr(self, "_toast", None)
        if old is not None:
            try:
                old.destroy()
            except tk.TclError:
                pass
        box = tk.Frame(self, background=apptheme.ACCENT if good else apptheme.AMBER, padx=2, pady=2)
        tk.Label(box, text=("✔  " if good else "⚠  ") + text, background=apptheme.RAISED,
                 foreground=apptheme.TEXT, padx=14, pady=8, wraplength=560, justify="left",
                 font=C.font(11, True)).pack()
        box.place(relx=0.5, rely=1.0, y=-56, anchor="s")
        box.lift()
        self._toast = box

        def hide(b=box):
            if getattr(self, "_toast", None) is b:
                self._toast = None
            try:
                b.destroy()
            except tk.TclError:
                pass
        self.after(int(seconds * 1000), hide)

    STARTUP_REFRESH = {"day": "when the saved list is more than a day old",
                       "always": "every time it opens",
                       "never": "only when I press Refresh"}

    def _index_is_fresh(self) -> bool:
        """Read the whole library again at start-up? Not while the saved list is recent: the library
        rarely changes, and this machine's own check-outs, check-ins and additions are already in it.
        Games added from another machine show after Refresh (or once the list is a day old)."""
        mode = self.cfg.get("startup_refresh", "day")
        if mode == "never":
            return True
        if mode == "always":
            return False
        return time.time() - (self.lib.indexed_at or 0) < 24 * 3600

    def _as_of(self):
        return time.strftime('%d %b %H:%M', time.localtime(self.lib.indexed_at or 0))

    def refresh(self, full=True):
        """full: read the whole library again (system by system, with a progress bar; the window can be
        used meanwhile). Otherwise only this machine's games and the shared files (start-up with a
        recent saved list)."""
        if not self.lib or self._indexing:
            return
        self._indexing = True
        self.refresh_btn.config(state="disabled")
        lib = self.lib
        meta = self.meta
        if full:
            self.set_status("Checking what's on this machine, then reading the library…")
            self._show_progress(0, 0)

        def progress(done, total, sysdir):
            self.events.put(("progress", lib, done, total, sysdir))

        def on_system(sysdir):
            self.events.put(("system_read", lib, sysdir))

        def work():
            failed = []
            try:
                if full:
                    changed = lib.refresh_this_machine()
                    self.events.put(("here", lib, changed))
                    t0 = time.monotonic()
                    failed = lib.refresh(progress, on_system)
                    logging.getLogger("esm").info("Library read: %d systems, %d games in %.0f s%s", len(lib.lib_sysdirs),
                                    len(lib.items), time.monotonic() - t0,
                                    f"; couldn't read {', '.join(failed)}" if failed else "")
                else:
                    changed = lib.refresh_this_machine()
                    self.events.put(("here", lib, changed))
                try:
                    meta.load()
                except Exception:  # noqa - artwork is optional
                    pass
                self.events.put(("indexed", lib, "", full, failed))
            except Exception as ex:  # noqa
                self.events.put(("indexed", lib, str(ex), full, failed))
        threading.Thread(target=work, daemon=True).start()

    def _show_progress(self, done, total):
        bar = getattr(self, "read_bar", None)
        if bar is None:
            self.read_bar = bar = ttk.Progressbar(self.bottom, length=140, maximum=1, mode="determinate")
        if total:
            bar.config(maximum=total, value=done)
        else:
            bar.config(maximum=1, value=0)
        if not bar.winfo_manager():
            bar.pack(side="right", padx=(8, 0), before=self.status)

    def _hide_progress(self):
        bar = getattr(self, "read_bar", None)
        if bar is not None and bar.winfo_manager():
            bar.pack_forget()

    def _on_progress(self, lib, done, total, sysdir):
        if lib is not self.lib:
            return
        self._show_progress(done, total)
        name = L.system_name(L.canonical(sysdir)) if sysdir else ""
        self.set_status(f"Reading the library: {done} of {total} systems" + (f" ({name})" if name else "")
                        + "… you can browse and check out meanwhile")
        now = time.monotonic()
        if now - getattr(self, "_counts_at", 0) >= 3:         # the systems list's numbers, now and then
            self._counts_at = now
            self.fill_systems()

    def _on_system_read(self, lib, sysdir):
        """A system is read: if it's the one on screen, show its games now."""
        if lib is not self.lib:
            return
        shown = self.system_sel
        if shown and shown != ALL and shown == L.canonical(sysdir):
            self.fill_games()

    def _on_here(self, lib, changed):
        if lib is not self.lib:
            return
        if changed:
            self.fill_all()
        else:
            self.update_space()

    def _indexed(self, lib, err, full=True, failed=()):
        self._indexing = False
        self.refresh_btn.config(state="normal")
        self._hide_progress()
        if lib is not self.lib:
            return
        if err:
            self.set_status("Couldn't read the library.")
            if full:
                self.connected = False
                self._conn_note(f"Not connected to the library ({L.connection_reason(err)}). "
                                "Showing the saved list; Refresh tries again.")
            messagebox.showerror(APP_NAME, f"Couldn't read the library at\n{lib.location}\n\n{err}\n\n"
                                 "Check that the drive or share is reachable, and the location in Settings.",
                                 parent=self)
            return
        if full and not err and not getattr(self, "connected", True):
            self._on_conn(lib, True, "")
        n = len(lib.items)
        if not full:
            self.set_status(f"Library as of {self._as_of()} ({n} games) · Refresh reads it again")
            self.load_bios()
            return
        self.images.forget()                   # pictures may have arrived from another machine
        self.fill_all()
        self.set_status(f"Library read: {n} games." + (f" Couldn't read: {', '.join(failed)} (kept what was "
                                                         "known; Refresh to try again)." if failed else ""))
        self.load_bios()

    def fill_all(self):
        self.fill_systems()
        self.fill_games()
        self.update_space()

    # ------------------------------------------------------------------ systems list
    def fill_systems(self):
        lib = self.lib
        counts, here = {}, {}
        for k in lib.all_keys():
            if lib.is_hidden(k):
                continue                                  # hidden games aren't counted
            it = lib.get(k)
            counts[it.system] = counts.get(it.system, 0) + 1
            if lib.status(k)[0] in ("here", "partial", "local_only", "card_out"):
                here[it.system] = here.get(it.system, 0) + 1
        self.sys_marquee.forget()
        self.sys_tree.delete(*self.sys_tree.get_children())
        total, total_here = sum(counts.values()), sum(here.values())
        m = self.sys_marquee
        self.sys_tree.insert("", "end", iid=ALL, values=(m.shown(ALL, "All systems"),
                                                         self._count_text(total, total_here), ""))
        for s in sorted(counts, key=lambda s: L.system_name(s, short=self.compact).lower()):   # as shown
            sb = self.bios.get(s)
            badge = sb.badge() if sb else ""
            tags = ("bios_missing",) if sb and sb.state == "missing" and sb.need == "required" else ()
            self.sys_tree.insert("", "end", iid=s, tags=tags,
                                 values=(m.shown(s, L.system_name(s, short=self.compact)),
                                         self._count_text(counts[s], here.get(s, 0)), badge))
        if self.system_sel not in counts and self.system_sel != ALL:
            self.system_sel = ALL
        self.sys_tree.selection_set(self.system_sel)
        self._fit_counts([self._count_text(total, total_here)] +
                         [self._count_text(counts[x], here.get(x, 0)) for x in counts])

    def _fit_counts(self, texts):
        """Widen the Games column to fit the longest count (big libraries: "3210 of 26412"), and
        the systems pane with it, so the system names keep their space."""
        try:
            import tkinter.font as tkfont
            font = tkfont.nametofont(ttk.Style().lookup("Treeview", "font") or "TkDefaultFont")
            need = max((font.measure(t) for t in texts), default=0) + 14
        except (tk.TclError, ValueError):
            return
        w = max(self.COUNT_W, need)
        extra = w - self.COUNT_W
        if int(self.sys_tree.column("count", "width")) != w:
            self.sys_tree.column("count", width=w)
        if extra != getattr(self, "_count_extra", 0):
            self._count_extra = extra
            self._place_sashes()

    def _count_text(self, n, h):
        if not h:                                       # how many are on this machine, of all
            return str(n)
        return f"{h}/{n}" if self.compact else f"{h} of {n}"

    def _on_system(self, _e=None):
        sel = self.sys_tree.selection()
        new = sel[0] if sel else ALL
        if new != self.system_sel:
            self.system_sel = new
            self.fill_games()
            sb = self.bios.get(new)
            if self.lib and new in self.lib.offline:
                sysdir, target = self.lib.offline[new]
                self.set_status(f"{L.system_name(new)}'s folder ({sysdir}) is a link to {target}, which isn't "
                                f"there: insert that SD card to use these games.")
            elif sb and sb.need:
                self.set_status(sb.text(L.system_name(new)))

    # ------------------------------------------------------------------ games list
    def _schedule_fill(self):
        if getattr(self, "_fill_after", None):
            self.after_cancel(self._fill_after)
        self._fill_after = self.after(250, self.fill_games)

    def _row(self, key, part=False):
        """(values, tags) for a game (a stack's row shows its preferred version and a badge)."""
        lib = self.lib
        it = lib.get(key)
        st, detail = lib.status(key)
        st_ = st
        elsewhere = lib.elsewhere(key)
        tags = []
        if st == "here":
            text, tags = "✔ On this machine", ["here"]
        elif st == "partial":
            text, tags = f"◐ Incomplete ({detail})", ["partial"]
        elif st == "local_only":
            text, tags = "Only on this machine", ["local_only"]
        elif st == "card_out":
            text, tags = "▣ On an SD card that isn't inserted", ["card_out"]
        elif elsewhere:
            text, tags = "In library · on " + ", ".join(elsewhere), ["elsewhere"]
        else:
            text = "In library"
        if elsewhere and st in ("here", "partial"):
            text += " · also on " + ", ".join(elsewhere)
        job = self._active_job(key)
        if job:
            if job.state == "running":
                verb = {"checkout": "Copying", "add": "Adding to library", "checkin": "Checking in",
                        "remove": "Removing"}[job.kind]
                text = f"{verb} {job.percent}%" + (f" · {L.human(job.speed)}/s" if job.speed else "") + \
                       (f" · {fmt_eta(job.eta)}" if job.eta else "")
            else:
                text = f"Waiting to {Q.KINDS[job.kind].lower()}"
            tags = ["busy"]
        fav = "★" if lib.is_favourite(key) else ""
        title = it.title
        stack = None if part else self.stacks.get(key)
        if stack:
            title = f"{L.version_label(it.title)}   [{stack.badge()}]"
            others = {lib.status(m)[0] for m in stack.members if m not in stack.versions[0]}
            if others & {"here", "partial", "local_only"} and st_ not in ("here", "partial"):
                text += " · another version is on this machine"
        return (fav, title, L.system_name(it.system), L.human(it.size), text), tags

    def _active_job(self, key):
        if not self.q:
            return None
        for j in self.q.snapshot():
            if j.key == key and j.state in ("queued", "running"):
                return j
        return None

    def _matches(self, key, flt, words):
        lib = self.lib
        it = lib.get(key)
        if self.system_sel != ALL and it.system != self.system_sel:
            return False
        if lib.is_hidden(key) != (flt == "Hidden"):     # hidden games only show under "Hidden"
            return False
        if words:
            rec = self.meta.get(key) if self.meta else {}
            hay = " ".join((it.title, it.path, rec.get("title", ""), rec.get("genre", ""),
                            rec.get("developer", ""), rec.get("publisher", ""), rec.get("year", ""))).lower()
            if not all(w in hay for w in words):
                return False
        if flt == FILTERS[0]:
            return True
        st = lib.status(key)[0]
        if flt == "On this machine":
            return st in ("here", "partial", "local_only", "card_out")
        if flt == "Not on this machine":
            return st == "not_here"
        if flt == "Checked out elsewhere":
            return bool(lib.elsewhere(key))
        if flt == "Favourites":
            return lib.is_favourite(key)
        if flt == "Only on this machine":
            return st == "local_only"
        if flt in ART_FILTERS:
            rec = self.meta.get(key) if self.meta else {}
            if flt == "Missing cover":
                return not rec.get("media", {}).get("cover")
            return not rec.get("desc")
        return True

    def fill_games(self):
        self._fill_after = None
        if not self.lib:
            return
        lib = self.lib
        if self.compact:                  # one system chosen: its name in every row only takes room
            cols = ("fav", "title", "size", "status") if self.system_sel != ALL else \
                   ("fav", "title", "system", "size", "status")
            if tuple(self.tree.cget("displaycolumns")) != cols:
                self.tree.configure(displaycolumns=cols)
                self.after_idle(self._fit_list_columns)
        flt = self.v_filter.get()
        words = [w for w in self.v_search.get().lower().split() if w]
        keys = [k for k in lib.all_keys() if self._matches(k, flt, words)]
        sel = set(self.selected_rows()) | set(self.selected())
        self.stacks = {}
        if self.stacking:
            for st in L.build_stacks([lib.get(k) for k in keys]):
                if len(st.members) > 1:
                    self.stacks[st.lead] = st
            stacked = {k for st in self.stacks.values() for k in st.members}
            rows = [k for k in keys if k not in stacked] + list(self.stacks)
        else:
            rows = keys
        self.stack_of = {m: lead for lead, st in self.stacks.items() for m in st.members}
        rows = self._sorted(rows)
        open_rows = {iid for iid in self.tree.get_children() if self.tree.item(iid, "open")}
        self.tree.delete(*self.tree.get_children())
        if self.view == "list":
            keep = []
            for k in rows:
                values, tags = self._row(k)
                self.tree.insert("", "end", iid=k, values=values, tags=tags, open=k in open_rows)
                st = self.stacks.get(k)
                if st:
                    for m in st.members:
                        v, t = self._row(m, part=True)
                        self.tree.insert(k, "end", iid=PART + m, values=v, tags=t)
                        if m in sel and m != k:
                            keep.append(PART + m)
                if k in sel:
                    keep.append(k)
            if keep:
                self.tree.selection_set(keep)
        else:
            self.grid_view.set_shape(self.cover_shapes.for_view({lib.get(k).system for k in rows}))
            self.grid_view.set_keys(rows)
            self.grid_view.set_selection([k for k in rows if k in sel], notify=False)
        total = sum(lib.get(k).size for k in keys)
        extra = f" ({len(keys)} files)" if len(rows) != len(keys) else ""
        self.count_label.config(text=f"{len(rows)} games{extra} · {L.human(total)}")
        self._update_selection()

    def set_stacking(self, on):
        self.stacking = bool(on)
        self.v_stack.set(self.stacking)
        if self.cfg.get("stack", True) != self.stacking:
            self.cfg["stack"] = self.stacking
            try:
                L.save_config(self.cfg)
            except OSError:
                pass
        self.fill_games()

    def stack_badge(self, key) -> str:
        st = self.stacks.get(key)
        return st.badge() if st else ""

    def with_keys(self, keys, func):
        """Run a game action on `keys` instead of the selection (a disc or version from a stack)."""
        self._override_keys = list(keys)
        try:
            return func()
        finally:
            self._override_keys = None

    def _sorted(self, keys):
        lib = self.lib
        col = self.sort_col
        if col == "size":
            f = lambda k: lib.get(k).size
        elif col == "title":
            f = lambda k: self.display_title(k).lower()
        elif col == "status":
            order = {"here": 0, "partial": 1, "card_out": 2, "local_only": 3, "not_here": 4}
            f = lambda k: (order[lib.status(k)[0]], lib.get(k).title.lower())
        elif col == "fav":
            f = lambda k: (not lib.is_favourite(k), lib.get(k).title.lower())
        else:
            f = lambda k: (L.system_name(lib.get(k).system).lower(), self.display_title(k).lower())
        return sorted(keys, key=f, reverse=self.sort_rev)

    def _sort(self, col):
        if self.games_touch.dragged:
            return
        self.sort_rev = (not self.sort_rev) if self.sort_col == col else (col == "size")
        self.sort_col = col
        self.fill_games()

    def refresh_rows(self, keys=None):
        if not self.lib:
            return
        if self.view == "covers":
            self.grid_view.draw()
            if self.details.key and (keys is None or self.details.key in keys):
                self.details_soon()
            return
        todo = list(keys) if keys is not None else list(self.tree.get_children())
        todo += [self.stack_of[k] for k in list(todo) if k in self.stack_of]
        for k in dict.fromkeys(todo):
            if self.tree.exists(k) and self.lib.get(k):
                values, tags = self._row(k)
                self.tree.item(k, values=values, tags=tags)
            if self.tree.exists(PART + k) and self.lib.get(k):
                values, tags = self._row(k, part=True)
                self.tree.item(PART + k, values=values, tags=tags)

    def selected_rows(self):
        """What's selected in the view: game keys, stack rows (their lead) and parts of stacks."""
        rows = self.grid_view.sel if self.view == "covers" else self.tree.selection()
        return [r[len(PART):] if r.startswith(PART) else r for r in rows]

    def selected(self):
        """The games the selection stands for: a stack means its preferred version (all its discs);
        a part of a stack means just that disc or version."""
        if self._override_keys is not None:
            return [k for k in self._override_keys if self.lib and self.lib.get(k)]
        raw = self.grid_view.sel if self.view == "covers" else self.tree.selection()
        out = []
        for r in raw:
            if r.startswith(PART):
                out.append(r[len(PART):])
            elif r in self.stacks:
                out.extend(self.stacks[r].versions[0])
            else:
                out.append(r)
        seen = set()
        return [k for k in out if self.lib and self.lib.get(k) and not (k in seen or seen.add(k))]

    def selected_stack(self):
        """The stack when exactly one stack row is selected, else None."""
        if self._override_keys is not None:
            return None
        raw = self.grid_view.sel if self.view == "covers" else self.tree.selection()
        return self.stacks.get(raw[0]) if len(raw) == 1 and raw[0] in self.stacks else None

    DETAILS_DELAY = 150      # ms: the details pane follows once moving stops, not on every step

    def details_soon(self, force=False):
        """Update the details pane shortly; many calls in a row (holding the D-pad, pictures
        arriving) make one update."""
        if getattr(self, "_details_after", None) is not None:
            try:
                self.after_cancel(self._details_after)
            except tk.TclError:
                pass
        self._details_force = force or getattr(self, "_details_force", False)

        def go():
            self._details_after = None
            f, self._details_force = self._details_force, False
            if self.lib:
                self.details.show(self.selected(), stack=self.selected_stack(), force=f)
        self._details_after = self.after(self.DETAILS_DELAY, go)

    def _update_selection(self):
        keys = self.selected()
        lib = self.lib
        stack = self.selected_stack()
        if lib:
            self.details_soon()
        if not keys:
            self.sel_label.config(text="Select games (Ctrl or Shift for several)")
            for b in (self.btn_out, self.btn_in, self.btn_add, self.btn_fav, self.btn_info):
                b.state(["disabled"])
            return
        sts = [lib.status(k)[0] for k in keys]
        size = sum(lib.get(k).size for k in keys)
        self.sel_label.config(text=f"{len(keys)} selected · {L.human(size)}")
        self.btn_out.state(["!disabled"] if any(s in ("not_here", "partial") for s in sts) else ["disabled"])
        self.btn_in.state(["!disabled"] if any(s in ("here", "partial") for s in sts) else ["disabled"])
        self.btn_add.state(["!disabled"] if any(s == "local_only" for s in sts) else ["disabled"])
        self.btn_fav.state(["!disabled"] if any(k in lib.items for k in keys) else ["disabled"])
        self.btn_info.state(["!disabled"] if len(keys) == 1 or stack else ["disabled"])

    # ------------------------------------------------------------------ actions
    def check_out(self):
        lib = self.lib
        keys = [k for k in self.selected() if lib.status(k)[0] in ("not_here", "partial") and k in lib.items]
        if not keys:
            return
        if not lib.local_roms and any(lib.items[k].system not in lib.system_folders for k in keys):
            messagebox.showinfo(APP_NAME, "Set this machine's ROM folder in Settings first.", parent=self)
            return
        out = sorted({lib.items[k].system for k in keys if lib.items[k].system in lib.offline})
        if out:
            cards = "\n".join(f"  {L.system_name(x)}: {lib.offline[x][0]} → {lib.offline[x][1]}" for x in out)
            messagebox.showwarning(APP_NAME, "These systems' folders aren't there right now (an SD card or drive "
                                   f"that isn't connected):\n\n{cards}\n\nConnect it, then check the games out.",
                                   parent=self)
            return
        need = sum(lib.items[k].size - (lib.local[k].size if k in lib.local else 0) for k in keys)
        # each system's games go to the drive its folder is on (a linked folder can be on an SD card)
        per_drive = {}                       # device -> [need, pending, free, label]
        for k in keys:
            system = lib.items[k].system
            dev, mount = L.drive_of(lib.system_path(system))
            sp = lib.system_space(system)
            if dev is None or not sp:
                continue
            d = per_drive.setdefault(dev, [0, 0, sp[2], L.drive_label(mount, dev)])
            d[0] += lib.items[k].size - (lib.local[k].size if k in lib.local else 0)
        for j in self.q.snapshot():
            if j.kind == "checkout" and j.state in ("queued", "running"):
                dev, _m = L.drive_of(lib.system_path(j.key.split("/", 1)[0]))
                if dev in per_drive:
                    per_drive[dev][1] += max(0, j.size - j.done)
        for d_need, pending, free, label in per_drive.values():
            if d_need + pending + Q.SPACE_MARGIN > free:
                where = "this machine" if label == "internal" else f"the SD card \"{label}\""
                messagebox.showwarning(APP_NAME, f"Not enough space on {where}.\n\nThese games need "
                                       f"{L.human(d_need)}" + (f" (plus {L.human(pending)} already queued)" if pending else "")
                                       + f", and {L.human(free)} is free.\n\nCheck some games in first to make room.",
                                       parent=self)
                return
        self.q.add("checkout", keys)
        self.set_status(f"Queued {len(keys)} game(s) to check out ({L.human(need)}).")
        self.refresh_rows(keys)

    def check_in(self):
        lib = self.lib
        keys = self.selected()
        here = [k for k in keys if lib.status(k)[0] == "here"]
        partial = [k for k in keys if lib.status(k)[0] == "partial"]
        local_only = [k for k in keys if lib.status(k)[0] == "local_only"]
        if not here and not partial:
            if local_only:
                messagebox.showinfo(APP_NAME, "These games aren't in the library, so checking them in would "
                                    "lose them. Use Add to library first.", parent=self)
            return
        size = sum(lib.local[k].size for k in here + partial)
        msg = (f"Remove {len(here) + len(partial)} game(s) ({L.human(size)}) from this machine?\n\n"
               "The library keeps its copy, and the app checks it's complete before removing anything. "
               "Your saves are separate and aren't touched.")
        if partial:
            msg += f"\n\n{len(partial)} of them are incomplete copies; the library has the whole game."
        if local_only:
            msg += f"\n\n{len(local_only)} selected game(s) aren't in the library and will be left alone."
        if not messagebox.askokcancel(APP_NAME, msg, parent=self):
            return
        self.q.add("checkin", here)
        self.q.add("remove", partial)
        self.refresh_rows(here + partial)

    def add_to_library(self):
        lib = self.lib
        keys = [k for k in self.selected() if lib.status(k)[0] == "local_only"]
        if not keys:
            return
        size = sum(lib.local[k].size for k in keys)
        if not messagebox.askokcancel(APP_NAME, f"Copy {len(keys)} game(s) ({L.human(size)}) from this machine "
                                      f"into the library?\n\nThey stay on this machine too.", parent=self):
            return
        self.q.add("add", keys)
        self.refresh_rows(keys)

    def toggle_favourite(self):
        lib = self.lib
        keys = [k for k in self.selected() if k in lib.items]
        if not keys:
            return
        on = not all(lib.is_favourite(k) for k in keys)

        def work():
            ok = lib.set_favourite(keys, on)
            self.events.put(("fav", keys, ok, lib.error))
        threading.Thread(target=work, daemon=True).start()

    def toggle_hidden(self):
        """Hide the selected games everywhere (every machine), or show them again."""
        lib = self.lib
        keys = self.selected()
        if self._override_keys is None:          # hiding a stack hides every disc and version
            for r in self.selected_rows():
                if r in self.stacks:
                    keys += self.stacks[r].members
        keys = [k for k in dict.fromkeys(keys) if k in lib.items]
        if not keys:
            return
        on = not all(lib.is_hidden(k) for k in keys)

        def work():
            ok = lib.set_hidden(keys, on)
            self.events.put(("hidden", keys, ok, lib.error, on))
        threading.Thread(target=work, daemon=True).start()

    def edit_info(self, key=None):
        keys = [key] if key else self.selected()[:1]
        if len(keys) == 1 and self.lib.get(keys[0]) and self.meta is not None:
            C.EditInfoDialog(self, keys[0])

    def save_info(self, key, fields):
        """From EditInfoDialog: keep the edit and write it to the library in the background."""
        it = self.lib.get(key)
        self.meta.edit(key, fields)
        self.refresh_meta_views([key])
        self.set_status(f"Saving the information for {self.display_title(key)}…")

        def work():
            self.meta.flush_async(info_systems=[it.system])
            self.meta.wait()
            ok = self.meta.write_ok

            def done():
                self.set_status(f"Information saved for {self.display_title(key)}." if ok else
                                "The change shows here; it couldn't be saved to the library yet "
                                "(it will be with the next artwork save).")
                self.fill_games()
            self.events.put(("call", done))
        threading.Thread(target=work, daemon=True).start()

    def show_details(self):
        keys = self.selected()
        if not keys or (len(keys) != 1 and not self.selected_stack()):
            return
        DetailsDialog(self, keys[0])

    def cancel_job(self):
        sel = self.qtree.selection()
        if sel and self.q:
            self.q.cancel(sel[0])

    def _job_details(self, _e=None):
        sel = self.qtree.selection()
        if not sel or not self.q:
            return
        for j in self.q.snapshot():
            if j.id == sel[0] and j.error:
                messagebox.showinfo(APP_NAME, f"{Q.KINDS[j.kind]}: {j.title}\n\n{j.error}", parent=self)

    # ------------------------------------------------------------------ transfers, space, status
    def fill_queue(self):
        jobs = self.q.snapshot() if self.q else []
        if bool(jobs) != bool(self.tf.winfo_ismapped()):
            self._arrange()
        have = set(self.qtree.get_children())
        ids = []
        for j in jobs:
            ids.append(j.id)
            if j.state == "running":
                status = (f"{L.human(j.done)} of {L.human(j.size)}" + (f" · {L.human(j.speed)}/s" if j.speed else "")
                          + (f" · {fmt_eta(j.eta)}" if j.eta else ""))
                if j.kind in ("checkin", "remove"):
                    status = "Checking the library's copy, then removing…"
            elif j.state == "queued":
                status = "Waiting" + (" (resumed from last time)" if j.note == "resumed" else "")
            elif j.state == "done":
                status = "Done"
            elif j.state == "failed":
                status = "Failed: " + j.error + "  (double-click for details)"
            else:
                status = "Cancelled"
            prog = f"{j.percent}%" if j.kind in ("checkout", "add") and j.state != "cancelled" else ""
            values = (j.title, Q.KINDS[j.kind], prog, status)
            if j.id in have:
                self.qtree.item(j.id, values=values, tags=(j.state,))
            else:
                self.qtree.insert("", "end", iid=j.id, values=values, tags=(j.state,))
        for iid in have - set(ids):
            self.qtree.delete(iid)

    def update_space(self):
        lib = self.lib
        if not lib or not lib.local_roms:
            self.space_label.config(text="This machine's ROM folder isn't set (Settings).")
            self.space_bar["value"] = 0
            return
        space = L.disk_space(lib.local_roms)
        n, size = lib.checked_out_size()
        drives = lib.drives() if space else []
        if space and len(drives) > 1:           # system folders linked to SD cards
            self.space_bar["value"] = 100 * space[1] / space[0] if space[0] else 0
            parts = " · ".join(f"{L.human(free)} free ({label})" for label, _t, _u, free, _s in drives)
            out = f" · not connected: {', '.join(L.system_name(x) for x in sorted(lib.offline))}" if lib.offline else ""
            self.space_label.config(text=f"{lib.label}: {parts} · {n} game(s) checked out ({L.human(size)}){out}")
        elif space:
            total, used, free = space
            self.space_bar["value"] = 100 * used / total if total else 0
            out = f" · not connected: {', '.join(L.system_name(x) for x in sorted(lib.offline))}" if lib.offline else ""
            self.space_label.config(text=f"{lib.label}: {L.human(free)} free of {L.human(total)} · "
                                         f"{n} game(s) checked out ({L.human(size)}){out}")
        else:
            self.space_label.config(text=f"{lib.local_roms} isn't reachable.")

    def set_status(self, text):
        self.status_marquee.set(text)                # cut to fit, scrolled through if it's long

    POLL_BUDGET = 0.05            # seconds of background events per tick; the window stays responsive

    def _poll(self):
        start = time.monotonic()
        scrape = None
        try:
            while time.monotonic() - start < self.POLL_BUDGET:
                ev = self.events.get_nowait()
                if ev[0] == "scrape":             # only the latest progress matters...
                    if scrape and (ev[1] // 10) != (scrape[1] // 10):
                        self._scrape_progress(*scrape[1:])      # ...but don't skip a 10-game step
                    scrape = ev
                    continue
                if ev[0] == "indexed":
                    self._indexed(*ev[1:])
                elif ev[0] == "progress":
                    self._on_progress(*ev[1:])
                elif ev[0] == "system_read":
                    self._on_system_read(*ev[1:])
                elif ev[0] == "here":
                    self._on_here(*ev[1:])
                elif ev[0] == "conn":
                    self._on_conn(*ev[1:])
                elif ev[0] == "call":
                    ev[1]()
                elif ev[0] == "log":
                    self.set_status(ev[1])
                elif ev[0] == "hidden":
                    _, keys, ok, err, on = ev
                    if not ok:
                        messagebox.showerror(APP_NAME, f"Couldn't save that to the library:\n{err}", parent=self)
                    n = len(keys)
                    self.set_status((f"{n} game(s) hidden; Show: Hidden lists them." if on else
                                     f"{n} game(s) shown again."))
                    self.fill_systems()
                    self.fill_games()
                elif ev[0] == "fav":
                    _, keys, ok, err = ev
                    if not ok:
                        messagebox.showerror(APP_NAME, f"Couldn't save favourites to the library:\n{err}", parent=self)
                    self.refresh_rows(keys)
        except pyqueue.Empty:
            pass
        if scrape:
            self._scrape_progress(*scrape[1:])
        if self.q and self.q.changed != self._q_seen:
            self._q_seen = self.q.changed
            self.fill_queue()
            changed, finished, checked_out = [], False, set()
            for j in self.q.snapshot():
                prev = self._job_states.get(j.id)
                cur = (j.state, j.percent)
                if prev != cur:
                    changed.append(j.key)
                    if j.state in ("done", "failed", "cancelled") and (not prev or prev[0] != j.state):
                        finished = True
                        if j.state == "done" and j.kind == "checkout":
                            checked_out.add(j.key.split("/", 1)[0])
                    self._job_states[j.id] = cur
            if checked_out:
                self.bios_after_checkout(checked_out)
            if finished:
                self.fill_systems()
                self.fill_games()
                self.update_space()
            elif changed:
                self.refresh_rows(changed)
        self._poll_id = self.after(20 if not self.events.empty() else 300, self._poll)   # catch up fast

    def destroy(self):
        if getattr(self, "cover_shapes", None):
            self.cover_shapes.save()
        if getattr(self, "pad", None):
            self.pad.stop()
            self.pad = None
        if getattr(self, "_poll_id", None):
            try:
                self.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        super().destroy()

    # ------------------------------------------------------------------ settings, closing
    def open_settings(self):
        SettingsDialog(self)

    def apply_settings(self):
        L.save_config(self.cfg)
        self.start_library()

    def on_close(self):
        if self.q and self.q.busy():
            if not messagebox.askokcancel(APP_NAME, "Transfers are still running or waiting.\n\nClose anyway? "
                                          "They'll carry on next time you open the ROM Library.", parent=self):
                return
        if self.q:
            self.q.stop(wait=3)
        if self.scraping():
            self.scraper.cancel()
            self.scraper.thread.join(10)       # it writes what it found before stopping
        self.destroy()


class DetailsDialog(tk.Toplevel):
    def __init__(self, app, key):
        super().__init__(app)
        lib = app.lib
        it = lib.get(key)
        self.title(it.title)
        self.transient(app)
        self.geometry("760x420")
        st, detail = lib.status(key)
        lib_item, loc_item = lib.items.get(key), lib.local.get(key)
        f = ttk.Frame(self, padding=10)
        f.pack(fill="both", expand=True)
        lines = [("Game", it.title), ("System", L.system_name(it.system)), ("Size", L.human(it.size))]
        if lib_item:
            lines.append(("In the library", L.join(lib.location, lib_item.sysdir, lib_item.path)))
        if loc_item:
            lines.append(("On this machine", str(lib.item_dir(loc_item) / loc_item.path)))
        other = lib.elsewhere(key)
        if other:
            lines.append(("Also checked out on", ", ".join(other)))
        for i, (a, b) in enumerate(lines):
            ttk.Label(f, text=a + ":", foreground=apptheme.DIM).grid(row=i, column=0, sticky="nw", padx=(0, 8))
            ttk.Label(f, text=b, wraplength=600).grid(row=i, column=1, sticky="w")
        tv = ttk.Treeview(f, columns=("file", "size", "here"), show="headings", height=8)
        for c, t, w in (("file", "File", 470), ("size", "Size", 100), ("here", "Here", 120)):
            tv.heading(c, text=t)
            tv.column(c, width=w, anchor="e" if c == "size" else "w")
        files = (lib_item or loc_item).files
        have = loc_item.files if loc_item else {}
        for rel, (s, _) in sorted(files.items()):
            h = have.get(rel)
            here = "✔" if h and h[0] == s else (f"{L.human(h[0])}" if h else "")
            tv.insert("", "end", values=(rel, L.human(s), here))
        tv.grid(row=len(lines), column=0, columnspan=2, sticky="nsew", pady=(10, 0))
        f.rowconfigure(len(lines), weight=1)
        f.columnconfigure(1, weight=1)
        ttk.Button(f, text="Close", command=self.destroy).grid(row=len(lines) + 1, column=1, sticky="e", pady=(8, 0))


class SettingsDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        cfg = app.cfg
        self.title("ROM Library settings")
        self.transient(app)
        self.resizable(True, False)
        share = cfg.get("share", {})
        loc = cfg.get("library", "")
        self.v_kind = tk.StringVar(value="share" if loc.startswith(L.SHARE_REMOTE + ":") else "folder")
        self.v_folder = tk.StringVar(value="" if self.v_kind.get() == "share" else loc)
        self.v_host = tk.StringVar(value=share.get("host", ""))
        self.v_share = tk.StringVar(value=share.get("share", ""))
        self.v_sub = tk.StringVar(value=share.get("folder", ""))
        self.v_user = tk.StringVar(value=share.get("user", ""))
        self.v_pass = tk.StringVar()
        self.v_local = tk.StringVar(value=cfg.get("local_roms") or L.default_local_roms())
        self.v_label = tk.StringVar(value=cfg.get("machine_label") or L.default_machine_label())
        self.v_rclone = tk.StringVar(value=cloudsync.find_rclone(cfg.get("rclone", "")))

        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)
        r = 0
        ttk.Label(f, text="Where is your ROM library?", font=("TkDefaultFont", 11, "bold")).grid(
            row=r, column=0, columnspan=3, sticky="w"); r += 1
        ttk.Radiobutton(f, text="A folder: a drive on this machine, or a network path like \\\\NUC\\Games\\roms "
                        "(easiest on Windows)", variable=self.v_kind, value="folder",
                        command=self._kind).grid(row=r, column=0, columnspan=3, sticky="w", pady=(6, 0)); r += 1
        self.folder_row = ttk.Frame(f)
        self.folder_row.grid(row=r, column=0, columnspan=3, sticky="ew", padx=(24, 0)); r += 1
        ttk.Entry(self.folder_row, textvariable=self.v_folder).pack(side="left", fill="x", expand=True)
        ttk.Button(self.folder_row, text="Browse…",
                   command=lambda: self._browse(self.v_folder)).pack(side="left", padx=(6, 0))
        ttk.Radiobutton(f, text="A network share, signing in with a username and password (best for the "
                        "Steam Deck)", variable=self.v_kind, value="share",
                        command=self._kind).grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 0)); r += 1
        self.share_box = ttk.Frame(f)
        self.share_box.grid(row=r, column=0, columnspan=3, sticky="ew", padx=(24, 0)); r += 1
        rows = (("Computer name or IP:", self.v_host, "e.g. NUC or 192.168.1.20"),
                ("Share name:", self.v_share, "the shared folder's name, e.g. Games"),
                ("Folder inside the share:", self.v_sub, "optional, e.g. roms"),
                ("Username:", self.v_user, ""),
                ("Password:", self.v_pass, "saved already; leave blank to keep it" if L.share_has_password()
                 else "kept in rclone's config, scrambled"))
        for i, (label, var, hint) in enumerate(rows):
            ttk.Label(self.share_box, text=label).grid(row=i, column=0, sticky="w", pady=1)
            ttk.Entry(self.share_box, textvariable=var, width=30,
                      show="•" if var is self.v_pass else "").grid(row=i, column=1, sticky="w", padx=6)
            ttk.Label(self.share_box, text=hint, foreground=apptheme.DIM).grid(row=i, column=2, sticky="w")
        tb = ttk.Frame(f)
        tb.grid(row=r, column=0, columnspan=3, sticky="w", pady=(6, 0)); r += 1
        ttk.Button(tb, text="Test", command=self.test).pack(side="left")
        self.test_label = ttk.Label(tb, text="", foreground=apptheme.DIM, wraplength=620)
        self.test_label.pack(side="left", padx=8)

        ttk.Separator(f).grid(row=r, column=0, columnspan=3, sticky="ew", pady=10); r += 1
        ttk.Label(f, text="This machine's ROM folder:").grid(row=r, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.v_local).grid(row=r, column=1, sticky="ew", padx=6)
        ttk.Button(f, text="Browse…", command=lambda: self._browse(self.v_local)).grid(row=r, column=2); r += 1
        ttk.Label(f, text="Games are checked out here. EmuDeck's is Emulation/roms; ES-DE and Steam ROM "
                  "Manager find them there.", foreground=apptheme.DIM).grid(row=r, column=1, columnspan=2, sticky="w"); r += 1
        ttk.Label(f, text="This machine's name:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(f, textvariable=self.v_label, width=30).grid(row=r, column=1, sticky="w", padx=6, pady=(6, 0)); r += 1
        ttk.Label(f, text="Shown to your other machines, e.g. \"On Steam Deck\".", foreground=apptheme.DIM).grid(
            row=r, column=1, columnspan=2, sticky="w"); r += 1
        ttk.Label(f, text="rclone:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(f, textvariable=self.v_rclone).grid(row=r, column=1, sticky="ew", padx=6, pady=(6, 0))
        ttk.Button(f, text="Download", command=self.download_rclone).grid(row=r, column=2, pady=(6, 0)); r += 1
        ttk.Label(f, text="rclone does the copying (the same one the Emulator Save Manager uses).",
                  foreground=apptheme.DIM).grid(row=r, column=1, columnspan=2, sticky="w"); r += 1
        self.v_bios = tk.BooleanVar(value=bool(cfg.get("bios_on_checkout", True)))
        r = self._system_folders_section(f, r, cfg)
        ttk.Checkbutton(f, text="When I check out a game, copy its system's BIOS from my BIOS Vault into "
                        "this machine's emulators if they don't have it", variable=self.v_bios).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(8, 0)); r += 1
        opts = LibraryApp.STARTUP_REFRESH
        self.v_startup = tk.StringVar(value=opts.get(cfg.get("startup_refresh", "day"), opts["day"]))
        ttk.Label(f, text="Read the library again:").grid(row=r, column=0, sticky="w", pady=(8, 0))
        ttk.Combobox(f, textvariable=self.v_startup, values=list(opts.values()), state="readonly",
                     width=40).grid(row=r, column=1, columnspan=2, sticky="w", padx=6, pady=(8, 0)); r += 1
        ttk.Label(f, text="When it opens, the Library shows its saved list at once and checks this machine's "
                          "games. Games added from another machine show after Refresh.",
                  foreground=apptheme.DIM, wraplength=520).grid(row=r, column=1, columnspan=2, sticky="w"); r += 1

        btns = ttk.Frame(f)
        btns.grid(row=r, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="Save", command=self.save).pack(side="right", padx=(0, 8))
        self._kind()
        self.grab_set()

    def _kind(self):
        share = self.v_kind.get() == "share"
        for w in self.share_box.winfo_children():
            try:
                w.state(["!disabled"] if share else ["disabled"])
            except tk.TclError:
                pass
        for w in self.folder_row.winfo_children():
            w.state(["disabled"] if share else ["!disabled"])

    def _browse(self, var):
        d = filedialog.askdirectory(parent=self, initialdir=var.get() or str(Path.home()))
        if d:
            var.set(str(Path(d)))

    def _form(self):
        """The form's values, read on the Tk thread (background threads must not touch Tk)."""
        return {"kind": self.v_kind.get(), "folder": self.v_folder.get().strip(), "host": self.v_host.get().strip(),
                "share": self.v_share.get().strip(), "sub": self.v_sub.get(), "user": self.v_user.get(),
                "password": self.v_pass.get(), "rclone": self.v_rclone.get().strip()}

    @staticmethod
    def _runner(form):
        exe = form["rclone"] or cloudsync.find_rclone("")
        if not exe or not Path(exe).is_file():
            raise RuntimeError("rclone wasn't found. Click Download, or enter where rclone is.")
        return L.limit_runner(cloudsync.RcloneRunner(exe, L.rclone_conf(), lambda m: None))

    @staticmethod
    def _location(runner, form):
        """Library location from the form (writes the share's rclone remote when that's chosen)."""
        if form["kind"] == "folder":
            if not form["folder"]:
                raise RuntimeError("Enter the library folder.")
            return form["folder"]
        if not form["host"] or not form["share"]:
            raise RuntimeError("Enter the computer's name and the share name.")
        return L.setup_share(runner, form["host"], form["share"], form["sub"], form["user"], form["password"])

    def test(self):
        self.test_label.config(text="Testing…", foreground=apptheme.DIM)
        form = self._form()

        def work():
            try:
                runner = self._runner(form)
                loc = self._location(runner, form)
                rc, out = runner.capture(["lsf", "--dirs-only", "--max-depth", "1", loc], timeout=60, merge=False)
                if rc != 0:
                    raise RuntimeError(L._last_lines(out) or f"rclone exited with {rc}")
                dirs = [d.strip("/") for d in out.splitlines() if d.strip() and not d.startswith(".")]
                known = [d for d in dirs if L.canonical(d) in L.SYSTEMS]
                if known:
                    msg = (f"Connected. Found {len(known)} system folder(s): "
                           + ", ".join(L.system_name(d) for d in known[:8]) + ("…" if len(known) > 8 else ""))
                    color = COLORS["here"]
                elif dirs:
                    msg = ("Connected, but no system folders like ps2 or gc are directly inside. "
                           "Is this the folder that holds them?")
                    color = COLORS["partial"]
                else:
                    msg = "Connected; the folder is empty (fine if you haven't copied the ROMs yet)."
                    color = COLORS["partial"]
            except Exception as ex:  # noqa
                msg, color = f"Couldn't connect: {ex}", COLORS["failed"]
            self.app.events.put(("call", lambda: self.winfo_exists() and
                                 self.test_label.config(text=msg, foreground=color)))
        threading.Thread(target=work, daemon=True).start()

    def _system_folders_section(self, f, r, cfg):
        """Systems kept somewhere else on this machine (e.g. Xbox 360 and PS3 on another drive)."""
        self.sys_folders = dict(cfg.get("system_folders") or {})
        ttk.Label(f, text="Systems kept elsewhere on this machine:").grid(row=r, column=0, sticky="nw", pady=(8, 0))
        box = ttk.Frame(f)
        box.grid(row=r, column=1, columnspan=2, sticky="ew", padx=6, pady=(8, 0)); r += 1
        self.sf_list = tk.Listbox(box, height=3, exportselection=False)
        self.sf_list.pack(side="left", fill="x", expand=True)
        bb = ttk.Frame(box)
        bb.pack(side="left", padx=(6, 0))
        ttk.Button(bb, text="Add…", command=self._add_system_folder).pack(fill="x")
        ttk.Button(bb, text="Remove", command=self._remove_system_folder).pack(fill="x", pady=(4, 0))
        ttk.Label(f, text="A system here is read from its own folder (another drive, say) as well as the ROM "
                  "folder, and its games are checked out there. A folder inside the system's ROM folder "
                  "(such as xbox360/roms) is read instead of it, so the rest of that folder isn't listed.", foreground=apptheme.DIM,
                  wraplength=560).grid(row=r, column=1, columnspan=2, sticky="w"); r += 1
        self._fill_system_folders()
        return r

    def _fill_system_folders(self):
        self.sf_list.delete(0, "end")
        self.sf_rows = sorted(self.sys_folders, key=lambda k: L.system_name(k).lower())
        for k in self.sf_rows:
            self.sf_list.insert("end", f"{L.system_name(k)}  →  {self.sys_folders[k]}")

    def _add_system_folder(self):
        names = sorted({L.system_name(k): k for k in L.SYSTEMS}.items(), key=lambda kv: kv[0].lower())
        dlg = tk.Toplevel(self)
        dlg.title("Keep a system somewhere else")
        dlg.transient(self)
        fr = ttk.Frame(dlg, padding=12)
        fr.pack(fill="both", expand=True)
        ttk.Label(fr, text="System:").grid(row=0, column=0, sticky="w")
        v_sys = tk.StringVar()
        cb = ttk.Combobox(fr, textvariable=v_sys, values=[n for n, _k in names], state="readonly", width=34)
        cb.grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(fr, text="Its folder:").grid(row=1, column=0, sticky="w", pady=(6, 0))
        v_dir = tk.StringVar()
        ttk.Entry(fr, textvariable=v_dir, width=44).grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 0))
        ttk.Button(fr, text="Browse…", command=lambda: self._browse(v_dir)).grid(row=1, column=2, pady=(6, 0))

        def ok():
            key = dict(names).get(v_sys.get())
            folder = v_dir.get().strip()
            if not key or not folder:
                messagebox.showinfo(APP_NAME, "Choose a system and its folder.", parent=dlg)
                return
            if not Path(folder).is_dir():
                messagebox.showerror(APP_NAME, f"{folder} isn't a folder on this machine.", parent=dlg)
                return
            self.sys_folders[key] = folder
            self._fill_system_folders()
            dlg.destroy()
        bb = ttk.Frame(fr)
        bb.grid(row=2, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(bb, text="Add", command=ok).pack(side="left")
        ttk.Button(bb, text="Cancel", command=dlg.destroy).pack(side="left", padx=(6, 0))
        self._sf_dialog = (dlg, v_sys, v_dir, ok)          # for tests
        return dlg

    def _remove_system_folder(self):
        sel = self.sf_list.curselection()
        if sel:
            self.sys_folders.pop(self.sf_rows[sel[0]], None)
            self._fill_system_folders()

    def download_rclone(self):
        self.v_rclone.set("Downloading…")

        def work():
            try:
                path = str(cloudsync.download_rclone(log=lambda m: None))
            except Exception as ex:  # noqa
                path, err = "", str(ex)
                self.app.events.put(("call", lambda: messagebox.showerror(APP_NAME, f"Download failed: {err}",
                                                                          parent=self.app)))
            self.app.events.put(("call", lambda: self.winfo_exists() and self.v_rclone.set(path)))
        threading.Thread(target=work, daemon=True).start()

    def save(self):
        form = self._form()
        try:
            runner = self._runner(form)
            loc = self._location(runner, form)
        except Exception as ex:  # noqa
            messagebox.showerror(APP_NAME, str(ex), parent=self)
            return
        local = self.v_local.get().strip()
        if L.same_or_nested(loc, local):
            messagebox.showerror(APP_NAME, "The library and this machine's ROM folder must be different folders "
                                 "(and not one inside the other).", parent=self)
            return
        cfg = self.app.cfg
        cfg["library"] = loc
        cfg["local_roms"] = local
        cfg["machine_label"] = self.v_label.get().strip()
        cfg["rclone"] = self.v_rclone.get().strip()
        cfg["bios_on_checkout"] = bool(self.v_bios.get())
        cfg["startup_refresh"] = next((k for k, v in LibraryApp.STARTUP_REFRESH.items()
                                       if v == self.v_startup.get()), "day")
        cfg["system_folders"] = dict(self.sys_folders)
        if self.v_kind.get() == "share":
            cfg["share"] = {"host": self.v_host.get().strip(), "share": self.v_share.get().strip(),
                            "folder": self.v_sub.get().strip(), "user": self.v_user.get().strip()}
        self.destroy()
        self.app.apply_settings()


def main():
    import applog
    applog.setup(L.APP_DIR, "library")              # before anything else, so a start-up error is logged
    applog.catch_crashes()
    try:
        app = LibraryApp()
    except Exception:
        applog.log.exception("The ROM Library couldn't start")
        applog.flush()
        raise
    if "--bios" in sys.argv:                 # opened from the Save Manager's BIOS button
        app.after(300, app.open_bios)
    app.mainloop()


if __name__ == "__main__":
    main()
