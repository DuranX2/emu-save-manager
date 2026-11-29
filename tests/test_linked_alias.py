"""Steam Deck: a system folder linked to the inserted SD card works even when another name for the
same system (an old link, e.g. 'PlayStation 2' -> a card that isn't there) is broken. Before, the
broken alias marked the whole system 'not connected' and checkouts were refused, or went to the
broken link when the working folder had no games yet."""
import os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/linkalias"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
import cloudsync, romlibrary as L, libqueue as Q

checks = 0


def ok(c, msg):
    global checks
    assert c, msg
    checks += 1


lib = T / "NUC/Games/roms"
for rel in ("ps2/Racer (USA).iso", "psp/Puzzle (USA).iso", "gc/Kart (USA).rvz"):
    p = lib / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(os.urandom(500))
roms = T / "home/Emulation/roms"; roms.mkdir(parents=True)
card = T / "run/media/deck/SONY"; (card / "ps2").mkdir(parents=True); (card / "psp").mkdir()
os.symlink(card / "ps2", roms / "ps2")                                  # works, no games yet
os.symlink(T / "run/media/deck/OLDCARD/ps2", roms / "PlayStation 2")   # an old link: broken
os.symlink(card / "psp", roms / "PSP")                                  # works under another name
os.symlink(T / "run/media/deck/OLDCARD/psp", roms / "psp")             # EmuDeck's name: broken
os.symlink(T / "run/media/deck/NINTENDO/gc", roms / "gc")              # only a broken one: card out
runner = cloudsync.RcloneRunner(shutil.which("rclone"), "", lambda m: None)
lb = L.Library(runner, str(lib), str(roms), machine="deck", label="Deck")
lb.refresh()

ok("ps2" not in lb.offline and "psp" not in lb.offline, lb.offline)
ok("gc" in lb.offline, "a system with only a broken link is still not connected")
ok(lb.local_dir_for("ps2") == "ps2" and lb.local_dir_for("psp") == "PSP", (lb.local_dir_for("ps2"), lb.local_dir_for("psp")))
ok(lb.system_space("ps2") is not None, "space for the card")
print("1. a working link wins over a broken alias for the same system: ok")

q = Q.TransferQueue(lb, log=lambda m: None, autostart=False)
q.add("checkout", ["ps2/Racer (USA).iso", "psp/Puzzle (USA).iso", "gc/Kart (USA).rvz"]); q.start()
end = time.time() + 60
while time.time() < end and any(j.state in ("queued", "running") for j in q.snapshot()):
    time.sleep(0.2)
st = {j.key: (j.state, j.error) for j in q.snapshot()}
ok(st["ps2/Racer (USA).iso"][0] == "done" and (card / "ps2/Racer (USA).iso").is_file(), st)
ok(st["psp/Puzzle (USA).iso"][0] == "done" and (card / "psp/Puzzle (USA).iso").is_file(), st)
ok(st["gc/Kart (USA).rvz"][0] == "failed", "gc's card isn't inserted")
ok(not (T / "run/media/deck/OLDCARD").exists(), "nothing created behind a broken link")
q.stop(wait=3)
print("2. checkouts go through the working link to the inserted card: ok")
print(f"test_linked_alias: {checks} checks passed OK")
