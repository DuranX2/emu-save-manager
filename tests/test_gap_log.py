"""Short freezes and transfers in the log (Deck, 2026-12-18: transfers paused for minutes, then
1.6 s freezes that were too short for the stall report, and the transfer queue logged nothing).
  1  a 1.2 s freeze in our code and one inside Tk are each explained: where the window's thread was
  2  a slow controller press hands its time to the same note
  3  a checkout logs its start, its copy and its end; a copy that waits for a library connection
     says what holds the connections; a long rclone command is logged
Run with xvfb-run -a."""
import faulthandler, logging, os, shutil, sys, threading, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/gaplog"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
faulthandler.dump_traceback_later(120, exit=True)
import tkinter as tk
import applog, gamepad, cloudsync, romlibrary as L, libqueue as Q

checks = 0


def ok(cond, msg=""):
    global checks
    if not cond:
        raise SystemExit(f"FAILED: {msg}")
    checks += 1


lines = []


class H(logging.Handler):
    def emit(self, r):
        lines.append(r.getMessage())


applog.log.addHandler(H())
applog.log.setLevel(logging.INFO)
applog.GAP_EVERY = 0

# 1 + 2 ---------------------------------------------------------------------------------------------


class Fake:
    name = "fake"
    held = set()

    def poll(self):
        return set(self.held)

    def present(self):
        return True

    def close(self):
        pass


root = tk.Tk()
be = Fake()


def on_press(action):
    if action == "menu":
        time.sleep(0.9)                       # a slow handler


nav = gamepad.Navigator(root, on_press, backend=be, keys=False)
nav._focused = lambda: True
dog = applog.Watchdog(root).start()


def frozen_in_our_code():
    time.sleep(1.2)


root.after(600, frozen_in_our_code)
root.tk.eval("after 2600 {after 1200}")      # a freeze inside Tk itself (no Python of ours running)
root.after(4600, lambda: be.held.add("menu"))
root.after(4700, lambda: be.held.discard("menu"))
root.after(7500, root.quit)
root.mainloop()
time.sleep(0.5)
gaps = [l for l in lines if "the window's thread was" in l]
for l in gaps:
    print("   ", l)
ok(any("didn't respond" in l and "frozen_in_our_code" in l for l in gaps), "our code is named")
ok(any("didn't respond" in l and "inside Tk" in l for l in gaps), "a freeze inside Tk says so")
ok(any(l.startswith("Slow response to menu") and "the window's thread was" in l for l in gaps),
   "a slow press is explained too")
dog.stop()
nav.stop()
root.destroy()
print("1-2. short freezes are explained in the log: ok")

# 3 ------------------------------------------------------------------------------------------------
lib = T / "NUC/roms"
for i in range(3):
    p = lib / "neogeo" / f"game{i}.zip"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(os.urandom(200_000))
roms = T / "Deck/roms"
(roms / "neogeo").mkdir(parents=True)
runner = cloudsync.RcloneRunner(shutil.which("rclone"), "", lambda m: None)
lb = L.Library(runner, str(lib), str(roms), machine="deck", label="Deck")
lb.refresh()
L.limit_runner(runner)
cloudsync.GATE_RUN_LOG = 0.5
lines.clear()

# hold every library connection for 4 s, as something stuck would
held = []
for _ in range(L.SHARE_COMMANDS):
    L.SHARE_GATE.acquire()
    held.append(1)
cloudsync._gate_holders[1] = ("lsjson", time.monotonic())
threading.Timer(Q.STEP_LOG + 1, lambda: [L.SHARE_GATE.release() for _ in held] and
                cloudsync._gate_holders.pop(1, None)).start()

q = Q.TransferQueue(lb, log=lambda m: None, autostart=False)
q.add("checkout", ["neogeo/game0.zip", "neogeo/game1.zip"])
q.start()
end = time.time() + 60
while time.time() < end and any(j.state in ("queued", "running") for j in q.snapshot()):
    time.sleep(0.2)
ok(all(j.state == "done" for j in q.snapshot()), [(j.state, j.error) for j in q.snapshot()])
for l in lines:
    print("   ", l)
ok(sum(l.startswith("Transfer start: checkout") for l in lines) == 2, "each transfer's start")
ok(sum(l.startswith("Transfer done:") and "/s)" in l for l in lines) == 2, "each transfer's end and speed")
ok(any("copy waited" in l and "in use: lsjson for" in l for l in lines), "the wait, and what held the connections")
ok(any("copy of 1 file ran" in l for l in lines), "the copy's time")

# a command that waits says what holds the connections; a long one is logged
for _ in range(L.SHARE_COMMANDS):
    L.SHARE_GATE.acquire()
cloudsync._gate_holders[2] = ("copy (a transfer)", time.monotonic() - 100)
threading.Timer(cloudsync.GATE_WAIT_LOG + 0.5,
                lambda: [L.SHARE_GATE.release() for _ in range(L.SHARE_COMMANDS)]).start()
lines.clear()
runner.capture(["lsjson", str(lib / "neogeo")])
cloudsync._gate_holders.pop(2, None)
ok(any(l.startswith("rclone lsjson waited") and "copy (a transfer) for 10" in l for l in lines), lines)
print("3. transfers and library connections are logged: ok")

# 4 the installed app names its modules briefly ("ui_library.py"): they still count as ours
src = "def here():\n    import sys\n    return sys._getframe()\n"
for fname, mod, want in (("ui_library.py", "ui_library", True), ("selectors.py", "selectors", False),
                         ("tkinter/__init__.py", "tkinter", False), ("applog.py", "applog", False),
                         ("PIL/ImageTk.py", "PIL.ImageTk", False)):
    g = {"__name__": mod}
    exec(compile(src, fname, "exec"), g)
    f = g["here"]()
    ok(applog._is_ours(f, f.f_code.co_filename) is want, f"{fname}: ours={not want}?")
print("4. the installed app's own frames are recognised: ok")
print(f"test_gap_log: {checks} checks passed")
