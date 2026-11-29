import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from core.header_detect import make_schema
from core.normalize import to_text
from core.reader import col_letter
from . import theme as T
from .state import ROLES, TITLES

FTYPES = [("Excel files", "*.xlsx *.xlsm"), ("All files", "*.*")]
HELP = {
    "template": "The database sheet that will be filled (your MW Design Database). It is never modified - the result is saved as a new file.",
    "Link Info": "Link Information export - one row per link. This file decides which links are processed.",
    "Site Data": "Site Data export - coordinates, site type and region of every site.",
    "Service Route": "Service Route export - the root (FON) site of every site.",
}


class LabelsDialog(tk.Toplevel):
    """Shows what the tool read from a file and lets the user correct the header rows if it guessed wrong."""

    def __init__(self, page, role):
        super().__init__(page)
        self.page, self.state, self.role = page, page.state, role
        sch, sd = self.state.schemas[role], self.state.sheets[role]
        self.title(f"{TITLES[role]} - what the tool read")
        self.configure(bg=T.SURFACE)
        self.geometry("1050x640")
        self.transient(page.winfo_toplevel())
        self.first, self.last = tk.IntVar(value=sch.header_first), tk.IntVar(value=sch.header_last)
        top = ttk.Frame(self)
        top.pack(fill="x", padx=12, pady=(10, 4))
        T.label(top, "Header rows:", T.TEXT_SUB).pack(side="left")
        ttk.Spinbox(top, from_=1, to=500, width=5, textvariable=self.first).pack(side="left", padx=4)
        T.label(top, "to", T.TEXT_SUB).pack(side="left")
        ttk.Spinbox(top, from_=1, to=500, width=5, textvariable=self.last).pack(side="left", padx=4)
        T.button(top, "Apply", self.apply, primary=True).pack(side="left", padx=8)
        T.button(top, "Detect again", self.redetect).pack(side="left")
        self.info = T.label(top, "", T.TEXT_MUT)
        self.info.pack(side="left", padx=14)
        pf = T.labelframe(self, "Sheet preview  (red = header rows, green = first data row; merged cells are already expanded)")
        pf.pack(fill="both", expand=True, padx=12, pady=4)
        frm, self.grid_t = T.tree(pf, ["#"], [46], height=10)
        frm.pack(fill="both", expand=True)
        self.grid_t.tag_configure("hdr", background=T.RED_TRGH, foreground="#ffd5db")
        self.grid_t.tag_configure("data1", background="#1d2a1d")
        lf = T.labelframe(self, "Labels found  (the rules refer to these names - never to column letters)")
        lf.pack(fill="both", expand=True, padx=12, pady=(4, 10))
        frm2, self.lab_t = T.tree(lf, ["Column", "Label", "Needed by a rule?"], [70, 420, 160], height=8, stretch_col="Label")
        frm2.pack(fill="both", expand=True)
        self.show()

    def show(self):
        sch, sd = self.state.schemas[self.role], self.state.sheets[self.role]
        self.grid_t.delete(*self.grid_t.get_children())
        self.lab_t.delete(*self.lab_t.get_children())
        ncols = min(sd.n_cols, 40)
        cols = ["#"] + [col_letter(c) for c in range(1, ncols + 1)]
        self.grid_t.configure(columns=cols)
        for c in cols:
            self.grid_t.heading(c, text=c)
            self.grid_t.column(c, width=46 if c == "#" else 120, stretch=False, anchor="w")
        lo = max(1, sch.header_first - 2)
        for r in range(lo, min(sd.n_rows, lo + 40) + 1):
            tag = "hdr" if sch.header_first <= r <= sch.header_last else ("data1" if r == sch.data_first else "")
            self.grid_t.insert("", "end", values=[r] + [to_text(sd.raw(r, c))[:40] for c in range(1, ncols + 1)], tags=(tag,))
        need = {l.casefold() for l in self.state.expected().get(self.role, set())}
        for c in sch.columns:
            self.lab_t.insert("", "end", values=(c.letter, c.label_id, "yes" if c.label_id.casefold() in need else ""))
        conf = sch.confidence
        self.info.configure(text=f"header {sch.header_first}-{sch.header_last}  |  data starts row {sch.data_first}  |  {len(sch.columns)} labels  |  confidence {conf:.0%}")

    def apply(self):
        f, l = int(self.first.get()), int(self.last.get())
        sd = self.state.sheets[self.role]
        if f < 1 or l < f or l > sd.n_rows:
            messagebox.showwarning("Header rows", "First must be 1 or more and not after Last; Last must be inside the sheet.", parent=self)
            return
        self._set(make_schema(self.role, sd, manual=(f, l), is_template=(self.role == "template")))

    def redetect(self):
        sd = self.state.sheets[self.role]
        self._set(make_schema(self.role, sd, is_template=(self.role == "template")))
        sch = self.state.schemas[self.role]
        self.first.set(sch.header_first)
        self.last.set(sch.header_last)

    def _set(self, sch):
        self.state.replace_schema(self.role, sch)
        self.show()
        self.page.refresh()
        self.page.app.schemas_changed()


class _Card:
    def __init__(self, page, parent, role, number):
        self.page, self.role = page, role
        self.path, self.sheet = tk.StringVar(), tk.StringVar()
        f = T.labelframe(parent, f"{number}.  {TITLES[role]}")
        f.pack(fill="x", padx=14, pady=6)
        T.label(f, HELP[role], T.TEXT_MUT, T.FONT_S, anchor="w", justify="left", wraplength=980).grid(row=0, column=0, columnspan=4, sticky="w")
        e = T.entry(f, self.path, 70, state="readonly")
        e.grid(row=1, column=0, sticky="ew", pady=4)
        T.button(f, "Browse...", self.browse).grid(row=1, column=1, padx=6)
        T.label(f, "Sheet:", T.TEXT_SUB).grid(row=1, column=2, padx=(10, 4))
        self.cb = ttk.Combobox(f, textvariable=self.sheet, state="readonly", width=22)
        self.cb.grid(row=1, column=3)
        self.cb.bind("<<ComboboxSelected>>", lambda _e: self.reload_sheet())
        self.status = T.label(f, "Not selected", T.TEXT_MUT, anchor="w", justify="left", wraplength=900)
        self.status.grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 0))
        self.btn = T.button(f, "View labels...", lambda: LabelsDialog(page, role), small=True)
        self.btn.grid(row=2, column=3, sticky="e")
        self.btn.configure(state="disabled")
        f.columnconfigure(0, weight=1)

    def browse(self):
        p = filedialog.askopenfilename(title=f"Select the {TITLES[self.role]}", filetypes=FTYPES)
        if p:
            self.page.load(self.role, p)

    def reload_sheet(self):
        if self.path.get() and self.sheet.get():
            self.page.load(self.role, self.path.get(), self.sheet.get())


class FilesPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app, self.state = app, app.state
        T.label(self, "Choose your four files. The tool finds the right sheet and the header rows by itself and reads columns by their "
                      "NAMES, so moved columns or extra rows at the top do not matter.", T.TEXT_SUB, wraplength=1000, justify="left"
                ).pack(anchor="w", padx=14, pady=(10, 2))
        self.cards = {}
        for n, role in enumerate(ROLES, 1):
            self.cards[role] = _Card(self, self, role, n)
        of = T.labelframe(self, "5.  Where to save the result")
        of.pack(fill="x", padx=14, pady=6)
        self.out = tk.StringVar(value=self.state.output_dir)
        T.entry(of, self.out, 70).grid(row=0, column=0, sticky="ew", pady=3)
        T.button(of, "Browse...", self.browse_out).grid(row=0, column=1, padx=6)
        T.label(of, "Your four original files are never changed - the filled database is saved here as a NEW file, with an audit report.",
                T.TEXT_MUT, T.FONT_S).grid(row=1, column=0, columnspan=2, sticky="w")
        of.columnconfigure(0, weight=1)
        self.next_lbl = T.label(self, "", T.TEXT_SUB, T.ui(9, True))
        self.next_lbl.pack(pady=(8, 4))
        self.out.trace_add("write", lambda *_: self._out_changed())
        self.refresh()

    def browse_out(self):
        d = filedialog.askdirectory(title="Output folder")
        if d:
            self.out.set(d)

    def _out_changed(self):
        self.state.output_dir = self.out.get()
        if self.state.profile:
            self.state.profile.output_dir = self.out.get()
        self.state.save_session()

    # ------------------------------------------------------------------
    def load(self, role, path, sheet=None):
        c = self.cards[role]
        c.status.configure(text="Reading ...", fg=T.AMBER)
        c.path.set(path)
        self.app.run_bg(lambda prog, cancel: self.state.load_role(role, path, sheet, prog), f"Reading {Path(path).name} ...",
                        lambda d: self._loaded(d), lambda: None, on_error=lambda e: self._failed(role, e))

    def _failed(self, role, err):
        c = self.cards[role]
        c.status.configure(text=f"Cannot read this file: {err}", fg=T.RED)
        messagebox.showerror("Cannot read the file", str(err))

    def _loaded(self, d):
        self.state.apply_loaded(d)
        self.refresh()
        self.app.schemas_changed()

    def autoload(self):
        """Re-read the files used last time (in the background)."""
        for role in ROLES:
            p = self.state.files.get(role)
            if p and Path(p).exists() and role not in self.state.schemas:
                self.load(role, p)

    def refresh(self):
        s = self.state
        for role, c in self.cards.items():
            if role in s.schemas:
                sch, sd = s.schemas[role], s.sheets[role]
                c.path.set(s.files[role])
                names = s.sheet_names.get(role) or [sch.sheet]
                c.cb["values"] = names
                c.sheet.set(sch.sheet)
                missing = s.missing_labels(role)
                bits = [f"header rows {sch.header_first}-{sch.header_last}", f"{len(sch.columns)} labels"]
                if role == "template":
                    n = max(0, sd.last_data_row() - sch.data_first + 1) if sd.last_data_row() >= sch.data_first else 0
                    bits.append(f"{n:,} data rows already in it (rows {sch.data_first}-{sd.last_data_row()})" if n else "no data rows yet")
                else:
                    last = sd.last_data_row()
                    bits.append(f"{max(0, last - sch.data_first + 1):,} data rows")
                if sch.header_source == "auto" and sch.confidence < 0.5:
                    bits.append("header guess is uncertain - check 'View labels'")
                if missing:
                    sug = [f"'{m}' (closest: '{s.suggest(role, m)}')" if s.suggest(role, m) else f"'{m}'" for m in missing[:6]]
                    c.status.configure(text=f"X  {len(missing)} label(s) the rules need were NOT found: " + "; ".join(sug) + ("..." if len(missing) > 6 else ""), fg=T.RED)
                else:
                    c.status.configure(text="OK  " + "  |  ".join(bits) + "  |  all needed labels found", fg=T.GREEN)
                c.btn.configure(state="normal")
            else:
                if s.files.get(role) and not c.path.get():
                    c.path.set(s.files[role])
                if not c.path.get():
                    c.status.configure(text="Not selected", fg=T.TEXT_MUT)
                c.btn.configure(state="disabled")
        done = s.all_loaded() and not any(s.missing_labels(r) for r in ROLES)
        self.next_lbl.configure(text="All files are ready - continue with  2  Mapping & Logic  to see how every column will be filled." if done else
                                "Select all four files to continue.", fg=T.GREEN if done else T.TEXT_SUB)
