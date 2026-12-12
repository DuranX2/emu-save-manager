"""Logs to the cloud (logsend.py) and how a run ended (applog run marker); run with xvfb-run -a.
  1  credentials are blanked out of log text
  2  a run killed without closing is noticed (and logged) at the next start; a normal close and a
     SIGTERM are not "unclean"
  3  needs_auto_send(): after an unclean run, an ERROR line, a freeze or a crash log; not after a send
  4  send() through a stand-in rclone: a zip and plain copies in latest/, scrubbed, at
     '<remote>:Emulator Save Manager logs/<machine>'; EmuDeck Cloud puts it in the account folder
  5  without Cloud Sync it says so; send_soon() does nothing when auto-send is off
  6  both apps: "Send logs" in the controller menus and a button; the health line counts widgets"""
import faulthandler, json, os, shutil, signal, subprocess, sys, textwrap, time, zipfile
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
T = Path("/tmp/logsendtest"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
faulthandler.dump_traceback_later(120, exit=True)
import applog, logsend

checks = 0


def ok(cond, what):
    global checks
    if not cond:
        raise SystemExit(f"FAILED: {what}")
    checks += 1


# 1 scrubbing ---------------------------------------------------------------------------------
s = logsend.scrub('pass = hunter2\npassword: "abc def"\n{"token": "{\\"access_token\\":\\"x\\"}"}\n'
                  'url ?devpassword=sec&ssid=me&sspassword=pw2 ok\nAuthorization: Bearer abc.def-ghi\n'
                  'prod.keys: header_key = 0123456789abcdef0123456789abcdef0123\n'
                  'Checked out psx/Game (USA).chd key psx/Game, 3 passes fine')
for secret in ("hunter2", "abc def", "access_token\\\":\\\"x", "sec&", "pw2", "abc.def-ghi", "0123456789abcdef0123"):
    ok(secret not in s, f"scrubbed {secret!r}: {s}")
ok("key psx/Game" in s and "3 passes fine" in s, "ordinary words stay")
ok(s.count("[removed]") >= 6, "marked as removed")

# 2 how the last run ended --------------------------------------------------------------------
prog = textwrap.dedent(f"""
    import os, sys, signal, time; sys.path.insert(0, {ROOT!r})
    import applog
    applog.setup(os.path.expanduser("~/.emu_save_manager"), "save_manager")
    print(applog.previous_run())
    how = sys.argv[1]
    if how == "kill": os._exit(9)
    if how == "term": os.kill(os.getpid(), signal.SIGTERM); time.sleep(5)
""")


def run(how):
    r = subprocess.run([sys.executable, "-c", prog, how], capture_output=True, text=True, timeout=30)
    return r.stdout.strip()


ok(run("kill") == "", "first run: unknown")
ok(run("clean") == "unclean", "after a kill: unclean")
ok(run("term") == "clean", "after a normal close: clean")
ok(run("clean") == "clean", "after SIGTERM: not unclean")
logtext = (T / "home/.emu_save_manager/logs/save_manager.log").read_text()
ok("didn't close normally" in logtext, "the unclean run is logged")
ok("Stopped by the system (SIGTERM)" in logtext and "ended by the system" in logtext, "SIGTERM noted")
run_state = json.loads((T / "home/.emu_save_manager/logs/save_manager.run.json").read_text())
ok(run_state["state"] == "closed", "a normal close is written down")

# 3 when to send by itself --------------------------------------------------------------------
ok(logsend.needs_auto_send() == "", "first check: what's already in the logs is old news")
run("kill"); run("clean")
ok("didn't close normally" in logsend.needs_auto_send(), "an unclean run since then asks for a send")


class FakeRunner:
    """Copies like rclone copyto / copy, into T/cloud for '<remote>:<path>'."""
    def __init__(self):
        self.calls = []

    def capture(self, args, timeout=120, merge=True):
        self.calls.append(args)
        verb, src, dst = args[0], Path(args[1]), T / "cloud" / args[2].split(":", 1)[1]
        if verb == "copyto":
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        else:
            shutil.copytree(src, dst, dirs_exist_ok=True)
        return 0, ""


lib_logs = T / "home/.emu_rom_library/logs"
lib_logs.mkdir(parents=True)
(lib_logs / "library.log").write_text("2026-12-12 INFO Library starting\n"
                                       "2026-12-12 INFO ScreenScraper login devpassword=topsecret\n")
cfg = {"cloud": {"remote": "onedrive", "base": "EmuDeck/saves"}}
good, msg = logsend.send(cfg, runner=FakeRunner(), note="test")
ok(good, f"sent: {msg}")
dest = T / "cloud" / "Emulator Save Manager logs"
machines = list(dest.iterdir())
ok(len(machines) == 1, f"one machine folder: {machines}")
zips = list(machines[0].glob("logs-*.zip"))
ok(len(zips) == 1, "the zip is there")
with zipfile.ZipFile(zips[0]) as z:
    names = set(z.namelist())
    ok({"system.txt", "emu_save_manager/save_manager.log", "emu_rom_library/library.log"} <= names, names)
    ok("topsecret" not in z.read("emu_rom_library/library.log").decode(), "scrubbed in the zip")
    ok("Note: test" in z.read("system.txt").decode(), "the note is in system.txt")
latest = machines[0] / "latest"
ok((latest / "emu_rom_library/library.log").is_file() and (latest / "system.txt").is_file(), "plain copies")
ok("topsecret" not in (latest / "emu_rom_library/library.log").read_text(), "plain copy scrubbed")
(T / "home/.emu_save_manager/logs/autosync.old.log").write_text("old\n")
logsend.send(cfg, runner=FakeRunner())
ok(not (latest / "emu_save_manager/autosync.old.log").exists(), "old logs only in the zip")
ok("Last run of save_manager: closed" in (latest / "system.txt").read_text(), "system.txt has how runs ended")
ok(logsend.needs_auto_send() == "", "nothing new since the send")
with open(lib_logs / "library.log", "a") as f:
    f.write("2026-12-12 10:00:00 INFO [MainThread] Health: memory 900 MB\n")
ok(logsend.needs_auto_send() == "", "ordinary lines don't ask for a send")
with open(lib_logs / "library.log", "a") as f:
    f.write("2026-12-12 10:01:00 ERROR [MainThread] Error in the window:\n")
ok("Error in the window" in logsend.needs_auto_send(), "an ERROR line asks for a send")
logsend.send(cfg, runner=FakeRunner())
(lib_logs / "library-crash.log").write_text("Fatal Python error: Segmentation fault\n")
ok("crash" in logsend.needs_auto_send(), "a crash log asks for a send")
ok(len(list(logsend.LOCAL_DIR.glob("logs-*.zip"))) <= logsend.KEEP_LOCAL, "local bundles are pruned")

# 4b EmuDeck Cloud: inside the account's folder
p = logsend.cloud_path({"cloud": {"remote": "Emudeck-cloud", "base": "u123/Emudeck/saves"}})
ok(p.startswith("Emudeck-cloud:u123/Emulator Save Manager logs/"), p)
ok(logsend.cloud_path(cfg).startswith("onedrive:Emulator Save Manager logs/"), logsend.cloud_path(cfg))

# 5 no Cloud Sync; auto-send off
good, msg = logsend.send({"cloud": {}})
ok(not good and "isn't set up" in msg, msg)
ok(not logsend.auto_enabled({"cloud": {"remote": "onedrive"}, "logs": {"auto_send": False}}), "off")
ok(logsend.auto_enabled({"cloud": {"remote": "onedrive"}}), "on by default with Cloud Sync")
ok(not logsend.auto_enabled({"cloud": {}}), "off without Cloud Sync")

# 6 the apps --------------------------------------------------------------------------------------
import tkinter as tk
from tkinter import messagebox
import emu_save_manager as esm, mainpad, libpad
shown = []
messagebox.showwarning = lambda *a, **k: shown.append(("warn",) + a)
messagebox.showinfo = lambda *a, **k: shown.append(("info",) + a)
app = esm.App()
app.geometry("1120x700+0+0")


def pump(sec=0.3, until=None):
    end = time.time() + sec
    while time.time() < end:
        app.update(); time.sleep(0.03)
        if until and until():
            return True
    return bool(until and until())


pump(0.5)


def buttons(w):
    out = []
    for c in w.winfo_children():
        try:
            if c.winfo_class() == "TButton":
                out.append(c.cget("text"))
        except tk.TclError:
            pass
        out += buttons(c)
    return out


ok("Send logs" in buttons(app), "Save Manager: Send logs button")
pad = mainpad.MainPad.__new__(mainpad.MainPad)
pad.app = app
src = Path(ROOT, "mainpad.py").read_text()
ok('("Send logs to the cloud", getattr(a, "send_logs", None))' in src, "Save Manager controller menu")
ok('("Send logs to the cloud", getattr(a, "send_logs", None))' in Path(ROOT, "libpad.py").read_text(),
   "Library controller menu")
app.send_logs()
ok(pump(5, lambda: shown), "a result is shown")
ok(shown[-1][0] == "warn" and "isn't set up" in shown[-1][2], shown[-1])
ok(getattr(app, "watchdog", None) is not None, "the Save Manager has a watchdog")
counts = app.watchdog._count_tk()
ok(counts.startswith("window: ") and "widgets" in counts and "timers" in counts, counts)
app.watchdog.stop()
app.destroy()
print(f"{checks} checks passed")
