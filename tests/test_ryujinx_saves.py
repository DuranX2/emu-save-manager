"""Ryujinx (Ryubing) saves in the Save Manager.
- Three folders, kept together: bis/user/save (the saves), bis/user/saveMeta, and bis/system/save
  (Ryujinx's system saves, incl. the index saying which numbered save folder belongs to which game).
- EmuDeck's links (Emulation/saves/ryujinx/{saves,saveMeta,system_saves}) come first and map to the
  same cloud folders; EmuDeck's 4th link, "system", holds the keys and is never synced as saves.
- Found without EmuDeck too (~/.config/Ryujinx, EmuDeck's portable folder on Windows, AppData).
- Each numbered save folder is named after its game, read from the index (imkvdb.arc).
- Ryujinx counts as "an emulator is running" (background sync waits; sync-on-exit names it)."""
import os, shutil, struct, subprocess, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/ryusaves"); shutil.rmtree(T, ignore_errors=True)
H = T / "home"; H.mkdir(parents=True)
os.environ["HOME"] = str(H); os.environ.pop("XDG_CONFIG_HOME", None); os.environ.pop("XDG_DATA_HOME", None)
sys.path.insert(0, ROOT)
import cloudsync as cs

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


EXPECT = {("Ryujinx", "Saves"): "ryujinx/saves", ("Ryujinx", "Save Metadata"): "ryujinx/saveMeta",
          ("Ryujinx", "System Saves"): "ryujinx/system_saves"}
emu_root = T / "B" / "Emulation"
for sub in EXPECT.values():
    (emu_root / "saves" / sub).mkdir(parents=True)
(emu_root / "saves/ryujinx/system").mkdir()                     # EmuDeck's keys link
cs.emudeck_roots = lambda: [emu_root]

import emu_save_manager as esm
for system in ("Linux", "Windows"):
    esm.SYSTEM = system
    profs = esm.builtin_profiles()
    ok([l["label"] for l in profs["Ryujinx"]["locations"]] == ["Saves", "Save Metadata", "System Saves"], "")
    for (emu, label), sub in EXPECT.items():
        loc = next(l for l in profs[emu]["locations"] if l["label"] == label)
        ok(cs.default_subpath(emu, label) == sub, (emu, label))
        ok(loc["candidates"][0] == str(emu_root / "saves" / sub), (system, label, loc["candidates"][:2]))
    ok(not any("system" == c.rstrip("/\\").split("/")[-1] for l in profs["Ryujinx"]["locations"]
               for c in l["candidates"]), "the keys folder is never a save location")
print("1. three locations, EmuDeck's links first, EmuDeck's cloud folders; the keys folder never: ok")

# 2. without EmuDeck: Ryujinx's own folder on the Deck/Linux, and EmuDeck's portable folder on Windows
cs.emudeck_roots = lambda: []


class A:
    cfg = {"overrides": {}}
    autodetect = staticmethod(esm.App.autodetect)
    resolve = esm.App.resolve


rj = H / ".config/Ryujinx"
for sub in ("bis/user/save", "bis/user/saveMeta", "bis/system/save"):
    (rj / sub).mkdir(parents=True)
esm.SYSTEM = "Linux"
a = A(); a.profiles = esm.builtin_profiles()
got = a.resolve("Ryujinx")
ok(got == {"Saves": rj / "bis/user/save", "Save Metadata": rj / "bis/user/saveMeta",
           "System Saves": rj / "bis/system/save"}, got)
shutil.rmtree(rj)
port = H / "emudeck/EmulationStation-DE/Emulators/Ryujinx/portable"
(port / "bis/user/save").mkdir(parents=True)
esm.SYSTEM = "Windows"
a = A(); a.profiles = esm.builtin_profiles()
ok(a.resolve("Ryujinx").get("Saves") == port / "bis/user/save", a.resolve("Ryujinx"))
print("2. found without EmuDeck: ~/.config/Ryujinx, and EmuDeck's portable folder on Windows: ok")


# 3. game names from the index
def imkvdb(entries):
    out = b"IMKV" + struct.pack("<II", 0, len(entries))
    for program, user, save_id in entries:
        key = struct.pack("<Q", program) + user + struct.pack("<Q", 0) + bytes([1, 0, 0, 0]) + b"\0" * 0x1C
        val = struct.pack("<QQQ", save_id, 0x100000, 0) + bytes([1, 0]) + b"\0" * 0x26
        out += b"IMEN" + struct.pack("<II", len(key), len(val)) + key + val
    return out


root = T / "ryujinx"
saves, meta, system = root / "bis/user/save", root / "bis/user/saveMeta", root / "bis/system/save"
user = bytes.fromhex("00000000000000010000000000000000")
BOTW, MARIO = 0x01007EF00011E000, 0x0100000000010000
idx = system / "8000000000000000/0/imkvdb.arc"; idx.parent.mkdir(parents=True)
idx.write_bytes(imkvdb([(BOTW, user, 1), (MARIO, user, 2), (0, b"\0" * 16, 0x8000000000000010)]))
(system / "8000000000000000/0/lastPublishedId").write_bytes(b"\x03" + b"\0" * 7)
for sid, files in ((1, ("0/game_data.sav", "0/caption.jpg", "1/game_data.sav")), (2, ("0/save.bin",)),
                   (5, ("0/orphan.bin",))):
    for f in files:
        p = saves / f"{sid:016x}" / f; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"s" * 64)
m = meta / f"{1:016x}/00000001.meta"; m.parent.mkdir(parents=True); m.write_bytes(b"m" * 16)
import saveinfo as S
ok(S.ryujinx_index(idx) == {"0000000000000001": "01007EF00011E000", "0000000000000002": "0100000000010000"},
   S.ryujinx_index(idx))
ok(S.ryujinx_index(T / "nope") == {} and S.ryujinx_index(m) == {}, "missing / not an index: empty")


def rels(b):
    return sorted(p.relative_to(b).as_posix() for p in b.rglob("*") if p.is_file())


groups, left = S.identify("Ryujinx", [("Saves", saves, rels(saves)), ("Save Metadata", meta, rels(meta)),
                                      ("System Saves", system, rels(system))])
by = {g.key: g for g in groups}
botw = by["ryujinx:0000000000000001"]
ok(botw.game_id == "01007EF00011E000" and botw.id_kind == "switch" and botw.system == "Switch", botw)
ok(sorted(r for _l, r, _role in botw.files) == ["0000000000000001/0/caption.jpg", "0000000000000001/0/game_data.sav",
                                                 "0000000000000001/00000001.meta", "0000000000000001/1/game_data.sav"],
   botw.files)
ok(("Save Metadata", "0000000000000001/00000001.meta", "Save information") in botw.files, botw.files)
ok(by["ryujinx:0000000000000002"].game_id == "0100000000010000", "")
orphan = by["ryujinx:0000000000000005"]
ok(orphan.title == "Switch save 0000000000000005" and not orphan.game_id, orphan)
ok(len(by["ryujinx:system"].files) == 2 and not left, (by["ryujinx:system"].files, left))
# the index is found through EmuDeck's link names too (no "System Saves" location given)
groups, _ = S.identify("Ryujinx", [("Saves", saves, rels(saves))])
ok({g.key: g.game_id for g in groups}["ryujinx:0000000000000001"] == "01007EF00011E000", "")
print("3. numbered save folders are named after their games from Ryujinx's index: ok")

# 4. running Ryujinx holds background syncs; sync-on-exit names it
import autosync, exitwatch
for n in ("ryujinx.exe", "ryujinx"):
    ok(n.startswith(autosync.EMULATOR_PREFIXES), n)
ok(exitwatch.pretty("Ryujinx.exe") == "Ryujinx" and exitwatch.pretty("Ryujinx") == "Ryujinx", "")
fake = T / "Ryujinx"; shutil.copy("/bin/sleep", fake)
p = subprocess.Popen([str(fake), "20"])
try:
    time.sleep(0.3)
    ok("ryujinx" in autosync.running_emulators(), autosync.running_emulators())
finally:
    p.kill(); p.wait()
print("4. Ryujinx running holds background syncs; sync-on-exit names it: ok")

# 5. sync jobs: three, to EmuDeck's cloud folders
cs.emudeck_roots = lambda: [emu_root]
esm.SYSTEM = "Linux"
a = A(); a.profiles = esm.builtin_profiles()
jobs = autosync.build_jobs({"cloud": {}}, {"Ryujinx": a.profiles["Ryujinx"]}, a.resolve)
subs = sorted(str(v) for j in jobs for k, v in j.items() if isinstance(v, str) and v.startswith("ryujinx/"))
ok(subs == ["ryujinx/saveMeta", "ryujinx/saves", "ryujinx/system_saves"], (subs, jobs))
print("5. sync jobs go to ryujinx/saves, saveMeta and system_saves: ok")
print(f"all {checks} checks passed")
