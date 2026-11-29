"""When the ROM Library closes straight away (from the Save Manager), the error is kept and shown:
  * whatever the Library prints goes to ~/.emu_rom_library/logs/library-output.log;
  * the Save Manager shows the end of it (and of library.log) with Updates… and the log folder;
  * an error that stops the Library starting, an error in a window callback and one in a thread
    are written to library.log with their tracebacks;
  * Check for updates… is in both apps' controller menus, and the Library can open Updates.
Run with xvfb-run -a."""
import faulthandler, os, shutil, stat, subprocess, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/crashlog"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
faulthandler.dump_traceback_later(120, exit=True)
import emu_save_manager as esm, applog, mainpad, libpad

checks = 0


def ok(c, what):
    global checks
    assert c, what
    checks += 1


logs = T / "home/.emu_rom_library/logs"

# 1. the Library's output is kept (a stand-in that fails at once, like an early start-up error)
fake = T / "fake_library.py"
fake.write_text("import sys\nprint('starting', sys.argv[1:])\n"
                "raise ImportError('libfoo.so.1: cannot open shared object file')\n")
real_exe = sys.executable
esm.sys.frozen = True
esm.sys.executable = str(T / "fake_exe")
(T / "fake_exe").write_text(f"#!/bin/sh\nexec {real_exe} {fake} \"$@\"\n")
os.chmod(T / "fake_exe", 0o755)
proc = esm.launch_library("--bios")
proc.wait(10)
del esm.sys.frozen
esm.sys.executable = real_exe
out = (logs / esm.LIBRARY_OUTPUT).read_text()
ok("started from the Save Manager: --rom-library --bios" in out and "libfoo.so.1" in out, out)
rep = esm.library_crash_report()
ok("libfoo.so.1" in rep and rep.count("started from") == 0, rep)
print("1. what the Library prints is kept, and the report shows this start's part: ok")

# 2. the Save Manager shows it when the Library closes straight away
app = esm.App()
app.geometry("900x600+0+0")


def pump(sec, until=None):
    end = time.time() + sec
    while time.time() < end:
        app.update(); time.sleep(0.03)
        if until and until():
            return True
    return bool(until and until())


pump(1)
p = subprocess.Popen([real_exe, "-c", "import sys; sys.exit(1)"])
app._hand_over(p)
ok(pump(5, lambda: getattr(app, "crash_dialog", None) is not None), "a report window opens")
t = [w for w in app.crash_dialog.winfo_children()[0].winfo_children() if w.winfo_class() == "Text"][0]
ok("libfoo.so.1" in t.get("1.0", "end"), t.get("1.0", "end"))
ok("closed straight away" in app.status.cget("text"), app.status.cget("text"))
app.crash_dialog.destroy(); app.crash_dialog = None
p = subprocess.Popen([real_exe, "-c", "import time; time.sleep(0.2)"])     # a normal close: no report
app._hand_over(p)
pump(2)
ok(app.crash_dialog is None, "no report for a clean exit")
print("2. the Save Manager shows why the Library closed, with Updates… and the log folder: ok")

# 3. Check for updates… in the Save Manager's controller menu
pad = mainpad.MainPad.__new__(mainpad.MainPad); pad.app = app
ok(dict(pad.menu_items()).get("Check for updates…") == app.open_updates, [t for t, _ in pad.menu_items()])
app.destroy()
print("3. Check for updates… is in the Save Manager's controller menu: ok")

# 4. Library: start-up errors, window errors and thread errors reach library.log
import ui_library as U, romlibrary as L
real = U.LibraryApp


class Broken:
    def __init__(self, *a, **k):
        raise KeyError("stack")


U.LibraryApp = Broken
try:
    U.main(); ok(False, "should raise")
except KeyError:
    pass
U.LibraryApp = real
text = (logs / "library.log").read_text()
ok("couldn't start" in text and "KeyError: 'stack'" in text, text[-500:])
lib = T / "lib"; (lib / "snes").mkdir(parents=True); (lib / "snes/A (USA).sfc").write_bytes(b"x" * 10)
la = U.LibraryApp(cfg={"library": str(lib), "local_roms": str(T / "local"), "view": "list"})
la.after(10, lambda: 1 / 0)
la.update(); time.sleep(0.1); la.update()
import threading
th = threading.Thread(target=lambda: [][1], name="tester"); th.start(); th.join()
applog.flush()
text = (logs / "library.log").read_text()
ok("Error in the window" in text and "ZeroDivisionError" in text, text[-400:])
ok("Uncaught error in thread tester" in text and "IndexError" in text, text[-400:])
ok((logs / "library-crash.log").exists(), "hard crashes have a file")
print("4. start-up, window and thread errors are logged with their tracebacks: ok")

# 5. the Library can check for updates too
labels = [t for t, _f in libpad.library_items(la)]
ok("Check for updates…" in labels, labels)
la.open_updates(); la.update()
import ui_update
ok(isinstance(la.updates.dialog, ui_update.UpdatesDialog), "the Updates window opens from the Library")
la.updates.dialog.destroy()
la.destroy()
print("5. the Library has Check for updates… too: ok")
print(f"gui_crashlog: {checks} checks passed OK")
