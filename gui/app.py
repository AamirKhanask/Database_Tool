import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

import paths
from . import theme as T
from .files_page import FilesPage
from .mapping_page import MappingPage
from .run_page import RunPage
from .side_widget import SideWidget
from .state import State
from .worker import BackgroundJob


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.state = State()
        root.title("MW Design Database Filler")
        root.configure(bg=T.BG)
        sw = root.winfo_screenwidth()
        root.geometry(f"{min(1500, sw - 40)}x880")
        root.minsize(1000, 700)
        T.apply_style(root)
        self._icon()
        self._build()
        self._ex_version = None
        root.protocol("WM_DELETE_WINDOW", self._close)
        self._tick()
        if self.state.logic_error:
            messagebox.showerror("Logic rules", self.state.logic_error)
        root.after(400, self.files.autoload)

    def _icon(self):
        logo = paths.ASSETS_DIR / "logo.png"
        if logo.exists():
            try:
                from PIL import Image, ImageTk
                self._img = ImageTk.PhotoImage(Image.open(logo).convert("RGBA").resize((64, 64)))
                self.root.iconphoto(True, self._img)
            except Exception:
                pass

    def _build(self):
        r = self.root
        tk.Frame(r, bg=T.RED, height=3).pack(fill="x")
        banner = tk.Frame(r, bg=T.SURFACE, pady=6)
        banner.pack(fill="x")
        left = tk.Frame(banner, bg=T.SURFACE)
        left.pack(side="left", padx=18)
        gt, ge = T.greeting()
        self.greet = tk.Label(left, text=f"{ge}  {gt}", font=T.dot(15), bg=T.SURFACE, fg=T.GOLD)
        self.greet.pack(anchor="w")
        for line in T.BLESSINGS[:2]:
            tk.Label(left, text=line, font=T.ui(7), bg=T.SURFACE, fg=T.TEXT_SUB, wraplength=620, justify="left").pack(anchor="w", pady=(1, 0))
        right = tk.Frame(banner, bg=T.SURFACE)
        right.pack(side="right", padx=18)
        self.time_lbl = tk.Label(right, font=T.dot(22), bg=T.SURFACE, fg=T.TEXT)
        self.time_lbl.pack(anchor="e")
        self.date_lbl = tk.Label(right, font=T.ui(8), bg=T.SURFACE, fg=T.TEXT_MUT)
        self.date_lbl.pack(anchor="e")
        tk.Frame(r, bg=T.BORDER, height=1).pack(fill="x")
        tk.Label(r, text="MW Design Database Filler", font=T.dot(15), bg=T.BG, fg=T.TEXT).pack(pady=(6, 3))

        sb = tk.Frame(r, bg=T.SURFACE)
        sb.pack(fill="x", side="bottom")
        self.status = tk.Label(sb, text="Ready", bg=T.SURFACE, fg=T.TEXT_MUT, font=T.FONT_S, anchor="w")
        self.status.pack(side="left", padx=10, pady=3)
        self.busy = ttk.Progressbar(sb, mode="indeterminate", length=160, style="Red.Horizontal.TProgressbar")

        body = tk.Frame(r, bg=T.BG)
        body.pack(fill="both", expand=True)
        self.nb = ttk.Notebook(body)
        self.side = SideWidget(body, self)
        self.nb.pack(side="left", fill="both", expand=True, padx=(10, 8), pady=(0, 4))
        self.files = FilesPage(self.nb, self)
        self.mapping = MappingPage(self.nb, self)
        self.runp = RunPage(self.nb, self)
        self.pages = {}
        for name, page in (("Files", self.files), ("Mapping", self.mapping), ("Run", self.runp)):
            label = {"Files": "Files", "Mapping": "Mapping & Logic", "Run": "Run"}[name]
            self.nb.add(page, text=f"  {len(self.pages) + 1}  {label}  ")
            self.pages[name] = page
        self.nb.bind("<<NotebookTabChanged>>", self._tab_changed)

    # ------------------------------------------------------------------ helpers
    def goto(self, name):
        self.nb.select(self.pages[name])

    def _tab_changed(self, _e=None):
        page = self.nb.nametowidget(self.nb.select())
        if page is self.mapping:
            key = (self.state.version, self.state.lib.sha)
            if self.state.profile is not None and key != self._ex_version:
                self._ex_version = key
                self.mapping.refresh_examples()
            else:
                self.mapping.refresh()
        elif page is self.runp:
            self.runp.refresh()

    def _tick(self):
        now = datetime.now()
        self.time_lbl.configure(text=now.strftime("%H:%M:%S"))
        self.date_lbl.configure(text=now.strftime("%A,  %d %B %Y"))
        gt, ge = T.greeting()
        self.greet.configure(text=f"{ge}  {gt}")
        self.root.after(1000, self._tick)

    def run_bg(self, fn, label, on_done, on_finish=None, on_error=None):
        self.status.configure(text=label, fg=T.RED)
        self.busy.pack(side="right", padx=10)
        self.busy.start(12)

        def prog(pct, msg):
            self.status.configure(text=msg)

        def done(result, err, tb):
            self.busy.stop()
            self.busy.pack_forget()
            self.status.configure(text="Ready", fg=T.TEXT_MUT)
            if on_finish:
                on_finish()
            if err is not None:
                (on_error or (lambda e: messagebox.showerror("Error", str(e))))(err)
                return
            on_done(result)
        BackgroundJob(fn, prog, done, self.root).start()

    # ------------------------------------------------------------------ change notifications
    def schemas_changed(self):
        self._ex_version = None
        self.files.refresh()
        self.runp.refresh()
        if self.nb.nametowidget(self.nb.select()) is self.mapping:
            self._tab_changed()

    def rules_changed(self):
        self._ex_version = None
        self.runp.refresh()

    def review_rules(self):
        self.mapping.only_confirm.set(True)
        self.goto("Mapping")
        self.mapping.refresh()

    def _close(self):
        try:
            self.runp.sync()
            self.state.save_session()
        except Exception:
            pass
        self.root.destroy()
