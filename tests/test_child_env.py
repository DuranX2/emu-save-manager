"""Starting the app again (the ROM Library from the Save Manager, the sync-on-exit watcher, the
relaunch after an update) uses a clean environment: PyInstaller's _PYI_* markers are dropped and
PYINSTALLER_RESET_ENVIRONMENT=1 is set, so the new copy sets up its own library path. With the
markers inherited, the Library on the Steam Deck loaded system libraries instead of its own and
stopped at once (libBLT.2.5.so.8.6 not found)."""
import os, shutil, sys
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/childenv"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
import updater, emu_save_manager as esm, exitwatch

checks = 0


def ok(c, what):
    global checks
    assert c, what
    checks += 1


base = {"PATH": "/usr/bin", "HOME": "/home/deck", "_PYI_ARCHIVE_FILE": "/x/EmuSaveManager",
        "_PYI_PARENT_PROCESS_LEVEL": "1", "_PYI_APPLICATION_HOME_DIR": "/x/_internal", "_MEIPASS2": "/x",
        "LD_PRELOAD": "gameoverlayrenderer.so", "SteamGamepadUI": "1"}
env = updater.child_env(base)
ok(not any(k.startswith("_PYI_") for k in env) and "_MEIPASS2" not in env, env)
ok(env["PYINSTALLER_RESET_ENVIRONMENT"] == "1", env)
ok(env["PATH"] == "/usr/bin" and env["SteamGamepadUI"] == "1" and env["LD_PRELOAD"] == "gameoverlayrenderer.so",
   "everything else is kept")
print("1. child_env drops PyInstaller's markers and asks for a fresh start: ok")

seen = []


class FakePopen:
    def __init__(self, cmd, **kw):
        seen.append((cmd, kw))


real = esm.subprocess.Popen
os.environ["_PYI_PARENT_PROCESS_LEVEL"] = "1"
try:
    esm.subprocess.Popen = FakePopen
    esm.launch_library("--bios")
    exitwatch.subprocess.Popen = FakePopen
    exitwatch._start_detached(["prog", "--watch"])
    updater.subprocess.Popen = FakePopen
    updater.run_setup(Path("/tmp/setup.exe"))
finally:
    esm.subprocess.Popen = exitwatch.subprocess.Popen = updater.subprocess.Popen = real
    os.environ.pop("_PYI_PARENT_PROCESS_LEVEL", None)
ok(len(seen) == 3, seen)
for cmd, kw in seen:
    e = kw.get("env") or {}
    ok(e.get("PYINSTALLER_RESET_ENVIRONMENT") == "1" and "_PYI_PARENT_PROCESS_LEVEL" not in e, (cmd, sorted(e)))
print("2. the Library, the watcher and the update relaunch all start with it: ok")
print(f"test_child_env: {checks} checks passed OK")
