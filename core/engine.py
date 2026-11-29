"""Core engine: loads files, resolves labels, joins sheets, evaluates mappings/logic, records flags."""
import difflib
import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .header_detect import build_columns, detect_header, fingerprint, first_data_row, make_schema, skip_meta_rows
from .logic_engine import CompiledRule, LogicError, LogicLibrary
from .models import ColumnInfo, FileSchema, Join, Mapping, Profile
from .normalize import EXCEL_ERRORS, NORMALIZERS, NULL_TOKENS, clean_label, is_blank, label_key, normalize_key, to_text
from .reader import SheetData, load_sheet

ERROR, WARN, INFO = "error", "warn", "info"


class Cancelled(Exception):
    pass


def file_sha256(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


CHANNEL = "Channel"                      # pseudo source: the TX frequency of the current (expanded) output row
NEAR, FAR = "Near End", "Far End"


def clean_tx_freq(raw: str) -> List[str]:
    """main.py clean_tx_freq: split a list cell, drop _H/_V polarity suffixes, keep first occurrence of each value."""
    if not raw:
        return []
    out, seen = [], set()
    for p in (x.strip() for x in re.split(r"[,\n\r]+", raw) if x.strip()):
        f = re.sub(r"_[HVhv]$", "", p).strip()
        if f and f not in seen:
            seen.add(f)
            out.append(f)
    return out


def coerce_kind(v: Any, kind: str):
    """Write the value the way the template column expects it. -> (value, warning or None)"""
    if v is None or (isinstance(v, str) and v.strip() == ""):
        return None, None
    if kind == "text":
        return to_text(v), None
    if kind in ("number", "integer"):
        if isinstance(v, bool):
            return v, "a yes/no value in a number column"
        if isinstance(v, (int, float)):
            n = v
        else:
            s = str(v).strip()
            try:
                n = float(s)
            except ValueError:
                return s, f"'{s}' is not a number"
            if math.isnan(n) or math.isinf(n):
                return s, f"'{s}' is not a number"
        if n == int(n) and abs(n) < 1e15:
            return int(n), None
        return n, (f"{n} is not a whole number" if kind == "integer" else None)
    return v, None


@dataclass
class Issue:
    severity: str
    message: str


@dataclass
class Flag:
    row: int            # 0-based output row index (-1 = whole run)
    col: int            # index into RunResult.active (-1 = row level)
    severity: str
    code: str
    detail: str


class Source:
    """A loaded sheet + its resolved schema."""

    def __init__(self, schema: FileSchema, sd: SheetData):
        self.schema, self.sd = schema, sd
        self.col_by_id = {c.label_id: c.index for c in schema.columns}
        self.col_by_key: Dict[str, List[int]] = defaultdict(list)
        for c in schema.columns:
            self.col_by_key[label_key(c.label_id)].append(c.index)
        self.notes: List[str] = []
        self._rows: Optional[List[int]] = None

    def col(self, label: str) -> Optional[int]:
        """Exact label first; otherwise a UNIQUE case/space-insensitive match."""
        if label in self.col_by_id:
            return self.col_by_id[label]
        hits = self.col_by_key.get(label_key(label), [])
        return hits[0] if len(hits) == 1 else None

    def col_label(self, idx: int) -> str:
        for c in self.schema.columns:
            if c.index == idx:
                return c.label_id
        return f"col{idx}"

    def rows(self) -> List[int]:
        if self._rows is None:
            sch, sd = self.schema, self.sd
            leaf_keys = {c.index: label_key(c.leaf) for c in sch.columns}
            out, skipped_rep, skipped_hidden = [], 0, 0
            last = sd.last_data_row()
            for r in range(sch.data_first, last + 1):
                if sd.row_blank(r):
                    continue
                if sch.skip_hidden_rows and r in sd.hidden_rows:
                    skipped_hidden += 1
                    continue
                same = sum(1 for ci, k in leaf_keys.items() if k and label_key(to_text(sd.raw(r, ci))) == k)
                if leaf_keys and same >= max(2, 0.7 * len(leaf_keys)):
                    skipped_rep += 1                       # repeated header line inside the data
                    continue
                out.append(r)
            if skipped_rep:
                self.notes.append(f"{sch.alias}: {skipped_rep} repeated header row(s) inside the data were skipped")
            if skipped_hidden:
                self.notes.append(f"{sch.alias}: {skipped_hidden} hidden row(s) skipped (as configured)")
            self._rows = out
        return self._rows

    def value(self, r: int, col: int) -> Any:
        v = self.sd.value(r, col, self.schema.propagate_merged)
        if isinstance(v, str):                       # like the old tool: trim, and nan/none/nat/#n/a mean "empty"
            s = v.strip()
            return None if (s == "" or s.lower() in NULL_TOKENS) else s
        return v

    def text(self, r: int, col: int) -> str:
        s = self.sd.text(r, col, self.schema.propagate_merged).strip()
        return "" if s.lower() in NULL_TOKENS else s


class JoinIndex:
    """Looks up the matching row of another sheet.  Like the old tool: the exact id first, then the fallback form."""

    def __init__(self, src: Source, join: Join, cols: List[int]):
        self.join, self.src = join, src
        self.levels = [join.normalizer] + ([join.fallback] if join.fallback else [])
        self.indexes: List[Dict[Tuple[str, ...], List[int]]] = [dict() for _ in self.levels]
        self.blank_key_rows = 0
        for r in src.rows():
            raw = [src.text(r, c) for c in cols]
            if any(x == "" for x in raw):
                self.blank_key_rows += 1
                continue
            for lvl, norm in enumerate(self.levels):
                parts = [normalize_key(x, norm) for x in raw]
                if any(p == "" for p in parts):
                    continue
                key = tuple(sorted(parts)) if join.unordered else tuple(parts)
                self.indexes[lvl].setdefault(key, []).append(r)
        self.dup_keys = sum(1 for v in self.indexes[0].values() if len(self._distinct(v)) > 1)

    def _distinct(self, rows: List[int]) -> List[int]:
        """Rows that repeat the same content are one row (e.g. an id exported twice)."""
        seen, out = set(), []
        for r in rows:
            sig = tuple(self.src.sd.grid[r - 1])
            if sig not in seen:
                seen.add(sig)
                out.append(r)
        return out

    def lookup(self, raw_parts: List[str]) -> List[int]:
        for lvl, norm in enumerate(self.levels):
            parts = [normalize_key(x, norm) for x in raw_parts]
            key = tuple(sorted(parts)) if self.join.unordered else tuple(parts)
            rows = self.indexes[lvl].get(key)
            if rows:
                return self._distinct(rows)
        return []


def resolve_schema(alias: str, stored: FileSchema, sd: SheetData, is_template=False) -> Tuple[FileSchema, List[str]]:
    """Re-read the labels of a file against what the profile stored. Mappings follow LABELS, not letters."""
    notes: List[str] = []
    want = set(stored.labels())
    cols = build_columns(sd, stored.header_first, stored.header_last)
    have = {c.label_id for c in cols}
    first, last, conf, how = stored.header_first, stored.header_last, stored.confidence, stored.header_source
    if want and not want <= have and stored.header_source != "manual":
        f2, l2, c2 = detect_header(sd, hint_leaves=[c.leaf for c in stored.columns], is_template=is_template)
        cols2 = build_columns(sd, f2, l2)
        if want <= {c.label_id for c in cols2}:
            cols, first, last, conf, how = cols2, f2, l2, c2, "stored"
            notes.append(f"{alias}: header moved to rows {f2}-{l2} - labels re-located automatically")
    _, meta = skip_meta_rows(sd, last)
    sch = FileSchema(alias=alias, path=sd.path, sheet=sd.sheet, header_first=first, header_last=last,
                     data_first=first_data_row(sd, last), columns=cols, confidence=conf, header_source=how,
                     fingerprint=fingerprint(cols), propagate_merged=stored.propagate_merged,
                     skip_hidden_rows=stored.skip_hidden_rows, meta_rows=meta)
    if is_template:
        sch.data_first = (meta[-1] if meta else last) + 1
    removed = sorted(want - have) if want else []
    if want and removed and sch.header_source != "manual":
        pass
    return sch, notes


class Engine:
    def __init__(self, profile: Profile, library: LogicLibrary,
                 progress: Optional[Callable[[float, str], None]] = None,
                 cancel: Optional[Callable[[], bool]] = None):
        self.p = profile
        self.lib = library
        self._progress = progress or (lambda pct, msg: None)
        self._cancel = cancel or (lambda: False)
        self.template: Optional[Source] = None
        self.sources: Dict[str, Source] = {}
        self.indexes: Dict[str, JoinIndex] = {}
        self.ref_source: Dict[str, str] = {}
        self.issues: List[Issue] = []
        self.notes: List[str] = []
        self.compiled: Dict[str, CompiledRule] = {}
        self.file_hashes: Dict[str, str] = {}
        self._cur_row = 0
        self._chan: Dict[str, str] = {NEAR: "", FAR: ""}
        self._counts: Dict[Tuple[int, ...], Counter] = {}
        self._drows: Optional[List[int]] = None
        library.add_function("COUNT_SAME", self._count_same)

    # ------------------------------------------------------------------ driver rows / expansion / counts
    def _driver_rows(self) -> List[int]:
        if self._drows is None:
            drv = self.sources[self.p.driver]
            rows = drv.rows()
            if self.p.driver_key:
                kc = drv.col(self.p.driver_key)
                kept = [r for r in rows if kc is not None and not is_blank(drv.value(r, kc))]
                if len(kept) != len(rows):
                    drv.notes.append(f"{drv.schema.alias}: {len(rows) - len(kept)} row(s) without a '{self.p.driver_key}' were skipped")
                rows = kept
            self._drows = rows
        return self._drows

    def _entries(self) -> List[Tuple[int, str, str]]:
        """One output row per driver row - or per TX frequency when the cell lists several (main.py behaviour)."""
        rows, ex = self._driver_rows(), self.p.expansion
        if not ex:
            return [(r, "", "") for r in rows]
        src = self.sources[ex["ref"]]
        cn, cf = src.col(ex["near"]), src.col(ex["far"])
        out: List[Tuple[int, str, str]] = []
        for r in rows:
            a, b = clean_tx_freq(src.text(r, cn)), clean_tx_freq(src.text(r, cf))
            if len(a) > 1:
                for i in range(max(len(a), len(b))):
                    out.append((r, a[i] if i < len(a) else "", b[i] if i < len(b) else ""))
            else:
                out.append((r, a[0] if a else "", b[0] if b else ""))
        return out

    def _count_same(self, *labels):
        drv = self.sources[self.p.driver]
        cols = [drv.col(str(x)) for x in labels]
        if not cols or any(c is None for c in cols):
            raise LogicError(f"COUNT_SAME: column not found in {drv.schema.alias}: {', '.join(map(str, labels))}")
        key = tuple(cols)
        cnt = self._counts.get(key)
        if cnt is None:
            cnt = Counter()
            for r in self._driver_rows():
                t = tuple(drv.text(r, c) for c in cols)
                if all(t):
                    cnt[t] += 1
            self._counts[key] = cnt
        cur = tuple(drv.text(self._cur_row, c) for c in cols)
        return cnt.get(cur, 0) if all(cur) else 0

    # ------------------------------------------------------------------ helpers
    def _check_cancel(self):
        if self._cancel():
            raise Cancelled()

    def progress(self, pct: float, msg: str):
        self._progress(pct, msg)

    # ------------------------------------------------------------------ loading
    def load(self, lo=0.0, hi=15.0):
        p = self.p
        jobs = ([("template", p.template)] if p.template else []) + [(s.alias, s) for s in p.sources]
        for n, (alias, stored) in enumerate(jobs):
            self._check_cancel()
            self.progress(lo + (hi - lo) * n / max(1, len(jobs)), f"Reading {Path(stored.path).name} [{stored.sheet}] ...")
            sd = load_sheet(stored.path, stored.sheet)
            is_t = alias == "template"
            sch, notes = resolve_schema(stored.alias, stored, sd, is_template=is_t)
            self.notes += notes
            self.file_hashes[stored.path] = file_sha256(stored.path)
            src = Source(sch, sd)
            if is_t:
                self.template = src
            else:
                self.sources[alias] = src
        self.ref_source = {p.driver: p.driver} if p.driver else {}
        for j in p.joins:
            self.ref_source[j.name] = j.target
        self.progress(hi, "Files loaded")

    # ------------------------------------------------------------------ validation
    def _suggest(self, label: str, src: Source) -> str:
        m = difflib.get_close_matches(label, src.schema.labels(), n=3, cutoff=0.5)
        return f" Closest labels: {', '.join(m)}" if m else ""

    def validate(self) -> List[Issue]:
        P, add = self.p, []
        I = lambda sev, msg: add.append(Issue(sev, msg))
        if not self.template:
            I(ERROR, "No customer template selected.")
            self.issues = add
            return add
        if not P.sources:
            I(ERROR, "No input files added.")
        if not P.driver or P.driver not in self.sources:
            I(ERROR, "Choose which input file drives the rows (Files tab -> 'One output row per row of').")
        names = [s.alias for s in P.sources]
        for a in names:
            if any(ch in a for ch in ".[]") or not a.strip():
                I(ERROR, f"Alias '{a}' may not be empty or contain  . [ ]")
        if len(set(names)) != len(names):
            I(ERROR, "Two input files have the same alias.")
        # file level notes
        for alias, src in ([("template", self.template)] + list(self.sources.items())):
            sd, sch = src.sd, src.schema
            if sch.header_source == "auto" and sch.confidence < 0.5:
                I(WARN, f"{alias}: header row detection confidence is low ({sch.confidence:.0%}) - confirm it in the Labels tab.")
            if sd.uncached_formulas:
                I(WARN, f"{alias}: {sd.uncached_formulas} formula cell(s) have no stored result - open the file in Excel, save it, and reload.")
            if sd.error_cells:
                I(WARN, f"{alias}: contains {sd.error_cells} Excel error cell(s) (#N/A, #REF! ...) - such cells will be flagged, never copied.")
            hr = [r for r in sd.hidden_rows if r >= sch.data_first]
            if hr:
                I(WARN, f"{alias}: {len(hr)} hidden row(s) in the data area - they are {'SKIPPED' if sch.skip_hidden_rows else 'INCLUDED'}.")
            if sd.hidden_cols:
                I(INFO, f"{alias}: {len(sd.hidden_cols)} hidden column(s) - hidden columns are still readable by label.")
        # joins
        seen_refs = {P.driver} if P.driver else set()
        for j in P.joins:
            if j.name in names or j.name in [x.name for x in P.joins if x is not j]:
                I(ERROR, f"Join name '{j.name}' clashes with a file alias or another join.")
            if any(ch in j.name for ch in ".[]") or not j.name.strip():
                I(ERROR, f"Join name '{j.name}' may not be empty or contain  . [ ]")
            if j.target not in self.sources:
                I(ERROR, f"Join '{j.name}': target file '{j.target}' not loaded."); continue
            if j.from_ref not in seen_refs:
                I(ERROR, f"Join '{j.name}': starts from '{j.from_ref}' which is not the driver or an earlier join.")
                seen_refs.add(j.name); continue
            if j.normalizer not in NORMALIZERS or (j.fallback and j.fallback not in NORMALIZERS):
                I(ERROR, f"Join '{j.name}': unknown key normalizer '{j.normalizer}'/'{j.fallback}'.")
            if not j.from_labels or len(j.from_labels) != len(j.to_labels):
                I(ERROR, f"Join '{j.name}': needs the same number (>=1) of key columns on both sides.")
            else:
                fs, ts = self.sources[self.ref_source[j.from_ref]], self.sources[j.target]
                for a in j.from_labels:
                    if fs.col(a) is None:
                        I(ERROR, f"Join '{j.name}': key column '{a}' not found in {fs.schema.alias}.{self._suggest(a, fs)}")
                for b in j.to_labels:
                    if ts.col(b) is None:
                        I(ERROR, f"Join '{j.name}': key column '{b}' not found in {ts.schema.alias}.{self._suggest(b, ts)}")
            seen_refs.add(j.name)
        if P.driver in self.sources:
            drv = self.sources[P.driver]
            if P.driver_key and drv.col(P.driver_key) is None:
                I(ERROR, f"{P.driver}: key column '{P.driver_key}' not found.{self._suggest(P.driver_key, drv)}")
            ex = P.expansion
            if ex:
                es = self.sources.get(ex.get("ref"))
                for k in ("near", "far"):
                    if es is None or es.col(ex.get(k, "")) is None:
                        I(ERROR, f"{ex.get('ref')}: frequency column '{ex.get(k)}' not found.{self._suggest(ex.get(k, ''), es) if es else ''}")
        # mappings
        tcols = self.template.schema
        used_cols: Dict[int, str] = {}
        active = 0
        for m in P.mappings:
            mode = m.mode()
            tc = self.template.col(m.column)
            if mode == "none":
                continue
            active += 1
            if tc is None:
                I(ERROR, f"Template column '{m.column}' no longer exists in the template.{self._suggest(m.column, self.template)}"); continue
            if tc in used_cols:
                I(ERROR, f"Template column '{m.column}' is mapped twice.")
            used_cols[tc] = m.column
            if "#" in m.column.rsplit(" ", 1)[-1] and m.column.rsplit(" ", 1)[-1].startswith("#"):
                I(WARN, f"Template label '{m.column}' is duplicated in the template - check it is the intended column ({tc}).")
            nset = sum(1 for x in (m.logic, m.constant != "", bool(m.ref or m.label)) if x)
            if nset > 1:
                I(ERROR, f"'{m.column}': choose ONE of  file+label / logic / fixed value."); continue
            if mode == "direct":
                if m.ref not in self.ref_source:
                    I(ERROR, f"'{m.column}': file/join '{m.ref}' does not exist."); continue
                src = self.sources.get(self.ref_source[m.ref])
                if not src:
                    I(ERROR, f"'{m.column}': source '{self.ref_source[m.ref]}' not loaded."); continue
                if src.col(m.label) is None:
                    I(ERROR, f"'{m.column}': label '{m.label}' not found in {src.schema.alias}.{self._suggest(m.label, src)}")
                elif m.label not in src.col_by_id:
                    I(INFO, f"'{m.column}': label matched '{m.label}' ignoring case/spacing.")
                if src and sum(1 for c in src.schema.columns if c.label == m.label.split(' #')[0]) > 1:
                    I(WARN, f"'{m.column}': label '{m.label}' appears more than once in {src.schema.alias} - verify it is the right column.")
            elif mode == "logic":
                try:
                    cr = self.lib.compile(m.logic)
                    self.compiled[m.logic] = cr
                    for ref, label in cr.refs:
                        if ref == CHANNEL:
                            if label not in (NEAR, FAR):
                                I(ERROR, f"Logic {m.logic}: [{ref}.{label}] - use [{CHANNEL}.{NEAR}] or [{CHANNEL}.{FAR}].")
                            continue
                        if ref not in self.ref_source:
                            I(ERROR, f"Logic {m.logic}: [{ref}.{label}] - '{ref}' is not a file or join name."); continue
                        src = self.sources.get(self.ref_source[ref])
                        if src and src.col(label) is None:
                            I(ERROR, f"Logic {m.logic}: label '{label}' not found in {src.schema.alias}.{self._suggest(label, src)}")
                except LogicError as e:
                    I(ERROR, f"'{m.column}': {e}")
        if active == 0:
            I(ERROR, "Nothing is mapped yet.")
        unmapped = [c.label_id for c in tcols.columns if c.index not in used_cols]
        if unmapped:
            I(INFO, f"{len(unmapped)} template column(s) have no mapping and will stay empty: " + ", ".join(unmapped[:12]) + ("..." if len(unmapped) > 12 else ""))
        # template state
        sd = self.template.sd
        idxs = list(used_cols)
        for mr, mc, xr, xc in sd.merged:
            if xr >= tcols.data_first and any(mc <= c <= xc for c in idxs):
                I(ERROR, f"The template has merged cells in its data area (rows {mr}-{xr}, col {mc}-{xc}); unmerge them first.")
        self.issues = add
        return add

    # ------------------------------------------------------------------ joins
    def build_indexes(self, lo=15.0, hi=20.0):
        for n, j in enumerate(self.p.joins):
            self._check_cancel()
            self.progress(lo + (hi - lo) * n / max(1, len(self.p.joins)), f"Indexing {j.target} for join '{j.name}' ...")
            ts = self.sources[j.target]
            cols = [ts.col(b) for b in j.to_labels]
            self.indexes[j.name] = JoinIndex(ts, j, cols)
            ji = self.indexes[j.name]
            if ji.dup_keys:
                self.issues.append(Issue(WARN if j.on_duplicate == "error" else INFO,
                                         f"Join '{j.name}': {ji.dup_keys} key(s) occur on several rows of {j.target} "
                                         f"(policy: {j.on_duplicate}). Rows hitting them are "
                                         f"{'flagged and left blank' if j.on_duplicate == 'error' else 'resolved by policy and flagged'}."))
            if ji.blank_key_rows:
                self.issues.append(Issue(INFO, f"Join '{j.name}': {ji.blank_key_rows} row(s) of {j.target} have a blank key and cannot be matched."))
        self.progress(hi, "Indexes ready")

    def _resolve_join(self, j: Join, ctx: Dict[str, Optional[int]]):
        """-> (row or None, (code, detail) or None, warn_pick or None)"""
        from_row = ctx.get(j.from_ref)
        if not from_row:
            return None, ("JOIN_UPSTREAM", f"join '{j.name}' not attempted: '{j.from_ref}' has no matching row"), None
        fs = self.sources[self.ref_source[j.from_ref]]
        raw = [fs.text(from_row, fs.col(a)) for a in j.from_labels]
        if any(x == "" for x in raw):
            return None, ("JOIN_KEY_BLANK", f"join '{j.name}': key is blank in {j.from_ref} row {from_row}"), None
        rows = self.indexes[j.name].lookup(raw)
        key = " + ".join(raw)
        if not rows:
            return None, ("JOIN_NO_MATCH", f"join '{j.name}': key '{key}' not found in {j.target}"), None
        if len(rows) == 1:
            return rows[0], None, None
        shown = ", ".join(str(x) for x in rows[:6])
        if j.on_duplicate == "error":
            return None, ("JOIN_DUPLICATE", f"join '{j.name}': key '{key}' is on {len(rows)} rows of {j.target} (rows {shown}) - not guessed"), None
        pick = rows[0] if j.on_duplicate == "first" else rows[-1]
        return pick, None, ("JOIN_DUP_PICKED", f"join '{j.name}': key '{key}' on {len(rows)} rows ({shown}); used row {pick} ({j.on_duplicate})")

    # ------------------------------------------------------------------ one row (also used by the logic tester)
    def _active(self) -> List[Tuple[Mapping, int]]:
        out = []
        for m in self.p.mappings:
            if m.mode() != "none":
                tc = self.template.col(m.column)
                if tc is not None:
                    out.append((m, tc))
        return out

    def row_context(self, r0: int):
        """Resolve all joins for one driver row -> (ctx, fails, picks)."""
        P = self.p
        ctx: Dict[str, Optional[int]] = {P.driver: r0}
        fails: Dict[str, Tuple[str, str]] = {}
        picks: Dict[str, Tuple[str, str]] = {}
        for j in P.joins:
            row, fail, pick = self._resolve_join(j, ctx)
            ctx[j.name] = row
            if fail:
                fails[j.name] = fail
            if pick:
                picks[j.name] = pick
        return ctx, fails, picks

    def attach(self, sheets: Dict[str, SheetData]):
        """Use already-loaded sheets (GUI tester) instead of reading the files again."""
        P = self.p
        self.template = Source(P.template, sheets["template"])
        self.sources = {s.alias: Source(s, sheets[s.alias]) for s in P.sources}
        self.ref_source = {P.driver: P.driver} if P.driver else {}
        for j in P.joins:
            self.ref_source[j.name] = j.target

    def eval_row(self, r0: int, active, chan: Tuple[str, str] = ("", "")):
        self._cur_row = r0
        self._chan = {NEAR: chan[0], FAR: chan[1]}
        ctx, fails, picks = self.row_context(r0)
        values: List[Any] = []
        flags: List[Tuple[int, str, str, str]] = []
        for k, (m, tc) in enumerate(active):
            mode = m.mode()
            v: Any = None
            if mode == "constant":
                v = m.constant
            elif mode == "direct":
                v = self._direct(m, ctx, fails, picks, k, flags)
            else:
                v = self._logic(m, ctx, fails, picks, k, flags)
            v, warn = coerce_kind(v, "text" if m.as_text else m.kind)
            if warn:
                flags.append((k, "NOT_A_NUMBER", WARN, f"{m.column}: {warn}"))
            if is_blank(v):
                v = None
                if m.required and not any(f[0] == k and f[1] != "JOIN_DUP_PICKED" for f in flags):
                    flags.append((k, "REQUIRED_BLANK", ERROR, "required column is blank"))
            values.append(v)
        return values, ctx, flags

    def _sev(self, ref: str, code: str) -> str:
        j = self.p.join(ref)
        return WARN if (j and j.missing == "warn" and code in ("JOIN_NO_MATCH", "JOIN_UPSTREAM")) else ERROR

    def _direct(self, m, ctx, fails, picks, k, flags):
        if m.ref in fails:
            code, detail = fails[m.ref]
            flags.append((k, code, self._sev(m.ref, code), detail))
            return None
        row = ctx.get(m.ref)
        if not row:
            flags.append((k, "JOIN_UPSTREAM", ERROR, f"'{m.ref}' has no matching row"))
            return None
        if m.ref in picks:
            flags.append((k, picks[m.ref][0], WARN, picks[m.ref][1]))
        src = self.sources[self.ref_source[m.ref]]
        col = src.col(m.label)
        v = src.value(row, col)
        if isinstance(v, str) and v.strip() in EXCEL_ERRORS:
            flags.append((k, "SRC_EXCEL_ERROR", ERROR, f"{src.schema.alias} row {row} / '{m.label}' contains {v.strip()}"))
            return None
        if m.as_text and not is_blank(v):
            v = src.text(row, col)
        return v

    def _logic(self, m, ctx, fails, picks, k, flags):
        cr = self.compiled.get(m.logic) or self.lib.compile(m.logic)
        vals: Dict[Tuple[str, str], Any] = {}
        for ref, label in cr.refs:
            if ref == CHANNEL:
                vals[(ref, label)] = self._chan.get(label, "") or None
                continue
            if ref in fails:
                flags.append((k, "LOGIC_INPUT_UNRESOLVED", self._sev(ref, fails[ref][0]), f"{m.logic}: input [{ref}.{label}] unavailable - {fails[ref][1]}"))
                return None
            row = ctx.get(ref)
            if not row:
                flags.append((k, "LOGIC_INPUT_UNRESOLVED", ERROR, f"{m.logic}: '{ref}' has no matching row"))
                return None
            if ref in picks:
                flags.append((k, picks[ref][0], WARN, picks[ref][1]))
            src = self.sources[self.ref_source[ref]]
            v = src.value(row, src.col(label))
            if isinstance(v, str) and v.strip() in EXCEL_ERRORS:
                flags.append((k, "SRC_EXCEL_ERROR", ERROR, f"{m.logic}: [{ref}.{label}] contains {v.strip()}"))
                return None
            vals[(ref, label)] = v
        if not cr.blank_ok:
            blanks = [f"[{r}.{l}]" for (r, l), v in vals.items() if is_blank(v)]
            if blanks:
                flags.append((k, "LOGIC_BLANK_INPUT", ERROR, f"{m.logic}: blank input {', '.join(blanks)} - not evaluated"))
                return None
        try:
            out = cr.evaluate(lambda r, l: vals[(r, l)])
        except LogicError as e:
            flags.append((k, "LOGIC_ERROR", ERROR, f"{m.logic}: {e}"))
            return None
        return out

    # ------------------------------------------------------------------ whole run
    def process(self, lo=20.0, hi=70.0) -> "RunResult":
        active = self._active()
        driver = self.sources[self.p.driver]
        entries = self._entries()
        rows = entries
        res = RunResult(active=active, columns=[self.template.schema.columns[0]] * 0)
        res.refs = [self.p.driver] + [j.name for j in self.p.joins]
        res.driver_rows = len(self._driver_rows())
        res.entries = entries
        res.filled = [0] * len(active)
        res.blank = [0] * len(active)
        res.flagged = [0] * len(active)
        intern: Dict[str, str] = {}
        t0, last_emit = time.time(), 0.0
        n = len(rows)
        for i, (r0, near, far) in enumerate(rows):
            if i % 200 == 0:
                self._check_cancel()
                now = time.time()
                if now - last_emit > 0.15:
                    last_emit = now
                    rate = i / max(now - t0, 1e-6)
                    eta = (n - i) / rate if rate else 0
                    self.progress(lo + (hi - lo) * i / max(n, 1),
                                  f"Filling row {i:,} of {n:,}   ({rate:,.0f} rows/s, ~{eta:,.0f}s left)")
            values, ctx, flags = self.eval_row(r0, active, (near, far))
            res.values.append(values)
            res.ctx.append([ctx.get(x) or 0 for x in res.refs])
            for k, code, sev, detail in flags:
                detail = intern.setdefault(detail, detail)
                res.flags.append(Flag(i, k, sev, code, detail))
            flagged_cols = {f[0] for f in flags if f[2] == ERROR}
            for k, v in enumerate(values):
                if v is None:
                    res.blank[k] += 1
                else:
                    res.filled[k] += 1
                if k in flagged_cols:
                    res.flagged[k] += 1
        self.progress(hi, f"Computed {n:,} row(s)")
        return res


@dataclass
class RunResult:
    active: List[Tuple[Mapping, int]]
    columns: list = field(default_factory=list)
    refs: List[str] = field(default_factory=list)
    values: List[List[Any]] = field(default_factory=list)
    ctx: List[List[int]] = field(default_factory=list)
    flags: List[Flag] = field(default_factory=list)
    driver_rows: int = 0
    filled: List[int] = field(default_factory=list)
    blank: List[int] = field(default_factory=list)
    flagged: List[int] = field(default_factory=list)
    entries: List[Tuple[int, str, str]] = field(default_factory=list)   # (driver sheet row, near freq, far freq)

    def error_count(self) -> int:
        return sum(1 for f in self.flags if f.severity == ERROR)

    def warn_count(self) -> int:
        return sum(1 for f in self.flags if f.severity == WARN)

    def flag_summary(self) -> Dict[Tuple[str, str], int]:
        d: Dict[Tuple[str, str], int] = defaultdict(int)
        for f in self.flags:
            d[(f.code, f.severity)] += 1
        return dict(d)
