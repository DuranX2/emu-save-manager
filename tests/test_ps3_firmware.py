"""BIOS Vault: the PS3 system software (PS3UPDAT.PUP) for RPCS3.
Identified by its header the way RPCS3 checks it (magic, file table, expected size, version text in
entry 0x100); allowed in the vault although it is ~200 MB (the vault otherwise skips files over 64 MB);
filed under Sony - PlayStation 3; the newest version is copied into EmuDeck's BIOS folder; RPCS3 is
listed with the firmware it has installed (dev_flash/vsh/etc/version.txt) and a note when the vault's
is newer or none is installed. Nothing is ever copied into RPCS3's own folder.
The PUP here is made up: the real layout, no Sony content."""
import os, shutil, struct, sys
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = Path("/tmp/ps3fw"); shutil.rmtree(T, ignore_errors=True); (T / "home").mkdir(parents=True)
os.environ["HOME"] = str(T / "home"); os.environ["XDG_CONFIG_HOME"] = str(T / "home/.config")
sys.path.insert(0, ROOT)
import biosdb, biosvault, biostargets

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


def pup(version: str, pad: int = 4096, extra=b"") -> bytes:
    """SCEUF header + 2 file entries (0x100 version.txt, 0x200 a package) + 2 hash entries + data."""
    count = 2
    head_len = 0x30 + count * 32 + count * 32
    ver = (version + "\n").encode()
    blob = os.urandom(pad) + extra
    off_v, off_b = head_len, head_len + len(ver)
    data_len = len(ver) + len(blob)
    h = b"SCEUF\x00\x00\x00" + struct.pack(">5Q", 1, 0x10000, count, head_len, data_len)
    h += struct.pack(">3Q8x", 0x100, off_v, len(ver)) + struct.pack(">3Q8x", 0x200, off_b, len(blob))
    h += b"\x00" * (count * 32)
    return h + ver + blob


# 1. identification
i = biosdb.identify(pup("4.93"), "PS3UPDAT.PUP")
ok(i.system == biosdb.PS3 and i.status == "identified" and "4.93" in i.label, i)
ok(i.names == ("PS3UPDAT.PUP",) and i.extra["version"] == "4.93", i)
ok(biosdb.identify(pup("4.92"), "anything.bin").extra["version"] == "4.92", "found by contents, not by name")
cut = pup("4.93", 20000)[:9000]
i = biosdb.identify(cut, "PS3UPDAT.PUP")
ok(i.status == "damaged" and "truncated" in i.label, i)
ok(biosdb.identify(b"SCEUF\x00\x00\x00" + b"\x00" * 64, "x.pup").status == "damaged", "empty file table")
ok(biosdb.identify(b"not a pup" * 100, "PS3UPDAT.PUP").system != biosdb.PS3, "named like it, isn't one")
ok(biosdb.version_key("4.93") > biosdb.version_key("4.91") > biosdb.version_key(""), "")
print("1. PS3UPDAT.PUP identified by its header (version, truncated, damaged): ok")

# 2. adding to the vault: bigger than 64 MB is fine for a PUP; it goes under Sony - PlayStation 3
src = T / "downloads"; src.mkdir()
big = pup("4.93", 70 * 1024 * 1024)                      # past the vault's 64 MB limit
(src / "PS3UPDAT.PUP").write_bytes(big)
(src / "old").mkdir(); (src / "old/PS3UPDAT.PUP").write_bytes(pup("4.91"))
(src / "movie.mkv").write_bytes(b"\x00" * (65 * 1024 * 1024))   # other big files still skipped
vault = T / "vault"; vault.mkdir()
biosvault.add(vault, [str(src)], log=lambda m: None)
entries = biosvault.scan(vault)
pups = [e for e in entries if e.ident.system == biosdb.PS3]
ok(len(pups) == 2 and all(e.rel.startswith("Sony - PlayStation 3/") for e in pups), [e.rel for e in entries])
ok(not any("movie" in e.rel for e in entries), [e.rel for e in entries])
ok(biostargets.newest_pup(entries).ident.extra["version"] == "4.93", "")
print("2. added to the vault (70 MB allowed for a PUP), filed under Sony - PlayStation 3: ok")

# 3. EmuDeck's BIOS folder gets the newest one as PS3UPDAT.PUP
bios = T / "home/Emulation/bios"; bios.mkdir(parents=True)
t = biostargets.Target("emudeck", bios, "test")
dests = {str(d.relative_to(bios)): e for e, d in biostargets.plan(t, entries)}
ok("PS3UPDAT.PUP" in dests and dests["PS3UPDAT.PUP"].ident.extra["version"] == "4.93", list(dests))
r = biostargets.install(t, entries, log=lambda m: None)
ok((bios / "PS3UPDAT.PUP").read_bytes() == big, r)
ok(biostargets.status_of(t, entries)["present"] >= 1, "")
print("3. the newest copied to EmuDeck's BIOS folder: ok")

# 4. RPCS3: found, its firmware version read, notes; nothing copied into it
rp = T / "home/.config/rpcs3"; (rp / "GuiConfigs").mkdir(parents=True)
ts = [x for x in biostargets.find_targets() if x.kind == "rpcs3"]
ok(len(ts) == 1 and ts[0].folder == rp and ts[0].extra["firmware"] == "", ts)
ok(biostargets.plan(ts[0], entries) == [], "nothing copied into RPCS3")
notes = biostargets.coverage(ts[0], entries)
ok(any("No firmware installed yet; the vault has 4.93" in n and "Install Firmware" in n for n in notes), notes)
vt = rp / "dev_flash/vsh/etc/version.txt"; vt.parent.mkdir(parents=True)
vt.write_text("release:04.9100:\nbuild:12345,67890:\n")
ts = [x for x in biostargets.find_targets() if x.kind == "rpcs3"]
ok(ts[0].extra["firmware"] == "4.91", ts[0].extra)
ok(any("4.91 installed; the vault has a newer one, 4.93" in n for n in biostargets.coverage(ts[0], entries)), "")
vt.write_text("release:04.9300:\nbuild:1,2:\n")
ts = [x for x in biostargets.find_targets() if x.kind == "rpcs3"]
ok(ts[0].extra["firmware"] == "4.93" and not biostargets.coverage(ts[0], entries), "up to date: no note")
ok(any("the vault has no PS3 system software" in n and "Add files" in n and "Install Firmware" in n for n in biostargets.coverage(ts[0], [])), "")
r = biostargets.install(ts[0], entries, log=lambda m: None)
ok(sorted(p.name for p in rp.iterdir()) == ["GuiConfigs", "dev_flash"], list(rp.iterdir()))
# found next to its saves when it lives elsewhere (a portable copy)
port = T / "portable/rpcs3"; (port / "dev_hdd0/home/00000001/savedata").mkdir(parents=True); (port / "dev_flash").mkdir()
roots = biostargets.rpcs3_roots(lambda emu: {"Saves": str(port / "dev_hdd0/home/00000001/savedata")} if emu == "RPCS3" else {})
ok(port in roots and rp in roots, roots)
print("4. RPCS3 listed with its installed firmware and what to do; nothing copied into it: ok")

# 5. the Vault window shows the version instead of a file count
import time, tkinter as tk, ui_biosvault


class App(tk.Tk):
    cfg = {"bios_vault": {"folder": str(vault)}, "cloud": {}}

    def resolve(self, emu):
        return {}

    def save_cfg(self):
        pass


app = App(); app.withdraw()
w = ui_biosvault.BiosVaultDialog(app)
rows, end = [], time.time() + 60
while time.time() < end:
    app.update(); time.sleep(0.05)
    rows = [(w.ttree.item(i, "text"), w.ttree.item(i, "values")) for i in w.ttree.get_children()]
    if any(t_ == "RPCS3 firmware" for t_, _v in rows):
        break
ok(any(t_ == "RPCS3 firmware" and v and v[0] == "firmware 4.93" for t_, v in rows), rows)
# its own folder is labelled as such (not a place to put the file); a selected line shows in full
node = next(i for i in w.ttree.get_children() if w.ttree.item(i, "text") == "RPCS3 firmware")
kids = [w.ttree.item(i, "text") for i in w.ttree.get_children(node)]
ok(any(k.startswith("Its own folder (nothing is copied here): ") for k in kids), kids)
w.ttree.selection_set(w.ttree.get_children(node)[0]); app.update()
ok(w.tdetail.cget("text").startswith("RPCS3 firmware: Its own folder"), w.tdetail.cget("text"))
w.destroy(); app.destroy()
print("5. the Vault window lists RPCS3 with firmware 4.93: ok")
print(f"all {checks} checks passed")
