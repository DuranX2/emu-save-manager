"""PS3 folder games and ES-DE. Reported: Dragon's Crown, checked out from the library to the Deck,
didn't show in ES-DE. ES-DE lists a PS3 game folder only when its name ends in ".ps3" (with
"RPCS3 Directory" as the PS3 emulator); the library's folder is "Dragon's Crown [BLUS31116]".
Now a checkout writes "<name>.ps3"; "<name>" in the library and "<name>.ps3" on a machine are one
game (same key, "here", check-in compares the right files); the library's copy is never renamed;
a folder the user renamed to .ps3 by hand also counts; other systems are unchanged."""
import os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/ps3esde"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
import cloudsync, romlibrary as L, libqueue as Q

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


def mk(p, size=500):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(os.urandom(size)); return p


lib = T / "NUC/roms"
DC = "Dragon's Crown [BLUS31116]"
for rel in ("PS3_GAME/PARAM.SFO", "PS3_GAME/USRDIR/EBOOT.BIN", "PS3_DISC.SFB"):
    mk(lib / "ps3" / DC / rel)
mk(lib / "ps3/Already Named.ps3/PS3_GAME/USRDIR/EBOOT.BIN")
mk(lib / "psx/Game (USA)/Game (USA).cue", 100); mk(lib / "psx/Game (USA)/Game (USA).bin")
roms = T / "deck/Emulation/roms"; (roms / "ps3").mkdir(parents=True); (roms / "psx").mkdir()
runner = cloudsync.RcloneRunner(shutil.which("rclone"), "", lambda m: None)


def library():
    lb = L.Library(runner, str(lib), str(roms), machine="deck", label="Deck")
    lb.refresh()
    return lb


KEY = f"ps3/{DC}"
lb = library()
ok(KEY in lb.items and lb.items[KEY].is_dir and lb.items[KEY].path == DC, list(lb.items))
ok("ps3/Already Named" in lb.items, "a library folder already called .ps3 has the same kind of key")
ok(L.local_path_for(lb.items[KEY]) == DC + ".ps3", "")
ok(L.local_path_for(lb.items["ps3/Already Named"]) == "Already Named.ps3", "")
ok(L.key_path("psx", "Game.ps3", True) == "Game.ps3", "other systems untouched")
print("1. keys: 'Name' in the library and 'Name.ps3' are one game: ok")

q = Q.TransferQueue(lb, log=lambda m: None, autostart=False)


def run(kind, keys):
    q.add(kind, keys); q.start()
    end = time.time() + 60
    while time.time() < end and any(j.state in ("queued", "running") for j in q.snapshot()):
        time.sleep(0.2)
    return {j.key: (j.state, j.error) for j in q.snapshot() if j.kind == kind}


st = run("checkout", [KEY, "ps3/Already Named", "psx/Game (USA)"])
ok(all(s == "done" for s, _ in st.values()), st)
ok((roms / "ps3" / (DC + ".ps3") / "PS3_GAME/USRDIR/EBOOT.BIN").is_file(), list((roms / "ps3").iterdir()))
ok(not (roms / "ps3" / DC).exists(), "not also under the old name")
ok((roms / "ps3/Already Named.ps3/PS3_GAME/USRDIR/EBOOT.BIN").is_file(), "")
ok((roms / "psx/Game (USA)/Game (USA).cue").is_file(), "PS1 unchanged")
ok((lib / "ps3" / DC / "PS3_GAME/USRDIR/EBOOT.BIN").is_file() and not (lib / "ps3" / (DC + ".ps3")).exists(),
   "the library's copy is never renamed")
ok(lb.status(KEY)[0] == "here", lb.status(KEY))
lb2 = library()                                       # after a fresh look at the disk too
ok(lb2.status(KEY)[0] == "here" and lb2.local[KEY].path == DC + ".ps3", (lb2.status(KEY), lb2.local.get(KEY)))
ok(lb2.status("psx/Game (USA)")[0] == "here", "")
print("2. checkout writes 'Name.ps3'; it counts as here; the library's folder keeps its name: ok")

# 3. check-in compares the right files and removes the .ps3 folder
q2 = Q.TransferQueue(lb2, log=lambda m: None, autostart=False); q = q2
st = run("checkin", [KEY])
ok(st[KEY][0] == "done", st)
ok(not (roms / "ps3" / (DC + ".ps3")).exists() and (lib / "ps3" / DC).is_dir(), "")
print("3. check-in compares 'Name.ps3' with the library's 'Name' and removes it here: ok")

# 4. a game checked out before this change and renamed by hand to .ps3 still counts as here
shutil.copytree(lib / "ps3" / DC, roms / "ps3" / (DC + ".ps3"))
lb3 = library()
ok(lb3.status(KEY)[0] == "here", lb3.status(KEY))
shutil.rmtree(roms / "ps3" / (DC + ".ps3")); shutil.copytree(lib / "ps3" / DC, roms / "ps3" / DC)
lb4 = library()
ok(lb4.status(KEY)[0] == "here", "the old name still counts too")
print("4. a folder renamed to .ps3 by hand (or left as it was) counts as the same game: ok")
print(f"all {checks} checks passed")
