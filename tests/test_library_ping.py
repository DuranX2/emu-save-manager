"""ROM Library start-up connection check (2026-12-31: "a quick toast saying Connection OK or Not
Connected"). Run with xvfb-run -a.
  1  check_connection: a reachable library is OK; a missing one isn't; rclone errors become plain reasons
  2  the window: "Library connected" shows briefly and goes; with the library unreachable, it retries once,
     then "Library not connected: ..." and a note that stays in the bottom row; a working Refresh clears it
  3  the message is inside the window (no new toplevel)"""
import faulthandler, os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/libping"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
faulthandler.dump_traceback_later(150, exit=True)
import tkinter as tk
import cloudsync, romlibrary as L

checks = 0


def ok(c, what):
    global checks
    if not c:
        raise SystemExit(f"FAILED: {what}")
    checks += 1


lib, local = T / "lib", T / "local"
(lib / "snes").mkdir(parents=True)
(lib / "snes" / "Game (USA).sfc").write_bytes(b"x")
local.mkdir()
runner = cloudsync.RcloneRunner(shutil.which("rclone"), "", lambda m: None)

# 1 ------------------------------------------------------------------------------------------------
ok(L.check_connection(runner, str(lib)) == (True, ""), "a reachable library")
good, why = L.check_connection(runner, str(T / "nowhere"))
ok(not good and "isn't there" in why, why)
for text, want in (("dial tcp 192.168.1.5:445: i/o timeout", "isn't answering"),
                   ("STATUS_LOGON_FAILURE", "refused the login"),
                   ("maximum number of connections", "user limit"),
                   ("STATUS_BAD_NETWORK_NAME", "wasn't found"),
                   ("something odd happened", "something odd happened")):
    ok(want in L.connection_reason(text), f"{text!r} -> {L.connection_reason(text)!r}")
ok(not L.check_connection(runner, "")[0], "no library set")
print("1. check_connection and plain reasons: ok")

# 2 + 3 ---------------------------------------------------------------------------------------------
import ui_library as U
U.LibraryApp.CONNECT_RETRY = 1
tries = []
real_check = L.check_connection
down = {"on": False}


def fake_check(r, location, timeout=L.CHECK_TIMEOUT):
    tries.append(time.monotonic())
    if down["on"]:
        return False, L.connection_reason("dial tcp 192.168.1.5:445: i/o timeout")
    return real_check(r, location, timeout)


L.check_connection = fake_check


def pump(app, sec, until=None):
    end = time.time() + sec
    while time.time() < end:
        app.update(); time.sleep(0.01)
        if until and until():
            return True
    return bool(until and until())


def toast_text(app):
    t = getattr(app, "_toast", None)
    if t is None or not t.winfo_exists():
        return ""
    return t.winfo_children()[0].cget("text")


cfg = {"library": str(lib), "local_roms": str(local), "view": "list"}
app = U.LibraryApp(cfg=dict(cfg))
tops_before = [w for w in app.winfo_children() if isinstance(w, tk.Toplevel)]
ok(pump(app, 15, lambda: "Library connected" in toast_text(app)), "the connected message shows")
ok(not [w for w in app.winfo_children() if isinstance(w, tk.Toplevel)] or
   [w for w in app.winfo_children() if isinstance(w, tk.Toplevel)] == tops_before, "no new window for it")
ok(app._toast.winfo_manager() == "place", "placed inside the window")
ok(len(tries) == 1, f"one check when it works: {len(tries)}")
ok(pump(app, 6, lambda: toast_text(app) == ""), "and it goes by itself")
ok(getattr(app, "conn_label", None) is None or not app.conn_label.winfo_manager(), "no note while connected")
app.destroy()

down["on"] = True
tries.clear()
app = U.LibraryApp(cfg=dict(cfg))
ok(pump(app, 20, lambda: "not connected" in toast_text(app)), "the not-connected message shows")
ok(len(tries) == 2 and tries[1] - tries[0] >= 0.9, f"one retry first: {tries}")
ok("isn't answering" in toast_text(app), toast_text(app))
ok(app.conn_label.winfo_manager() and "Not connected to the library" in app.conn_label.cget("text"),
   "a note stays in the bottom row")
ok(pump(app, 10, lambda: toast_text(app) == ""), "the message goes")
ok(app.conn_label.winfo_manager(), "the note stays")
down["on"] = False
app.refresh()
ok(pump(app, 20, lambda: not app._indexing and not app.conn_label.winfo_manager()), "a working Refresh clears it")
ok("Library connected" in toast_text(app), "and says so")
app.destroy()
L.check_connection = real_check
print("2-3. start-up message, retry, note, Refresh: ok")
print(f"test_library_ping: {checks} checks passed")
