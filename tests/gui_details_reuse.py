"""ROM Library details pane: its widgets are kept and reused, never destroyed, when the selection
moves (Deck log 2026-12-18: destroying them took ~1.6 s per move under gamescope). Checks:
  1  moving between games destroys no widget, and the pane's widget count stops growing
  2  what's shown is the current game's (title, facts, status, buttons), in the right order,
     with nothing left over from the previous game; a game with fewer facts hides the extra rows
  3  the buttons run the current game's actions (not the first game's)
  4  several selected, and nothing selected, show correctly; then a single game again
Run with xvfb-run -a."""
import faulthandler, os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/detailsreuse"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
faulthandler.dump_traceback_later(120, exit=True)
import tkinter as tk
from tkinter import ttk
import ui_library as U, ui_covers as C

checks = 0


def ok(c, what):
    global checks
    if not c:
        raise SystemExit(f"FAILED: {what}")
    checks += 1


lib, local = T / "lib", T / "local"
for i in range(12):
    p = lib / "snes" / f"Game {i:02d} (USA).sfc"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * (1000 + i))
local.mkdir()
(local / "snes").mkdir()
shutil.copy(lib / "snes" / "Game 03 (USA).sfc", local / "snes" / "Game 03 (USA).sfc")   # one is here
app = U.LibraryApp(cfg={"library": str(lib), "local_roms": str(local), "view": "covers"})


def pump(sec, until=None):
    end = time.time() + sec
    while time.time() < end:
        app.update(); time.sleep(0.01)
        if until and until():
            return True
    return bool(until and until())


ok(pump(20, lambda: app.lib and len(app.lib.items) == 12 and not app._indexing), "library indexed")
pump(0.5)
dp = app.details
keys = sorted(app.lib.items)
# game information: one game with many facts, one with few
if app.meta is not None:
    app.meta.edit(keys[0], {"title": "First Game", "genre": "Racing", "players": "1-2",
                            "developer": "Dev One", "publisher": "Pub One", "date": "1994"})
    app.meta.edit(keys[1], {"title": "Second Game"})

destroyed = []
real_destroy = tk.Misc.destroy


def counting_destroy(self):
    try:
        if str(self).startswith(str(dp.inner)):
            destroyed.append(str(self))
    except Exception:  # noqa
        pass
    return real_destroy(self)


tk.Misc.destroy = counting_destroy


def visible_texts():
    """The pane's shown widgets' texts, in packing order (grid rows read left to right)."""
    out = []

    def walk(w):
        mgr = w.winfo_manager()
        kids = w.pack_slaves() if w.pack_slaves() else sorted(
            w.grid_slaves(), key=lambda c: (int(c.grid_info()["row"]), int(c.grid_info()["column"])))
        for c in kids:
            try:
                t = c.cget("text")
            except tk.TclError:
                t = None
            if t:
                out.append(t)
            walk(c)
    walk(dp.inner)
    return out


def show(key_list):
    dp.show(key_list, force=True)
    pump(0.1)


# 1 + 2 moving between games -----------------------------------------------------------------
show([keys[0]])
first = visible_texts()
ok(any("First Game" in t for t in first) and "Racing" in first and "Dev One" in first, first)
ok(first.index("Racing") < first.index("Dev One"), f"facts in order: {first}")
sizes = []
for k in keys[:8] * 3:
    show([k])
    sizes.append(len(dp._pool))
ok(not destroyed, f"no widget destroyed while moving: {destroyed[:5]}")
ok(sizes[-1] == sizes[7], f"the pool stops growing: {sizes}")
show([keys[1]])
second = visible_texts()
ok(any("Second Game" in t for t in second), second)
for leftover in ("First Game", "Racing", "Dev One", "Pub One", "1-2"):
    ok(leftover not in " | ".join(second), f"nothing left from the first game ({leftover}): {second}")
ok(any("In the library" in t for t in second), f"status shown: {second}")
show([keys[3]])
third = visible_texts()
ok(any("On this machine" in t for t in third) and "⬆ Check in" in third and "⬇ Check out" not in third,
   f"status and buttons for a game that's here: {third}")
print("1-2. moving reuses the pane's widgets and shows only the current game: ok")

# 3 buttons act on the current game ------------------------------------------------------------
called = []
app.choose_picture = lambda key, kind: called.append(("cover", key))
app.edit_info = lambda key: called.append(("edit", key))
show([keys[5]])
show([keys[6]])


def button(text):
    for w in dp._pool.values():
        if isinstance(w, ttk.Button) and w.winfo_manager() and w.cget("text") == text:
            return w
    return None


b = button("Edit…")
ok(b is not None, "the Edit button is shown")
b.invoke()
ok(called == [("edit", keys[6])], f"Edit is for the current game: {called}")
button("Choose cover…").invoke()
ok(called[-1] == ("cover", keys[6]), f"Choose cover is for the current game: {called}")
print("3. the buttons act on the current game: ok")

# 4 several, nothing, then one again -----------------------------------------------------------
show(keys[:3])
ok(any("3 games selected" in t for t in visible_texts()), visible_texts())
show([])
ok(any("Select a game" in t for t in visible_texts()), visible_texts())
show([keys[0]])
again = visible_texts()
ok(any("First Game" in t for t in again) and "Racing" in again, again)
ok(not any("games selected" in t or "Select a game" in t for t in again), f"nothing left over: {again}")
ok(not destroyed, f"still nothing destroyed: {destroyed[:5]}")
print("4. several, none, and one again: ok")

tk.Misc.destroy = real_destroy
app.destroy()
print(f"gui_details_reuse: {checks} checks passed")
