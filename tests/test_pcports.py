"""PC ports (pcports.py): the launcher's list becomes one entry with a row per game; only the listed save files
are synced, kept in the history and backed up; a save's folder moves as a whole; a moved game is followed; a
running game holds the sync back.  Sync parts need rclone (PATH, or RCLONE=<path>)."""
import json, os, shutil, subprocess, sys, tempfile, time, zipfile
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path(tempfile.mkdtemp(prefix="pcports_"))
for k in ("HOME", "USERPROFILE", "APPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
    os.environ[k] = str(T / "home")
os.environ.pop("PC_PORTS_SAVES", None)
sys.path.insert(0, ROOT)
import autosync, cloudsync as cs, emptysaves as es, emu_save_manager as esm, exitwatch, pcports, saveinfo
import savehistory as sh, syncplan

def put(p, data, age=0.0):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
    os.utime(p, (time.time() - age,) * 2)
def files(d): return {p.relative_to(d).as_posix() for p in Path(d).rglob("*") if p.is_file()}

assert pcports.NAME not in esm.builtin_profiles()                  # no launcher: nothing new
A, B = T / "ports/Mech/hdd", T / "ports/Ghost"
SAVE = "E/UDATA/4d530017/59E5F0453F4D"
put(A / SAVE / "MASave.sav", b"level 1", 900); put(A / SAVE / "SaveMeta.xbx", "\ufeffName=Pilot\r\n".encode("utf-16-le"), 900)
put(A / "E/TDATA/4d530017/GlobalSettings.dat", b"settings", 900)
put(A / "E/TDATA/4d530017/$u/default.xbe", b"update", 900)
put(A / "Z/fbd13caa.cache", b"c" * 1000); put(A / "Partition1.img", b"i" * 1000)
put(B / "controllerPak_header.sav", b"pak"); put(B / "game.exe", b"x")
LIST = T / "home/.pc_ports/saves.json"
def write(a=A, more=()):
    put(LIST, json.dumps({"version": 1, "games": [
        {"title": "MechAssault", "root": str(a), "files": ["E/UDATA/*", "E\\TDATA\\*"], "folder": str(a.parent)},
        {"title": "Ghost Recon 2: Summit Strike", "root": str(B), "files": ["controllerPak_*.sav"], "folder": str(B)},
        *more]}).encode())
write(more=[{"title": "No files", "root": str(A), "files": []}, {"title": "Relative", "root": "x", "files": ["*"]}, 5])
assert [g["label"] for g in pcports.games()] == ["MechAssault", "Ghost Recon 2 - Summit Strike"]
for bad in (b"", b"[]", b'{"version": 2, "games": []}', b'{"version": 1, "games": {}}'):
    put(LIST, bad); assert pcports.games() == [], bad
write()
print("1. the list is read, bad entries are left out: ok")

WANT = {f"{SAVE}/MASave.sav", f"{SAVE}/SaveMeta.xbx", "E/TDATA/4d530017/GlobalSettings.dat"}
cfg, profiles, resolve = autosync.load_app()
prof = profiles[pcports.NAME]
def scan(i):
    loc = prof["locations"][i]
    return esm.scan_location(loc["label"], Path(loc["candidates"][0]), ["*"], True, loc["exclude_dirs"], loc["include"])
assert {e.rel.as_posix() for e in scan(0)} == WANT and [e.rel.name for e in scan(1)] == ["controllerPak_header.sav"]
g, left = saveinfo.identify(pcports.NAME, [("MechAssault", A, sorted(WANT))])
assert not left and {x.detail for x in g} == {"Pilot", "Settings and general data"} and g[0].title == "MechAssault", g
z = esm.create_backup(pcports.NAME, scan(0), {"MechAssault": str(A)}, "", T / "bk", lambda f: None)
put(A / SAVE / "MASave.sav", b"broken")
_m, plan, bases = esm.plan_restore(z, resolve(pcports.NAME))
esm.execute_restore(z, plan, pcports.NAME, bases, T / "bk", lambda f: None)
assert (A / SAVE / "MASave.sav").read_bytes() == b"level 1" and len(plan) == 3
print("2. save list, backup and restore take only the saves: ok")

h = sh.SaveHistory(T / "hist"); key = sh.location_key(pcports.NAME, "MechAssault")
h.snapshot(key, A, "local", include=prof["locations"][0]["include"], exclude_dirs=pcports.NOT_SAVES)
assert {r for r, *_ in h.files(key)} == WANT
v = h.versions(key, f"{SAVE}/MASave.sav")[0]
put(A / SAVE / "MASave.sav", b"level 2")
h.restore_file(key, f"{SAVE}/MASave.sav", v, A)                    # snapshots the folder first
assert not any(r.startswith(("Z/", "Part")) for r, *_ in h.files(key)), h.files(key)
assert (A / SAVE / "MASave.sav").read_bytes() == b"level 1" and len(h.versions(key, f"{SAVE}/MASave.sav")) == 3
put(A / SAVE / "empty.sav", b""); put(A / "Z/empty.cache", b"")
loc = prof["locations"][0]
assert [f.rel for f in es.scan([(pcports.NAME, "MechAssault", A, (), loc["include"])], T / "bk")] == [f"{SAVE}/empty.sav"]
(A / SAVE / "empty.sav").unlink()
print("3. history and the search for empty saves take only the saves: ok")

assert cs.default_subpath(pcports.NAME, "Ghost Recon 2 - Summit Strike") == "pc-ports/ghost_recon_2_-_summit_strike"
subs = [cs.default_subpath(pcports.NAME, x["label"]) for x in prof["locations"]]
assert len(set(subs)) == 2 and cs.default_subpath("My Emu", "Saves") == "my_emu/saves"
prog = B / ("run.exe" if os.name == "nt" else "run")
shutil.copy2(shutil.which("ping") if os.name == "nt" else shutil.which("sleep"), prog)
p = subprocess.Popen([str(prog)] + (["-n", "30", "127.0.0.1"] if os.name == "nt" else ["30"]), stdout=subprocess.DEVNULL)
try:
    time.sleep(0.5)
    assert pcports.running() == ["Ghost Recon 2 - Summit Strike"]
    assert "Ghost Recon 2 - Summit Strike" in autosync.running_emulators()
    assert "Ghost Recon 2 - Summit Strike" in exitwatch.snapshot()["emulators"]
finally:
    p.kill(); p.wait()
time.sleep(0.3); assert pcports.running() == []; prog.unlink()
print("4. a cloud folder per game, and a running game is noticed: ok")

rclone = os.environ.get("RCLONE") or shutil.which("rclone")
if not rclone:
    print("rclone not found: sync part skipped"); print("PCPORTS OK (sync skipped)"); sys.exit(0)
cloud = T / "cloud"; cloud.mkdir()
conf = T / "rclone.conf"; conf.write_text(f"[onedrive]\ntype = alias\nremote = {cloud.as_posix()}\n")
logs = []
def sync(mode="both"):
    logs.clear()
    cfg, profiles, resolve = autosync.load_app()
    only = {pcports.NAME: profiles[pcports.NAME]}
    jobs = autosync.build_jobs(cfg, only, resolve)
    ok, bad = autosync.run_jobs(cs.RcloneRunner(rclone, str(conf), logs.append), jobs, "onedrive", "S", mode, False,
                                T / "backups", logs.append)
    assert not bad, logs
    return jobs
sync()
C = cloud / "S/pc-ports/mechassault"
assert files(cloud / "S/pc-ports") == {f"mechassault/{r}" for r in WANT} | {
    "ghost_recon_2_-_summit_strike/controllerPak_header.sav"}, files(cloud)
assert files(T / "backups/history/objects")
print("5. only the saves reach the cloud: ok")

# the other PC played: its save folder replaces ours whole, with the file it no longer has moved to the backup
put(A / SAVE / "old.dat", b"old", 800); sync(); assert (C / SAVE / "old.dat").is_file()
put(C / SAVE / "MASave.sav", b"level 9"); (C / SAVE / "old.dat").unlink(); put(C / "Z/evil.cache", b"no")
sync()
assert (A / SAVE / "MASave.sav").read_bytes() == b"level 9" and not (A / SAVE / "old.dat").exists()
assert list((T / "backups/cloud_overwritten").rglob("old.dat")) and not (A / "Z/evil.cache").exists()
put(A / SAVE / "MASave.sav", b"here, level 10"); put(C / SAVE / "SaveMeta.xbx", b"there")
sync()
assert (A / SAVE / "MASave.sav").read_bytes() == b"here, level 10" and (C / SAVE / "MASave.sav").read_bytes() == b"level 9"
assert [c[2] for c in syncplan.all_conflicts()] == [SAVE], syncplan.all_conflicts()
for f, _s, item, _i in syncplan.all_conflicts(): syncplan.choose(f, item, "local")
sync(); assert (C / SAVE / "MASave.sav").read_bytes() == b"here, level 10" and not syncplan.all_conflicts()
print("6. a save moves as a whole, and two changed copies are a conflict: ok")

N = T / "drive2/Mech/hdd"; shutil.copytree(A, N); write(N)
# played later on the new drive: the first sync after a move goes by date (the sync record belongs to the
# old folder), and saves within syncplan.TOLERANCE of each other count as the same time - so wait past it
time.sleep(syncplan.TOLERANCE + 0.2)
put(N / SAVE / "MASave.sav", b"on drive 2: level 11"); before = (A / SAVE / "MASave.sav").read_bytes()
assert sync()[0]["local"] == N and (C / SAVE / "MASave.sav").read_bytes() == b"on drive 2: level 11"
assert (A / SAVE / "MASave.sav").read_bytes() == before
write(T / "unplugged/hdd"); n = files(C)
assert len(sync()) == 1 and files(C) == n
print("7. a moved game is followed, a missing drive changes nothing: ok")
shutil.rmtree(T, ignore_errors=True)
print("PCPORTS OK")
