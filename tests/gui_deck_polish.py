"""ROM Library on the Steam Deck's screen (1280x800, the "compact" layout). Reported: strings in the
systems list cut off. Now: names that don't fit end in "…" and the selected one scrolls to show the
rest; counts read "12/345"; the longest system names have short forms there (and are sorted as
shown); with one system chosen the game list drops its System column and the Game column fills the
list; the selected title scrolls when it's cut; the status line is cut to fit and scrolled through.
Run under xvfb-run with a 1280x800 screen."""
import os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/deckpolish"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
import tkinter as tk
from tkinter import ttk
import marquee as MQ, romlibrary as L, ui_library as U

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


def pump(app, sec):
    end = time.time() + sec
    while time.time() < end:
        app.update(); time.sleep(0.01)


# 1. the helpers
r = tk.Tk(); r.geometry("140x300")
import tkinter.font as tkfont
f = tkfont.nametofont("TkDefaultFont")
long = "PC Engine CD / TurboGrafx-CD and a lot more words"
cut = MQ.fit(f, long, 100)
ok(cut.endswith("…") and f.measure(cut) <= 100 and long.startswith(cut[:-1]), cut)
ok(MQ.fit(f, "Short", 100) == "Short", "")
tv = ttk.Treeview(r, columns=("name",), show="headings"); tv.column("name", width=120); tv.pack(fill="x")
MQ.TreeMarquee.DELAY_MS, MQ.TreeMarquee.STEP_MS, MQ.TreeMarquee.END_MS = 50, 10, 50
m = MQ.TreeMarquee(tv, "name", ellipsize=True)
tv.insert("", "end", iid="a", values=(m.shown("a", long),))
tv.insert("", "end", iid="b", values=(m.shown("b", "Short"),))
pump(r, 0.1)
ok(tv.set("a", "name").endswith("…") and tv.set("b", "name") == "Short", tv.set("a", "name"))
tv.selection_set("a"); pump(r, 0.3)
W = int(tv.column("name", "width")) - m.PAD
ok(tv.set("a", "name") != MQ.fit(f, long, W) and long.find(tv.set("a", "name").rstrip("…")) > 0,
   tv.set("a", "name"))                                   # scrolled on: a later part of the name shows
tv.selection_set("b"); pump(r, 0.1)
ok(tv.set("a", "name") == MQ.fit(f, long, W), tv.set("a", "name"))   # put back when left
r.geometry("420x300"); pump(r, 0.3)                       # the window (and the column) widens
ok(tv.set("a", "name") == long, "re-cut when the column widens")
r.geometry("140x300"); pump(r, 0.2)
lab = ttk.Label(r, text=""); lab.pack(fill="x")
MQ.LabelMarquee.DELAY_MS, MQ.LabelMarquee.STEP_MS, MQ.LabelMarquee.END_MS = 50, 5, 50
lm = MQ.LabelMarquee(lab); pump(r, 0.1)
lm.set("A very long status message " * 6); pump(r, 0.05)
ok(lab.cget("text").endswith("…") and f.measure(lab.cget("text")) <= lab.winfo_width(), lab.cget("text"))
r.destroy()
print("1. '…' to fit, the selected row scrolls and is put back, labels scroll: ok")

# 2. the Library in the Deck layout
def mk(p):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"\0" * 10)


lib, local = T / "NUC/roms", T / "Emulation/roms"
for s in ("gba", "pcengine", "pcenginecd", "ngpc", "snes", "atarijaguar", "nds"):
    for i in range(3):
        mk(lib / s / f"Legend of the Long Title - Extended Subtitle Edition (USA) (Rev 1) {i}.bin")
mk(local / "gba/Legend of the Long Title - Extended Subtitle Edition (USA) (Rev 1) 0.bin")
U.messagebox.showerror = lambda *a, **k: None
app = U.LibraryApp(cfg=dict(L.load_config(), library=str(lib), local_roms=str(local), view="list"))
app.geometry("1280x800+0+0")
end = time.time() + 40
while time.time() < end and not (app.lib and app.lib.items and not app._indexing):
    pump(app, 0.05)
pump(app, 0.5)
ok(app.compact, "1280x800 is the Deck layout")
rows = {i: app.sys_tree.item(i, "values") for i in app.sys_tree.get_children()}
ok(rows["gba"][0] == "GB Advance" and rows["pcenginecd"][0].startswith("PC Engine CD"), rows)
ok(rows["gba"][1] == "1/3" and rows[U.ALL][1] == "1/21", rows)
shown = [app.sys_marquee.full[i] for i in app.sys_tree.get_children() if i != U.ALL]
ok(shown == sorted(shown, key=str.lower), shown)                  # sorted as shown
w = int(app.sys_tree.column("name", "width")) - MQ.TreeMarquee.PAD
ok(all(app.sys_marquee.font.measure(v[0]) <= w for v in rows.values()), (w, rows))
print("2. systems: short names, '12/345' counts, sorted as shown, every name fits:", [v[0] for v in rows.values()])

# 3. one system: no System column, the Game column fills the list; All: it's back
app.sys_tree.selection_set("gba"); pump(app, 0.6)
ok("system" not in app.tree.cget("displaycolumns"), app.tree.cget("displaycolumns"))
used = int(app.tree.column("#0", "width")) + sum(int(app.tree.column(c, "width")) for c in app.tree.cget("displaycolumns"))
ok(abs(used - app.tree.winfo_width()) <= 8, (used, app.tree.winfo_width()))
app.sys_tree.selection_set(U.ALL); pump(app, 0.6)
ok("system" in app.tree.cget("displaycolumns"), app.tree.cget("displaycolumns"))
print("3. one system: the System column goes and Game fills the list; All systems: it's back: ok")

# 4. the status line fits its room
app.set_status("Dreamcast BIOS: not in your BIOS Vault (Flycast runs most games without it). "
               "Add your own BIOS files to the vault, then Install, and they are copied in.")
pump(app, 0.2)
ok(app.status.cget("text").endswith("…") and app.status.winfo_width() < 1280, app.status.cget("text"))
ok(app.status_marquee.text.startswith("Dreamcast BIOS"), "the whole message is kept")
app.destroy()
print("4. a long status message is cut to its room (and scrolled through): ok")
print(f"gui_deck_polish OK ({checks} checks)")
