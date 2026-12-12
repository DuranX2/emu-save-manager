"""Controller press timing (gamepad.PressTimer): a slow handler is logged as handling, a slow redraw
as drawing; a press that opens a question box is not slowness. The health line counts drawn items,
presses and the whole system. Run with xvfb-run -a."""
import os,sys,time,logging,faulthandler; faulthandler.dump_traceback_later(20, exit=True); sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tkinter as tk, gamepad, applog
recs=[]
class H(logging.Handler):
    def emit(self, r): recs.append(r.getMessage())
applog.log.addHandler(H()); applog.log.setLevel(logging.INFO)
class Fake:
    name="t"; held=set()
    def poll(self): return set(self.held)
    def present(self): return True
    def close(self): pass
root=tk.Tk(); be=Fake()
def cb(a):
    if a=="ok": time.sleep(0.5)             # slow handler
    if a=="menu":                            # slow drawing: an idle task
        root.after_idle(lambda: time.sleep(0.6))
    if a=="back":
        from tkinter import messagebox; messagebox.askokcancel("q","q",parent=root)
nav=gamepad.Navigator(root, cb, backend=be, keys=False); nav._focused=lambda: True
def pump(s):
    e=time.time()+s
    while time.time()<e: root.update(); time.sleep(0.005)
pump(0.2)
for a in ("down","ok","menu"):
    be.held={a}; pump(0.1); be.held=set(); pump(1.2)
root.after(1500, lambda: root.tk.eval(".__tk__messagebox.ok invoke"))
be.held={"back"}; pump(0.1); be.held=set(); pump(2.5)
w=applog.Watchdog(root); print(w._count_tk())
for r in recs: print(r)
assert sum("Slow response" in r for r in recs)==2, recs
assert any("Slow response to ok" in r and "handling 0.5" in r for r in recs)
assert any("Slow response to menu" in r and "drawing 0.6" in r for r in recs)
w._sys_before=None; w._system(); time.sleep(1); print(w._system())
print("LAT OK")
