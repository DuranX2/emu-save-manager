"""pcports.py - saves of the PC ports that the Port Launcher starts (no GUI).

The launcher writes ~/.pc_ports/saves.json: for each game the folder its saves are under (also when the game
was moved to another drive), which files in it are saves, and the folder its program runs from:

    {"version": 1, "games": [{"title": "Black", "root": "C:\\Games\\Black\\savedata",
                              "files": ["Partition1/UDATA/*"], "folder": "C:\\Games\\Black"}]}

Those become one "PC Ports" entry with a row per game.  Only the listed files are ever read, copied or
synced: the same folders also hold caches and disk images of several gigabytes.  In "files", * also
matches folders below ("E/UDATA/*" is everything under E/UDATA).  Nothing here changes any file.
"""

import fnmatch
import json
import os
import re
from pathlib import Path

NAME = "PC Ports"
NOT_SAVES = ("$c", "$u")                 # downloaded content and title updates on an Xbox hard disk
# One Xbox save (UDATA/<title id>/<save>/) or PlayStation 3 save (savedata/<save>/): several files that
# are only valid together, so a sync copies the folder as a whole.
_SAVE_FOLDER = re.compile(r"(?:^|.*/)(?:(?:udata|userdata)/[0-9a-f]{8}|savedata)/[^/]+(?=/)", re.I)


def list_file() -> Path:
    return Path(os.environ.get("PC_PORTS_SAVES") or Path.home() / ".pc_ports" / "saves.json")


def games() -> list:
    """[{'label', 'root', 'files', 'folder'}], [] without the launcher (or with an unreadable list)."""
    try:
        data = json.loads(list_file().read_text(encoding="utf-8-sig"))
        entries = data["games"] if data.get("version") == 1 else []
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    out, seen = [], set()
    for g in entries if isinstance(entries, list) else []:
        try:
            label, root = label_of(g["title"]), str(g["root"])
            files = [f.replace("\\", "/") for f in g["files"] if f.strip()]
            folder = str(g.get("folder") or "")
        except (KeyError, TypeError, AttributeError):
            continue
        if label and files and os.path.isabs(root) and label.lower() not in seen:
            seen.add(label.lower())
            out.append({"label": label, "root": root, "files": files, "folder": folder})
    return out


def label_of(title: str) -> str:
    """The game's title as a folder name: 'Ghost Recon 2: Summit Strike' -> 'Ghost Recon 2 - Summit Strike'."""
    return re.sub(r'[<>"/\\|?*\x00-\x1f]', "_", re.sub(r"\s*:\s*", " - ", title)).strip(" .-")


def add_profile(profiles: dict) -> dict:
    """Adds (or brings up to date) the PC Ports entry, when the launcher has listed any games."""
    found = games()
    if found:
        profiles[NAME] = {
            "notes": "The PC ports in the Port Launcher, which says where each game keeps its saves. New and "
                     "moved games are followed once the launcher has been open. Close the game before restoring.",
            "locations": [{"label": g["label"], "candidates": [g["root"]], "patterns": ["*"], "recursive": True,
                           "exclude_dirs": list(NOT_SAVES), "include": g["files"]} for g in found]}
    return profiles


def subpath(label: str) -> str:
    """The cloud folder of one game."""
    return "pc-ports/" + "".join(c if c.isalnum() or c in "-_" else "_" for c in label.lower())


def running() -> list:
    """The games that are running right now: a program in the game's folder is."""
    folders = [(g["label"], os.path.normcase(os.path.normpath(g["folder"])).rstrip("\\/") + os.sep)
               for g in games() if g["folder"]]
    if not folders:
        return []
    paths = [os.path.normcase(p) for p in _program_paths()]
    return sorted({label for label, folder in folders if any(p.startswith(folder) for p in paths)})


def _program_paths() -> list:
    if os.name != "nt":
        out = []
        for d in Path("/proc").glob("[0-9]*"):
            try:
                out.append(os.readlink(d / "exe"))
            except OSError:
                pass
        return out
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                             ctypes.POINTER(wintypes.DWORD))
    enum = k.K32EnumProcesses
    enum.argtypes = (ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    size, used = 4096, wintypes.DWORD()
    while True:
        pids = (wintypes.DWORD * size)()
        if not enum(pids, ctypes.sizeof(pids), ctypes.byref(used)):
            return []
        if used.value < ctypes.sizeof(pids):
            break
        size *= 2
    out = []
    for pid in pids[:used.value // ctypes.sizeof(wintypes.DWORD)]:
        h = k.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        buf, n = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            out.append(buf.value)
        k.CloseHandle(h)
    return out


# ---- which files are saves -----------------------------------------------------------------
def included(rel: str, include) -> bool:
    """Is this file (posix path under the folder) one of the listed saves?  No list: every file is."""
    return not include or any(fnmatch.fnmatchcase(rel.lower(), p.lower()) for p in include)


def may_hold(folder: str, include) -> bool:
    """Can a folder (posix path, '.' for the top) hold listed files?  Saves walking through the others."""
    if not include or folder in ("", "."):
        return True
    here = folder.lower() + "/"
    for p in include:
        fixed = re.split(r"[*?\[]", p.lower(), maxsplit=1)[0]
        if fixed.startswith(here) or here.startswith(fixed):
            return True
    return False


def save_folder(rel: str) -> str:
    """The save folder a file belongs to, '' if it is not in one."""
    m = _SAVE_FOLDER.match(rel)
    return m.group(0) if m else ""


def save_name(folder: Path) -> str:
    """What the player called an Xbox save (SaveMeta.xbx), '' if unknown."""
    try:
        raw = (folder / "SaveMeta.xbx").read_bytes()[:4096]
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-le", "ignore")
    except OSError:
        return ""
    m = re.search(r"^Name=([^\r\n\0]*)", text, re.M)
    return m.group(1).strip() if m else ""
