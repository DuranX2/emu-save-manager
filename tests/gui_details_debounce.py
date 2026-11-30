"""ROM Library on the Deck slowed to seconds per move: every step rebuilt the details pane (and each
picture arriving rebuilt it again), and clearing it got slow. Now:
  * moving quickly only moves the cursor; the pane updates once, ~150 ms after moving stops;
  * the same game again doesn't rebuild the pane; a change it shows (picture, favourite) does;
  * the covers and the pane use fonts that stay open (redraws don't open new ones).
Run with xvfb-run -a."""
import faulthandler, os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/debounce"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
faulthandler.dump_traceback_later(120, exit=True)
import ui_library as U, ui_covers as C, libpad

checks = 0


def ok(c, what):
    global checks
    assert c, what
    checks += 1


lib, local = T / "lib", T / "local"
for i in range(60):
    p = lib / "snes" / f"Game {i:02d} (USA).sfc"; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x" * 9)
local.mkdir()
app = U.LibraryApp(cfg={"library": str(lib), "local_roms": str(local), "view": "covers"})


def pump(sec, until=None):
    end = time.time() + sec
    while time.time() < end:
        app.update(); time.sleep(0.01)
        if until and until():
            return True
    return bool(until and until())


assert pump(20, lambda: app.lib and len(app.lib.items) == 60 and not app._indexing)
pump(0.5)
rebuilds = []
real_show = C.DetailsPanel._show
real_clear = C.DetailsPanel._clear


def counted_show(self, keys, stack=None):
    rebuilds.append(tuple(keys or ()))
    return real_show(self, keys, stack)


def slow_clear(self):                              # the Deck: clearing the pane got slow
    time.sleep(0.3)
    return real_clear(self)


C.DetailsPanel._show = counted_show
C.DetailsPanel._clear = slow_clear
keys = app.grid_view.keys

# 1. holding the D-pad: 20 quick steps
pad = libpad.LibraryPad.__new__(libpad.LibraryPad); pad.app = app; pad.marking = False; pad.zone = "games"
app.grid_view.set_selection([keys[0]]); app.on_grid_select(); pump(0.4)
rebuilds.clear()
t = time.time()
for i in range(1, 21):
    pad._go_to(keys[i]); app.update(); time.sleep(0.04)
moving = time.time() - t
ok(moving < 2.5, f"20 steps took {moving:.1f} s (each rebuild costs 0.3 s here)")
ok(len(rebuilds) <= 2, rebuilds)
ok(pump(1.5, lambda: app.details.key == keys[20]), app.details.key)
ok(rebuilds[-1] == (keys[20],), rebuilds)
print(f"1. 20 quick steps: {moving:.1f} s, {len(rebuilds)} rebuild(s); the pane follows once moving stops: ok")

# 2. nothing changed: no rebuild; something it shows changed: one rebuild
n = len(rebuilds)
app._update_selection(); pump(0.4)
app.on_image(keys[20]); pump(0.4)
ok(len(rebuilds) == n, "the same game and state: not rebuilt")
app.lib.shared.setdefault("items", {}).setdefault(keys[20], {})["fav"] = True
app.refresh_rows([keys[20]]); pump(0.4)
ok(len(rebuilds) == n + 1, "a favourite change shows")
print("2. unchanged: no rebuild; a change it shows: one rebuild: ok")

# 3. fonts stay open across redraws
C.DetailsPanel._clear = real_clear
before = set(app.tk.call("font", "names"))
for i in range(15):
    app.grid_view.draw(); app.details.show([keys[i]], force=True); app.update()
after = set(app.tk.call("font", "names"))
ok(len(after - before) == 0, after - before)
ok(len(C._FONTS) >= 3, C._FONTS)
print("3. redraws use fonts that stay open: ok")
app.destroy()
print(f"gui_details_debounce: {checks} checks passed OK")
