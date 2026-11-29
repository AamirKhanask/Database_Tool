"""Independent second pass over the OUTPUT file and the SOURCE files."""
import warnings
import zipfile
from typing import Any, Dict, List, Set, Tuple

from lxml import etree
from openpyxl import load_workbook

from .engine import CHANNEL, Engine, RunResult, clean_tx_freq, coerce_kind, file_sha256
from .header_detect import build_columns
from .logic_engine import LogicLibrary
from .normalize import NULL_TOKENS, is_blank, normalize_key
from .reader import load_sheet
from .xlsx_edit import NS, _Q, ApplyResult, split_ref, untouched_report


def _same(a: Any, b: Any) -> bool:
    if is_blank(a) and is_blank(b):
        return True
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    if num(a) and num(b):
        return abs(a - b) <= 1e-9 * max(1.0, abs(a))
    return type(a) == type(b) and a == b


class _Problems:
    def __init__(self, cap: int = 20):
        self.items: List[str] = []
        self.cnt: Dict[str, int] = {}
        self.cap = cap

    def add(self, cat: str, msg: str):
        self.cnt[cat] = self.cnt.get(cat, 0) + 1
        if self.cnt[cat] <= self.cap:
            self.items.append(msg)

    def finish(self) -> List[str]:
        for cat, c in self.cnt.items():
            if c > self.cap:
                self.items.append(f"... and {c - self.cap} more '{cat}' problems")
        return self.items


def _rows_xml(zf: zipfile.ZipFile, part: str):
    parser = etree.XMLParser(huge_tree=True, remove_blank_text=False, resolve_entities=False)
    root = etree.fromstring(zf.read(part), parser)
    return root, {int(r.get("r")): r for r in root.find(_Q("sheetData"))}


def _cells_of(row) -> Dict[int, bytes]:
    return {split_ref(c.get("r"))[0]: etree.tostring(c) for c in row}


class _Fresh:
    """A brand-new read of a source file; shares no state with the run."""

    def __init__(self, src):
        s = src.schema
        self.sd = load_sheet(s.path, s.sheet, check_formulas=False)
        self.idx = {c.label_id: c.index for c in build_columns(self.sd, s.header_first, s.header_last)}
        self.prop, self.src = s.propagate_merged, src

    def _col(self, run_col: int) -> int:
        return self.idx[self.src.col_label(run_col)]

    def value(self, r: int, run_col: int):
        v = self.sd.value(r, self._col(run_col), self.prop)
        if isinstance(v, str):
            s = v.strip()
            return None if (s == "" or s.lower() in NULL_TOKENS) else s
        return v

    def text(self, r: int, run_col: int) -> str:
        s = self.sd.text(r, self._col(run_col), self.prop).strip()
        return "" if s.lower() in NULL_TOKENS else s


def verify_output(eng: Engine, res: RunResult, plan, ar: ApplyResult, src_path: str, out_path: str, sheet_part: str,
                  lib: LogicLibrary, progress=lambda p, m: None, lo: float = 82, hi: float = 96) -> List[str]:
    P = _Problems()
    span = hi - lo
    prog = lambda f, m: progress(lo + span * f, m)

    # 1) input files unchanged while we worked
    prog(0.0, "Verifying: input files unchanged ...")
    for path, h in eng.file_hashes.items():
        if file_sha256(path) != h:
            P.add("input", f"Input file changed while the tool was running: {path}")
    if file_sha256(src_path) != eng.file_hashes.get(src_path, file_sha256(src_path)):
        P.add("input", "The template file itself changed while the tool was running")

    # 2) package: only the worksheet part and workbook.xml may differ
    prog(0.05, "Verifying: file package is intact ...")
    rep = untouched_report(src_path, out_path, sheet_part)
    if not rep["same_part_list"]:
        P.add("package", "The list of parts inside the file changed")
    if not rep["other_parts_identical"]:
        P.add("package", f"Unexpected parts changed: {[x for x in rep['changed_parts'] if x not in (sheet_part, 'xl/workbook.xml')]}")

    # 3) inside the worksheet: nothing outside the intended cells changed
    prog(0.12, "Verifying: every untouched row and cell is identical ...")
    with zipfile.ZipFile(src_path) as a, zipfile.ZipFile(out_path) as b:
        oroot, orows = _rows_xml(a, sheet_part)
        nroot, nrows = _rows_xml(b, sheet_part)
    targeted: Dict[int, Set[int]] = {op.row: set(op.values) for op in plan.ops}
    for r, row in orows.items():
        nr = nrows.get(r)
        if nr is None:
            P.add("rows", f"Row {r} of the template disappeared")
            continue
        if r not in targeted:
            if etree.tostring(row) != etree.tostring(nr):
                P.add("rows", f"Row {r} changed although nothing was meant to be written there")
        else:
            oc, nc = _cells_of(row), _cells_of(nr)
            for col, xml in oc.items():
                if col in targeted[r]:
                    continue
                if nc.get(col) != xml:
                    P.add("cells", f"Cell {etree.fromstring(xml).get('r')} changed but was not targeted")
            for col in nc:
                if col not in oc and col not in targeted[r]:
                    P.add("cells", f"Unexpected new cell in row {r}, column {col}")
    extra = set(nrows) - set(orows)
    if extra != set(ar.created_rows):
        P.add("rows", f"New rows differ from the plan: {sorted(extra)[:5]} vs {sorted(ar.created_rows)[:5]}")
    skip = {_Q("sheetData"), _Q("dimension"), _Q("autoFilter")}
    o_other = [etree.tostring(e) for e in oroot if e.tag not in skip]
    n_other = [etree.tostring(e) for e in nroot if e.tag not in skip]
    if o_other != n_other:
        P.add("sheet", "Sheet settings (views, validations, formats, merges ...) are not identical")

    # 4) read the output back with a DIFFERENT reader and compare every written value
    prog(0.30, "Verifying: reading the new file back ...")
    wanted = sorted(targeted)
    if wanted:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = load_workbook(out_path, read_only=True, data_only=False)
            try:
                ws = wb[eng.template.schema.sheet]
                actual: Dict[int, tuple] = {}
                wset = set(wanted)
                for r, row in enumerate(ws.iter_rows(min_row=wanted[0], max_row=wanted[-1], values_only=True), start=wanted[0]):
                    if r in wset:
                        actual[r] = row
            finally:
                wb.close()
        checked = 0
        for op in plan.ops:
            row = actual.get(op.row, ())
            for col, exp in op.values.items():
                act = row[col - 1] if col - 1 < len(row) else None
                if isinstance(act, str) and act.startswith("=") and not (isinstance(exp, str) and exp.startswith("=")):
                    continue                                    # a formula of the template was (correctly) kept
                checked += 1
                if not _same(exp, act):
                    P.add("readback", f"Row {op.row}, column {col}: expected {exp!r} but the file holds {act!r}")
    n_formulas = sum(len(nrows[r].findall(".//" + _Q("f"))) for r in ar.created_rows if r in nrows)
    if n_formulas != ar.formulas_copied:
        P.add("formula", f"New rows hold {n_formulas} formula cell(s) but {ar.formulas_copied} were expected")
    # 5) a complete second run from freshly loaded files must give the identical result
    prog(0.45, "Verifying: independent second computation from freshly loaded files ...")
    lib2 = LogicLibrary(lib.default_path, lib.user_path)
    eng2 = Engine(eng.p, lib2)
    eng2.load(0, 1)
    eng2.validate()
    eng2.build_indexes(0, 1)
    res2 = eng2.process(0, 1)
    if res2.entries != res.entries:
        P.add("rerun", "The second computation produced a different list of rows")
    elif res2.values != res.values:
        for i, (x, y) in enumerate(zip(res.values, res2.values)):
            if x != y:
                k = next(k for k in range(len(x)) if x[k] != y[k])
                P.add("rerun", f"Output row {i + 1}, {res.active[k][0].column}: first run {x[k]!r}, second run {y[k]!r}")

    # 6) direct copies and join keys re-read from the source files
    prog(0.70, "Verifying: direct copies and id matches against the source files ...")
    fresh: Dict[str, _Fresh] = {a: _Fresh(s) for a, s in eng.sources.items()}
    ref_idx = {n: k for k, n in enumerate(res.refs)}
    pure = []
    for k, (m, tc) in enumerate(res.active):
        cr = eng.compiled.get(m.logic)
        if cr is not None and cr.pure_ref and len(cr.refs) == 1 and cr.refs[0][0] != CHANNEL:
            pure.append((k, m, cr.refs[0]))
    n = len(res.values)
    ex = eng.p.expansion
    if ex:                                           # the per-frequency rows, re-derived from a fresh read of the link file
        fs = fresh[ex["ref"]]
        src = eng.sources[ex["ref"]]
        for i, (r0, near, far) in enumerate(res.entries):
            a = clean_tx_freq(fs.text(r0, src.col(ex["near"])))
            b = clean_tx_freq(fs.text(r0, src.col(ex["far"])))
            if near not in (a if len(a) > 1 else a[:1] or [""]) or (len(a) <= 1 and near != (a[0] if a else "")):
                P.add("direct", f"Output row {i + 1}: near-end frequency {near!r} is not in the source list {a}")
            if far and far not in b:
                P.add("direct", f"Output row {i + 1}: far-end frequency {far!r} is not in the source list {b}")
    for i in range(n):
        ctx = res.ctx[i]
        for j in eng.p.joins:
            row = ctx[ref_idx[j.name]]
            if not row:
                continue
            fa = fresh[eng.ref_source[j.from_ref]]
            ft = fresh[j.target]
            fs = eng.sources[eng.ref_source[j.from_ref]]
            a = [fa.text(ctx[ref_idx[j.from_ref]], fs.col(x)) for x in j.from_labels]
            t = [ft.text(row, eng.sources[j.target].col(x)) for x in j.to_labels]
            ok = False
            for norm in [j.normalizer] + ([j.fallback] if j.fallback else []):
                x1 = [normalize_key(v, norm) for v in a]
                x2 = [normalize_key(v, norm) for v in t]
                if j.unordered:
                    x1, x2 = sorted(x1), sorted(x2)
                ok = ok or x1 == x2
            if not ok:
                P.add("join", f"Output row {i + 1}: join '{j.name}' matched {a} with {t}")
        for k, m, (ref, label) in pure:
            r_ = ctx[ref_idx[ref]]
            if not r_:
                continue
            fr = fresh[eng.ref_source[ref]]
            src = eng.sources[eng.ref_source[ref]]
            exp, _ = coerce_kind(fr.value(r_, src.col(label)), "text" if m.as_text else m.kind)
            if not _same(exp, res.values[i][k]):
                P.add("direct", f"Output row {i + 1}, {m.column}: source {ref} row {r_} holds {exp!r}, output has {res.values[i][k]!r}")
    prog(1.0, f"Verified {len(res.values):,} rows")
    return P.finish()
