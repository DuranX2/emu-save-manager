"""
applog.py - a log file for the apps, and a watchdog that records what was going on when a window
stops responding.

  setup(folder, name)        logging to <folder>/logs/<name>.log (1 MB, 3 old copies kept)
  catch_crashes(name)        write any error that would end the program (or a Tk callback, or a
                             thread) to the log, and hard crashes (segfaults) to <name>-crash.log
  previous_run()             how the last run of this app ended ("clean", "unclean" or ""): setup()
                             notes each start and close in <name>.run.json, so a crash or a kill
                             (one that left no traceback) is noticed and logged at the next start
  Watchdog(root).start()     if the Tk window hasn't handled events for FREEZE_SECONDS, write
                             every thread's stack to the log once (and how long it lasted when it
                             recovers), so a freeze can be found from the log afterwards

Never logs credentials: callers log what happened, not command lines with passwords.
"""

import atexit
import collections
import faulthandler
import json
import logging
import os
import signal
import sys
import traceback
import logging.handlers
import threading
import time
from pathlib import Path

FREEZE_SECONDS = 10
SLOW_SECONDS = 2.5        # a shorter stall: log where the window was busy (at most every SLOW_EVERY)
SLOW_EVERY = 20
SAMPLE_SECONDS = 0.1      # how often the window's thread is sampled (a tiny profiler, always on)
REPORT_SECONDS = 30       # how often a busy window says where its time went
HEALTH_SECONDS = 60       # how often memory, threads, CPU and window objects are written down
_HERE = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger("esm")
_file = None
_run_file = None
_previous = ""


def setup(folder, name) -> Path:
    """Log to <folder>/logs/<name>.log; returns the log file's path."""
    global _file
    d = Path(folder) / "logs"
    path = d / f"{name}.log"
    try:
        d.mkdir(parents=True, exist_ok=True)
        if not any(isinstance(h, logging.handlers.RotatingFileHandler) and Path(h.baseFilename) == path
                   for h in log.handlers):
            h = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(message)s"))
            log.addHandler(h)
        log.setLevel(logging.INFO)
        _file = path
    except OSError:
        pass
    _note_start(d / f"{name}.run.json")
    return path


def log_path():
    return _file


def previous_run() -> str:
    """"unclean" when this app's last run never reached a normal close (a crash, a kill, the
    system ending it); "clean" when it closed normally; "" when unknown (first run)."""
    return _previous


def _note_start(run_file):
    """Read how the last run ended, then mark this one as running until it closes."""
    global _run_file, _previous
    if _run_file is not None:
        return
    try:
        old = json.loads(Path(run_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = None
    if isinstance(old, dict):
        if old.get("state") == "running":
            _previous = "unclean"
            log.warning("The last run (started %s, pid %s) didn't close normally: it crashed, was "
                        "killed or the system ended it. Its last health line above shows memory then.",
                        old.get("started", "?"), old.get("pid", "?"))
        else:
            _previous = "clean"
            if old.get("state") == "terminated":
                log.info("The last run was ended by the system (%s).", old.get("how", "a signal"))
    _run_file = Path(run_file)
    _write_run("running", started=time.strftime("%Y-%m-%d %H:%M:%S"))
    atexit.register(_write_run, "closed")
    if hasattr(signal, "SIGTERM") and threading.current_thread() is threading.main_thread():
        try:
            prev = signal.getsignal(signal.SIGTERM)
            if prev in (signal.SIG_DFL, None):
                signal.signal(signal.SIGTERM, _on_term)
        except (ValueError, OSError):
            pass


_run_info = {}


def _write_run(state, **extra):
    if _run_file is None:
        return
    _run_info.update(extra, state=state, pid=os.getpid())
    if state != "running":
        _run_info["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        tmp = _run_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(_run_info), encoding="utf-8")
        os.replace(tmp, _run_file)
    except OSError:
        pass


def _on_term(signum, frame):
    """Asked to stop (Steam closing the app, a shutdown): note it, then stop as before."""
    log.info("Stopped by the system (SIGTERM).")
    flush()
    _write_run("terminated", how="SIGTERM")
    os._exit(128 + signum)


_crash_file = None


def catch_crashes(root=None):
    """From here on, an error that would end the program, one in a Tk callback (pass the Tk root,
    or call again with it once it exists) or one in a thread is written to the log with its
    traceback; a hard crash (segfault, abort) writes every thread's stack to <log>-crash.log."""
    global _crash_file

    def excepthook(kind, value, tb):
        log.error("Uncaught error:\n%s", "".join(traceback.format_exception(kind, value, tb)).rstrip())
        flush()
        sys.__excepthook__(kind, value, tb)
    sys.excepthook = excepthook

    def thread_hook(args):
        if args.exc_type is SystemExit:
            return
        log.error("Uncaught error in thread %s:\n%s", getattr(args.thread, "name", "?"),
                  "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)).rstrip())
        flush()
    threading.excepthook = thread_hook
    if _file is not None and _crash_file is None:
        try:
            _crash_file = open(_file.with_name(_file.stem + "-crash.log"), "a", encoding="utf-8")
            faulthandler.enable(file=_crash_file, all_threads=True)
        except OSError:
            _crash_file = None
    if root is not None:
        def tk_hook(kind, value, tb):
            log.error("Error in the window:\n%s", "".join(traceback.format_exception(kind, value, tb)).rstrip())
            flush()
            traceback.print_exception(kind, value, tb)
        root.report_callback_exception = tk_hook


def flush():
    for h in log.handlers:
        try:
            h.flush()
        except Exception:  # noqa
            pass


GAP_LOG = 0.8              # a freeze this long (too short for SLOW_SECONDS) is explained in the log
GAP_EVERY = 20             # at most one such note per this many seconds


_OTHERS = set(getattr(sys, "stdlib_module_names", ())) | {"PIL", "certifi", "applog"}


def _is_ours(frame, path) -> bool:
    """A frame in one of the apps' own modules. Run from source that's a file in this folder; in
    the installed (PyInstaller) app, files have short names (\"ui_library.py\"), so it goes by the
    module: a top-level module that isn't Python's own or a library's. (Until 1.12.6 the installed
    app never matched, so the sampler saw only library code.)"""
    if path.startswith(_HERE):
        return "applog" not in path
    name = frame.f_globals.get("__name__", "")
    if not name or "." in name or os.sep in path or "/" in path:
        return False
    return name.split(".")[0] not in _OTHERS


class Watchdog:
    """A heartbeat from the Tk thread every second; a background thread notices when it stops."""

    def __init__(self, root, seconds=FREEZE_SECONDS):
        self.root, self.seconds = root, seconds
        self.beat = time.monotonic()
        self.running = False
        self._after = None
        self.frozen_since = None
        self.tk_thread = threading.get_ident()      # made on the Tk thread
        self.last_slow = 0.0
        self.slow_logged = False
        self.recent = collections.deque(maxlen=int(12 / SAMPLE_SECONDS))   # (time, what) for ~12 s
        self.gaps = collections.deque()
        self.last_gap = -GAP_EVERY
        self.gaps_skipped = 0

    def start(self):
        self.running = True
        self._tick()
        try:
            import gamepad
            gamepad.gap_hook = self.gap                # short freezes seen by the controller's polls
        except Exception:  # noqa
            pass
        threading.Thread(target=self._watch, name="watchdog", daemon=True).start()
        return self

    def stop(self):
        self.running = False
        if self._after:
            try:
                self.root.after_cancel(self._after)
            except Exception:  # noqa - the window is going away
                pass

    def _tick(self):
        self.beat = time.monotonic()
        if self.beat - getattr(self, "_counted", 0) >= HEALTH_SECONDS - 1:
            self._counted = self.beat
            self.tk_counts = self._count_tk()
        if self.running:
            try:
                self._after = self.root.after(1000, self._tick)
            except Exception:  # noqa
                self.running = False

    def _count_tk(self) -> str:
        """Widgets, pictures and pending timers in the window (on its own thread): a number that
        keeps climbing between health lines is a leak."""
        try:
            n, stack = 0, [self.root]
            while stack:
                w = stack.pop()
                n += 1
                stack.extend(w.winfo_children())
            items = 0
            stack = [self.root]
            while stack:
                w = stack.pop()
                stack.extend(w.winfo_children())
                if w.winfo_class() == "Canvas":
                    items += len(w.find_all())
            images = len(self.root.tk.splitlist(self.root.tk.call("image", "names")))
            timers = len(self.root.tk.splitlist(self.root.tk.call("after", "info")))
            out = f"window: {n} widgets, {items} drawn items, {images} pictures, {timers} timers"
            try:
                import gamepad
                pt = gamepad.press_timer.stats()
                if pt:
                    out += f"; {pt}"
            except Exception:  # noqa
                pass
            return out
        except Exception:  # noqa - a nicety
            return ""

    def _slow(self, idle):
        """The window is busy for a few seconds: note where (only the window's thread)."""
        frame = sys._current_frames().get(self.tk_thread)
        if frame is None:
            return
        where = "".join(traceback.format_stack(frame, limit=14)).rstrip()
        log.warning("The window has been busy for %.1f s, in:\n%s", idle, where)
        flush()

    # ---- a tiny always-on profiler: where does the window's time go, and who uses the CPU? ----
    def _sample(self, counts):
        """One look at the window's thread: idle (waiting in Tk), or busy in which of our functions.
        Every look is also kept for a few seconds (`recent`), so a short freeze can be explained."""
        frame = sys._current_frames().get(self.tk_thread)
        if frame is None:
            return False
        ours, top = None, None
        inner = f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_code.co_name}"
        f = frame
        while f is not None:
            path = f.f_code.co_filename
            if _is_ours(f, path):
                if ours is None:
                    ours = f"{os.path.basename(path)}:{f.f_code.co_name}:{f.f_lineno}"
                top = f"{os.path.basename(path)}:{f.f_code.co_name}"
            f = f.f_back
        if inner.endswith(":mainloop"):           # Tk's own loop: drawing, or the window system
            what = "inside Tk (drawing, or waiting on the window system)"
        elif ours is not None:
            what = ours if inner.split(":")[0] == ours.split(":")[0] else f"{ours} → {inner}"
        else:
            what = inner
        self.recent.append((time.monotonic(), what))
        if ours is None:                             # in Tk's own loop: waiting for something to do
            return False
        counts[(top, ours)] = counts.get((top, ours), 0) + 1
        return True

    @staticmethod
    def _thread_cpu():
        """{thread name: CPU seconds} (Linux: /proc), plus the whole process and its children."""
        out = {}
        ticks = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
        for t in threading.enumerate():
            tid = getattr(t, "native_id", None)
            try:
                with open(f"/proc/self/task/{tid}/stat") as fh:
                    parts = fh.read().rsplit(")", 1)[1].split()
                out[t.name] = (int(parts[11]) + int(parts[12])) / ticks
            except (OSError, IndexError, ValueError, TypeError):
                continue
        tm = os.times()
        out["(whole app)"] = tm.user + tm.system
        out["(programs it started, e.g. rclone)"] = tm.children_user + tm.children_system
        return out

    _sys_before = None

    def _system(self) -> str:
        """The whole machine over the interval (Linux): CPU busy and waiting on disks, and the
        programs using most CPU (the window system, Steam, rclone...): a slow-down that isn't in
        this app shows up here."""
        try:
            with open("/proc/stat") as fh:
                f = [int(x) for x in fh.readline().split()[1:8]]
            procs = {}
            for d in os.listdir("/proc"):
                if not d.isdigit():
                    continue
                try:
                    with open(f"/proc/{d}/stat") as fh:
                        raw = fh.read()
                    name = raw[raw.index("(") + 1:raw.rindex(")")]
                    parts = raw[raw.rindex(")") + 2:].split()
                    procs[int(d)] = (name, int(parts[11]) + int(parts[12]))
                except (OSError, ValueError, IndexError):
                    continue
        except (OSError, ValueError):
            return ""
        before, self._sys_before = self._sys_before, (f, procs, time.monotonic())
        if before is None:
            return ""
        f0, p0, t0 = before
        d = [a - b for a, b in zip(f, f0)]
        total = sum(d) or 1
        busy = 100 * (total - d[3] - d[4]) / total
        iowait = 100 * d[4] / total
        ticks = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
        wall = max(time.monotonic() - t0, 0.5)
        use = []
        for pid, (name, t) in procs.items():
            if pid in p0 and p0[pid][0] == name:
                pct = (t - p0[pid][1]) / ticks / wall * 100
                if pct >= 2:
                    use.append((pct, name))
        use.sort(reverse=True)
        top = ", ".join(f"{n} {p:.0f}%" for p, n in use[:6])
        return f"system: CPU {busy:.0f}% busy, {iowait:.0f}% waiting on disks" + (f"; top: {top}" if top else "")

    def _health(self, cpu_before, wall):
        wall = max(wall, 0.5)
        cpu = self._thread_cpu()
        rss = ""
        try:
            with open("/proc/self/status") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        rss = line.split(":", 1)[1].strip()
        except OSError:
            pass
        busy = sorted(((cpu[k] - cpu_before.get(k, 0)) / wall * 100, k) for k in cpu)
        busy = [f"{k} {p:.0f}%" for p, k in reversed(busy) if p >= 3][:8]
        extra = ""
        try:
            extra = self.extra() if callable(getattr(self, "extra", None)) else ""
        except Exception:  # noqa - a nicety
            extra = ""
        counts = getattr(self, "tk_counts", "")
        system = self._system() if sys.platform.startswith("linux") else ""
        extra = "; ".join(x for x in (counts, extra, system) if x)
        log.info("Health: memory %s, %d threads; CPU over %.0f s: %s%s", rss or "?", threading.active_count(),
                 wall, ", ".join(busy) or "idle", f"; {extra}" if extra else "")
        flush()
        return cpu

    def gap(self, t0, t1, what="The window didn't respond"):
        """Note a short freeze (from the controller's polls or a slow press); the profiler thread
        writes what the window's thread was doing during it, once its looks are in."""
        self.gaps.append((t0, t1, what))

    def _explain_gaps(self):
        now = time.monotonic()
        while self.gaps and self.gaps[0][1] < now - 2 * SAMPLE_SECONDS:
            t0, t1, what = self.gaps.popleft()
            if now - self.last_gap < GAP_EVERY:
                self.gaps_skipped += 1
                continue
            seen = {}
            for t, w in list(self.recent):
                if t0 <= t <= t1:
                    seen[w] = seen.get(w, 0) + 1
            if not seen:
                continue
            self.last_gap = now
            parts = ", ".join(f"{n}× {w}" for w, n in sorted(seen.items(), key=lambda kv: -kv[1])[:5])
            more = f" ({self.gaps_skipped} more since the last note)" if self.gaps_skipped else ""
            self.gaps_skipped = 0
            log.info("%s for %.2f s; the window's thread was: %s%s", what, t1 - t0, parts, more)

    def _profile(self):
        counts, busy, total = {}, 0, 0
        last_report = last_health = time.monotonic()
        cpu_mark, cpu_at = self._thread_cpu(), time.monotonic()
        while self.running:
            time.sleep(SAMPLE_SECONDS)
            total += 1
            if self._sample(counts):
                busy += 1
            if self.gaps:
                self._explain_gaps()
            now = time.monotonic()
            if now - last_report >= REPORT_SECONDS:
                if total and busy / total >= 0.25:
                    top = sorted(counts.items(), key=lambda kv: -kv[1])[:6]
                    lines = "\n".join(f"    {n * 100 // total:3d}%  {ours}   (from {top_})"
                                       for (top_, ours), n in top)
                    log.warning("The window was busy %d%% of the last %d s. Most of it in:\n%s",
                                busy * 100 // total, REPORT_SECONDS, lines)
                    cpu = self._thread_cpu()                     # and who else used the CPU meanwhile
                    self._health(cpu_mark, now - cpu_at)
                    cpu_mark, cpu_at = cpu, now
                    flush()
                counts, busy, total, last_report = {}, 0, 0, now
            if now - last_health >= HEALTH_SECONDS and now - cpu_at >= 1:
                cpu_mark = self._health(cpu_mark, now - cpu_at)
                cpu_at, last_health = now, now

    def _watch(self):
        threading.Thread(target=self._profile, name="profiler", daemon=True).start()
        while self.running:
            time.sleep(0.5)
            idle = time.monotonic() - self.beat
            now = time.monotonic()
            if idle >= SLOW_SECONDS and not self.slow_logged and self.frozen_since is None \
                    and now - self.last_slow >= SLOW_EVERY:
                self.slow_logged, self.last_slow = True, now
                self._slow(idle)
            elif idle < SLOW_SECONDS:
                self.slow_logged = False
            if idle >= self.seconds and self.frozen_since is None:
                self.frozen_since = self.beat
                log.warning("The window hasn't responded for %d s. What every thread is doing:", idle)
                for h in log.handlers:
                    h.flush()
                if _file:
                    try:
                        with open(_file, "a", encoding="utf-8") as f:
                            faulthandler.dump_traceback(file=f, all_threads=True)
                    except OSError:
                        pass
            elif idle < self.seconds and self.frozen_since is not None:
                log.warning("The window responds again (it was stuck for about %d s).",
                            time.monotonic() - self.frozen_since)
                self.frozen_since = None
