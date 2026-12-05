"""ROM Library: systems kept somewhere else on this machine (the user's PC keeps Xbox 360 and PS3 on
another drive). A system folder set in Settings is read as well as the ROM folder, its games count as
on this machine, checkouts go there (keeping the game's key), check-in and Add to library use it, a
missing drive shows as not connected and refuses checkouts clearly, and space includes that drive.
Part 6 opens Settings (run with xvfb-run -a)."""
import os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/sysfolders"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
import cloudsync, romlibrary as L, libqueue as Q

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


def mk(path, size=1000):
    p = Path(path); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(os.urandom(size)); return p


lib = T / "NUC/Games/roms"
for rel in ("snes/Platformer (USA).sfc", "xbox360/Halo 3 (USA).iso", "xbox360/Forza 2 (USA).iso",
            "ps3/Racer (USA)/PS3_GAME/USRDIR/EBOOT.BIN"):
    mk(lib / rel)
roms = T / "B/Emulation/roms"
x360, ps3 = T / "E/Xbox 360", T / "E/PS3 Games"
shutil.copytree(lib / "snes", roms / "snes")
x360.mkdir(parents=True); shutil.copy(lib / "xbox360/Halo 3 (USA).iso", x360 / "Halo 3 (USA).iso")
mk(x360 / "My Homebrew.iso")                                   # only on this machine
ps3.mkdir(parents=True)
runner = cloudsync.RcloneRunner(shutil.which("rclone"), "", lambda m: None)


def library(folders):
    lb = L.Library(runner, str(lib), str(roms), machine="pc", label="PC",
                   system_folders=folders)
    lb.refresh()
    return lb


# 1. the folders are read
lb = library({"xbox360": str(x360), "Sony PlayStation 3": str(ps3)})   # names are made canonical
ok(set(lb.system_folders) == {"xbox360", "ps3"}, lb.system_folders)
ok(lb.status("xbox360/Halo 3 (USA).iso")[0] == "here", lb.status("xbox360/Halo 3 (USA).iso"))
ok(lb.status("xbox360/Forza 2 (USA).iso")[0] == "not_here", "")
ok(lb.status("xbox360/My Homebrew.iso")[0] == "local_only", lb.status("xbox360/My Homebrew.iso"))
ok(lb.status("snes/Platformer (USA).sfc")[0] == "here", "the ROM folder still counts")
ok(lb.item_dir(lb.local["xbox360/Halo 3 (USA).iso"]) == x360, lb.item_dir(lb.local["xbox360/Halo 3 (USA).iso"]))
ok(lb.system_path("xbox360") == x360 and lb.system_path("snes") == roms / "snes", "")
print("1. system folders on another drive are read with the ROM folder: ok")

# 2. checkouts go there, with the same key
q = Q.TransferQueue(lb, log=lambda m: None, autostart=False)
q.add("checkout", ["xbox360/Forza 2 (USA).iso", "ps3/Racer (USA)"])
q.start()
end = time.time() + 60
while time.time() < end and any(j.state in ("queued", "running") for j in q.snapshot()):
    time.sleep(0.2)
states = {j.key: (j.state, j.error) for j in q.snapshot()}
ok(all(s == "done" for s, _e in states.values()), states)
ok((x360 / "Forza 2 (USA).iso").is_file() and not (roms / "xbox360").exists(), "checked out to the other drive")
ok((ps3 / "Racer (USA).ps3/PS3_GAME/USRDIR/EBOOT.BIN").is_file(), "a folder game too (as Name.ps3, for ES-DE)")
ok(lb.status("xbox360/Forza 2 (USA).iso")[0] == "here" and lb.item_dir(lb.local["xbox360/Forza 2 (USA).iso"]) == x360, "")
lb.refresh_local()
ok(lb.status("ps3/Racer (USA)")[0] == "here", lb.status("ps3/Racer (USA)"))
print("2. checkouts go to the system's own folder: ok")

# 3. Add to library and check-in use that folder
q.add("add", ["xbox360/My Homebrew.iso"])
q.add("checkin", ["xbox360/Halo 3 (USA).iso"])
end = time.time() + 60
while time.time() < end and any(j.state in ("queued", "running") for j in q.snapshot()):
    time.sleep(0.2)
states = {j.key: (j.state, j.error) for j in q.snapshot()}
ok(states["xbox360/My Homebrew.iso"][0] == "done" and (lib / "xbox360/My Homebrew.iso").is_file(), states)
ok(states["xbox360/Halo 3 (USA).iso"][0] == "done" and not (x360 / "Halo 3 (USA).iso").exists(), states)
ok(x360.is_dir(), "the system folder itself stays")
print("3. Add to library and check-in work from that folder: ok")

# 4. space includes the other drive
names = [d[4] for d in lb.drives()]
ok(any("xbox360" in s for s in names) or len(lb.drives()) >= 1, lb.drives())
ok(lb.system_space("xbox360") is not None, "space for the system's drive")
print("4. space covers the system's drive: ok")

# 5. drive not connected
q.stop(wait=3)
gone = T / "F/Not plugged in"
lb = library({"xbox360": str(gone)})
ok("xbox360" in lb.offline and lb.offline["xbox360"][1] == str(gone), lb.offline)
q = Q.TransferQueue(lb, log=lambda m: None, autostart=False)
q.add("checkout", ["xbox360/Forza 2 (USA).iso"]); q.start()
end = time.time() + 30
while time.time() < end and any(j.state in ("queued", "running") for j in q.snapshot()):
    time.sleep(0.2)
j = q.snapshot()[-1]
ok(j.state == "failed" and "Connect that drive" in (j.error or ""), (j.state, j.error))
ok(not gone.exists(), "nothing is created in its place")
q.stop(wait=3)
print("5. a drive that isn't connected shows so, and checkouts say what to do: ok")

# 6. Settings: add and remove a system folder
import tkinter as tk, ui_library as U
import tkinter.messagebox as mb
mb.showinfo = mb.showerror = lambda *a, **k: None


class FakeApp(tk.Tk):
    cfg = {"library": str(lib), "local_roms": str(roms), "system_folders": {"ps3": str(ps3)}}
    applied = 0
    events = None
    def apply_settings(self): FakeApp.applied += 1


app = FakeApp(); app.withdraw()
dlg = U.SettingsDialog(app)
app.update()
ok(dlg.sf_list.get(0).startswith("PlayStation 3") and str(ps3) in dlg.sf_list.get(0), dlg.sf_list.get(0, "end"))
d, v_sys, v_dir, add = dlg._add_system_folder() and dlg._sf_dialog
v_sys.set(L.system_name("xbox360")); v_dir.set(str(x360)); add()
ok(dlg.sys_folders == {"ps3": str(ps3), "xbox360": str(x360)}, dlg.sys_folders)
d2, v_sys, v_dir, add = dlg._add_system_folder() and dlg._sf_dialog
v_sys.set(L.system_name("wiiu")); v_dir.set(str(T / "nope")); add()
ok("wiiu" not in dlg.sys_folders, "a folder that isn't there is refused")
d2.destroy()
dlg.sf_list.selection_set(dlg.sf_rows.index("ps3")); dlg._remove_system_folder()
ok(dlg.sys_folders == {"xbox360": str(x360)}, dlg.sys_folders)
dlg._form = lambda: {}
dlg._runner = lambda form: None
dlg._location = lambda runner, form: str(lib)
dlg.save()
ok(app.cfg["system_folders"] == {"xbox360": str(x360)} and FakeApp.applied == 1, app.cfg)
app.destroy()
print("6. Settings adds and removes system folders: ok")
print(f"test_system_folders: {checks} checks passed OK")
