"""Covers on screen load first (ui_covers.ImageCache); run with xvfb-run -a.
  1  after scrolling past 100 games, the first copy from the library is for the tiles on screen,
     at most BATCH of them; the tiles scrolled past are dropped and asked again when back in view
  2  pictures already on this machine show without waiting for a slow copy from the library"""
import faulthandler, os, queue, shutil, sys, threading, time
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
faulthandler.dump_traceback_later(90, exit=True)
import tkinter as tk
from PIL import Image
import ui_covers as UC

T = Path("/tmp/coverorder"); shutil.rmtree(T, ignore_errors=True); (T / "lib").mkdir(parents=True)
(T / "here").mkdir()
for i in range(120):
    Image.new("RGB", (60, 84), (i, 80, 120)).save(T / "lib" / f"g{i}.png")
checks = 0


def ok(cond, what):
    global checks
    if not cond:
        raise SystemExit(f"FAILED: {what}")
    checks += 1


class Store:
    def __init__(self):
        self.fetches = []
        self.delay = 0.6

    def get(self, key):
        return {"media": {"cover": f"{key}.png"}}

    def media_path(self, key, kind):
        p = T / "here" / f"{key}.png"
        return p if p.is_file() else None

    def fetch_media(self, keys, kinds):
        self.fetches.append(sorted(keys))
        time.sleep(self.delay)
        for k in keys:
            shutil.copy(T / "lib" / f"{k}.png", T / "here" / f"{k}.png")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.meta = Store()
        self.events = queue.Queue()
        self.lib = None
        self.shown = []

    def on_image(self, key):
        self.shown.append((time.monotonic(), key))


app = App()
cache = UC.ImageCache(app, 60, 84)


def pump(sec, until=None):
    end = time.time() + sec
    while time.time() < end:
        try:
            while True:
                ev = app.events.get_nowait()
                ev[1]()
        except queue.Empty:
            pass
        app.update()
        if until and until():
            return True
        time.sleep(0.01)
    return bool(until and until())


# 1 scrolling fast past 100 games: the copy runs slowly, so requests pile up behind the first one
app.meta.delay = 1.0
cache.visible = frozenset(["g0"])
cache.get("g0")
pump(0.2)                                       # the first copy (g0) is now running
for i in range(1, 100):                         # tiles passed while scrolling
    cache.visible = frozenset(f"g{j}" for j in range(max(0, i - 4), i + 1))
    cache.get(f"g{i}")
on_screen = [f"g{j}" for j in range(95, 100)]
ok(pump(10, lambda: len(app.meta.fetches) >= 2), f"a second copy ran: {app.meta.fetches}")
second = app.meta.fetches[1]
ok(set(on_screen) <= set(second), f"the on-screen tiles are in the next copy: {second}")
ok(len(second) <= cache.BATCH, f"a small batch: {len(second)}")
ok(pump(10, lambda: all(k in {s[1] for s in app.shown} for k in on_screen)), "the on-screen covers show")
pump(1.5)
fetched = {k for f in app.meta.fetches for k in f}
ok(len(fetched) <= 1 + cache.BATCH + cache.RECENT, f"tiles scrolled past aren't all copied: {len(fetched)}")
ok("g10" not in fetched and ("g10", "cover", 60, 84) not in cache.pending, "a passed tile is dropped")
cache.visible = frozenset(["g10"])
ok(cache.get("g10") is None and ("g10", "cover", 60, 84) in cache.pending, "back in view: asked again")
ok(pump(10, lambda: any(k == "g10" for _, k in app.shown)), "and shown")

# 2 pictures already here don't wait for a slow copy
for i in (110, 111, 112):
    shutil.copy(T / "lib" / f"g{i}.png", T / "here" / f"g{i}.png")
app.meta.delay = 3.0
app.shown.clear()
cache.visible = frozenset(["g110", "g111", "g112", "g113"])
t0 = time.monotonic()
for k in ("g113", "g110", "g111", "g112"):      # g113 must be copied (slow); the others are here
    cache.get(k)
ok(pump(2, lambda: {"g110", "g111", "g112"} <= {k for _, k in app.shown}), "local covers show at once")
first = {k: t for t, k in app.shown}
ok(max(first[k] for k in ("g110", "g111", "g112")) - t0 < 1.5, "well before the copy finishes")
ok(pump(6, lambda: any(k == "g113" for _, k in app.shown)), "the copied one follows")

app.destroy()
print(f"test_cover_order: {checks} checks passed")
