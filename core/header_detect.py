"""Finds the header band (single or multi-level, merged cells included) and extracts labels."""
import hashlib
import re
from datetime import date, datetime
from typing import Dict, List, Optional, Sequence, Tuple

from .models import ColumnInfo, FileSchema
from .normalize import clean_label, is_blank, label_key
from .reader import SheetData, col_letter

_NUMLIKE = re.compile(r"^[-+]?\d+([.,]\d+)?%?$")
WINDOW = 40


def _shape(v) -> str:
    if is_blank(v):
        return ""
    if isinstance(v, bool):
        return "B"
    if isinstance(v, (int, float)):
        return "N"
    if isinstance(v, (date, datetime)):
        return "D"
    out: List[str] = []
    for ch in str(v).strip():
        t = "A" if ch.isupper() else "a" if ch.islower() else "9" if ch.isdigit() else ch
        if not out or out[-1] != t:
            out.append(t)
    return "".join(out)


def _sim(a: List[str], b: List[str]) -> float:
    tot = same = 0
    for x, y in zip(a, b):
        if x or y:
            tot += 1
            same += 1 if x == y else 0
    return same / tot if tot else 0.0


class _Row:
    __slots__ = ("n", "strs", "digs", "distinct", "shapes")

    def __init__(self, vals: Sequence):
        cells = [v for v in vals if not is_blank(v)]
        self.n = len(cells)
        self.strs = sum(1 for v in cells if isinstance(v, str) and not _NUMLIKE.match(v.strip()))
        self.digs = sum(1 for v in cells
                        if not isinstance(v, str) or any(ch.isdigit() for ch in v))
        self.distinct = len({clean_label(v).casefold() for v in cells})
        self.shapes = [_shape(v) for v in vals]


def _has_merge(sd: SheetData, r: int) -> bool:
    return any(mr <= r <= xr and (xc > mc or xr > mr) for mr, mc, xr, xc in sd.merged)


def detect_header(sd: SheetData, hint_leaves: Optional[Sequence[str]] = None,
                  window: int = WINDOW, is_template: bool = False) -> Tuple[int, int, float]:
    """Returns (first_header_row, last_header_row, confidence 0..1)."""
    top = min(window, sd.n_rows)
    if top == 0:
        return 1, 1, 0.0
    rows: Dict[int, _Row] = {r: _Row(sd.grid[r - 1]) for r in range(1, min(sd.n_rows, top + 10) + 1)}
    W = max((x.n for x in rows.values()), default=0)

    # 1) stored labels from an earlier run are the strongest evidence
    if hint_leaves:
        hints = {label_key(h) for h in hint_leaves if h}
        for r in range(1, top + 1):
            have = {label_key(v) for v in sd.grid[r - 1] if not is_blank(v)}
            if hints and len(hints & have) >= 0.7 * len(hints):
                return _extend_up(sd, rows, r, W), r, 1.0

    # 2) score every candidate row as "last header row"
    scores: List[Tuple[float, int]] = []
    for r in range(1, top + 1):
        st = rows[r]
        if st.n < (2 if W >= 2 else 1):
            continue
        following = [rows[k] for k in range(r + 1, min(sd.n_rows, r + 9) + 1) if rows[k].n >= 1][:6]
        if not following:
            # An EMPTY customer template: its header is simply the last filled row of the sheet.
            if not is_template:
                continue
        fill = st.n / W
        text_ratio = st.strs / st.n
        uniq = st.distinct / st.n
        digit_pen = st.digs / st.n
        base = fill * text_ratio * uniq * (1 - 0.5 * digit_pen)
        if not following:
            support, contrast = 0.6, 0.4
            scores.append((base * (0.5 + 0.5 * support) * (0.3 + contrast) * (1 - 0.002 * r), r))
            continue
        support = sum(min(1.0, f.n / st.n) for f in following) / len(following)
        sim_rf = sum(_sim(st.shapes, f.shapes) for f in following) / len(following)
        if len(following) >= 2:
            pairs = [_sim(following[i].shapes, following[i + 1].shapes) for i in range(len(following) - 1)]
            inner = sum(pairs) / len(pairs)
        else:
            inner = 1.0
        contrast = max(0.0, inner - sim_rf)
        score = base * (0.5 + 0.5 * support) * (0.3 + contrast) * (1 - 0.002 * r)
        scores.append((score, r))
    if not scores:
        return 1, 1, 0.0
    scores.sort(reverse=True)
    best, last = scores[0]
    first = _extend_up(sd, rows, last, W)
    rest = [s for s, r in scores[1:] if not (first <= r <= last)]
    second = rest[0] if rest else 0.0
    conf = best / (best + second) if (best + second) > 0 else 0.0
    if best < 0.05:
        conf = min(conf, 0.3)
    return first, last, round(conf, 3)


_TAG = re.compile(r"^[A-Za-z][A-Za-z &/]*\s*\|\s*[A-Za-z][A-Za-z &/]*$")


def is_tag_row(sd: SheetData, r: int) -> bool:
    """A row of ownership tags such as 'Vendor | List' / 'Auto | Calculated' under the header labels."""
    if r < 1 or r > sd.n_rows:
        return False
    cells = [str(v).strip() for v in sd.grid[r - 1] if not is_blank(v)]
    return len(cells) >= 3 and sum(1 for c in cells if _TAG.match(c)) >= 0.8 * len(cells)


def _extend_up(sd: SheetData, rows: Dict[int, _Row], last: int, W: int) -> int:
    """Add group-header rows (merged parent labels) sitting above the leaf header row."""
    first = last
    leaf_n = (rows.get(last) or _Row(sd.grid[last - 1])).n
    for _ in range(4):
        k = first - 1
        if k < 1:
            break
        st = rows.get(k) or _Row(sd.grid[k - 1])
        if st.n < 2 or st.distinct < 2:
            break                                  # empty row or a title spanning the whole width
        if st.strs / st.n < 0.8:
            break
        if not _has_merge(sd, k):
            break                                  # group headers are merged cells; otherwise stop
        if st.n < 0.6 * max(leaf_n, 1):
            break                                  # a title row covers only part of the width - not a header band
        first = k
    return first


def build_columns(sd: SheetData, first: int, last: int) -> List[ColumnInfo]:
    has_data = [False] * (sd.n_cols + 1)
    for r in range(last + 1, sd.n_rows + 1):
        row = sd.grid[r - 1]
        for c in range(1, sd.n_cols + 1):
            if not has_data[c] and not is_blank(row[c - 1]):
                has_data[c] = True
    raw: List[Tuple[int, List[str]]] = []
    for c in range(1, sd.n_cols + 1):
        parts: List[str] = []
        for r in range(first, last + 1):
            p = clean_label(sd.raw(r, c))
            if p and (not parts or parts[-1].casefold() != p.casefold()):
                parts.append(p)
        if not parts:
            if not has_data[c]:
                continue
            parts = [f"[Col {col_letter(c)}]"]
        raw.append((c, parts))
    leaf_count: Dict[str, int] = {}
    for _, parts in raw:
        leaf_count[parts[-1].casefold()] = leaf_count.get(parts[-1].casefold(), 0) + 1
    cols: List[ColumnInfo] = []
    seen: Dict[str, int] = {}
    for c, parts in raw:
        full = " | ".join(parts)
        # a plain leaf label ("Near End") whenever it is unique in the file; group path only to tell duplicates apart
        label = parts[-1] if leaf_count[parts[-1].casefold()] == 1 else full
        seen[label] = seen.get(label, 0) + 1
        label_id = label if seen[label] == 1 else f"{label} #{seen[label]}"
        cols.append(ColumnInfo(index=c, letter=col_letter(c), label_id=label_id,
                               label=full, path=parts, leaf=parts[-1]))
    return cols


def fingerprint(cols: Sequence[ColumnInfo]) -> str:
    return hashlib.sha256("\n".join(c.label_id for c in cols).encode("utf-8")).hexdigest()[:16]


def skip_meta_rows(sd: SheetData, header_last: int) -> Tuple[int, List[int]]:
    """Rows right under the header that are ownership tags ("Vendor | List"). Returns (next row, meta rows)."""
    r, meta = header_last + 1, []
    while is_tag_row(sd, r):
        meta.append(r)
        r += 1
    return r, meta


def first_data_row(sd: SheetData, header_last: int) -> int:
    r, _ = skip_meta_rows(sd, header_last)
    while r <= sd.n_rows and sd.row_blank(r):
        r += 1
    return r


def make_schema(alias: str, sd: SheetData, stored: Optional[FileSchema] = None,
                manual: Optional[Tuple[int, int]] = None, is_template: bool = False) -> FileSchema:
    """Create a schema. Priority: manual override > stored schema (if still valid) > auto-detect."""
    source = "auto"
    conf = 0.0
    if manual:
        first, last = manual
        source, conf = "manual", 1.0
    else:
        hint = [c.leaf for c in stored.columns] if stored and stored.columns else None
        first, last, conf = detect_header(sd, hint_leaves=hint, is_template=is_template)
        if hint and conf == 1.0:
            source = "stored"
    cols = build_columns(sd, first, last)
    _, meta = skip_meta_rows(sd, last)
    sch = FileSchema(alias=alias, path=sd.path, sheet=sd.sheet, header_first=first,
                     header_last=last, data_first=first_data_row(sd, last), columns=cols,
                     confidence=conf, header_source=source, fingerprint=fingerprint(cols), meta_rows=meta)
    if is_template:                                   # an (almost) empty template: data starts right under the header/tag rows
        sch.data_first = (meta[-1] if meta else last) + 1
    if stored:
        sch.propagate_merged = stored.propagate_merged
        sch.skip_hidden_rows = stored.skip_hidden_rows
    return sch


def diff_schema(old: Optional[FileSchema], new: FileSchema) -> Tuple[List[str], List[str]]:
    """(labels removed since stored, labels added since stored)."""
    if not old or not old.columns:
        return [], []
    o, n = set(old.labels()), set(new.labels())
    return sorted(o - n), sorted(n - o)
