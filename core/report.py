"""Audit trail: Excel report (summary, changes, flags, rules) + CSV with the source of EVERY written cell."""
import csv
from datetime import datetime
from pathlib import Path
from typing import Any, List

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from .engine import CHANNEL, ERROR, NEAR, Engine, RunResult
from .logic_engine import LogicLibrary, rule_hash
from .normalize import to_text


def _row_of(plan, i):
    return plan.row_of.get(i)


def _src_addr(eng: Engine, res: RunResult, i: int, ref: str, label: str) -> str:
    if ref == CHANNEL:
        ex = eng.p.expansion or {}
        src = eng.sources.get(ex.get("ref"))
        if not src:
            return ""
        lab = ex["near"] if label == NEAR else ex["far"]
        col = src.col(lab)
        r0 = res.entries[i][0]
        return f"{Path(src.schema.path).name}[{src.schema.sheet}]!{get_column_letter(col)}{r0} (item for this row)"
    alias = eng.ref_source.get(ref)
    src = eng.sources.get(alias) if alias else None
    if not src:
        return f"{ref}.{label}"
    ref_idx = {n: k for k, n in enumerate(res.refs)}
    row = res.ctx[i][ref_idx[ref]] if ref in ref_idx else 0
    col = src.col(label)
    if not row or col is None:
        return f"{ref}.{label}=NO ROW"
    return f"{Path(src.schema.path).name}[{src.schema.sheet}]!{get_column_letter(col)}{row}"


def write_provenance_csv(eng: Engine, res: RunResult, plan, ar, path: str, lib: LogicLibrary = None):
    first_col_cache = {}
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["output_cell", "template_column", "value", "rule", "source_cells"])
        lib = lib or eng.lib
        for i, vals in enumerate(res.values):
            sheet_row = _row_of(plan, i)
            if sheet_row is None:
                continue
            for k, (m, tc) in enumerate(res.active):
                v = vals[k]
                if v is None:
                    continue
                cr = eng.compiled.get(m.logic) or lib.compile(m.logic)
                srcs = " ; ".join(_src_addr(eng, res, i, r, l) for r, l in cr.refs)
                w.writerow([f"{get_column_letter(tc)}{sheet_row}", m.column, to_text(v), m.logic, srcs])


def write_audit_xlsx(eng: Engine, res: RunResult, plan, ar, path: str, out_file: str, verify_problems: List[str],
                     verified: bool, elapsed: float, status: str, lib: LogicLibrary):
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Summary")
    ws.append(["MW Design Database Filler - audit report"])
    ws.append(["Run time", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
    ws.append(["Status", status])
    ws.append(["Elapsed (s)", round(elapsed, 1)])
    ws.append(["Output file", out_file])
    ws.append(["Mode", "Update matching rows + add new ones" if plan.mode == "update" else "Add all as new rows at the end"])
    ws.append(["Links read", res.driver_rows])
    ws.append(["Output rows computed", len(res.values)])
    ws.append(["New rows added", plan.new_rows, f"from sheet row {plan.first_new_row}"])
    ws.append(["Existing rows updated", plan.updated_rows, f"{len(plan.changes)} cell(s) changed (see 'Changes')"])
    ws.append(["Existing rows already up to date", plan.unchanged_rows])
    ws.append(["Rows not written (ambiguous / duplicate)", plan.skipped_rows])
    ws.append(["Template rows of updated links with no new counterpart (left untouched)", plan.stale_rows])
    ws.append(["Existing values kept because the new value was blank", plan.kept_existing])
    ws.append(["Existing values protected by a 'keep existing' rule", plan.protected])
    ws.append(["Template formulas kept (cells not overwritten)", ar.kept_formula])
    ws.append(["Formulas copied into new rows", ar.formulas_copied])
    ws.append(["ERROR flags (cells needing review)", res.error_count()])
    ws.append(["WARNING flags", res.warn_count()])
    ws.append(["Independent verification", ("PASSED" if verified and not verify_problems else "FAILED" if verified else "not run")])
    ws.append(["Logic rules fingerprint", lib.sha])
    ws.append([])
    ws.append(["File", "Role", "Sheet", "Header rows", "Data starts", "Labels", "SHA-256"])
    allsrc = [("Template", eng.template)] + [(a, s) for a, s in eng.sources.items()]
    for alias, s in allsrc:
        sc = s.schema
        ws.append([sc.path, alias, sc.sheet, f"{sc.header_first}-{sc.header_last}", sc.data_first, len(sc.columns), eng.file_hashes.get(sc.path, "")])
    ws.append([])
    ws.append(["Checks and notes"])
    for it in eng.issues:
        ws.append([it.severity.upper(), it.message])
    for n in eng.notes:
        ws.append(["NOTE", n])
    for s in eng.sources.values():
        for n in s.notes:
            ws.append(["NOTE", n])
    for pb in verify_problems:
        ws.append(["VERIFY", pb])

    ws = wb.create_sheet("Changes")
    ws.append(["Sheet row", "Vendor Link ID", "Column", "Old value", "New value", "Note"])
    id_col = eng.template.col("Vendor Link ID")
    for row, col, old, new in plan.changes[:500000]:
        note = "same value - stored as text, now a number" if (to_text(old) == to_text(new)) else ""
        ws.append([row, to_text(eng.template.sd.value(row, id_col)) if id_col else "", col, to_text(old), to_text(new), note])

    ws = wb.create_sheet("Flags")
    ws.append(["Severity", "Code", "Vendor Link ID", "Sheet row", "Column", "Detail"])
    pos = next((k for k, (m, _) in enumerate(res.active) if m.column == "Vendor Link ID"), None)
    shown = 0
    for f in sorted(res.flags, key=lambda x: (x.severity != ERROR, x.row, x.col)):
        if shown >= 1_000_000:
            ws.append(["", "TRUNCATED", "", "", "", f"{len(res.flags) - shown} more flags not listed"])
            break
        link = to_text(res.values[f.row][pos]) if pos is not None else ""
        r = _row_of(plan, f.row)
        ws.append([f.severity.upper(), f.code, link, r if r else "(not written)",
                   res.active[f.col][0].column if f.col >= 0 else "", f.detail])
        shown += 1

    ws = wb.create_sheet("Columns")
    ws.append(["Template column", "Rule", "Logic", "Required", "Filled", "Blank", "Cells flagged"])
    for k, (m, tc) in enumerate(res.active):
        r = lib.rules.get(m.logic)
        ws.append([m.column, m.logic, r.expression if r else "", "yes" if m.required else "", res.filled[k], res.blank[k], res.flagged[k]])

    ws = wb.create_sheet("Rules")
    ws.append(["Rule", "Fills column", "Type", "Logic", "Changed by user", "Confirmed", "Fingerprint"])
    for name, r in sorted(lib.rules.items()):
        logic = r.expression if r.type == "expression" else (r.expression + "  | patterns: " + "; ".join(f"{p['match']} -> {p['result']}" for p in r.patterns) if r.type == "patterns" else r.expression)
        ws.append([name, r.column, r.type, logic, "yes" if name in lib.user_rules else "", "yes" if lib.confirmed.get(name) == rule_hash(r) else "", rule_hash(r)])
    wb.save(path)
