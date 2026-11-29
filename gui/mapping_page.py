import dataclasses
import tkinter as tk
from tkinter import messagebox, ttk

import paths
from core.logic_engine import FUNCTION_HELP, KINDS, LogicError, Rule, parse_expression
from core.normalize import to_text
from . import theme as T
from .logic_util import open_path

ST_OK, ST_CONFIRM, ST_BAD, ST_MINE, ST_FORMULA, ST_MANUAL = "ready", "CONFIRM", "PROBLEM", "yours", "formula", "not filled"


def describe(state, rule: Rule) -> str:
    try:
        text, refs = parse_expression(rule.expression.strip())
    except LogicError:
        return rule.description
    if rule.type == "expression" and text.strip() == "V0" and len(refs) == 1:
        ref, label = refs[0]
        role = state.ref_role(ref)
        who = {"NE Site": "Site Data (near end)", "FE Site": "Site Data (far end)", "NE Route": "Service Route (near end)",
               "FE Route": "Service Route (far end)", "Link Info": "Link Information", "Channel": "TX frequency"}.get(ref, ref)
        return f"{who} > {label}"
    return rule.description or rule.expression[:60]


class MappingPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app, self.state = app, app.state
        self.sel_iid = None
        self.cur_rule = None
        self.snapshot = None
        self.filter = tk.StringVar()
        self.only_confirm = tk.BooleanVar(value=False)
        self.example_n = tk.IntVar(value=1)
        self._examples, self._ex_info = {}, None

        top = ttk.Frame(self)
        top.pack(fill="x", padx=10, pady=(8, 4))
        self.summary = T.label(top, "", T.TEXT_SUB)
        self.summary.pack(side="left")
        T.button(top, "Reset ALL rules to default", self.reset_all, small=True).pack(side="right", padx=(6, 0))
        T.button(top, "Confirm all pending...", self.confirm_all, small=True).pack(side="right", padx=6)
        ttk.Checkbutton(top, text="Only rules needing my confirmation", variable=self.only_confirm, command=self.refresh).pack(side="right", padx=8)
        e = T.entry(top, self.filter, 18)
        e.pack(side="right")
        e.bind("<KeyRelease>", lambda _e: self.refresh())
        T.label(top, "Search:", T.TEXT_MUT).pack(side="right", padx=(0, 4))

        ex = ttk.Frame(self)
        ex.pack(fill="x", padx=10)
        T.label(ex, "Examples shown for link #", T.TEXT_MUT, T.FONT_S).pack(side="left")
        sp = ttk.Spinbox(ex, from_=1, to=100000, width=6, textvariable=self.example_n, command=self.refresh_examples)
        sp.pack(side="left", padx=4)
        sp.bind("<Return>", lambda _e: self.refresh_examples())
        self.ex_lbl = T.label(ex, "", T.TEXT_SUB, T.FONT_S)
        self.ex_lbl.pack(side="left", padx=8)

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=10, pady=6)
        left = ttk.Frame(pw)
        right = ttk.Frame(pw)
        pw.add(left, weight=2)
        pw.add(right, weight=3)
        cols = ["#", "Template column", "Filled from", "Example", "Status"]
        frm, self.tree = T.tree(left, cols, [30, 170, 220, 110, 72], height=18, stretch_col="Filled from")
        frm.pack(fill="both", expand=True)
        for tag, color in ((ST_OK, T.TEXT), (ST_CONFIRM, T.AMBER), (ST_BAD, "#ff6b81"), (ST_MINE, "#6fb7ff"),
                           (ST_FORMULA, T.TEXT_MUT), (ST_MANUAL, T.TEXT_MUT), ("sep", T.GOLD)):
            self.tree.tag_configure(tag, foreground=color)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self._build_details(right)

    # ------------------------------------------------------------------ details panel
    def _build_details(self, parent):
        sc = tk.Canvas(parent, bg=T.SURFACE, highlightthickness=0)
        sb = ttk.Scrollbar(parent, orient="vertical", command=sc.yview)
        sc.configure(yscrollcommand=sb.set)
        sc.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        f = ttk.Frame(sc)
        win = sc.create_window((0, 0), window=f, anchor="nw")
        f.bind("<Configure>", lambda _e: sc.configure(scrollregion=sc.bbox("all")))
        sc.bind("<Configure>", lambda e: (sc.itemconfigure(win, width=e.width), self._rewrap(e.width)))
        sc.bind("<Enter>", lambda _e: sc.bind_all("<MouseWheel>", lambda ev: sc.yview_scroll(int(-ev.delta / 120), "units")))
        sc.bind("<Leave>", lambda _e: sc.unbind_all("<MouseWheel>"))
        self.d_title = T.label(f, "Select a column on the left", T.TEXT, T.ui(11, True), anchor="w", justify="left", wraplength=560)
        self.d_title.pack(fill="x", padx=8, pady=(4, 0))
        self.d_dict = T.label(f, "", T.TEXT_MUT, T.FONT_S, anchor="w", justify="left", wraplength=560)
        self.d_dict.pack(fill="x", padx=8)
        self.banner = tk.Frame(f, bg="#3a2a08", highlightthickness=1, highlightbackground=T.AMBER)
        self.banner_txt = tk.Label(self.banner, bg="#3a2a08", fg="#ffe3a3", font=T.FONT_S, justify="left", anchor="w", wraplength=540)
        self.banner_txt.pack(fill="x", padx=8, pady=(6, 2))
        T.button(self.banner, "I have read this - confirm this logic", self.confirm_one, primary=True).pack(anchor="w", padx=8, pady=(0, 6))
        self.note = T.label(f, "", T.TEXT_MUT, T.FONT_S, anchor="w", justify="left", wraplength=560)

        ed = T.labelframe(f, "How this cell is filled  (editable)")
        ed.pack(fill="x", padx=8, pady=6)
        self.ed = ed
        self.v_desc, self.v_kind, self.v_upd = tk.StringVar(), tk.StringVar(value="auto"), tk.StringVar(value="overwrite")
        self.v_req, self.v_blank = tk.BooleanVar(), tk.BooleanVar()
        self.v_dm, self.v_dtext = tk.StringVar(value="keep"), tk.StringVar()
        T.label(ed, "Description").grid(row=0, column=0, sticky="w")
        T.entry(ed, self.v_desc, 20).grid(row=0, column=1, columnspan=3, sticky="ew", padx=4, pady=2)
        self.l_expr = T.label(ed, "Logic")
        self.l_expr.grid(row=1, column=0, sticky="nw")
        self.t_expr = T.textbox(ed, height=5, width=30, wrap="word")
        self.t_expr.grid(row=1, column=1, columnspan=3, sticky="ew", padx=4, pady=2)
        ins = ttk.Frame(ed)
        ins.grid(row=2, column=1, columnspan=3, sticky="w", padx=4)
        T.label(ins, "Insert a column:", T.TEXT_MUT, T.FONT_S).pack(side="left")
        self.v_ref, self.v_lab = tk.StringVar(), tk.StringVar()
        self.cb_ref = ttk.Combobox(ins, textvariable=self.v_ref, state="readonly", width=12)
        self.cb_ref.pack(side="left", padx=3)
        self.cb_lab = ttk.Combobox(ins, textvariable=self.v_lab, state="readonly", width=30)
        self.cb_lab.pack(side="left", padx=3)
        self.cb_ref.bind("<<ComboboxSelected>>", lambda _e: self._ref_changed())
        T.button(ins, "Insert", self.insert_ref, small=True).pack(side="left", padx=3)
        self.l_tab = T.label(ed, "Table")
        self.t_tab = T.textbox(ed, height=6, width=30, wrap="none")
        self.l_def = T.label(ed, "If nothing matches")
        self.f_def = ttk.Frame(ed)
        ttk.Combobox(self.f_def, textvariable=self.v_dm, values=["keep", "error", "value"], state="readonly", width=8).pack(side="left")
        T.entry(self.f_def, self.v_dtext, 18).pack(side="left", padx=4)
        T.label(self.f_def, "keep = write the original text;  error = flag the cell;  value = write this text", T.TEXT_MUT, T.FONT_S).pack(side="left")
        r2 = ttk.Frame(ed)
        r2.grid(row=6, column=0, columnspan=4, sticky="w", pady=(6, 0))
        T.label(r2, "Write as").pack(side="left")
        ttk.Combobox(r2, textvariable=self.v_kind, values=list(KINDS), state="readonly", width=9).pack(side="left", padx=4)
        ttk.Checkbutton(r2, text="Required (flag if empty)", variable=self.v_req).pack(side="left", padx=8)
        r3 = ttk.Frame(ed)
        r3.grid(row=7, column=0, columnspan=4, sticky="w", pady=(4, 0))
        T.label(r3, "On rows already in the template:").pack(side="left")
        ttk.Combobox(r3, textvariable=self.v_upd, values=["overwrite", "keep"], state="readonly", width=10).pack(side="left", padx=4)
        T.label(r3, "keep = never replace a value that is already there", T.TEXT_MUT, T.FONT_S).pack(side="left")
        ttk.Checkbutton(ed, text="Run even if an input cell is empty", variable=self.v_blank).grid(row=8, column=0, columnspan=4, sticky="w")
        ed.columnconfigure(3, weight=1)
        self.l_ex = T.label(ed, "", T.TEXT_MUT, T.FONT_S, anchor="w", justify="left", wraplength=540)
        self.l_ex.grid(row=9, column=0, columnspan=4, sticky="w", pady=(4, 0))
        bb = ttk.Frame(ed)
        bb.grid(row=10, column=0, columnspan=4, sticky="w", pady=(8, 2))
        self.b_save = T.button(bb, "Save changes", self.save, primary=True)
        self.b_save.pack(side="left", padx=(0, 6))
        self.b_reset = T.button(bb, "Reset to default", self.reset_one)
        self.b_reset.pack(side="left", padx=6)
        T.button(bb, "Show functions", self.show_functions, small=True).pack(side="left", padx=6)
        T.button(bb, "Open rules file", lambda: open_path(str(paths.LOGIC_USER if paths.LOGIC_USER.exists() else paths.LOGIC_DEFAULT)), small=True).pack(side="left")

        tf = T.labelframe(f, "Test on real data")
        tf.pack(fill="x", padx=8, pady=6)
        row = ttk.Frame(tf)
        row.pack(fill="x")
        self.test_n = tk.IntVar(value=1)
        T.label(row, "Link #").pack(side="left")
        ttk.Spinbox(row, from_=1, to=100000, width=7, textvariable=self.test_n).pack(side="left", padx=4)
        T.button(row, "Test", self.test, small=True).pack(side="left")
        T.label(row, "  uses the text above (saved or not)", T.TEXT_MUT, T.FONT_S).pack(side="left")
        self.out = T.textbox(tf, height=8, width=30, wrap="word")
        self.out.pack(fill="x", pady=(4, 0))
        self.out.configure(state="disabled")
        self._set_state(False)

    def _rewrap(self, width: int):
        w = max(240, width - 50)
        for lbl in (self.d_title, self.d_dict, self.banner_txt, self.note, self.l_ex):
            lbl.configure(wraplength=w)

    def _set_state(self, on: bool):
        for w in (self.b_save, self.b_reset):
            w.configure(state="normal" if on else "disabled")

    # ------------------------------------------------------------------ list
    def _status(self, rule: Rule, pending) -> str:
        if self.state.rule_problems(rule):
            return ST_BAD
        if rule.name in pending:
            return ST_CONFIRM
        if rule.name in self.state.lib.user_rules:
            return ST_MINE
        return ST_OK

    def refresh_examples(self):
        s = self.state
        self._examples, self._ex_info = {}, None
        if s.profile is None or not s.all_loaded():
            self.ex_lbl.configure(text="")
            return
        try:
            n = s.n_examples()
            idx = max(0, min(n - 1, int(self.example_n.get()) - 1))
            self._examples, self._ex_info = s.eval_example(idx)
            link = self._examples.get("Vendor Link ID", (None,))[0]
            self.ex_lbl.configure(text=f"{link}   (of {n:,} output rows)" if link else f"(of {n:,} output rows)")
        except Exception as e:
            self.ex_lbl.configure(text=f"examples unavailable: {e}")
        self.refresh()

    def refresh(self):
        s = self.state
        sel = self.tree.selection()
        keep = sel[0] if sel else self.sel_iid
        self.tree.delete(*self.tree.get_children())
        tpl = s.schemas.get("template")
        if not tpl:
            self.summary.configure(text="Load the four files first (tab 1).")
            return
        pending = set(s.lib.pending_confirmation())
        rules = s.lib.column_rules()
        fcols = s.formula_columns()
        q = self.filter.get().strip().lower()
        n_ok = n_bad = 0
        for i, c in enumerate(tpl.columns, 1):
            r = rules.get(c.label_id)
            if r:
                st = self._status(r, pending)
                ex = self._examples.get(c.label_id)
                exs = "" if not self._examples else ("(blank)" if ex is None or ex[0] is None else to_text(ex[0])[:30])
                if ex and any(f[2] == "error" for f in ex[1]):
                    exs = "! " + exs
                src, status = describe(s, r), st
                n_ok += st in (ST_OK, ST_MINE)
                n_bad += st in (ST_BAD, ST_CONFIRM)
            elif c.label_id in fcols:
                src, exs, st, status = "formula inside the template (kept as it is)", "", ST_FORMULA, ST_FORMULA
            else:
                src, exs, st, status = "not filled by this tool (manual / other team)", "", ST_MANUAL, ST_MANUAL
            if self.only_confirm.get() and st not in (ST_CONFIRM, ST_BAD):
                continue
            if q and q not in (c.label_id + " " + src).lower():
                continue
            self.tree.insert("", "end", iid="c:" + c.label_id, values=(i, c.label_id, src, exs, status), tags=(st,))
        helpers = [r for r in s.lib.rules.values() if not r.column]
        if helpers and not self.only_confirm.get():
            self.tree.insert("", "end", iid="sep", values=("", "Helper rules (used by other rules)", "", "", ""), tags=("sep",))
            for r in sorted(helpers, key=lambda x: x.name):
                if q and q not in (r.name + r.description).lower():
                    continue
                st = self._status(r, pending)
                self.tree.insert("", "end", iid="r:" + r.name, values=("", r.name, r.description[:60], "", st), tags=(st,))
        self.summary.configure(text=f"{len(rules)} columns filled by rules  |  {len(pending)} need your confirmation  |  {n_bad} to review")
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)

    # ------------------------------------------------------------------ selection / editor
    def _rule_for(self, iid: str):
        if iid.startswith("c:"):
            return self.state.lib.column_rules().get(iid[2:]), iid[2:]
        if iid.startswith("r:"):
            return self.state.lib.rules.get(iid[2:]), iid[2:]
        return None, None

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel or sel[0] == "sep":
            return
        iid = sel[0]
        if iid == self.sel_iid:
            return
        if self.cur_rule is not None and self.snapshot is not None:
            try:
                if self._collect().to_yaml_dict() != self.snapshot:
                    if not messagebox.askyesno("Unsaved changes", "You changed this rule but did not save it.\nDiscard the changes?"):
                        self.tree.selection_set(self.sel_iid)
                        return
            except Exception:
                pass
        self.sel_iid = iid
        rule, label = self._rule_for(iid)
        self.show(rule, label)

    def show(self, rule, label):
        s = self.state
        for w in (self.banner, self.note):
            w.pack_forget()
        if rule is None:
            self.cur_rule, self.snapshot = None, None
            info = s.dict_info(label) if label else None
            fcols = s.formula_columns()
            self.d_title.configure(text=label or "")
            msg = ("This column is calculated by a formula that lives in the template. The tool keeps it and copies it into new rows."
                   if label in fcols else "This column is not filled by this tool: it belongs to another team or is entered by hand.")
            self.d_dict.configure(text=msg + (f"\n\nTemplate description: {info.get('description', '')}\nExample: {info.get('example', '')}" if info else ""))
            self._set_state(False)
            self._clear_editor()
            return
        self.cur_rule = rule
        self._set_state(True)
        info = s.dict_info(rule.column) if rule.column else None
        self.d_title.configure(text=(rule.column or rule.name) + ("" if rule.column else "   (helper rule)"))
        lines = []
        if info:
            lines.append(f"Owner: {info.get('owner', '')}   |   Type: {info.get('type', '')}   |   Entry: {info.get('entry', '')}")
            if info.get("description"):
                lines.append("Template says: " + info["description"])
            if info.get("example"):
                lines.append("Template example: " + info["example"])
            if info.get("remark"):
                lines.append("Template remark: " + info["remark"])
        self.d_dict.configure(text="\n".join(lines))
        pending = rule.name in s.lib.pending_confirmation()
        if pending:
            self.banner_txt.configure(text="NEEDS YOUR CONFIRMATION\n\n" + (rule.evidence or "Please check this rule."))
            self.banner.pack(fill="x", padx=8, pady=6, after=self.d_dict)
        elif rule.evidence:
            self.note.configure(text="Note: " + rule.evidence)
            self.note.pack(fill="x", padx=8, pady=4, after=self.d_dict)
        self.v_desc.set(rule.description)
        self.v_kind.set(rule.kind)
        self.v_upd.set(rule.update)
        self.v_req.set(rule.required)
        self.v_blank.set(rule.allow_blank_inputs)
        self._set_text(self.t_expr, rule.expression)
        self.l_expr.configure(text="Input" if rule.type != "expression" else "Logic")
        for w in (self.l_tab, self.t_tab, self.l_def, self.f_def):
            w.grid_remove()
        if rule.type == "patterns":
            self.l_tab.configure(text="Patterns\n(first match wins)\nregex => result")
            self.l_tab.grid(row=3, column=0, sticky="nw")
            self.t_tab.grid(row=3, column=1, columnspan=3, sticky="ew", padx=4, pady=2)
            self._set_text(self.t_tab, "\n".join(f"{p['match']}  =>  {p['result']}" for p in rule.patterns))
        elif rule.type == "map":
            self.l_tab.configure(text="Table\nkey = value")
            self.l_tab.grid(row=3, column=0, sticky="nw")
            self.t_tab.grid(row=3, column=1, columnspan=3, sticky="ew", padx=4, pady=2)
            self._set_text(self.t_tab, "\n".join(f"{k} = {v}" for k, v in rule.table.items()))
        if rule.type in ("patterns", "map"):
            self.l_def.grid(row=5, column=0, sticky="w")
            self.f_def.grid(row=5, column=1, columnspan=3, sticky="w", padx=4)
            if not rule.has_default:
                self.v_dm.set("error"); self.v_dtext.set("")
            elif rule.default == "@input":
                self.v_dm.set("keep"); self.v_dtext.set("")
            else:
                self.v_dm.set("value"); self.v_dtext.set(to_text(rule.default))
        self.l_ex.configure(text=("Format example:  " + rule.example) if rule.example else "")
        self.b_reset.configure(text="Reset to default" if rule.name in s.lib.defaults else "Delete my rule",
                               state="normal" if (rule.name in s.lib.user_rules) else "disabled")
        refs = ["Link Info", "NE Site", "FE Site", "NE Route", "FE Route", "Channel"]
        self.cb_ref["values"] = refs
        self.v_ref.set(refs[0])
        self._ref_changed()
        self._set_text(self.out, "")
        self.out.configure(state="disabled")
        self.snapshot = self._collect().to_yaml_dict()

    def _clear_editor(self):
        self.v_desc.set("")
        self._set_text(self.t_expr, "")
        self._set_text(self.out, "")
        self.out.configure(state="disabled")
        for w in (self.l_tab, self.t_tab, self.l_def, self.f_def):
            w.grid_remove()
        self.l_ex.configure(text="")

    def _set_text(self, w, s):
        w.configure(state="normal")
        w.delete("1.0", "end")
        w.insert("1.0", s)

    def _ref_changed(self):
        role = self.state.ref_role(self.v_ref.get())
        if self.v_ref.get() == "Channel":
            labels = ["Near End", "Far End"]
        else:
            sch = self.state.schemas.get(role) if role else None
            labels = sch.labels() if sch else []
        self.cb_lab["values"] = labels
        if self.v_lab.get() not in labels:
            self.v_lab.set(labels[0] if labels else "")

    def insert_ref(self):
        if self.v_ref.get() and self.v_lab.get():
            self.t_expr.insert("insert", f"[{self.v_ref.get()}.{self.v_lab.get()}]")
            self.t_expr.focus_set()

    def _collect(self) -> Rule:
        r = self.cur_rule
        if r is None:
            raise ValueError("No rule selected")
        expr = self.t_expr.get("1.0", "end").strip()
        table, pats = dict(r.table), [dict(p) for p in r.patterns]
        has_def, default = r.has_default, r.default
        if r.type == "patterns":
            pats = []
            for ln in self.t_tab.get("1.0", "end").splitlines():
                ln = ln.strip()
                if not ln or ln.startswith("#"):
                    continue
                if "=>" not in ln:
                    raise ValueError(f"Pattern line needs  regex  =>  result :  '{ln}'")
                m, res = ln.split("=>", 1)
                pats.append({"match": m.strip(), "result": res.strip()})
            if not pats:
                raise ValueError("The pattern table is empty.")
        if r.type == "map":
            table = {}
            for ln in self.t_tab.get("1.0", "end").splitlines():
                ln = ln.strip()
                if not ln or ln.startswith("#"):
                    continue
                if "=" not in ln:
                    raise ValueError(f"Table line needs  key = value :  '{ln}'")
                k, v = ln.split("=", 1)
                table[k.strip()] = v.strip()
            if not table:
                raise ValueError("The table is empty.")
        if r.type in ("patterns", "map"):
            mode = self.v_dm.get()
            has_def, default = (False, None) if mode == "error" else ((True, "@input") if mode == "keep" else (True, self.v_dtext.get()))
        return dataclasses.replace(r, description=self.v_desc.get().strip(), expression=expr, table=table, patterns=pats,
                                   has_default=has_def, default=default, allow_blank_inputs=self.v_blank.get(), kind=self.v_kind.get(),
                                   required=self.v_req.get(), update=self.v_upd.get())

    # ------------------------------------------------------------------ actions
    def save(self):
        try:
            rule = self._collect()
        except ValueError as e:
            messagebox.showerror("Rule not saved", str(e))
            return
        probs = self.state.rule_problems(rule)
        hard = [p for p in probs if "syntax" in p or "unknown function" in p or "circle" in p or "no such rule" in p or "needs the rule name" in p
                or "bad pattern" in p or "empty" in p or "Unclosed" in p or "Missing" in p or "must look like" in p]
        if hard:
            messagebox.showerror("Rule not saved", "\n".join(hard))
            return
        if probs and not messagebox.askyesno("Check this rule", "\n".join(probs[:6]) + "\n\nSave anyway?"):
            return
        try:
            self.state.lib.set_rule(rule)
        except Exception as e:
            messagebox.showerror("Save failed", str(e))
            return
        self.state.rules_changed()
        self.app.rules_changed()
        self.sel_iid = None
        self.refresh_examples()
        self.tree.selection_set(self._iid_of(rule))
        messagebox.showinfo("Saved", f"'{rule.name}' saved and confirmed.\nThe previous version is kept in config/logic_history.\nThe next run uses the new logic.")

    def _iid_of(self, rule):
        return ("c:" + rule.column) if rule.column else ("r:" + rule.name)

    def reset_one(self):
        r = self.cur_rule
        if not r:
            return
        what = "Reset this rule to the shipped default?" if r.name in self.state.lib.defaults else "Delete your rule?"
        if messagebox.askyesno("Reset", what):
            if r.name in self.state.lib.defaults:
                self.state.lib.reset(r.name)
            else:
                self.state.lib.delete_custom(r.name)
            self.state.rules_changed()
            self.app.rules_changed()
            iid = self.sel_iid
            self.sel_iid = None
            self.refresh_examples()
            if iid and self.tree.exists(iid):
                self.tree.selection_set(iid)

    def reset_all(self):
        if self.state.lib.user_rules and messagebox.askyesno(
                "Reset ALL", f"Throw away your {len(self.state.lib.user_rules)} changed rule(s) and go back to the shipped defaults?\n"
                             "(A backup of your file is kept in config/logic_history.)"):
            self.state.lib.reset_all()
            self.state.rules_changed()
            self.app.rules_changed()
            self.sel_iid = None
            self.refresh_examples()
        elif not self.state.lib.user_rules:
            messagebox.showinfo("Reset", "You have not changed any rule - nothing to reset.")

    def confirm_one(self):
        if self.cur_rule:
            self.state.lib.confirm(self.cur_rule.name)
            self.state.rules_changed()
            self.app.rules_changed()
            iid = self.sel_iid
            self.sel_iid = None
            self.refresh()
            if iid and self.tree.exists(iid):
                self.tree.selection_set(iid)

    def confirm_all(self):
        pend = self.state.lib.pending_confirmation()
        if not pend:
            messagebox.showinfo("Confirm", "Nothing is waiting for confirmation.")
            return
        d = tk.Toplevel(self)
        d.title("Confirm uncertain rules")
        d.configure(bg=T.SURFACE)
        d.geometry("760x560")
        d.transient(self.winfo_toplevel())
        T.label(d, "Read each point. Confirm only if the logic is right - otherwise close this window and edit the rule.", T.TEXT_SUB,
                wraplength=720, justify="left").pack(anchor="w", padx=12, pady=8)
        txt = T.textbox(d, height=24, width=90, wrap="word")
        txt.pack(fill="both", expand=True, padx=12)
        for n in pend:
            r = self.state.lib.rules[n]
            txt.insert("end", f"{r.column or n}\n   logic: {r.expression}\n   {r.evidence}\n\n")
        txt.configure(state="disabled")

        def go():
            for n in pend:
                self.state.lib.confirm(n)
            self.state.rules_changed()
            self.app.rules_changed()
            d.destroy()
            self.sel_iid = None
            self.refresh()
        T.button(d, f"I have read all {len(pend)} - confirm them", go, primary=True).pack(pady=10)

    def test(self):
        try:
            rule = self._collect()
            if self.state.profile is None:
                raise ValueError("Load the four files first (tab 1).")
            lines = self.state.test_rule(rule, int(self.test_n.get()) - 1)
        except (ValueError, LogicError) as e:
            lines = [f"Cannot test: {e}"]
        except Exception as e:
            lines = [f"Unexpected error: {type(e).__name__}: {e}"]
        self._set_text(self.out, "\n".join(lines))
        self.out.configure(state="disabled")

    def show_functions(self):
        d = tk.Toplevel(self)
        d.title("Functions you can use in a rule")
        d.configure(bg=T.SURFACE)
        d.geometry("820x520")
        d.transient(self.winfo_toplevel())
        txt = T.textbox(d, height=24, width=100, wrap="word")
        txt.pack(fill="both", expand=True, padx=10, pady=10)
        txt.insert("end", "Column reference:  [Name.Column label]   Names: Link Info, NE Site, FE Site, NE Route, FE Route, Channel\n"
                          "Use == for equals, 'and' / 'or', quotes around text.  A rule is not evaluated when one of its inputs is empty "
                          "(the cell is flagged) unless 'Run even if an input cell is empty' is ticked.\n\n")
        for sig, desc in FUNCTION_HELP:
            txt.insert("end", f"{sig}\n     {desc}\n")
        txt.configure(state="disabled")
