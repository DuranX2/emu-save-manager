"""Text that doesn't fit its column, made readable (ROM Library, mostly for the Steam Deck's screen).

TreeMarquee watches one column of a ttk.Treeview:
  * with ellipsize=True every row's text is cut to the column with a "…" (instead of Tk cutting a
    letter in half), and cut again when the column changes width; for small lists (the systems);
  * the selected row's text, when it doesn't fit, scrolls after a short pause to show the rest,
    pauses at the end, and starts again; selecting another row puts the text back.

Display only: the app reads its data from the library, never back from the list."""
import tkinter as tk
from tkinter import ttk
import tkinter.font as tkfont

ELLIPSIS = "…"


def fit(font, text: str, width: int) -> str:
    """`text` cut with "…" to fit `width` pixels in `font` (unchanged if it fits)."""
    if width <= 0 or font.measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:                                   # the longest prefix that fits with the "…"
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid].rstrip() + ELLIPSIS) <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ELLIPSIS


class TreeMarquee:
    DELAY_MS = 900          # before the selected row starts to scroll
    STEP_MS = 110           # one character per step
    END_MS = 1400           # the pause at the end before it starts again
    PAD = 14                # the cell's own padding

    def __init__(self, tree: ttk.Treeview, column: str, ellipsize: bool = False, style: str = ""):
        self.tree, self.col, self.ellipsize = tree, column, ellipsize
        name = ttk.Style(tree).lookup(style or tree.cget("style") or "Treeview", "font") or "TkDefaultFont"
        try:
            self.font = tkfont.nametofont(name)
        except tk.TclError:
            self.font = tkfont.Font(font=name)
        self.full = {}                               # iid -> its whole text (ellipsize mode)
        self.iid = None                              # the row scrolling now
        self.text = ""                               # its whole text
        self.wrote = None                            # what was last put in its cell
        self.pos = 0
        self.job = None
        self._width = None
        tree.bind("<<TreeviewSelect>>", lambda e: self.restart(), add="+")
        tree.bind("<Configure>", lambda e: self._width_changed(), add="+")

    # ------------------------------------------------------------------ the column
    def width(self) -> int:
        try:
            return int(self.tree.column(self.col, "width")) - self.PAD
        except tk.TclError:
            return 0

    def shown(self, iid: str, text: str) -> str:
        """The text to put in the cell for `iid` (remembered, and cut to fit, in ellipsize mode)."""
        if not self.ellipsize:
            return text
        self.full[iid] = text
        return fit(self.font, text, self.width())

    def forget(self):
        self.stop()
        self.full.clear()

    def refit(self):
        """Cut every remembered row to the column again (it changed width)."""
        if not self.ellipsize:
            return
        w = self.width()
        for iid, text in list(self.full.items()):
            if self.tree.exists(iid) and iid != self.iid:
                self.tree.set(iid, self.col, fit(self.font, text, w))
        self.restart()

    def _width_changed(self):
        w = self.width()
        if w != self._width:
            self._width = w
            self.tree.after_idle(self.refit)

    # ------------------------------------------------------------------ scrolling the selected row
    def _whole(self, iid: str) -> str:
        return self.full.get(iid) if self.ellipsize and iid in self.full else str(self.tree.set(iid, self.col))

    def restart(self):
        self.stop()
        sel = self.tree.selection()
        if len(sel) != 1 or not self.tree.exists(sel[0]):
            return
        iid = sel[0]
        text = self._whole(iid)
        if self.font.measure(text) <= self.width():
            return
        self.iid, self.text, self.pos = iid, text, 0
        self._put(fit(self.font, text, self.width()))
        self.job = self.tree.after(self.DELAY_MS, self._step)

    def _put(self, s: str):
        if self.iid and self.tree.exists(self.iid):
            self.tree.set(self.iid, self.col, s)
            self.wrote = s

    def _step(self):
        self.job = None
        if not (self.iid and self.tree.exists(self.iid)):
            return
        if str(self.tree.set(self.iid, self.col)) != self.wrote:
            self.iid = None                          # the row was filled in again meanwhile: let it be
            return
        w = self.width()
        rest = self.text[self.pos:]
        if self.font.measure(rest) <= w:             # the end is showing: pause, then start over
            self.pos = 0
            self.job = self.tree.after(self.END_MS, self._again)
            return
        self.pos += 1
        self._put(fit(self.font, self.text[self.pos:], w))
        self.job = self.tree.after(self.STEP_MS, self._step)

    def _again(self):
        self.job = None
        if self.iid and self.tree.exists(self.iid) and str(self.tree.set(self.iid, self.col)) == self.wrote:
            self._put(fit(self.font, self.text, self.width()))
            self.job = self.tree.after(self.DELAY_MS, self._step)

    def stop(self):
        if self.job:
            try:
                self.tree.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None
        if self.iid and self.tree.exists(self.iid) and str(self.tree.set(self.iid, self.col)) == self.wrote:
            self.tree.set(self.iid, self.col, self.shown(self.iid, self.text) if self.ellipsize else self.text)
        self.iid, self.wrote = None, None


class LabelMarquee:
    """A ttk.Label whose text, when longer than the room it has, is cut with "…" and scrolled
    through a couple of times (a status line on the Deck's screen), then left cut."""
    DELAY_MS, STEP_MS, END_MS, TIMES = 1500, 90, 1500, 2

    def __init__(self, label: ttk.Label):
        self.label = label
        name = str(label.cget("font")) or ttk.Style(label).lookup(label.winfo_class(), "font") or "TkDefaultFont"
        try:
            self.font = tkfont.nametofont(name)
        except tk.TclError:
            self.font = tkfont.Font(font=name)
        self.text, self.pos, self.rounds, self.job = "", 0, 0, None
        label.bind("<Configure>", lambda e: self._show(start=False), add="+")

    def width(self) -> int:
        return max(0, self.label.winfo_width() - 6)

    def set(self, text: str):
        if text == self.text:
            return
        self.text, self.rounds = text, 0
        self._show(start=True)

    def _cancel(self):
        if self.job:
            try:
                self.label.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None

    def _show(self, start: bool):
        w = self.width()
        if w < 20:                                   # not laid out yet
            self.label.config(text=self.text)
            return
        if start or not self.job:
            self._cancel()
            self.pos = 0
            self.label.config(text=fit(self.font, self.text, w))
            if self.font.measure(self.text) > w and self.rounds < self.TIMES:
                self.job = self.label.after(self.DELAY_MS, self._step)

    def _step(self):
        self.job = None
        w = self.width()
        if self.font.measure(self.text[self.pos:]) <= w:
            self.rounds += 1
            self.job = self.label.after(self.END_MS, lambda: self._show(start=True))
            return
        self.pos += 1
        self.label.config(text=fit(self.font, self.text[self.pos:], w))
        self.job = self.label.after(self.STEP_MS, self._step)
