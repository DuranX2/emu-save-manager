"""ROM Library: a system's own folder can be a subfolder of its ROM folder. On the user's Steam Deck the
Xbox 360 games are in Emulation/roms/xbox360/roms, and xbox360/ itself holds hundreds of cache folders
that were listed as games. With Xbox 360 set to xbox360/roms (Settings > Systems kept elsewhere), only
that subfolder is read; checkouts, check-ins and space use it; other systems and a folder on another
drive behave as before; the setting also works when xbox360 is a link to an SD card."""
import os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/x360sub"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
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


lib = T / "NUC/roms"
for rel in ("snes/Platformer (USA).sfc", "xbox360/Halo 3 (USA).iso", "xbox360/Forza 2 (USA).iso"):
    mk(lib / rel)
roms = T / "deck/Emulation/roms"
shutil.copytree(lib / "snes", roms / "snes")
x360 = roms / "xbox360"
shutil.copy(lib / "xbox360/Halo 3 (USA).iso", mk(x360 / "roms/Halo 3 (USA).iso"))
for i in range(40):                                   # the cache folders beside roms/
    mk(x360 / f"cache{i:03d}/{i:08X}/data.bin", 50)
mk(x360 / "content/0000000000000000/4D5307E6/00000002/dlc", 50)
runner = cloudsync.RcloneRunner(shutil.which("rclone"), "", lambda m: None)


def library(folders, local=roms):
    lb = L.Library(runner, str(lib), str(local), machine="deck", label="Deck", system_folders=folders)
    lb.refresh()
    return lb


def x360_keys(lb):
    return sorted(k for k, it in lb.local.items() if it.system == "xbox360")


# 0. without the setting the cache folders are listed (the reported problem)
lb = library({})
ok(len(x360_keys(lb)) > 40, len(x360_keys(lb)))
print("0. without the setting, xbox360's cache folders show as games: confirmed")

# 1. Xbox 360 set to xbox360/roms: only its games
lb = library({"xbox360": str(x360 / "roms")})
ok(lb.replaced_sysdirs() == {"xbox360"}, lb.replaced_sysdirs())
ok(x360_keys(lb) == ["xbox360/Halo 3 (USA).iso"], x360_keys(lb))
ok(lb.status("xbox360/Halo 3 (USA).iso")[0] == "here", lb.status("xbox360/Halo 3 (USA).iso"))
ok(lb.status("xbox360/Forza 2 (USA).iso")[0] == "not_here", "")
ok(lb.status("snes/Platformer (USA).sfc")[0] == "here", "other systems still come from the ROM folder")
ok(lb.system_path("xbox360") == x360 / "roms", lb.system_path("xbox360"))
ok("xbox360" not in lb.offline, lb.offline)
print("1. only xbox360/roms is read; the cache folders are gone: ok")

# 2. checkout and check-in use the subfolder
q = Q.TransferQueue(lb, log=lambda m: None, autostart=False)
q.add("checkout", ["xbox360/Forza 2 (USA).iso"])
q.start()


def wait():
    end = time.time() + 60
    while time.time() < end and any(j.state in ("queued", "running") for j in q.snapshot()):
        time.sleep(0.2)
    return {j.key: (j.state, j.error) for j in q.snapshot()}


st = wait()
ok(all(s == "done" for s, _e in st.values()), st)
ok((x360 / "roms/Forza 2 (USA).iso").is_file() and not (x360 / "Forza 2 (USA).iso").exists(), "into roms/")
q.add("checkin", ["xbox360/Halo 3 (USA).iso"])
st = wait()
ok(st["xbox360/Halo 3 (USA).iso"][0] == "done", st)
ok(not (x360 / "roms/Halo 3 (USA).iso").exists(), "checked in from roms/")
ok(all((x360 / f"cache{i:03d}/{i:08X}/data.bin").is_file() for i in range(40)), "cache folders untouched")
q.stop() if hasattr(q, "stop") else None
print("2. checkouts and check-ins use xbox360/roms; nothing else is touched: ok")

# 3. a folder on another drive is still read AS WELL AS the ROM folder (the PC's setup)
other = T / "E/Xbox 360"; mk(other / "My Homebrew.iso")
lb = library({"xbox360": str(other)})
ok(lb.replaced_sysdirs() == set(), lb.replaced_sysdirs())
ks = x360_keys(lb)
ok("xbox360/My Homebrew.iso" in ks and any(k.startswith("xbox360/roms") for k in ks) and len(ks) > 40, ks[:5])
print("3. a folder on another drive is read as well as the ROM folder (unchanged): ok")

# 4. xbox360 is a link to an SD card; the setting may name the card's path or the link's
card = T / "sdcard/xbox360"
shutil.copytree(x360, card)
roms2 = T / "deck2/Emulation/roms"; roms2.mkdir(parents=True)
os.symlink(card, roms2 / "xbox360")
for folder in (card / "roms", roms2 / "xbox360/roms"):
    lb = library({"xbox360": str(folder)}, local=roms2)
    ok(lb.replaced_sysdirs() == {"xbox360"}, (folder, lb.replaced_sysdirs()))
    ok(x360_keys(lb) == ["xbox360/Forza 2 (USA).iso"], x360_keys(lb))
# a missing subfolder (card out) shows the system as not connected, not as cache folders
os.unlink(roms2 / "xbox360")
lb = library({"xbox360": str(card / "missing")}, local=roms2)
ok("xbox360" in lb.offline and not x360_keys(lb), lb.offline)
print("4. works through a linked SD card; a missing folder shows as not connected: ok")

print(f"all {checks} checks passed")
