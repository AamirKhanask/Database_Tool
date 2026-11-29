"""Shared application state: the four files, their labels, the logic rules, the settings."""
import difflib
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import paths
from core.engine import Engine
from core.header_detect import make_schema
from core.logic_engine import LogicError, LogicLibrary, Rule
from core.models import FileSchema, Mapping, Options, Profile
from core.normalize import label_key, to_text as to_text_
from core.preset import build_profile, expected_labels, load_preset, pick_sheet
from core.reader import SheetData, load_sheet
from core.template_info import dictionary_for, read_dictionary

ROLES = ["template", "Link Info", "Site Data", "Service Route"]
TITLES = {"template": "Customer template", "Link Info": "Link Information", "Site Data": "Site Data", "Service Route": "Service Route"}


class State:
    def __init__(self):
        paths.ensure_dirs()
        self.preset = load_preset(paths.PRESET_FILE)
        self.logic_error = ""
        try:
            self.lib = LogicLibrary(paths.LOGIC_DEFAULT, paths.LOGIC_USER, paths.LOGIC_HISTORY_DIR)
        except LogicError as e:
            self.logic_error = str(e)
            self.lib = LogicLibrary(Path("__none__"), None, None)
        self.files: Dict[str, str] = {r: "" for r in ROLES}
        self.sheets: Dict[str, SheetData] = {}
        self.schemas: Dict[str, FileSchema] = {}
        self.sheet_names: Dict[str, List[str]] = {}
        self.dictionary: Dict[str, Dict[str, str]] = {}
        self.profile: Optional[Profile] = None
        self.options = Options()
        self.output_dir = str(paths.DEFAULT_OUTPUT_DIR)
        self.mode = ""
        self.version = 0
        self._ex: Optional[Tuple[Any, Engine]] = None
        self.load_session()

    # ------------------------------------------------------------------ session
    def load_session(self):
        try:
            d = json.loads(paths.SESSION_FILE.read_text(encoding="utf-8"))
        except Exception:
            return
        self.files.update({k: v for k, v in d.get("files", {}).items() if k in ROLES})
        self.output_dir = d.get("output_dir", self.output_dir)
        o = d.get("options", {})
        self.options = Options(**{k: v for k, v in o.items() if k in Options.__dataclass_fields__})

    def save_session(self):
        try:
            paths.SESSION_FILE.write_text(json.dumps({"files": self.files, "output_dir": self.output_dir,
                                                      "options": self.options.__dict__}, indent=2), encoding="utf-8")
        except Exception:
            pass

    # ------------------------------------------------------------------ files
    def expected(self) -> Dict[str, Set[str]]:
        exp = expected_labels(self.preset, self.lib)
        exp["template"] = {r.column for r in self.lib.rules.values() if r.column}
        return exp

    def hint(self, role: str) -> str:
        if role == "template":
            return self.preset.get("template", {}).get("sheet_hint", "")
        return next((s["sheet_hint"] for s in self.preset["sources"] if s["alias"] == role), "")

    def load_role(self, role: str, path: str, sheet: Optional[str] = None,
                  progress: Callable[[float, str], None] = lambda p, m: None) -> Dict[str, Any]:
        """Worker-thread job: read one file, choose the right sheet, detect header rows and labels."""
        progress(5, f"Reading {Path(path).name} ...")
        names: List[str] = []
        if not sheet:
            sheet, names = pick_sheet(path, self.hint(role), self.expected().get(role, set()))
        sd = load_sheet(path, sheet)
        schema = make_schema(role, sd, is_template=(role == "template"))
        out = {"role": role, "path": path, "sheet": sd.sheet, "sheet_names": names or [sd.sheet], "sd": sd, "schema": schema}
        if role == "template":
            progress(70, "Reading the template's Fields Dictionary ...")
            out["dictionary"] = read_dictionary(path)
        progress(100, "Done")
        return out

    def apply_loaded(self, d: Dict[str, Any]):
        r = d["role"]
        self.files[r] = d["path"]
        self.sheets[r] = d["sd"]
        self.schemas[r] = d["schema"]
        self.sheet_names[r] = d["sheet_names"]
        if r == "template":
            self.dictionary = d.get("dictionary", {})
        self.rebuild()
        self.save_session()

    def replace_schema(self, role: str, schema: FileSchema):
        self.schemas[role] = schema
        self.rebuild()

    def loaded(self, role: str) -> bool:
        return role in self.schemas

    def all_loaded(self) -> bool:
        return all(r in self.schemas for r in ROLES)

    def missing_labels(self, role: str) -> List[str]:
        sch = self.schemas.get(role)
        if not sch:
            return []
        have = {label_key(c.label_id) for c in sch.columns}
        return sorted(l for l in self.expected().get(role, set()) if label_key(l) not in have)

    def suggest(self, role: str, label: str) -> str:
        sch = self.schemas.get(role)
        if not sch:
            return ""
        m = difflib.get_close_matches(label, sch.labels(), n=1, cutoff=0.6)
        return m[0] if m else ""

    # ------------------------------------------------------------------ profile / examples
    def rebuild(self):
        self.version += 1
        self._ex = None
        if self.all_loaded():
            others = {r: self.schemas[r] for r in ROLES if r != "template"}
            self.profile = build_profile(self.preset, self.lib, self.schemas["template"], others, self.options, self.output_dir)
        else:
            self.profile = None

    def rules_changed(self):
        self.version += 1
        self._ex = None
        self.rebuild()

    def example_engine(self) -> Engine:
        key = (self.version, self.lib.sha)
        if self._ex is None or self._ex[0] != key:
            eng = Engine(self.profile, self.lib)
            eng.attach({"template": self.sheets["template"], **{r: self.sheets[r] for r in ROLES if r != "template"}})
            eng.build_indexes()
            eng._entries_cache = eng._entries()
            self._ex = (key, eng)
        return self._ex[1]

    def n_examples(self) -> int:
        return len(self.example_engine()._entries_cache)

    def eval_example(self, idx: int):
        """{column: (value, [flags])} for one output row (the whole rule set)."""
        eng = self.example_engine()
        r0, near, far = eng._entries_cache[idx]
        active = eng._active()
        values, ctx, flags = eng.eval_row(r0, active, (near, far))
        out = {}
        for k, (m, tc) in enumerate(active):
            out[m.column] = (values[k], [f for f in flags if f[0] == k])
        return out, (r0, near, far)

    def test_rule(self, rule: Rule, idx: int) -> List[str]:
        """Evaluate a (possibly unsaved) rule on one real row and describe inputs + result."""
        eng = self.example_engine()
        n = len(eng._entries_cache)
        if not 0 <= idx < n:
            raise ValueError(f"Choose a link between 1 and {n}.")
        r0, near, far = eng._entries_cache[idx]
        cr = self.lib.compile_rule(rule)
        eng.compiled[rule.name] = cr
        eng._cur_row, eng._chan = r0, {"Near End": near, "Far End": far}
        ctx, fails, picks = eng.row_context(r0)
        lines = [f"Output row {idx + 1}  =  row {r0} of the Link Information file", ""]
        for j, f in fails.items():
            lines.append(f"{j}: {f[1]}")
        lines.append("Inputs:")
        for ref, label in cr.refs:
            if ref == "Channel":
                lines.append(f"  [{ref}.{label}] = {(near if label == 'Near End' else far)!r}")
                continue
            row = ctx.get(ref)
            if not row:
                lines.append(f"  [{ref}.{label}] = (no matching row)")
                continue
            src = eng.sources[eng.ref_source[ref]]
            col = src.col(label)
            lines.append(f"  [{ref}.{label}] = {'(column not found)' if col is None else repr(src.value(row, col))}   (row {row})")
        flags: list = []
        m = Mapping(column="__test__", logic=rule.name, kind=rule.kind)
        res = eng._logic(m, ctx, fails, picks, 0, flags)
        from core.engine import coerce_kind
        res, warn = coerce_kind(res, rule.kind)
        lines += ["", f"RESULT: {res!r}" if res is not None else "RESULT: (blank)"]
        for _, code, sev, detail in flags:
            lines.append(f"FLAG {sev.upper()} {code}: {detail}")
        if warn:
            lines.append(f"FLAG WARN: {warn}")
        return lines

    # ------------------------------------------------------------------ rule helpers for the Mapping page
    def ref_role(self, ref: str) -> Optional[str]:
        for j in self.preset.get("joins", []):
            if j["name"] == ref:
                return j["target"]
        return ref if ref in ROLES else None

    def rule_problems(self, rule: Rule) -> List[str]:
        try:
            cr = self.lib.compile_rule(rule)
        except LogicError as e:
            return [str(e)]
        probs: List[str] = []
        for ref, label in cr.refs:
            if ref == "Channel":
                if label not in ("Near End", "Far End"):
                    probs.append(f"[Channel.{label}] - use Near End or Far End")
                continue
            role = self.ref_role(ref)
            if role is None:
                probs.append(f"'{ref}' is not a file name (use Link Info, NE Site, FE Site, NE Route, FE Route, Channel)")
                continue
            sch = self.schemas.get(role)
            if sch and label_key(label) not in {label_key(c.label_id) for c in sch.columns}:
                probs.append(f"column '{label}' not found in the {TITLES.get(role, role)} file")
        tpl = self.schemas.get("template")
        if rule.column and tpl and label_key(rule.column) not in {label_key(c.label_id) for c in tpl.columns}:
            probs.append(f"template column '{rule.column}' not found in the template")
        return probs

    def formula_columns(self) -> Set[str]:
        """Template columns the template itself calculates (ownership tag row says 'Calculated')."""
        tpl, sd = self.schemas.get("template"), self.sheets.get("template")
        out: Set[str] = set()
        if tpl and sd and tpl.meta_rows:
            for c in tpl.columns:
                if "calculated" in to_text_(sd.raw(tpl.meta_rows[0], c.index)).lower():
                    out.add(c.label_id)
        return out

    def dict_info(self, column: str) -> Optional[Dict[str, str]]:
        return dictionary_for(column, self.dictionary) if self.dictionary else None
