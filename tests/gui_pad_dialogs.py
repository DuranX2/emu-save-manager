"""Controller audit: question boxes, dropdowns, number boxes, Tk's folder picker, and the menus that
stand in for buttons. Run under xvfb-run (no window manager), where - as in Steam Deck Game Mode - a
new question box doesn't get the keyboard focus: the controller used to do nothing until it closed
(reported for "Add to library"'s question)."""
import os, sys, time, tkinter as tk, re
from pathlib import Path
from tkinter import ttk, messagebox, filedialog
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import mainpad

checks = 0


def ok(cond, msg=""):
    global checks
    assert cond, msg
    checks += 1


class Fake:
    name = "test"

    def __init__(self):
        self.held = set()

    def poll(self):
        return set(self.held)

    def present(self):
        return True

    def close(self):
        pass


root = tk.Tk(); root.geometry("500x400")
be = Fake()
pad = mainpad.PadBase(root, "list", backend=be)


def pump(s):
    end = time.time() + s
    while time.time() < end:
        root.update(); time.sleep(0.01)


def press_later(actions, start=400):
    """Press each action (as the controller would) once the next dialog is up."""
    t = start
    for a in actions:
        root.after(t, lambda a=a: be.held.add(a))
        root.after(t + 90, lambda a=a: be.held.discard(a))
        t += 300


pump(0.5)                                              # the window is up, as in the app
# 1. question boxes: A presses the highlighted button, D-pad moves, B cancels - without focus
for presses, want in ((["ok"], True), (["right", "ok"], False), (["back"], False)):
    press_later(presses)
    got = messagebox.askokcancel("Q", "Copy 1 game into the library?", parent=root)
    ok(got is want, (presses, got))
press_later(["right", "ok"])
ok(messagebox.askyesno("Q", "Remove?", parent=root) is False, "")
press_later(["ok"])
messagebox.showinfo("Q", "Done", parent=root)          # returns once A closes it
ok(True)
print("1. question boxes answer the controller even without keyboard focus (A, D-pad, B): ok")

# 2. a window with a dropdown and a number box: Left/Right change their values
top = tk.Toplevel(root); top.grab_set()
v = tk.StringVar(value="Every 15 minutes")
fired = []
cb = ttk.Combobox(top, textvariable=v, state="readonly",
                  values=["Every 5 minutes", "Every 15 minutes", "Every hour"])
cb.pack(); cb.bind("<<ComboboxSelected>>", lambda e: fired.append(v.get()))
n = tk.StringVar(value="3")
sp = ttk.Spinbox(top, from_=1, to=10, textvariable=n); sp.pack()
ttk.Button(top, text="Close", command=top.destroy).pack()
pump(0.3)
root.tk.call("focus", str(cb))
for a in ("right", "right", "right"):
    mainpad.dialog_action(root, str(top), a)
ok(v.get() == "Every hour" and fired == ["Every hour"], (v.get(), fired))
mainpad.dialog_action(root, str(top), "left")
ok(v.get() == "Every 15 minutes", v.get())
mainpad.dialog_action(root, str(top), "down")            # up/down still move between fields
ok(mainpad.focus_path(root) == str(sp), mainpad.focus_path(root))
mainpad.dialog_action(root, str(top), "right"); mainpad.dialog_action(root, str(top), "right")
ok(n.get() == "5", n.get())
mainpad.dialog_action(root, str(top), "left")
ok(n.get() == "4", n.get())
top.destroy(); pump(0.2)
print("2. Left/Right change a dropdown's and a number box's value; Up/Down still move between fields: ok")

# 3. Tk's folder picker: Up/Down move through its folder list, LB/RB move on, B closes
base = Path("/tmp/padfd"); [(base / d).mkdir(parents=True, exist_ok=True) for d in ("alpha", "beta", "gamma")]
seen = {}


def drive_picker():
    t = ".__tk_choosedir"
    icons = f"{t}.contents.icons"
    root.tk.call("focus", f"{icons}.cHull.canvas")

    def picked():
        sel = root.tk.call(icons, "selection", "get")
        return str(root.tk.call(icons, "get", sel)) if sel else ""
    for a in ("down", "down", "up"):
        mainpad.dialog_action(root, t, a)
        seen.setdefault("picked", []).append(picked())
    seen["focus_after_down"] = mainpad.focus_path(root)
    mainpad.dialog_action(root, t, "next")
    seen["focus_after_next"] = mainpad.focus_path(root)
    mainpad.dialog_action(root, t, "back")


root.after(600, drive_picker)
res = filedialog.askdirectory(parent=root, initialdir=str(base))
ok(seen["picked"] == ["alpha", "beta", "alpha"], seen)                       # moved through the folders
ok(seen["focus_after_down"].endswith(".icons.cHull.canvas"), seen)          # stayed in the list
ok(not seen["focus_after_next"].endswith(".canvas"), seen)                   # LB/RB moved on
ok(res in ("", ()), res)                                                     # B cancelled
print("3. Tk's folder picker: Up/Down move through folders (alpha, beta, alpha), LB/RB move on, B cancels: ok")

# 4. the Save Manager's Y menu reaches every main-window button
class SM:
    current = "PCSX2"
    def __getattr__(self, name):
        return lambda *a: None


p = mainpad.MainPad.__new__(mainpad.MainPad); p.app = SM()
items = dict(p.menu_items())
more = dict(items["Saves and backups"])
for label in ("Locations…", "Open the save folder", "Delete the selected backup",
              "Export a copy of the selected backup…", "Import a backup…", "Change the backup folder…",
              "Open the backup folder", "Add a custom emulator…", "Remove the selected custom emulator"):
    ok(label in more, (label, list(more)))
ok("Refresh" in items, list(items))
print("4. the Save Manager's Y menu has the main window's other buttons (Saves and backups): ok")

# 5. the Library's Y menu has its transfer queue
import libpad, libqueue as Q
qt = ttk.Treeview(root); qt.pack()
calls = []


class App:
    def __init__(self):
        self.qtree = qt

        class QQ:
            def snapshot(_s):
                return [Q.Job(id="j1", kind="checkout", key="snes/a", title="Game A", size=10, state="running"),
                        Q.Job(id="j2", kind="add", key="snes/b", title="Game B", size=10, state="failed", error="share full")]

            def cancel_all(_s):
                calls.append("cancel all")

            def clear_finished(_s):
                calls.append("clear")
        self.q = QQ()
        for j in ("j1", "j2"):
            qt.insert("", "end", iid=j, values=(j,))

    def cancel_job(self):
        calls.append(("cancel", self.qtree.selection()))

    def _job_details(self, _e=None):
        calls.append(("details", self.qtree.selection()))


ti = dict(libpad.transfer_items(App()))
ok(set(ti) == {"Check out: Game A  (running)", "Add to library: Game B  (failed)", "Cancel all", "Clear finished"}, list(ti))
dict(ti["Check out: Game A  (running)"])["Cancel"]()
dict(ti["Add to library: Game B  (failed)"])["Show the error"]()
ti["Cancel all"](); ti["Clear finished"]()
ok(calls == [("cancel", ("j1",)), ("details", ("j2",)), "cancel all", "clear"], calls)
print("5. the Library's Y menu has Transfers: cancel / error per job, Cancel all, Clear finished: ok")

# 6. every list that acts on a double-click also acts on A (Return), in every window
gaps = []
for f in sorted(Path(ROOT).glob("ui_*.py")) + [Path(ROOT) / "emu_save_manager.py"]:
    src = f.read_text(encoding="utf-8")
    for m in re.finditer(r"(\S+)\.bind\(\"<Double-1>\"", src):
        w = m.group(1)
        if f'{w}.bind("<Return>"' not in src:
            gaps.append(f"{f.name}: {w}")
ok(not gaps, gaps)
print("6. every double-click action also answers A (Return): ok")

# 7. a question opened BY a controller press (a menu item's "Add to library?") answers the
#    controller too: polling goes on inside the box's own event loop. Holding A from the press
#    that opened it doesn't answer it.
answers, early = [], []
pad.menu = None
pad._ok = lambda: answers.append(messagebox.askokcancel("Add to library", "Copy 1 game?", parent=root))
root.focus_force(); pump(0.3)


def rescue():                                         # without the fix nothing answers: close it
    try:
        root.tk.eval("if {[winfo exists .__tk__messagebox]} {.__tk__messagebox.cancel invoke}")
    except tk.TclError:
        pass


def at(ms, f):
    root.after(ms, f)


# everything is booked before the box opens: it runs its own event loop until answered
at(0, lambda: be.held.add("ok"))                     # opens the box; A stays held 0.8 s
at(800, lambda: (early.append(list(answers)), be.held.discard("ok")))
at(1000, lambda: be.held.add("right")); at(1090, lambda: be.held.discard("right"))
at(1300, lambda: be.held.add("ok")); at(1390, lambda: be.held.discard("ok"))      # Cancel
at(2300, lambda: be.held.add("ok")); at(2400, lambda: be.held.discard("ok"))      # open again
at(2800, lambda: be.held.add("ok")); at(2890, lambda: be.held.discard("ok"))      # OK
at(4500, rescue); at(5000, rescue)
pump(6)
ok(early == [[]], f"holding A doesn't answer the box it opened: {early}")
ok(answers == [False, True], f"D-pad + A answered Cancel, then A answered OK: {answers}")
del pad._ok
print("7. a question opened from a controller press answers the controller: ok")
pad.stop(); root.destroy()

print(f"gui_pad_dialogs OK ({checks} checks)")
