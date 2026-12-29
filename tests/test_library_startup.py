"""ROM Library start-up and reading (2026-12-29: "it takes several minutes before you can do anything",
"a progress meter so it doesn't just look stuck"). Run with xvfb-run -a.
  1  Library.refresh() reads this machine first, then the library one system at a time: progress for
     each, games of a read system in items straight away; a removed system goes, a new game comes
  2  a system that can't be read keeps what was known (and is reported); none readable raises
  3  the window: with a saved list under a day old, start-up reads only this machine (no listing of the
     library); with an old list, or 'always', it reads everything, with a progress bar and the status
     "N of M systems"; 'never' never does; Refresh always does; the setting is saved"""
import faulthandler, json, os, shutil, sys, time
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/libstartup"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home")
sys.path.insert(0, ROOT)
faulthandler.dump_traceback_later(180, exit=True)
import cloudsync, romlibrary as L

checks = 0


def ok(c, what):
    global checks
    if not c:
        raise SystemExit(f"FAILED: {what}")
    checks += 1


lib, local = T / "lib", T / "local"
for system, n in (("snes", 5), ("ps2", 4), ("gc", 3), ("neogeo", 2)):
    for i in range(n):
        p = lib / system / f"{system} game {i} (USA).bin"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * (100 + i))
(local / "snes").mkdir(parents=True)
shutil.copy(lib / "snes" / "snes game 0 (USA).bin", local / "snes")

runner = cloudsync.RcloneRunner(shutil.which("rclone"), "", lambda m: None)
lb = L.Library(runner, str(lib), str(local), machine="m1", label="PC")

# 1 -----------------------------------------------------------------------------------------------
seen, counts_when_read = [], {}


def progress(done, total, sysdir):
    seen.append((done, total, sysdir))


def on_system(sysdir):
    counts_when_read[sysdir] = sum(1 for k in lb.items if k.startswith(L.canonical(sysdir) + "/"))


failed = lb.refresh(progress, on_system)
ok(failed == [], failed)
ok(seen[0] == (0, 4, "") and seen[-1][:2] == (4, 4), f"progress from 0 to 4 of 4: {seen}")
ok(sorted(s for _, _, s in seen[1:]) == ["gc", "neogeo", "ps2", "snes"], seen)
ok(counts_when_read == {"gc": 3, "neogeo": 2, "ps2": 4, "snes": 5}, f"games in as each is read: {counts_when_read}")
ok(len(lb.items) == 14, len(lb.items))
ok(lb.status("snes/snes game 0 (USA).bin")[0] == "here", "this machine's game is here")
cache = json.loads(L.INDEX_CACHE.read_text())
ok(len(cache["items"]) == 14 and cache["at"] > 0, "the index is saved")

shutil.rmtree(lib / "neogeo")
(lib / "gc" / "gc game 9 (USA).bin").write_bytes(b"y")
lb.refresh()
ok(not any(k.startswith("neogeo/") for k in lb.items), "a removed system goes")
ok("gc/gc game 9 (USA).bin" in lb.items and len(lb.items) == 13, "a new game comes")
print("1. this machine first, then system by system with progress: ok")

# 2 -----------------------------------------------------------------------------------------------
real = L.list_library


def flaky(r, location):
    if location.rstrip("/").endswith("ps2"):
        raise RuntimeError("share went away")
    return real(r, location)


L.list_library = flaky
(lib / "ps2" / "ps2 game 0 (USA).bin").unlink()      # would be gone, but ps2 can't be read
failed = lb.refresh()
ok(failed == ["ps2"], failed)
ok("ps2/ps2 game 0 (USA).bin" in lb.items, "an unreadable system keeps what was known")
L.list_library = lambda r, location: (_ for _ in ()).throw(RuntimeError("no share"))
try:
    lb.refresh()
    ok(False, "should raise when no system can be read")
except RuntimeError as ex:
    ok("no share" in str(ex), ex)
L.list_library = real
lb.refresh()
ok("ps2/ps2 game 0 (USA).bin" not in lb.items, "read again once it works")
print("2. a system that can't be read keeps what was known: ok")

# 3 the window ------------------------------------------------------------------------------------
import ui_library as U
listings = []
real_systems = L.list_system_folders


def counted(r, location):
    listings.append(location)
    return real_systems(r, location)


L.list_system_folders = counted
base = {"library": str(lib), "local_roms": str(local), "view": "list"}


def run(cfg, until_s=30):
    app = U.LibraryApp(cfg=dict(cfg))
    end = time.time() + until_s
    bar_seen, status_seen = False, set()
    while time.time() < end:
        app.update(); time.sleep(0.01)
        bar = getattr(app, "read_bar", None)
        if bar is not None and bar.winfo_manager():
            bar_seen = True
        status_seen.add(app.status_marquee.text if hasattr(app.status_marquee, "text") else "")
        if app.lib and not app._indexing and time.time() > end - until_s + 1.0:
            break
    return app, bar_seen, status_seen


listings.clear()
app, bar, _ = run(base)                         # the saved list is minutes old
ok(listings == [], f"a recent saved list: no reading of the library at start-up ({listings})")
ok(not bar and len(app.lib.items) == 12, "nothing to show progress for; the saved games are shown")
(lib / "snes" / "snes game 7 (USA).bin").write_bytes(b"z")
real_refresh = L.Library.refresh
statuses = []


def slow_refresh(self, progress=None, on_system=None):        # slow enough to watch the bar
    def p(done, total, sysdir):
        time.sleep(0.3)
        progress(done, total, sysdir)
    return real_refresh(self, p, on_system)


L.Library.refresh = slow_refresh
app.set_status = lambda t, real=app.set_status: (statuses.append(t), real(t))[1]
app.refresh()
end = time.time() + 30
bar_seen = False
while time.time() < end and (app._indexing or time.time() < end - 29):
    app.update(); time.sleep(0.01)
    if getattr(app, "read_bar", None) is not None and app.read_bar.winfo_manager():
        bar_seen = True
ok(listings, "Refresh reads the library")
ok(bar_seen and not app.read_bar.winfo_manager(), "the progress bar shows while reading, then goes")
ok(any("Reading the library: 2 of 3 systems" in t and "browse and check out meanwhile" in t for t in statuses),
   f"the status counts systems: {statuses}")
ok("snes/snes game 7 (USA).bin" in app.lib.items, "Refresh found the new game")
L.Library.refresh = real_refresh
app.destroy()

listings.clear()
app, _, _ = run(dict(base, startup_refresh="always"))
ok(listings, "'always': reads the library at start-up")
app.destroy()

c = json.loads(L.INDEX_CACHE.read_text()); c["at"] = time.time() - 2 * 86400
L.INDEX_CACHE.write_text(json.dumps(c))
listings.clear()
app, _, _ = run(dict(base))
ok(listings, "a saved list two days old: reads the library at start-up")
app.destroy()

c = json.loads(L.INDEX_CACHE.read_text()); c["at"] = time.time() - 30 * 86400
L.INDEX_CACHE.write_text(json.dumps(c))
listings.clear()
app, _, _ = run(dict(base, startup_refresh="never"))
ok(listings == [], "'never': not even a month-old list is read again at start-up")

d = U.SettingsDialog(app)
app.update()
ok(d.v_startup.get() == U.LibraryApp.STARTUP_REFRESH["never"], d.v_startup.get())
d.v_startup.set(U.LibraryApp.STARTUP_REFRESH["always"])
real_apply = app.apply_settings
app.apply_settings = lambda: None
d.save()
ok(app.cfg.get("startup_refresh") == "always", app.cfg.get("startup_refresh"))
app.apply_settings = real_apply
app.destroy()
print("3. start-up reads the library only when the saved list is old (or asked to): ok")
print(f"test_library_startup: {checks} checks passed")
