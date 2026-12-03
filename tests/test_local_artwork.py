"""ROM Library artwork for games that are only on this machine. The user's PS3 and Xbox 360 games kept
in their own folders (Settings > Systems kept elsewhere) got no artwork unless they were also in the
library: the look-up only took library games. Now a look-up (all games, one system, selected) covers
games only here too; the result is stored in the library under the same key, so it is already there
if the game is added to the library later. Edit information / own cover are offered for them too;
Hide and Favourite stay library-only (they are kept in the library's own list).
Part 3 opens the window (run with xvfb-run -a)."""
import io, os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/localart"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
import cloudsync, romlibrary as L, libmeta as M
from PIL import Image

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


def mk(path, size=1000):
    p = Path(path); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(os.urandom(size)); return p


def png():
    b = io.BytesIO(); Image.new("RGB", (300, 420), (200, 30, 30)).save(b, "PNG"); return b.getvalue()


lib = T / "NUC/roms"
mk(lib / "xbox360/Halo 3 (USA).iso"); mk(lib / "snes/Platformer (USA).sfc")
roms = T / "deck/Emulation/roms"
mk(roms / "snes/Mine Only (USA).sfc")                          # only here, in the ROM folder
x360 = roms / "xbox360"
mk(x360 / "roms/Halo 3 (USA).iso"); mk(x360 / "roms/Gears of War (USA).iso")   # Gears: only here
mk(x360 / "cache000/00000000/data.bin", 50)
ps3 = T / "E/PS3 Games"
mk(ps3 / "Demon's Souls [BLUS30443]/PS3_GAME/USRDIR/EBOOT.BIN", 500)          # only here, other drive
runner = cloudsync.RcloneRunner(shutil.which("rclone"), "", lambda m: None)
lb = L.Library(runner, str(lib), str(roms), machine="deck", label="Deck",
               system_folders={"xbox360": str(x360 / "roms"), "ps3": str(ps3)})
lb.refresh()
GEARS, SOULS, MINE = "xbox360/Gears of War (USA).iso", "ps3/Demon's Souls [BLUS30443]", "snes/Mine Only (USA).sfc"
for k in (GEARS, SOULS, MINE):
    ok(lb.status(k)[0] == "local_only", (k, lb.status(k)))


class Fake:
    """A source that knows every game: records what it was asked."""
    name, label, available = "fake", "Fake", True

    def __init__(self):
        self.asked = []

    def lookup(self, item):
        self.asked.append(item.key)
        return {"title": item.title, "desc": f"About {item.title}"}, {"cover": png()}


# 1. the look-up covers games only on this machine, and stores them in the library
store = M.MetaStore(lb)
src = Fake()
M.Scraper(store, [src], lb.all_keys()).run()
for k in (GEARS, SOULS, MINE, "xbox360/Halo 3 (USA).iso"):
    ok(k in src.asked, (k, src.asked))
    ok(store.get(k).get("desc") and store.get(k).get("media", {}).get("cover"), (k, store.get(k)))
ok(not any("cache000" in k for k in src.asked), src.asked)
store2 = M.MetaStore(lb); store2.load()
ok(store2.get(GEARS).get("desc", "").startswith("About Gears of War"), store2.get(GEARS))
print("1. games only on this machine are looked up and saved to the library: ok")

# 2. the key is the same once the game is added to the library: nothing to look up again
shutil.copy(x360 / "roms/Gears of War (USA).iso", lib / "xbox360/Gears of War (USA).iso")
lb.refresh()
ok(lb.status(GEARS)[0] == "here", lb.status(GEARS))
src2 = Fake()
M.Scraper(store2, [src2], lb.all_keys()).run()
ok(GEARS not in src2.asked and store2.get(GEARS).get("desc"), src2.asked)
os.remove(lib / "xbox360/Gears of War (USA).iso"); lb.refresh()
print("2. added to the library later, the game keeps its artwork: ok")

# 3. the window: Artwork scopes, one system, menus
import tkinter as tk
import ui_library as U, ui_covers as C, libpad as P
app = U.LibraryApp.__new__(U.LibraryApp)
started = []
U.LibraryApp.start_scrape = lambda self, keys, **kw: started.append(list(keys))
cfg = {"library": str(lib), "local_roms": str(roms), "system_folders": {"xbox360": str(x360 / "roms"), "ps3": str(ps3)}}
L.save_config(dict(L.load_config(), **cfg))
app = U.LibraryApp()
end = time.time() + 30
while time.time() < end and not (app.lib and app.lib.local and app.meta is not None):
    app.update(); time.sleep(0.05)
ok(app.lib and GEARS in app.lib.local, "the window loaded the library")
app.scrape_system("xbox360")
ok(started and GEARS in started[-1] and "xbox360/Halo 3 (USA).iso" in started[-1], started[-1:])
app.scrape_system("ps3")
ok(started[-1] == [SOULS], started[-1])
dlg = C.ArtworkDialog(app)
dlg.v_scope.set("all"); dlg.start()
ok(all(k in started[-1] for k in (GEARS, SOULS, MINE)), started[-1])
app.system_sel = "ps3"; dlg.v_scope.set("system"); dlg.start()
ok(started[-1] == [SOULS], started[-1])
dlg.destroy()
app._override_keys = [GEARS]
labels = [lab for lab, _f in P.game_items(app, [GEARS], parts=False)]
ok("Edit information…" in labels and "Use my own cover picture…" in labels, labels)
ok("Hide" not in labels and "★ Favourite" not in labels, labels)
opened = []
C.EditInfoDialog = lambda a, k: opened.append(k)
app.edit_info(GEARS)
ok(opened == [GEARS], opened)
app._override_keys = None
app.destroy()
print("3. Artwork… (all / one system), the system menu and the game menu include them: ok")
print(f"all {checks} checks passed")
