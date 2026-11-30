"""ROM Library stacks: discs, regions and variants of one game shown as one entry (display only).
  * the rules: disc / region / language / revision / beta tags are ignored for grouping, 'Name, The'
    = 'The Name'; versions go USA > Europe > Japan, release before variants, newest revision first;
  * list view: one row with a badge, ▸ opens one row per disc/version; covers: one cover, a badge;
  * a stack acts as its preferred version (all its discs); Discs ▸ / Versions ▸ act on one part;
  * hiding a stack hides every part; the controller's menu opens the submenus; stacking can be
    switched off (remembered). Run with xvfb-run -a."""
import faulthandler, os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/stacks"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
faulthandler.dump_traceback_later(150, exit=True)
import romlibrary as L, ui_library as U, libpad, mainpad

checks = 0


def ok(c, what):
    global checks
    assert c, what
    checks += 1


# 1. the rules
class I:
    def __init__(self, t, system="psx"):
        self.system, self.title, self.key = system, t, f"{system}/{t}.chd"


st = {s.key: s for s in L.build_stacks([I(t) for t in (
    "Final Fantasy VII (Japan) (Disc 1)", "Final Fantasy VII (Europe) (Disc 2)", "Final Fantasy VII (USA) (Disc 2)",
    "Final Fantasy VII (USA) (Disc 1)", "Final Fantasy VII (Europe) (Disc 1)", "Final Fantasy VII (USA) (Disc 3)",
    "Crash Bandicoot (USA) (Beta)", "Crash Bandicoot (Europe) (En,Fr,De)", "Crash Bandicoot (USA)",
    "Crash Bandicoot (USA) (Rev 1)", "Legend of Zelda, The (USA)", "The Legend of Zelda (Japan)",
    "Metal Gear Solid (USA) (Disc 1)", "Metal Gear Solid 2 (USA)")] + [I("Final Fantasy VII (USA)", "pc")]
    + [I("Okami (USA)", "ps2"), type("J", (), {"system": "ps2", "title": "Okami (USA)", "key": "ps2/Okami (USA).iso"})()])}
okami = st["ps2/okami"]
ok(okami.badge() == "2 versions" and sorted(okami.labels) == ["Okami (USA) · CHD", "Okami (USA) · ISO"], okami.labels)
ff = st["psx/final fantasy vii"]
ok(ff.labels == ["Final Fantasy VII (USA)", "Final Fantasy VII (Europe)", "Final Fantasy VII (Japan)"], ff.labels)
ok([k.split("(Disc ")[1][0] for k in ff.versions[0]] == ["1", "2", "3"], ff.versions[0])
ok(ff.badge() == "3 discs · 3 versions", ff.badge())
crash = st["psx/crash bandicoot"]
ok(crash.labels == ["Crash Bandicoot (USA) (Rev 1)", "Crash Bandicoot (USA)", "Crash Bandicoot (USA) (Beta)",
                    "Crash Bandicoot (Europe) (En,Fr,De)"], crash.labels)
ok(len(st["psx/the legend of zelda"].versions) == 2, "'Legend of Zelda, The' joins 'The Legend of Zelda'")
ok("psx/metal gear solid 2" in st and len(st["psx/metal gear solid"].members) == 1, "sequels stay apart")
ok(len(st["pc/final fantasy vii"].members) == 1, "other systems stay apart")
print("1. the stacking rules: ok")

# a library
lib, local = T / "NUC/Games/roms", T / "Emulation/roms"
names = ["Final Fantasy VII (USA) (Disc 1).chd", "Final Fantasy VII (USA) (Disc 2).chd",
         "Final Fantasy VII (USA) (Disc 3).chd", "Final Fantasy VII (Europe) (Disc 1).chd",
         "Final Fantasy VII (Europe) (Disc 2).chd", "Crash Bandicoot (USA).chd",
         "Crash Bandicoot (Japan).chd", "Spyro the Dragon (USA).chd"]
for n in names:
    p = lib / "psx" / n; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(os.urandom(300))
(local / "psx").mkdir(parents=True)
shutil.copy(lib / "psx/Crash Bandicoot (Japan).chd", local / "psx/Crash Bandicoot (Japan).chd")
app = U.LibraryApp(cfg={"library": str(lib), "local_roms": str(local), "view": "list"})


def pump(sec=0.3, until=None):
    end = time.time() + sec
    while time.time() < end:
        app.update(); time.sleep(0.03)
        if until and until():
            return True
    return bool(until and until())


assert pump(30, lambda: app.lib and len(app.lib.items) == 8 and not app._indexing)
FF1, FF2, FF3 = (f"psx/Final Fantasy VII (USA) (Disc {n}).chd" for n in (1, 2, 3))
EU1, EU2 = (f"psx/Final Fantasy VII (Europe) (Disc {n}).chd" for n in (1, 2))
CR, CRJ, SP = "psx/Crash Bandicoot (USA).chd", "psx/Crash Bandicoot (Japan).chd", "psx/Spyro the Dragon (USA).chd"
added = []
app.q.add = lambda kind, keys: added.append((kind, list(keys)))

# 2. list view
app.fill_games(); pump(0.3)
rows = list(app.tree.get_children())
ok(sorted(rows) == sorted([FF1, CR, SP]), rows)
ok("[3 discs · 2 versions]" in app.tree.item(FF1, "values")[1], app.tree.item(FF1, "values"))
ok(len(app.tree.get_children(FF1)) == 5 and app.tree.get_children(FF1)[0] == U.PART + FF1, app.tree.get_children(FF1))
ok("another version is on this machine" in app.tree.item(CR, "values")[4], app.tree.item(CR, "values"))
ok("8 files" in app.count_label.cget("text") and app.count_label.cget("text").startswith("3 games"),
   app.count_label.cget("text"))
app.tree.selection_set([FF1]); app._update_selection(); pump(0.2)
ok(app.selected() == [FF1, FF2, FF3], app.selected())
texts = [w.cget("text") for w in app.details.inner.winfo_children() if isinstance(w, (U.ttk.Label, U.tk.Label))
         and "text" in w.keys()]
ok(any("3 discs · 2 versions" in t for t in texts) and any("Final Fantasy VII (Europe)" in t for t in texts), texts)
app.check_out(); pump(0.1)
ok(added and added[-1] == ("checkout", [FF1, FF2, FF3]), added)
print("2. list: one row per game, ▸ parts, the stack acts as the USA version (all 3 discs): ok")

# 3. menus: Discs ▸ and Versions ▸ act on one part
items = libpad.game_items(app, app.selected())
labels = [t for t, _f in items]
ok(labels[:2] == ["Discs", "Versions"], labels)
discs = dict(items)["Discs"]
ok([t for t, _ in discs] == ["Disc 1 · Final Fantasy VII (USA)", "Disc 2 · Final Fantasy VII (USA)",
                             "Disc 3 · Final Fantasy VII (USA)", "Disc 1 · Final Fantasy VII (Europe)",
                             "Disc 2 · Final Fantasy VII (Europe)"], [t for t, _ in discs])
versions = dict(items)["Versions"]
ok([t for t, _ in versions] == ["Final Fantasy VII (USA) (3 discs)", "Final Fantasy VII (Europe) (2 discs)"], versions)
dict(dict(versions)["Final Fantasy VII (Europe) (2 discs)"])["⬇ Check out"]()
ok(added[-1] == ("checkout", [EU1, EU2]), added[-1])
dict(dict(discs)["Disc 2 · Final Fantasy VII (USA)"])["⬇ Check out"]()
ok(added[-1] == ("checkout", [FF2]), added[-1])
ok(app.selected() == [FF1, FF2, FF3], "the selection is unchanged afterwards")
m = app.popup(type("E", (), {"x_root": 10, "y_root": 10})(), items, "FF7")
ok(m.type(2) == "cascade" and m.entrycget(2, "label") == "Discs", "right-click shows them as submenus")
m.unpost()
# a single disc row
app.tree.item(FF1, open=True); app.tree.selection_set([U.PART + EU1]); app._update_selection(); pump(0.2)
ok(app.selected() == [EU1] and app.selected_stack() is None, app.selected())
print("3. Discs ▸ and Versions ▸ act on just that disc or version: ok")

# 4. covers
app.set_view("covers"); pump(0.5)
ok(sorted(app.grid_view.keys) == sorted([FF1, CR, SP]), app.grid_view.keys)
ok(app.stack_badge(FF1) == "3 discs · 2 versions" and app.stack_badge(CR) == "2 versions" and not app.stack_badge(SP), "")
ok(any(app.grid_view.canvas.itemcget(i, "text") == "3 discs · 2 versions"
       for i in app.grid_view.canvas.find_all() if app.grid_view.canvas.type(i) == "text"), "the badge is drawn")
app._select([EU2]); pump(0.2)
ok(app.grid_view.sel == [FF1], "a disc selects its stack's cover")
print("4. covers: one cover per game with a badge: ok")

# 5. the controller menu follows a submenu
pad = mainpad.PadBase.__new__(mainpad.PadBase); pad.app = app; pad.menu = None; pad.zone = "games"
pad.show_hint = lambda: None
pad.open_menu("FF7", libpad.game_items(app, app.selected()))
ok(pad.menu.lb.get(0).endswith("▸"), pad.menu.lb.get(0))
pad.menu.act("ok")                                        # Discs ▸
sub = pad.menu.next
ok(sub is not None and sub.lb.get(0).startswith("Disc 1"), "the submenu opens in its place")
pad.menu, menu = sub, sub
menu.act("ok")                                            # Disc 1 · USA ▸
ok(menu.next is not None and menu.next.lb.get(0) == "⬇ Check out", menu.next.lb.get(0, "end"))
menu.next.act("ok")
ok(added[-1] == ("checkout", [FF1]), added[-1])
print("5. the controller opens Discs ▸ / Versions ▸ too: ok")

# 6. hiding a stack hides every part
app.grid_view.set_selection([FF1]); app.on_grid_select(); pump(0.1)
app.toggle_hidden()
ok(pump(15, lambda: all(app.lib.is_hidden(k) for k in (FF1, FF2, FF3, EU1, EU2))), "every disc and version")
ok(pump(10, lambda: sorted(app.grid_view.keys) == sorted([CR, SP])), app.grid_view.keys)
app.v_filter.set("Hidden"); app.fill_games(); pump(0.2)
ok(app.grid_view.keys == [FF1] and app.stack_badge(FF1) == "3 discs · 2 versions", app.grid_view.keys)
app.grid_view.set_selection([FF1]); app.on_grid_select(); pump(0.1)
app.toggle_hidden()
ok(pump(15, lambda: not any(app.lib.is_hidden(k) for k in (FF1, EU2))), "shown again")
app.v_filter.set(U.FILTERS[0])
print("6. hiding a stack hides every disc and version: ok")

# 7. switched off
app.set_stacking(False); pump(0.3)
ok(len(app.grid_view.keys) == 8 and app.cfg["stack"] is False and not app.stacks, len(app.grid_view.keys))
app.set_stacking(True); pump(0.3)
ok(len(app.grid_view.keys) == 3 and app.cfg["stack"] is True, "")
print("7. stacking can be switched off, and is remembered: ok")
app.destroy()
print(f"gui_stacks: {checks} checks passed OK")
