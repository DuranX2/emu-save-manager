"""BIOS Vault on Windows: "[WinError 448] The path cannot be traversed because it contains an
untrusted mount point" for Dolphin's ...\\Dolphin-x64\\User\\GC (an EmuDeck link into Emulation\\saves).
pathlib only passes over a few Windows errors, so is_dir() raised and the whole Vault scan stopped
with that error (the Deck was fine). Now a folder Windows refuses is skipped and named in the log;
for Dolphin's GC folder the link is read (not gone through) and the folder it points to is used.
WinError 448 is simulated: an OSError carrying winerror 448 for paths through the link."""
import os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/untrusted"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home"); os.environ["APPDATA"] = str(T / "home/AppData/Roaming")
sys.path.insert(0, ROOT)
import biostargets as BT, biosvault, biosdb

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


class WinError448(OSError):
    winerror = 448

    def __init__(self, path):
        super().__init__(22, "The path cannot be traversed because it contains an untrusted mount point", str(path))


real_gc = T / "B/Emulation/saves/dolphin/GC"; real_gc.mkdir(parents=True)
user = T / "home/emudeck/EmulationStation-DE/Emulators/Dolphin-x64/User"; user.mkdir(parents=True)
link = user / "GC"; os.symlink(real_gc, link)
BAD = str(link)
orig = {n: getattr(Path, n) for n in ("is_dir", "is_file", "exists")}


def refusing(name):
    def f(self):
        if str(self) == BAD or str(self).startswith(BAD + os.sep):
            raise WinError448(self)
        return orig[name](self)
    return f


for n in orig:
    setattr(Path, n, refusing(n))
ok(BAD.endswith("User/GC"))
try:
    Path(BAD).is_dir()
    ok(False, "the simulation should refuse")
except OSError as ex:
    ok(ex.winerror == 448)

# 1. the scan no longer stops; Dolphin uses the folder the link points to; the log says so
resolve = lambda emu: {"GameCube Saves": BAD} if emu == "Dolphin" else {}
targets = BT.find_targets(resolve)
dol = [t for t in targets if t.kind == "dolphin"]
ok(len(dol) == 1 and dol[0].folder == real_gc, [(t.kind, str(t.folder)) for t in targets])
ok(BAD in BT.BLOCKED and "WinError 448" in BT.BLOCKED[BAD] and str(real_gc) in BT.BLOCKED[BAD], BT.BLOCKED)
print("1. Dolphin's refused GC link: the folder it points to is used, and the log says why: ok")

# 2. installing a GameCube IPL goes to the real folder
vault = T / "vault"; (vault / "GameCube").mkdir(parents=True)
entries = biosvault.scan(vault)
st = BT.status_of(dol[0], entries)
ok(isinstance(st, dict) and "present" in st, st)
print("2. status works on the real folder: ok")

# 3. a refused link that can't be followed: skipped, no error, named in the log
os.unlink(link); os.symlink(T / "nowhere", link)
targets = BT.find_targets(resolve)
ok(not [t for t in targets if t.kind == "dolphin"] and BAD in BT.BLOCKED, (targets, BT.BLOCKED))
print("3. a refused folder that leads nowhere is skipped, not an error: ok")

# 4. a refused path in status checks (a file to install into a refused folder): 'missing', no error
t = BT.Target("files", link, "test")
ok(BT._exists(link / "IPL.bin") is False, "")
print("4. checks inside a refused folder answer 'not there' instead of failing: ok")

# 5. the Vault window: the scan finishes and the log names the folder
os.unlink(link); os.symlink(real_gc, link)
import tkinter as tk, ui_biosvault


class App(tk.Tk):
    cfg = {"bios_vault": {"folder": str(vault)}, "cloud": {}}

    def resolve(self, emu):
        return resolve(emu)

    def save_cfg(self):
        pass


app = App(); app.withdraw()
w = ui_biosvault.BiosVaultDialog(app)
end = time.time() + 60
text, rows = "", []
while time.time() < end:
    app.update(); time.sleep(0.05)
    text = w.log.get("1.0", "end")
    rows = [w.ttree.item(i, "text") for i in w.ttree.get_children()]
    if "Couldn't open" in text and rows:
        break
ok("Error:" not in text and f"Couldn't open {BAD}" in text, text[-400:])
ok(any("Dolphin" in r for r in rows), rows)
w.destroy(); app.destroy()
print("5. the Vault window fills in and logs the refused folder instead of stopping: ok")
print(f"all {checks} checks passed")
