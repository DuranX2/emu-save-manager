"""ROM Library start-up on a big ROM folder. Reported on the PC: the Library "crashed" opening; its log
showed the window busy for over 10 s in refresh_local -> list_local (this machine's ~10,600 games,
PS3 / Xbox 360 folders of many files, a cold disk) and nothing after: Windows called it "Not
responding". Now the window thread never scans this machine's folders: it shows the library and
this machine's games as the last scan found them (or, the first time, fills them in when the
background scan finishes); the refresh scans in the background."""
import os, shutil, sys, threading, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/libstart"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
import cloudsync, romlibrary as L, ui_library as U

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


def mk(p, size=100):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"\0" * size); return p


lib, local, other = T / "NUC/roms", T / "Emulation/roms", T / "E/PS3"
for n in ("A (USA).sfc", "B (USA).sfc", "C (USA).sfc"):
    mk(lib / "snes" / n)
mk(local / "snes/A (USA).sfc"); mk(local / "snes/Mine (USA).sfc")
mk(other / "Game [BLUS1]/PS3_GAME/USRDIR/EBOOT.BIN"); mk(lib / "ps3/Game [BLUS1]/PS3_GAME/USRDIR/EBOOT.BIN")
runner = cloudsync.RcloneRunner(shutil.which("rclone"), "", lambda m: None)
folders = {"ps3": str(other)}

# 1. a scan saves this machine's games; a new start reads them back without scanning
lb = L.Library(runner, str(lib), str(local), machine="pc", label="PC", system_folders=folders)
lb.refresh()
ok(L.LOCAL_CACHE.is_file(), "saved")
lb2 = L.Library(runner, str(lib), str(local), machine="pc", label="PC", system_folders=folders)
ok(lb2.load_cache() and lb2.load_local_cache(), "read back")
ok(set(lb2.local) == set(lb.local) and lb2.status("snes/A (USA).sfc")[0] == "here", (set(lb2.local), set(lb.local)))
ok(lb2.status("snes/Mine (USA).sfc")[0] == "local_only" and lb2.local_roots.get("ps3/Game [BLUS1]") == other,
   lb2.local_roots)
lb3 = L.Library(runner, str(lib), str(T / "elsewhere"), machine="pc", label="PC", system_folders=folders)
ok(not lb3.load_local_cache(), "another ROM folder: not used")
lb4 = L.Library(runner, str(lib), str(local), machine="pc", label="PC", system_folders={})
ok(not lb4.load_local_cache(), "other system folders: not used")
print("1. this machine's games are saved after a scan and read back at the next start: ok")

# 2. the window never scans on its own thread at start-up - with the saved list and without it
calls = []
real_list_local = L.list_local


def watched(root):
    calls.append(threading.current_thread() is threading.main_thread())
    time.sleep(0.5)                                   # a slow disk
    return real_list_local(root)


L.list_local = watched
U.messagebox.showerror = lambda *a, **k: None
cfg = dict(L.load_config(), library=str(lib), local_roms=str(local), system_folders=folders, view="list")
for label, drop in (("with the saved list", False), ("first start (no saved list)", True)):
    if drop:
        L.LOCAL_CACHE.unlink()
    calls.clear()
    t0 = time.time()
    app = U.LibraryApp(cfg=dict(cfg))
    app.update()
    opened = time.time() - t0
    end = time.time() + 30
    while time.time() < end and not (app.lib and app.lib.status("snes/A (USA).sfc")[0] == "here"
                                      and not app._indexing):
        app.update(); time.sleep(0.05)
    ok(calls and not any(calls), (label, calls))          # scanned, but never on the window thread
    ok(opened < 0.5 + 0.4, (label, opened))
    ok(app.lib.status("snes/A (USA).sfc")[0] == "here", (label, app.lib.status("snes/A (USA).sfc")))
    app.destroy()
    print(f"2. {label}: the window opened in {opened:.2f} s; this machine was scanned in the background: ok")
L.list_local = real_list_local
print(f"all {checks} checks passed")
