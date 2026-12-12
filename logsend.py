"""
logsend.py - put both apps' logs in the cloud, so they can be read on another machine (no need to
switch the Steam Deck to Desktop Mode to fetch them).

  bundle(dest)            a zip of every log of both apps plus system.txt (versions, screen, memory,
                          how the last runs ended); credentials are blanked out of every line
  send(cfg, log)          bundle, then copy it with Cloud Sync's rclone and remote to
                          <cloud>/Emulator Save Manager logs/<this machine>/  as  <stamp>.zip  and the
                          plain files in  latest/  (readable straight from the PC's OneDrive folder)
  needs_auto_send()       True after a crash, an error or a run that didn't close normally since the
                          last send; send_soon(root, cfg) sends in the background when it is

Only the apps' own logs go up: no saves, no settings files, no rclone config.
"""

import json
import os
import platform
import re
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

HOME = Path.home()
LOG_DIRS = (HOME / ".emu_save_manager" / "logs", HOME / ".emu_rom_library" / "logs",
            HOME / ".emu_save_manager" / "updates")
STATE_FILE = HOME / ".emu_save_manager" / "logsend.json"
LOCAL_DIR = HOME / ".emu_save_manager" / "log_bundles"
CLOUD_FOLDER = "Emulator Save Manager logs"
KEEP_LOCAL = 5
MAX_BYTES = 24_000_000          # a bundle's logs at most (newest first)
LATEST = "latest"

_SECRET_WORDS = r"(?:pass(?:word)?|sspassword|devpassword|token|access_token|refresh_token|secret|client_secret|" \
                r"api[_-]?key|apikey|auth(?:orization)?|cookie|session[_-]?id|ssid)"
_SECRETS = [
    re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)(\bBasic\s+)[A-Za-z0-9+/=]{8,}"),
    # key = value / key: value / "key": "value" (escaped quotes too) / ?key=value&
    re.compile(r'(?i)(\\?["\']?\b' + _SECRET_WORDS + r'\b\\?["\']?\s*[:=]\s*)'
               r'("(?:\\.|[^"\\])*"|\'[^\']*\'|[^\s,&;}\]]+)'),
    # Switch / Wii U style key lines: name = 32+ hex digits
    re.compile(r"(?i)(\b[a-z0-9_]{3,40}\s*=\s*)[0-9a-f]{32,}"),
]


def scrub(text: str) -> str:
    """Blank out anything that looks like a password, token or key."""
    for rx in _SECRETS:
        text = rx.sub(lambda m: m.group(1) + "[removed]", text)
    return text


def log_files():
    """Every log of both apps, newest first."""
    out = []
    for d in LOG_DIRS:
        try:
            for p in d.iterdir():
                n = p.name.lower()
                if p.is_file() and (n.endswith(".log") or re.search(r"\.log\.\d+$", n) or n.endswith(".run.json")):
                    out.append(p)
        except OSError:
            continue
    out.sort(key=lambda p: _mtime(p), reverse=True)
    return out


def _mtime(p) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _is_current(p: Path) -> bool:
    """Today's log, not a rotated (.log.1) or old (.old.log) copy: those are in the zip only."""
    n = p.name.lower()
    return not (re.search(r"\.log\.\d+$", n) or n.endswith(".old.log"))


def _arcname(p: Path) -> str:
    parent = p.parent.name
    app = {"logs": p.parent.parent.name.lstrip(".")}.get(parent, parent)
    return f"{app}/{p.name}"            # emu_save_manager/save_manager.log, emu_rom_library/library.log


def machine_label() -> str:
    try:
        import romlibrary
        cfg = romlibrary.load_config()
        return (cfg.get("machine_label") or romlibrary.default_machine_label()).strip() or "machine"
    except Exception:  # noqa
        return platform.node() or "machine"


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in " -_." else "_" for c in name).strip() or "machine"


def system_info() -> str:
    lines = [f"Sent: {time.strftime('%Y-%m-%d %H:%M:%S %z')}", f"Machine: {machine_label()}"]
    try:
        import updater
        lines.append(f"App version: {updater.current_version() or '(dev)'}")
    except Exception:  # noqa
        pass
    lines += [f"System: {platform.platform()}", f"Python: {sys.version.split()[0]}",
              f"Frozen: {bool(getattr(sys, 'frozen', False))}"]
    for k in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "SteamGamepadUI", "GAMESCOPE_WAYLAND_DISPLAY",
              "DISPLAY", "WAYLAND_DISPLAY"):
        if os.environ.get(k):
            lines.append(f"{k}: {os.environ[k]}")
    try:
        with open("/proc/meminfo") as fh:
            mem = {l.split(":")[0]: l.split(":")[1].strip() for l in fh if ":" in l}
        lines.append(f"Memory: total {mem.get('MemTotal', '?')}, available {mem.get('MemAvailable', '?')}, "
                     f"swap free {mem.get('SwapFree', '?')}")
    except OSError:
        pass
    try:
        lines.append(f"Load: {' '.join(f'{x:.2f}' for x in os.getloadavg())}")
    except (OSError, AttributeError):
        pass
    for p in log_files():
        if p.name.endswith(".run.json"):
            try:
                r = json.loads(p.read_text(encoding="utf-8"))
                lines.append(f"Last run of {p.name[:-9]}: {r.get('state')} (started {r.get('started')}, "
                             f"ended {r.get('ended', '-')}, pid {r.get('pid')})")
            except (OSError, ValueError):
                pass
    try:
        import cloudsync as cs
        import emu_save_manager as esm
        c = esm.load_config().get("cloud", {})
        if c.get("remote"):
            lines.append(f"Cloud remote: {c.get('remote')} "
                         f"({cs.remote_type(c.get('config', ''), c.get('remote', '')) or 'type unknown'})")
    except Exception:  # noqa
        pass
    return "\n".join(lines) + "\n"


def bundle(dest_dir=LOCAL_DIR, note: str = ""):
    """(zip path, folder of the plain scrubbed files).  The folder is a temporary one: the caller
    removes it."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    plain = Path(tempfile.mkdtemp(prefix="esm_logs_"))
    zpath = dest_dir / f"logs-{stamp}.zip"
    info = system_info() + (f"\nNote: {note}\n" if note else "")
    (plain / "system.txt").write_text(info, encoding="utf-8")
    total = 0
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("system.txt", info)
        for p in log_files():
            try:
                data = p.read_bytes()
            except OSError:
                continue
            if total + len(data) > MAX_BYTES:
                continue
            total += len(data)
            text = scrub(data.decode("utf-8", "replace"))
            arc = _arcname(p)
            z.writestr(arc, text)
            if _is_current(p):
                out = plain / arc
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8")
    old = sorted(dest_dir.glob("logs-*.zip"), key=_mtime, reverse=True)[KEEP_LOCAL:]
    for o in old:                       # only bundles this module made
        try:
            o.unlink()
        except OSError:
            pass
    return zpath, plain


def cloud_path(cfg: dict) -> str:
    """'<remote>:Emulator Save Manager logs/<machine>' (inside the account folder for EmuDeck Cloud)."""
    import cloudsync as cs
    import biosvault
    c = cfg.get("cloud", {})
    top = biosvault.remote_vault_path(c.get("remote", ""), c.get("base") or cs.DEFAULT_BASE, CLOUD_FOLDER)
    return f"{top}/{_safe(machine_label())}"


def where_text(cfg: dict) -> str:
    """Where the logs show up, in words: on OneDrive that's also the PC's OneDrive folder."""
    return f"{CLOUD_FOLDER}/{_safe(machine_label())} in your cloud storage ({cfg.get('cloud', {}).get('remote', '?')})"


def send(cfg: dict = None, log=None, note: str = "", runner=None) -> tuple:
    """(ok, message).  Never raises."""
    log = log or (lambda *_: None)
    try:
        import cloudsync as cs
        if cfg is None:
            import emu_save_manager as esm
            cfg = esm.load_config()
        c = cfg.get("cloud", {})
        if not c.get("remote") and runner is None:
            return False, "Cloud Sync isn't set up on this machine, so the logs can't be sent. " \
                          f"They are in {LOG_DIRS[0]} and {LOG_DIRS[1]}."
        if runner is None:
            exe = cs.usable_rclone(c.get("rclone", ""), log, conf=c.get("config", ""), remote=c.get("remote", ""),
                                   allow_download=False)
            if not exe or not Path(exe).is_file():
                return False, "rclone isn't available, so the logs can't be sent."
            runner = cs.RcloneRunner(exe, c.get("config", ""), lambda *_: None)
        t0 = time.monotonic()
        zpath, plain = bundle(note=note)
        dest = cloud_path(cfg)
        t1 = time.monotonic()
        try:
            code, out = runner.capture(["copyto", str(zpath), f"{dest}/{zpath.name}"], timeout=300)
            t2 = time.monotonic()
            if code != 0:
                return False, "Sending the logs failed: " + (out.strip().splitlines() or ["rclone error"])[-1]
            code, out = runner.capture(["copy", str(plain), f"{dest}/{LATEST}", "--transfers", "8",
                                        "--checkers", "8"], timeout=300)
            t3 = time.monotonic()
            if code != 0:
                return False, "The zip was sent, but the plain copy failed: " + \
                       (out.strip().splitlines() or ["rclone error"])[-1]
        finally:
            _rmtree(plain)
        _save_state({"sent": time.time(), "marks": _marks()})
        try:
            import applog
            applog.log.info("Logs sent to %s (%s): bundle %.1f s, zip %.1f s, plain copies %.1f s",
                            dest, zpath.name, t1 - t0, t2 - t1, t3 - t2)
        except Exception:  # noqa
            pass
        return True, f"Logs sent: {where_text(cfg)} — {zpath.name}, plain copies in {LATEST}/."
    except Exception as ex:  # noqa - sending logs must never break the app
        return False, f"Sending the logs failed: {ex}"


def _rmtree(path):
    import shutil
    shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------------------
# Sending on its own after a crash
# ---------------------------------------------------------------------------
_ERR = re.compile(r" (ERROR|CRITICAL) |didn't close normally|hasn't responded for|Fatal Python error")


def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state):
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass


def _marks() -> dict:
    """Size of each current log, so the next check reads only what's new."""
    out = {}
    for p in log_files():
        if p.suffix == ".log":
            try:
                out[str(p)] = p.stat().st_size
            except OSError:
                pass
    return out


def needs_auto_send() -> str:
    """Why the logs should go up now ('' if they needn't): a crash log, an error, a freeze or a
    run that didn't close normally written since the last send."""
    state = _load_state()
    if "marks" not in state:          # first time: what's in the logs already is old news
        _save_state({"marks": _marks()})
        return ""
    marks = state["marks"]
    for p in log_files():
        if p.suffix != ".log":
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        start = marks.get(str(p), 0)
        if size < start:               # the log was rotated: read it all
            start = 0
        if size == start:
            continue
        if p.name.endswith("-crash.log"):
            return f"{p.name} has a new crash report"
        try:
            with open(p, "rb") as f:
                f.seek(start)
                new = f.read(4_000_000).decode("utf-8", "replace")
        except OSError:
            continue
        m = _ERR.search(new)
        if m:
            line = new[new.rfind("\n", 0, m.start()) + 1:].split("\n", 1)[0]
            return f"{p.name}: {line[:160]}"
    return ""


def auto_enabled(cfg: dict) -> bool:
    return bool(cfg.get("logs", {}).get("auto_send", True)) and bool(cfg.get("cloud", {}).get("remote"))


_sending = threading.Lock()


def send_soon(root=None, cfg: dict = None, delay_ms=8000, on_done=None):
    """After a crash or error since the last send, send the logs in the background (once)."""
    result = []

    def start():
        threading.Thread(target=work, name="logsend", daemon=True).start()
        if on_done and root is not None:
            _report(root, result, on_done, time.monotonic() + 900)

    def work():
        if not _sending.acquire(blocking=False):
            return
        try:
            c = cfg
            if c is None:
                import emu_save_manager as esm
                c = esm.load_config()
            if not auto_enabled(c):
                return
            why = needs_auto_send()
            if not why:
                return
            ok, msg = send(c, note=f"sent by itself: {why}")
            try:
                import applog
                (applog.log.info if ok else applog.log.warning)("Automatic log send: %s", msg)
            except Exception:  # noqa
                pass
            if on_done and root is not None:
                result.append((ok, msg))
        finally:
            _sending.release()
    if root is not None:
        try:
            root.after(delay_ms, start)
            return
        except Exception:  # noqa
            pass
    start()


def send_in_background(root, cfg=None, on_done=None, note=""):
    """For the menu entry: send now (whatever the logs say), report on the window thread."""
    result = []
    if _sending.locked() and hasattr(root, "set_status"):
        try:
            root.set_status("Already sending the logs (started by itself); this one follows…")
        except Exception:  # noqa
            pass

    def work():
        with _sending:
            result.append(send(cfg, note=note or "sent from the menu"))
    threading.Thread(target=work, name="logsend", daemon=True).start()
    _report(root, result, on_done, time.monotonic() + 900)


def _report(root, result, on_done, give_up):
    """Hand the result to on_done on the window's thread (Tk mustn't be called from the sender)."""
    def check():
        if result:
            on_done(*result[0])
        elif time.monotonic() < give_up:
            try:
                root.after(200, check)
            except Exception:  # noqa - the window has closed
                pass
    try:
        root.after(200, check)
    except Exception:  # noqa
        pass
