"""Frameless splash screen (same behaviour as the old tool)."""
import tkinter as tk
from pathlib import Path

from paths import ASSETS_DIR
from . import theme as T


class SplashScreen:
    _W, _H, _BAR_W, _BAR_H, _RADIUS, _STEPS, _DELAY = 420, 320, 320, 14, 7, 60, 22

    def __init__(self, root: tk.Tk, on_done, title="MW Design Database Filler"):
        self._root, self._on_done, self._title = root, on_done, title
        T.init_fonts(root)
        self._img, self._step, self._canvas = None, 0, None
        root.overrideredirect(True)
        root.configure(bg=T.BG)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        x = (root.winfo_screenwidth() - self._W) // 2
        y = (root.winfo_screenheight() - self._H) // 2
        root.geometry(f"{self._W}x{self._H}+{x}+{y}")
        self._build()
        self._fade_in()

    def _build(self):
        root, W = self._root, self._W
        y = 50
        logo = ASSETS_DIR / "logo.png"
        if logo.exists():
            try:
                from PIL import Image, ImageTk
                img = Image.open(logo).convert("RGBA").resize((110, 110), Image.LANCZOS)
                self._img = ImageTk.PhotoImage(img)
                tk.Label(root, image=self._img, bg=T.BG).place(x=W // 2, y=y, anchor="n")
                y += 120
            except Exception:
                y = 30
        tk.Label(root, text=self._title, font=T.dot(20), bg=T.BG, fg=T.TEXT).place(x=W // 2, y=y, anchor="n")
        tk.Label(root, text="Initialising  \u2014  please wait\u2026", font=T.ui(8), bg=T.BG,
                 fg=T.TEXT_MUT).place(x=W // 2, y=y + 30, anchor="n")
        self._canvas = tk.Canvas(root, width=self._BAR_W + 4, height=self._BAR_H + 4, bg=T.BG, highlightthickness=0)
        self._canvas.place(x=W // 2, y=y + 68, anchor="n")
        self._draw(0.0)

    def _draw(self, f):
        c, bw, bh, r = self._canvas, self._BAR_W, self._BAR_H, self._RADIUS
        c.delete("all")
        self._rrect(c, 2, 2, 2 + bw, 2 + bh, r, fill="#2a2a2a", outline=T.BORDER)
        self._rrect(c, 2, 2, 2 + max(2 * r, int(bw * f)), 2 + bh, r, fill=T.RED, outline="")

    @staticmethod
    def _rrect(c, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
               x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        c.create_polygon(pts, smooth=True, **kw)

    def _alpha(self, a):
        try:
            self._root.attributes("-alpha", a)
        except tk.TclError:
            pass

    def _fade_in(self, a=0.0):
        a = min(a + 0.07, 1.0)
        self._alpha(a)
        if a < 1.0:
            self._root.after(20, self._fade_in, a)
        else:
            self._root.after(100, self._animate)

    def _animate(self):
        self._step += 1
        self._draw(self._step / self._STEPS)
        if self._step < self._STEPS:
            self._root.after(self._DELAY, self._animate)
        else:
            self._root.after(200, self._fade_out)

    def _fade_out(self, a=1.0):
        a = max(a - 0.08, 0.0)
        self._alpha(a)
        if a > 0.0:
            self._root.after(18, self._fade_out, a)
        else:
            self._root.destroy()
            self._on_done()
