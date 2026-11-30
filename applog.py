"""
applog.py - a log file for the apps, and a watchdog that records what was going on when a window
stops responding.

  setup(folder, name)        logging to <folder>/logs/<name>.log (1 MB, 3 old copies kept)
  catch_crashes(name)        write any error that would end the program (or a Tk callback, or a
                             thread) to the log, and hard crashes (segfaults) to <name>-crash.log
  Watchdog(root).start()     if the Tk window hasn't handled events for FREEZE_SECONDS, write
                             every thread's stack to the log once (and how long it lasted when it
                             recovers), so a freeze can be found from the log afterwards

Never logs credentials: callers log what happened, not command lines with passwords.
"""

import faulthandler
import logging
import sys
import traceback
import logging.handlers
import threading
import time
from pathlib import Path

FREEZE_SECONDS = 10
SLOW_SECONDS = 2.5        # a shorter stall: log where the window was busy (at most every SLOW_EVERY)
SLOW_EVERY = 20
log = logging.getLogger("esm")
_file = None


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
    return path


def log_path():
    return _file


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

    def start(self):
        self.running = True
        self._tick()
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
        if self.running:
            try:
                self._after = self.root.after(1000, self._tick)
            except Exception:  # noqa
                self.running = False

    def _slow(self, idle):
        """The window is busy for a few seconds: note where (only the window's thread)."""
        frame = sys._current_frames().get(self.tk_thread)
        if frame is None:
            return
        where = "".join(traceback.format_stack(frame, limit=14)).rstrip()
        log.warning("The window has been busy for %.1f s, in:\n%s", idle, where)
        flush()

    def _watch(self):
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
