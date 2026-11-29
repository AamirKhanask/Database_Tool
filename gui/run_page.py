import collections
import copy
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import paths
from core.engine import ERROR, INFO, WARN
from core.models import Profile
from core.normalize import to_text
from core.runner import RunSummary, run
from . import theme as T
from .logic_util import open_path
from .state import ROLES, TITLES
from .worker import BackgroundJob

_QUIET = ("Writing row", "Verifying row", "Filling row")


class RunPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app, self.state = app, app.state
        self.job, self.summary, self.t0, self._last = None, None, 0.0, ""
        o = self.state.options
        self.v = {k: tk.BooleanVar(value=getattr(o, k)) for k in ("extend_filter", "verify", "full_provenance", "strict")}
        self.mode = tk.StringVar(value=self.state.mode)
        self.pct = tk.IntVar(value=0)
        pad = 10

        topf = ttk.Frame(self)
        topf.pack(fill="x", padx=pad, pady=(8, 4))
        self.rf = rf = T.labelframe(topf, "Before you run")
        rf.pack(side="left", fill="both", expand=True, padx=(0, 6))
        self.check_rows = {}
        for key in ("files", "labels", "rules"):
            row = ttk.Frame(rf)
            row.pack(fill="x", pady=1)
            lbl = tk.Label(row, text="", bg=T.SURFACE, fg=T.TEXT_MUT, font=T.FONT, anchor="w", justify="left", wraplength=560)
            lbl.pack(side="left", fill="x", expand=True)
            self.check_rows[key] = lbl
        self.btn_review = T.button(rf, "Review the rules...", self.app.review_rules, small=True)

        self.mf = T.labelframe(self, "The template already contains data - how should the new data be added?")
        self.m_update = ttk.Radiobutton(self.mf, variable=self.mode, value="update", command=self._mode_changed,
                                        text="Update the links that are already in the template (matched by Vendor Link ID + NE TX Frequency Channel),\n"
                                             "and add links that are not there yet at the end.  Existing rows keep every column this tool does not fill.")
        self.m_update.pack(anchor="w", pady=2)
        self.m_append = ttk.Radiobutton(self.mf, variable=self.mode, value="append", command=self._mode_changed,
                                        text="Only add everything as NEW rows at the end (existing rows are not touched at all).")
        self.m_append.pack(anchor="w", pady=2)

        of = T.labelframe(topf, "Options")
        of.pack(side="right", fill="y")
        texts = {"extend_filter": "Extend the filter of the sheet to the new rows",
                 "verify": "Independent verification after writing (recommended)",
                 "full_provenance": "Write the cell-by-cell source trail (CSV)",
                 "strict": "Strict: do NOT write anything if any cell is flagged as an error"}
        for i, (k, t) in enumerate(texts.items()):
            ttk.Checkbutton(of, text=t, variable=self.v[k], command=self.sync).grid(row=i, column=0, sticky="w", padx=10, pady=1)

        bar = ttk.Frame(self)
        bar.pack(pady=(4, 4))
        self.btn_dry = T.button(bar, "Dry run  (shows what would happen, writes nothing)", lambda: self.start(True))
        self.btn_dry.pack(side="left", padx=8)
        self.btn_run = T.button(bar, "\u25b6   Run", lambda: self.start(False), primary=True)
        self.btn_run.pack(side="left", padx=8)
        self.btn_cancel = T.button(bar, "Cancel", self.cancel)
        self.btn_cancel.pack(side="left", padx=8)
        self.btn_cancel.configure(state="disabled")

        pf = T.labelframe(self, "Progress")
        pf.pack(fill="x", padx=pad, pady=4)
        row = ttk.Frame(pf)
        row.pack(fill="x")
        ttk.Progressbar(row, variable=self.pct, maximum=100, style="Red.Horizontal.TProgressbar").pack(side="left", fill="x", expand=True)
        self.pct_lbl = T.label(row, " 0%", T.RED, T.FONT_B, width=6)
        self.pct_lbl.pack(side="left")
        self.log_visible = False
        self.tgl = T.button(row, "Show log", self.toggle_log, small=True)
        self.tgl.pack(side="left", padx=(8, 0))
        self.status = T.label(pf, "Ready", T.TEXT_MUT, T.FONT_S, anchor="w")
        self.status.pack(fill="x", pady=(2, 0))
        self.log_wrap = tk.Frame(pf, bg="#111111", padx=1, pady=1)
        self.log = T.textbox(self.log_wrap, height=6, width=100, wrap="none")
        self.log.pack(fill="both", expand=True)
        self.log.configure(state="disabled")

        self.result = T.label(self, "", T.TEXT, T.ui(9, True), anchor="w", justify="left", wraplength=900)
        self.result.pack(fill="x", padx=pad, pady=(4, 2))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=pad, pady=4)
        f1, f2 = ttk.Frame(self.nb), ttk.Frame(self.nb)
        self.nb.add(f1, text="  What changes in the existing rows  ")
        self.nb.add(f2, text="  Issues and flags  ")
        frm, self.t_changes = T.tree(f1, ["Column", "Cells", "Example (old  ->  new)"], [230, 70, 520], height=7, stretch_col="Example (old  ->  new)")
        frm.pack(fill="both", expand=True)
        frm, self.t = T.tree(f2, ["Level", "Where", "Message"], [70, 210, 520], height=7, stretch_col="Message")
        frm.pack(fill="both", expand=True)
        self.t.tag_configure(ERROR, foreground="#ff6b81")
        self.t.tag_configure(WARN, foreground=T.AMBER)
        self.t.tag_configure(INFO, foreground=T.TEXT_SUB)

        ob = ttk.Frame(self)
        ob.pack(pady=(2, 8))
        self.b_folder = T.button(ob, "Open output folder", lambda: self._open("folder"), small=True)
        self.b_file = T.button(ob, "Open the filled database", lambda: self._open("out"), small=True)
        self.b_audit = T.button(ob, "Open audit report", lambda: self._open("audit"), small=True)
        for b in (self.b_folder, self.b_file, self.b_audit):
            b.pack(side="left", padx=6)
            b.configure(state="disabled")
        self.refresh()

    # ------------------------------------------------------------------ readiness
    def sync(self):
        o = self.state.options
        for k, var in self.v.items():
            setattr(o, k, var.get())
        self.state.mode = self.mode.get()
        self.state.save_session()

    def _mode_changed(self):
        self.state.mode = self.mode.get()
        self.refresh()

    def has_data(self) -> int:
        tpl, sd = self.state.schemas.get("template"), self.state.sheets.get("template")
        if not tpl or not sd:
            return 0
        last = sd.last_data_row()
        return max(0, last - tpl.data_first + 1) if last >= tpl.data_first else 0

    def blockers(self):
        s, out = self.state, []
        missing_files = [TITLES[r] for r in ROLES if not s.loaded(r)]
        if missing_files:
            out.append(("files", False, "Files: still to select/read - " + ", ".join(missing_files)))
        else:
            out.append(("files", True, "Files: all four files are read."))
        bad = {r: s.missing_labels(r) for r in ROLES if s.loaded(r) and s.missing_labels(r)}
        if bad:
            out.append(("labels", False, "Labels: not found - " + "; ".join(f"{TITLES[r]}: {', '.join(v[:4])}{'...' if len(v) > 4 else ''}" for r, v in bad.items())
                        + "   (see tab 1)"))
        elif not missing_files:
            out.append(("labels", True, "Labels: every label the rules need was found in the right file."))
        pend = s.lib.pending_confirmation()
        if pend:
            out.append(("rules", False, f"Rules: {len(pend)} rule(s) are waiting for your confirmation - " + ", ".join((s.lib.rules[p].column or p) for p in pend[:5]) + ("..." if len(pend) > 5 else "")))
        else:
            out.append(("rules", True, "Rules: all uncertain rules are confirmed."))
        return out

    def refresh(self):
        rows = self.blockers()
        ok = True
        for key, good, text in rows:
            self.check_rows[key].configure(text=("OK   " if good else "TO DO   ") + text, fg=T.GREEN if good else T.AMBER)
            ok = ok and good
        pend = any(k == "rules" and not g for k, g, _ in rows)
        if pend:
            self.btn_review.pack(anchor="w", pady=(2, 0))
        else:
            self.btn_review.pack_forget()
        n = self.has_data()
        if n:
            self.mf.pack(fill="x", padx=10, pady=4, after=self.rf.master)
        else:
            self.mf.pack_forget()
        need_mode = n > 0 and self.mode.get() not in ("update", "append")
        self.can_run = ok and not need_mode
        self._buttons(False)
        if ok and need_mode:
            self.status.configure(text=f"The template already holds {n:,} rows - choose how to add the new data above.", fg=T.AMBER)
        elif ok and self.status.cget("text").startswith("The template already"):
            self.status.configure(text="Ready", fg=T.TEXT_MUT)

    def _buttons(self, busy):
        st = "normal" if (self.can_run and not busy) else "disabled"
        for b in (self.btn_dry, self.btn_run):
            b.configure(state=st)
        self.btn_cancel.configure(state="normal" if busy else "disabled")

    def toggle_log(self):
        if self.log_visible:
            self.log_wrap.pack_forget()
            self.tgl.configure(text="Show log")
        else:
            self.log_wrap.pack(fill="both", expand=True, pady=(6, 2), before=self.status)
            self.tgl.configure(text="Hide log")
        self.log_visible = not self.log_visible

    def _log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    # ------------------------------------------------------------------ run
    def start(self, dry):
        self.sync()
        s = self.state
        if s.profile is None:
            return
        mode = self.mode.get() if self.has_data() else "append"
        if not dry and not messagebox.askyesno("Run", "Create the filled database now?\nYour original files are not changed - the result is saved as a NEW file."):
            return
        profile = Profile.from_dict(s.profile.to_dict())
        profile.options = copy.copy(s.options)
        profile.output_dir = s.output_dir
        self.log.configure(state="normal"); self.log.delete("1.0", "end"); self.log.configure(state="disabled")
        self.t.delete(*self.t.get_children()); self.t_changes.delete(*self.t_changes.get_children())
        self.result.configure(text="")
        for b in (self.b_folder, self.b_file, self.b_audit):
            b.configure(state="disabled")
        self._set_pct(0)
        self._buttons(True)
        self.t0, self._last = time.time(), ""
        self.status.configure(text="Starting ...", fg=T.RED)
        lib, out = s.lib, profile.output_dir or str(paths.DEFAULT_OUTPUT_DIR)
        self.job = BackgroundJob(lambda prog, cancel: run(profile, lib, out, paths.FIELD_LISTS_FILE, mode, dry, prog, cancel),
                                 self._progress, self._done, self.winfo_toplevel())
        self.job.start()
        self._tick()

    def cancel(self):
        if self.job:
            self.job.cancel()
            self.status.configure(text="Cancelling ...")

    def _tick(self):
        if self.job and not self.job._finished:
            self.pct_lbl.configure(text=f" {self.pct.get()}%")
            self.after(500, self._tick)

    def _set_pct(self, p):
        self.pct.set(int(p))
        self.pct_lbl.configure(text=f" {int(p)}%")

    def _progress(self, pct, msg):
        self._set_pct(pct)
        self.status.configure(text=f"{msg}   [{time.time() - self.t0:,.0f}s]")
        if msg != self._last and not msg.startswith(_QUIET):
            self._log(msg)
        self._last = msg

    def _done(self, summary, err, tb):
        self._buttons(False)
        if err is not None:
            self.status.configure(text="Error", fg=T.RED)
            self.result.configure(text=f"Unexpected error: {err}", fg="#ff6b81")
            self._log(tb or "")
            return
        S: RunSummary = summary
        self.summary = S
        good = S.ok and S.stage in ("done", "dry")
        self._set_pct(100 if good else self.pct.get())
        self.status.configure(text=("Done" if S.stage == "done" else "Dry run finished") if good else "Stopped", fg=T.GREEN if good else T.RED)
        errs = S.result.error_count() if S.result else 0
        self.result.configure(text=S.message, fg=T.GREEN if good and errs == 0 else (T.AMBER if good else "#ff6b81"))
        self._log(S.message)
        for it in S.issues:
            if it.severity != INFO or True:
                self.t.insert("", "end", values=(it.severity.upper(), "check", it.message), tags=(it.severity,))
        for p in S.verify_problems:
            self.t.insert("", "end", values=("ERROR", "verification", p), tags=(ERROR,))
        if S.result:
            first = S.engine.template.schema.data_first if S.engine else 1
            fl = sorted(S.result.flags, key=lambda f: (f.severity != ERROR, f.row, f.col))
            link_pos = next((k for k, (m, _) in enumerate(S.result.active) if m.column == "Vendor Link ID"), None)
            for f in fl[:3000]:
                m = S.result.active[f.col][0].column if f.col >= 0 else ""
                link = to_text(S.result.values[f.row][link_pos]) if link_pos is not None else f"row {f.row + 1}"
                self.t.insert("", "end", values=(f.severity.upper(), f"{link[:34]}  |  {m}", f"{f.code}: {f.detail}"), tags=(f.severity,))
            if len(fl) > 3000:
                self.t.insert("", "end", values=("INFO", "", f"... {len(fl) - 3000:,} more flags are in the audit report"), tags=(INFO,))
        if S.plan and S.plan.changes:
            by = collections.defaultdict(list)
            for row, col, old, new in S.plan.changes:
                by[col].append((old, new))
            for col, lst in sorted(by.items(), key=lambda kv: -len(kv[1])):
                o, n = lst[0]
                self.t_changes.insert("", "end", values=(col, len(lst), f"{to_text(o) or '(empty)'}  ->  {to_text(n) or '(empty)'}"))
            self.nb.select(0)
        elif errs or S.issues:
            self.nb.select(1)
        if S.output_path:
            for b in (self.b_folder, self.b_file, self.b_audit):
                b.configure(state="normal")
        if good and S.stage == "done" and errs:
            messagebox.showwarning("Review needed", f"{errs:,} cell(s) could not be filled safely.\nThey are left empty - see 'Issues and flags' and the audit report.")
        elif not good and S.stage in ("validate", "confirm", "mode", "plan"):
            messagebox.showwarning("Cannot run yet", S.message)

    def _open(self, what):
        S = self.summary
        if not S:
            return
        path = {"folder": str(Path(S.output_path).parent) if S.output_path else "", "out": S.output_path, "audit": S.audit_path}[what]
        if path:
            open_path(path)
