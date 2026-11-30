"""ROM Library speed with a big library (the user's Deck slowed to seconds per tile move):
  * stacking works each title's tags out once (cached), so refilling the list is cheap;
  * the checkout list (10,000+ entries) is read from disk only when the file changes, not for
    every tile's status, and changes (ours or another process's) are still seen;
  * the watchdog notes where the window was busy when it stalls for a few seconds.
Run with xvfb-run -a."""
import os, shutil, sys, time, json
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/libspeed"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
import romlibrary as L, applog

checks = 0


def ok(c, what):
    global checks
    assert c, what
    checks += 1


class I:
    def __init__(self, t, system="psx"):
        self.system, self.title, self.key = system, t, f"{system}/{t}.chd"


items = [I(f"Game {i // 3:04d} ({('USA', 'Europe', 'Japan')[i % 3]}) (Disc {1 + i % 2})") for i in range(12000)]
L.stack_key.cache_clear()
t = time.perf_counter(); first = L.build_stacks(items); t1 = time.perf_counter() - t
t = time.perf_counter(); again = L.build_stacks(items); t2 = time.perf_counter() - t
ok([s.versions for s in first] == [s.versions for s in again], "same stacks")
ok(L.stack_key.cache_info().hits >= 12000, L.stack_key.cache_info())
ok(t2 < t1, (t1, t2))
print(f"1. stacking 12,000 titles: {t1*1000:.0f} ms first, {t2*1000:.0f} ms after (cached): ok")

# 2. the checkout list
L.LOCAL_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
loc = str(T / "lib")
L.LOCAL_MANIFEST.write_text(json.dumps({loc: {f"gc/Game {i}.rvz": {"size": 1} for i in range(12000)}}))
import cloudsync
lb = L.Library(cloudsync.RcloneRunner(shutil.which("rclone") or "rclone", "", lambda m: None), loc,
               str(T / "roms"), machine="deck")
lb._publish_mine = lambda *a, **k: None             # no share in this test
lb.offline = {"gc": ("gc", "/run/media/deck/NINTENDO/gc")}
reads = [0]
real = L._read_json
def counting(path, default):
    if Path(path) == L.LOCAL_MANIFEST:
        reads[0] += 1
    return real(path, default)
L._read_json = counting
for i in range(200):
    lb.status(f"gc/Game {i}.rvz")
ok(reads[0] == 1, f"read {reads[0]} times for 200 statuses")
ok(lb.status("gc/Game 5.rvz")[0] == "card_out", lb.status("gc/Game 5.rvz"))
lb.record("gc/Game 5.rvz", False)                  # our own change
ok(lb.status("gc/Game 5.rvz")[0] == "not_here", "our change is seen")
time.sleep(0.02)
data = json.loads(L.LOCAL_MANIFEST.read_text()); data[loc]["gc/New.rvz"] = {"size": 1}
L.LOCAL_MANIFEST.write_text(json.dumps(data))     # another process's change
ok("gc/New.rvz" in lb.manifest() and lb.status("gc/New.rvz")[0] == "card_out", "a change on disk is seen")
m = lb.manifest(); m.clear()
ok(len(lb.manifest()) > 1000, "manifest() hands out a copy")
L._read_json = real
print("2. the checkout list is read once, and changes are still seen: ok")

# 3. the watchdog notes a few seconds' stall
import tkinter as tk
applog.setup(T / "logs", "speed")
root = tk.Tk(); root.withdraw()
applog.SLOW_EVERY = 0
wd = applog.Watchdog(root).start()


def busy_here():
    time.sleep(3.5)


root.after(200, busy_here)
end = time.time() + 6
while time.time() < end:
    root.update(); time.sleep(0.05)
wd.stop(); applog.flush()
text = (T / "logs/logs/speed.log").read_text()
ok("The window has been busy for" in text and "busy_here" in text, text[-600:])
ok("hasn't responded" not in text, "not reported as a freeze")
print("3. a few seconds' stall is logged with where the window was busy: ok")

# 4. the profiler: where a sluggish (not stuck) window spends its time, and which thread uses the CPU
applog.SAMPLE_SECONDS, applog.REPORT_SECONDS, applog.HEALTH_SECONDS = 0.05, 2, 3
stop = []


def spinner():                                 # a background thread burning CPU
    while not stop:
        sum(i * i for i in range(2000))


import threading
threading.Thread(target=spinner, name="spinner", daemon=True).start()


def sluggish_redraw():                         # many short busy spells: never 2.5 s at once
    end = time.time() + 0.4
    while time.time() < end:
        pass
    root.after(30, sluggish_redraw)


wd = applog.Watchdog(root)
wd.extra = lambda: "12 pictures cached"
wd.start()
root.after(10, sluggish_redraw)
end = time.time() + 5
while time.time() < end:
    root.update(); time.sleep(0.01)
wd.stop(); stop.append(1); applog.flush()
text = (T / "logs/logs/speed.log").read_text()
ok("The window was busy" in text and "sluggish_redraw" in text, text[-900:])
ok("Health:" in text and "spinner" in text and "12 pictures cached" in text, text[-900:])
root.destroy()
print("4. the profiler names where the window's time goes and which thread uses the CPU: ok")
print(f"test_library_speed: {checks} checks passed OK")
