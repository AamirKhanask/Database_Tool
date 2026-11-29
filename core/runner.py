"""Run pipeline: read -> check -> compute -> plan (update / append) -> write (surgical) -> verify -> audit."""
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .engine import Cancelled, ERROR, INFO, WARN, Engine, Flag, Issue, RunResult
from .logic_engine import LogicError, LogicLibrary
from .models import Profile
from .normalize import is_blank, to_text
from .reader import ReaderError
from .template_info import ListChecker
from .xlsx_edit import ApplyResult, RowOp, SheetEditor, XlsxEditError


@dataclass
class Plan:
    ops: List[RowOp] = field(default_factory=list)
    op_out_index: List[int] = field(default_factory=list)          # output row index per op
    changes: List[Tuple[int, str, Any, Any]] = field(default_factory=list)   # (sheet row, column, old, new) - update mode
    new_rows: int = 0
    updated_rows: int = 0
    unchanged_rows: int = 0
    skipped_rows: int = 0
    kept_existing: int = 0           # new value blank -> existing cell value kept
    protected: int = 0               # rule set to "keep existing" and the cell already had a value
    stale_rows: int = 0              # template rows of an updated link that have no new counterpart
    mode: str = "append"
    first_new_row: int = 0
    row_of: Dict[int, int] = field(default_factory=dict)       # output row index -> sheet row
    tmpl_last: int = 0
    ref_row: Optional[int] = None


@dataclass
class RunSummary:
    ok: bool = False
    stage: str = ""
    message: str = ""
    issues: List[Issue] = field(default_factory=list)
    result: Optional[RunResult] = None
    engine: Optional[Engine] = None
    plan: Optional[Plan] = None
    output_path: str = ""
    audit_path: str = ""
    provenance_path: str = ""
    verify_problems: List[str] = field(default_factory=list)
    verified: bool = False
    elapsed: float = 0.0
    cancelled: bool = False
    dry_run: bool = False
    apply_result: Optional[ApplyResult] = None


def _key(v: Any) -> str:
    return to_text(v).strip().casefold()


def same_value(old: Any, new: Any) -> bool:
    if is_blank(old) and is_blank(new):
        return True
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    if num(old) and num(new):
        return abs(old - new) <= 1e-9 * max(1.0, abs(old))
    return type(old) == type(new) and old == new


def template_state(eng: Engine) -> Tuple[int, int]:
    """(last data row, number of existing data rows) of the template."""
    tpl = eng.template
    sd, first = tpl.sd, tpl.schema.data_first
    last = sd.last_data_row()
    n = sum(1 for r in range(first, last + 1) if not sd.row_blank(r)) if last >= first else 0
    return (last if last >= first else first - 1), n


def build_plan(eng: Engine, res: RunResult, mode: str, tmpl_last: int, formula_cells: set) -> Plan:
    P, tpl = eng.p, eng.template
    sd, first = tpl.sd, tpl.schema.data_first
    plan = Plan(mode=mode, tmpl_last=tmpl_last, ref_row=tmpl_last if tmpl_last >= first else None)
    plan.first_new_row = max(tmpl_last + 1, first)
    pos = {m.column: k for k, (m, _) in enumerate(res.active)}
    n = len(res.values)

    existing: Dict[Tuple[str, ...], List[int]] = defaultdict(list)
    kc: List[int] = []
    if mode == "update":
        missing = [k for k in P.update_keys if k not in pos or tpl.col(k) is None]
        if missing or not P.update_keys:
            raise ValueError("Update mode needs these columns to identify existing rows: " + ", ".join(P.update_keys or ["(none set)"]))
        kc = [tpl.col(k) for k in P.update_keys]
        for r in range(first, tmpl_last + 1):
            parts = tuple(_key(sd.value(r, c)) for c in kc)
            if parts[0]:
                existing[parts].append(r)

    next_row = plan.first_new_row
    seen_keys: Dict[Tuple[str, ...], int] = {}
    touched_links = set()
    matched_rows = set()
    for i in range(n):
        vals = res.values[i]
        row_values = {tc: vals[k] for k, (m, tc) in enumerate(res.active)}
        target: Optional[int] = None
        if mode == "update":
            key = tuple(_key(vals[pos[k]]) for k in P.update_keys)
            if key in seen_keys:
                res.flags.append(Flag(i, -1, ERROR, "DUPLICATE_KEY", f"{' + '.join(P.update_keys)} = {' + '.join(key)} appears twice in the new data (output rows {seen_keys[key] + 1} and {i + 1}) - second one not written"))
                plan.skipped_rows += 1
                continue
            seen_keys[key] = i
            rows = existing.get(key, [])
            if len(rows) > 1:
                res.flags.append(Flag(i, -1, ERROR, "AMBIGUOUS_MATCH", f"{len(rows)} template rows match {' + '.join(key)} (rows {', '.join(map(str, rows[:5]))}) - not written, never guessed"))
                plan.skipped_rows += 1
                continue
            target = rows[0] if rows else None
            touched_links.add(key[0])
        if target is None:
            op = RowOp(next_row, {tc: v for tc, v in row_values.items() if not is_blank(v)})
            plan.ops.append(op)
            plan.op_out_index.append(i)
            plan.row_of[i] = next_row
            plan.new_rows += 1
            next_row += 1
        else:
            matched_rows.add(target)
            plan.row_of[i] = target
            changed: Dict[int, Any] = {}
            for k, (m, tc) in enumerate(res.active):
                new, old = vals[k], sd.value(target, tc)
                if not is_blank(old) and eng.lib.rules[m.logic].update == "keep":
                    plan.protected += 1               # the rule says: keep what is already in an existing row
                    continue
                if is_blank(new):
                    if not is_blank(old):
                        plan.kept_existing += 1
                    continue
                if (target, tc) in formula_cells:
                    continue                      # a formula of the template is never overwritten
                if not same_value(old, new):
                    changed[tc] = new
                    plan.changes.append((target, m.column, old, new))
            if changed:
                plan.ops.append(RowOp(target, changed))
                plan.op_out_index.append(i)
                plan.updated_rows += 1
            else:
                plan.unchanged_rows += 1
    if mode == "update" and touched_links:
        for key, rows in existing.items():
            if key[0] in touched_links:
                plan.stale_rows += sum(1 for r in rows if r not in matched_rows)
    return plan


def analyze(profile: Profile, library: LogicLibrary, lists_cfg: Path, mode: str,
            progress: Callable[[float, str], None], cancel: Callable[[], bool]):
    """Everything up to (and including) the write plan. Returns (engine, result, plan, summary, editor)."""
    S = RunSummary()
    eng = Engine(profile, library, progress, cancel)
    S.engine = eng
    library.load()
    eng.load(0, 15)
    eng.validate()
    S.issues = eng.issues
    if any(i.severity == ERROR for i in eng.issues):
        S.stage, S.message = "validate", "Fix the errors listed below, then run again. Nothing was written."
        return eng, None, None, S, None
    pending = library.pending_confirmation()
    if pending:
        S.stage = "confirm"
        S.message = f"{len(pending)} uncertain rule(s) still need your confirmation (Mapping tab): " + ", ".join(pending[:6]) + ("..." if len(pending) > 6 else "")
        return eng, None, None, S, None
    tmpl_last, n_existing = template_state(eng)
    if n_existing and mode not in ("append", "update"):
        S.stage, S.message = "mode", f"The template already holds {n_existing:,} rows. Choose how to add the new data (update matching rows + add new, or only add new rows)."
        return eng, None, None, S, None
    mode = mode if mode in ("append", "update") else "append"
    eng.build_indexes(15, 20)
    S.issues = eng.issues
    res = eng.process(20, 60)
    progress(61, "Checking values against the template's lists ...")
    chk = ListChecker(profile.template.path, lists_cfg)
    for i, vals in enumerate(res.values):
        for k, (m, tc) in enumerate(res.active):
            msg = chk.check(m.column, vals[k])
            if msg:
                res.flags.append(Flag(i, k, WARN, "VALUE_NOT_IN_LIST", msg))
    progress(63, "Planning where each row goes ...")
    editor = SheetEditor(profile.template.path, profile.template.sheet)
    try:
        plan = build_plan(eng, res, mode, tmpl_last, editor.formula_cells())
    except ValueError as e:
        editor.close()
        S.stage, S.message = "plan", str(e)
        return eng, res, None, S, None
    return eng, res, plan, S, editor


def run(profile: Profile, library: LogicLibrary, out_dir: str, lists_cfg: Path, mode: str = "", dry_run: bool = False,
        progress: Callable[[float, str], None] = lambda p, m: None,
        cancel: Callable[[], bool] = lambda: False) -> RunSummary:
    from .report import write_audit_xlsx, write_provenance_csv
    from .verify import verify_output
    t0 = time.time()
    S = RunSummary(dry_run=dry_run)
    try:
        eng, res, plan, S0, editor = analyze(profile, library, lists_cfg, mode, progress, cancel)
        S0.dry_run = dry_run
        S = S0
        if res is None or plan is None:
            S.elapsed = time.time() - t0
            return S
        S.result, S.plan = res, plan
        S.issues = eng.issues
        if dry_run:
            editor.close()
            S.ok, S.stage = True, "dry"
            S.message = _summary_line(res, plan, dry=True)
            progress(100, "Dry run complete")
            S.elapsed = time.time() - t0
            return S
        if profile.options.strict and res.error_count():
            editor.close()
            S.stage = "strict"
            S.message = f"Strict mode: {res.error_count():,} error flag(s) found - output NOT written. See the flags."
            S.elapsed = time.time() - t0
            return S
        out_dir_p = Path(out_dir or ".")
        out_dir_p.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        tpl = Path(profile.template.path)
        out_file = out_dir_p / f"{tpl.stem}_filled_{stamp}{tpl.suffix}"
        progress(64, "Writing into the template file (only the filled cells change) ...")
        try:
            ar = editor.apply(plan.ops, plan.ref_row, lambda i, n: progress(64 + 16 * i / max(n, 1), f"Writing row {i:,} of {n:,} ..."))
            progress(81, "Saving the new file ...")
            editor.save(str(out_file), extend_filter=profile.options.extend_filter)
            sheet_part = editor.sheet_part
        finally:
            editor.close()
        S.apply_result, S.output_path = ar, str(out_file)
        if profile.options.verify:
            S.verify_problems = verify_output(eng, res, plan, ar, profile.template.path, str(out_file), sheet_part, library,
                                              progress, 82, 96)
            S.verified = True
        progress(96, "Writing the audit report ...")
        status = "COMPLETED" if not S.verify_problems else "COMPLETED - VERIFICATION FAILED"
        S.elapsed = time.time() - t0
        audit = out_dir_p / f"{tpl.stem}_audit_{stamp}.xlsx"
        write_audit_xlsx(eng, res, plan, ar, str(audit), str(out_file), S.verify_problems, S.verified, S.elapsed, status, library)
        S.audit_path = str(audit)
        if profile.options.full_provenance:
            prov = out_dir_p / f"{tpl.stem}_provenance_{stamp}.csv"
            write_provenance_csv(eng, res, plan, ar, str(prov))
            S.provenance_path = str(prov)
        S.ok = not S.verify_problems
        S.stage = "done"
        S.message = _summary_line(res, plan, ar=ar) + (
            "  Verification PASSED." if S.verified and not S.verify_problems else
            "  VERIFICATION FAILED - do not use this file, see the report." if S.verify_problems else "")
        progress(100, "Finished")
    except Cancelled:
        S.cancelled, S.stage = True, "cancelled"
        S.message = ("Cancelled by user. Nothing was written." if not S.output_path else
                     "Cancelled after the output file was saved - that file is complete but was NOT verified.")
    except ReaderError as e:
        S.stage, S.message = "load", str(e)
    except LogicError as e:
        S.stage, S.message = "logic", f"Problem in the logic rules: {e}"
    except XlsxEditError as e:
        S.stage, S.message = "write", f"Cannot edit the template: {e}"
    except Exception as e:
        import traceback
        S.stage, S.message = "crash", f"Unexpected error: {e}\n{traceback.format_exc()}"
    S.elapsed = time.time() - t0
    return S


def _summary_line(res: RunResult, plan: Plan, dry=False, ar: Optional[ApplyResult] = None) -> str:
    verb = "would be" if dry else "were"
    parts = []
    if plan.mode == "update":
        parts.append(f"{plan.updated_rows:,} existing row(s) {verb} updated ({len(plan.changes):,} cell(s) change)")
        parts.append(f"{plan.new_rows:,} new row(s) {verb} added")
        if plan.unchanged_rows:
            parts.append(f"{plan.unchanged_rows:,} already up to date")
    else:
        parts.append(f"{plan.new_rows:,} new row(s) {verb} added at row {plan.first_new_row}")
    parts.append(f"{res.error_count():,} cell(s) need review, {res.warn_count():,} warning(s)")
    return ("Dry run: " if dry else "Done: ") + "; ".join(parts) + "."
