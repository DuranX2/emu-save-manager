"""BIOS Vault: Switch (Ryujinx / Ryubing).
- prod.keys / title.keys are identified by NAME ONLY and never opened: the marker text inside the
  stand-in file below must never appear in any label, log line or report.
- Keys are added and installed only when the user turned on "Include Switch keys" (off by default).
- Firmware (.nca files) is kept as the folder it came in, or the zip, whole; both may be bigger than
  the 64 MB other files are limited to.
- Install: EmuDeck's Emulation/bios/ryujinx/keys and firmware/<name>/ (only where Ryujinx is set up);
  Ryujinx's own system/ gets the keys. RetroArch gets none of it.
- The Vault window lists Ryujinx with "keys / firmware" and a note on what is missing.
The files here are stand-ins: no real keys or firmware."""
import io, json, os, shutil, sys, zipfile
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/switchvault"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
HOME = T / "home"
os.environ["HOME"] = str(HOME); os.environ["XDG_CONFIG_HOME"] = str(HOME / ".config")
sys.path.insert(0, ROOT)
import biosdb, biosvault, biostargets

checks = 0
SECRET = "STAND_IN_KEY_CONTENT_0123456789abcdef"


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


def set_keys(on):
    p = HOME / ".emu_save_manager/config.json"; p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"bios_vault": {"switch_keys": on}}))


logs = []
log = logs.append

# 1. identification
i = biosdb.identify(f"master_key_00 = {SECRET}\n".encode(), "prod.keys")
ok(i.system == biosdb.SWITCH and i.status == "identified" and i.names == ("prod.keys",), i)
ok(SECRET not in i.label and "keys" in (i.extra or {}), i)
ok(biosdb.identify(b"x" * 100, "title.keys").names == ("title.keys",), "")
ok(biosdb.identify(b"x" * (2 * 1024 * 1024), "prod.keys").system != biosdb.SWITCH, "a 2 MB 'prod.keys' isn't one")
ok(biosdb.identify(os.urandom(500), "0a1b2c3d.nca").status == "in-set", "")
print("1. keys identified by name (never parsed); .nca files kept with their folder: ok")

# sources: a firmware folder (one file past 64 MB), a firmware zip, the keys
src = T / "dumps"
fw = src / "Firmware 19.0.1"; fw.mkdir(parents=True)
for n in range(4):
    (fw / f"{n:032x}.nca").write_bytes(os.urandom(2000))
(fw / f"{9:032x}.nca").write_bytes(b"\0" * (66 * 1024 * 1024))
zbuf = io.BytesIO()
with zipfile.ZipFile(zbuf, "w") as z:
    for n in range(5):
        z.writestr(f"{n + 20:032x}.nca", os.urandom(1000))
(src / "Firmware 18.1.0.zip").write_bytes(zbuf.getvalue())
(src / "keys").mkdir()
(src / "keys/prod.keys").write_text(f"master_key_00 = {SECRET}\n")
(src / "keys/title.keys").write_text(f"0100 = {SECRET}\n")
vault = T / "vault"; vault.mkdir()

# 2. keys off (the default): firmware added, keys skipped
set_keys(False)
c = biosvault.add(vault, [str(fw), str(src / "Firmware 18.1.0.zip"), str(src / "keys")], log=log)
rels = sorted(e.rel for e in biosvault.scan(vault))
ok(sum(r.startswith("Nintendo - Switch/Firmware 19.0.1/") for r in rels) == 5, rels)
ok("Nintendo - Switch/Firmware 18.1.0.zip" in rels, rels)
ok(not any(r.endswith(".keys") for r in rels) and c["skipped"] == 2, (rels, c))
ok(any("Include Switch keys" in m for m in logs), logs)
print("2. keys off: firmware folder (incl. a 66 MB file) and zip added; keys skipped: ok")

# 3. keys on: added under Nintendo - Switch/
set_keys(True)
biosvault.add(vault, [str(src / "keys")], log=log)
entries = biosvault.scan(vault)
ok({"Nintendo - Switch/prod.keys", "Nintendo - Switch/title.keys"} <= {e.rel for e in entries}, [e.rel for e in entries])
zipe = next(e for e in entries if e.rel.endswith(".zip"))
ok(zipe.ident.status == "identified" and "5 files" in zipe.ident.label, zipe.ident)
ok(set(biostargets.switch_firmware(entries)) == {"Firmware 19.0.1", "Firmware 18.1.0.zip"}, "")
print("3. keys on: prod.keys and title.keys added: ok")

# 4. EmuDeck's bios folder (Ryujinx set up) and Ryujinx's own folder
bios = HOME / "Emulation/bios"; (bios / "ryujinx/keys").mkdir(parents=True)
rj = HOME / ".config/Ryujinx"; (rj / "system").mkdir(parents=True)
ed = biostargets.Target("emudeck", bios, "test")
dests = sorted(str(d.relative_to(bios)) for _e, d in biostargets.plan(ed, entries))
ok("ryujinx/keys/prod.keys" in dests and "ryujinx/keys/title.keys" in dests, dests)
ok("ryujinx/firmware/Firmware 18.1.0.zip" in dests and
   sum(d.startswith("ryujinx/firmware/Firmware 19.0.1/") for d in dests) == 5, dests)
ok(not any(d.startswith(("prod", "title")) or d.endswith(".nca") and "/" not in d for d in dests), dests)
biostargets.install(ed, entries, log=log)
ok((bios / "ryujinx/keys/prod.keys").read_text().endswith(f"{SECRET}\n"), "copied byte for byte")
ok((bios / "ryujinx/firmware/Firmware 19.0.1").is_dir(), "")
ts = [t for t in biostargets.find_targets() if t.kind == "ryujinx"]
ok(len(ts) == 1 and ts[0].folder == rj and ts[0].extra == {"keys": False, "firmware": 0}, ts)
ok([str(d.relative_to(rj)) for _e, d in biostargets.plan(ts[0], entries)] == ["system/prod.keys", "system/title.keys"], "")
biostargets.install(ts[0], entries, log=log)
ts = [t for t in biostargets.find_targets() if t.kind == "ryujinx"]
ok(ts[0].extra["keys"] is True, ts[0].extra)
notes = biostargets.coverage(ts[0], entries)
ok(any("No firmware installed" in n and "Firmware 19.0.1" in n for n in notes), notes)
reg = rj / "bis/system/Contents/registered/abc.nca"; reg.mkdir(parents=True)
ts = [t for t in biostargets.find_targets() if t.kind == "ryujinx"]
ok(ts[0].extra["firmware"] == 1 and not biostargets.coverage(ts[0], entries), biostargets.coverage(ts[0], entries))
# without Ryujinx set up in EmuDeck: nothing goes to Emulation/bios for Switch
bios2 = T / "other/Emulation/bios"; bios2.mkdir(parents=True)
ok(not any(e.ident.system == biosdb.SWITCH for e, _d in biostargets.plan(biostargets.Target("emudeck", bios2, "t"), entries)), "")
# RetroArch gets none of it
ra = biostargets.Target("retroarch", T / "ra/system", "t")
ok(not any(e.ident.system == biosdb.SWITCH for e, _d in biostargets.plan(ra, entries)), "")
print("4. installed to Emulation/bios/ryujinx/{keys,firmware} and Ryujinx's system folder; not RetroArch: ok")

# 5. keys turned off again: nothing more is installed, Ryujinx's note says how to turn it on
set_keys(False)
dests = [str(d.relative_to(bios)) for _e, d in biostargets.plan(ed, entries)]
ok(not any(d.endswith(".keys") for d in dests), dests)
shutil.rmtree(rj / "system"); (rj / "system").mkdir()
ts = [t for t in biostargets.find_targets() if t.kind == "ryujinx"]
ok(biostargets.plan(ts[0], entries) == [], "")
ok(any("Include Switch keys" in n for n in biostargets.coverage(ts[0], entries)), "")
print("5. keys off: not installed; the note says how to turn it on: ok")

# 6. the key contents never appear in labels, logs, the cache or the install manifest
blob = "\n".join(map(str, logs)) + "".join(e.ident.label for e in biosvault.scan(vault))
for f in (HOME / ".emu_save_manager").rglob("*"):
    if f.is_file() and f.suffix in (".json", ".txt", ".log"):
        blob += f.read_text(errors="replace")
ok(SECRET not in blob, "key contents leaked")
print("6. key contents never in labels, logs, cache or manifest: ok")

# 7. the window: the setting, and Ryujinx's row
import time, tkinter as tk, ui_biosvault
reg.mkdir(parents=True, exist_ok=True)


class App(tk.Tk):
    cfg = {"bios_vault": {"folder": str(vault)}, "cloud": {}}

    def resolve(self, emu):
        return {}

    def save_cfg(self):
        (HOME / ".emu_save_manager/config.json").write_text(json.dumps(self.cfg))


app = App(); app.withdraw()
w = ui_biosvault.BiosVaultDialog(app)
ok(w.v_keys.get() is False, "off by default")
w.v_keys.set(True); w._save_opts()
ok(biosvault.switch_keys_on() is True, "saved")
rows, end = [], time.time() + 60
while time.time() < end:
    app.update(); time.sleep(0.05)
    rows = [(w.ttree.item(i, "text"), w.ttree.item(i, "values")) for i in w.ttree.get_children()]
    if any(t_ == "Ryujinx" for t_, _v in rows):
        break
ok(any(t_ == "Ryujinx" and v and v[0] == "no keys · firmware ✔" for t_, v in rows), rows)
w.destroy(); app.destroy()
print("7. the Vault window: the setting (off by default) and Ryujinx's row: ok")
print(f"all {checks} checks passed")
