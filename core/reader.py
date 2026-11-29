"""Reads an Excel/CSV sheet into a grid, expanding merged cells and keeping number formats."""
import csv
import re
import warnings
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .normalize import is_blank, to_text, EXCEL_ERRORS

SUPPORTED = (".xlsx", ".xlsm", ".csv")
_ZERO_FMT = re.compile(r"^0+$")


class ReaderError(Exception):
    pass


def list_sheets(path: str) -> List[str]:
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".csv":
        return ["csv"]
    if ext == ".xls":
        raise ReaderError("Old .xls format is not supported. Open it in Excel and use "
                          "Save As -> .xlsx (this avoids silent data conversion problems).")
    if ext not in SUPPORTED:
        raise ReaderError(f"Unsupported file type: {ext}")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = load_workbook(path, read_only=True, data_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


class SheetData:
    """grid is 0-based [row][col]; every public method uses 1-based sheet coordinates."""

    def __init__(self, path: str, sheet: str):
        self.path = path
        self.sheet = sheet
        self.grid: List[List[Any]] = []
        self.n_rows = 0
        self.n_cols = 0
        self.merged: List[Tuple[int, int, int, int]] = []    # min_r,min_c,max_r,max_c
        self.merged_filled: Set[Tuple[int, int]] = set()     # non-anchor merged positions
        self.fmt: Dict[Tuple[int, int], str] = {}            # non-General formats of numeric/date cells
        self.hidden_rows: Set[int] = set()
        self.hidden_cols: Set[int] = set()
        self.error_cells = 0
        self.uncached_formulas = 0

    # ---- access ---------------------------------------------------------
    def raw(self, r: int, c: int) -> Any:
        if r < 1 or c < 1 or r > self.n_rows or c > self.n_cols:
            return None
        return self.grid[r - 1][c - 1]

    def value(self, r: int, c: int, propagate: bool = True) -> Any:
        if not propagate and (r, c) in self.merged_filled:
            return None
        return self.raw(r, c)

    def text(self, r: int, c: int, propagate: bool = True) -> str:
        """Display text: numbers formatted like '00123' keep their zero padding."""
        v = self.value(r, c, propagate)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            f = self.fmt.get((r, c))
            if f and _ZERO_FMT.match(f) and float(v) == int(v) and v >= 0:
                return str(int(v)).zfill(len(f))
        return to_text(v)

    def row_blank(self, r: int, cols: Optional[range] = None) -> bool:
        row = self.grid[r - 1]
        rng = cols if cols is not None else range(1, self.n_cols + 1)
        return all(is_blank(row[c - 1]) for c in rng)

    def last_data_row(self) -> int:
        for r in range(self.n_rows, 0, -1):
            if not self.row_blank(r):
                return r
        return 0


def _pad(grid, n_cols):
    for row in grid:
        if len(row) < n_cols:
            row.extend([None] * (n_cols - len(row)))


def load_sheet(path: str, sheet: Optional[str] = None, check_formulas: bool = True) -> SheetData:
    p = Path(path)
    if not p.exists():
        raise ReaderError(f"File not found: {path}")
    ext = p.suffix.lower()
    if ext == ".csv":
        return _load_csv(p)
    if ext == ".xls":
        raise ReaderError("Old .xls format is not supported. Save it as .xlsx first.")
    if ext not in SUPPORTED:
        raise ReaderError(f"Unsupported file type: {ext}")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = load_workbook(str(p), data_only=True)
    except Exception as e:
        raise ReaderError(f"Cannot open {p.name}: {e}")
    try:
        name = sheet or wb.sheetnames[0]
        if name not in wb.sheetnames:
            raise ReaderError(f"Sheet '{name}' not found in {p.name}. Available: {wb.sheetnames}")
        ws = wb[name]
        sd = SheetData(str(p), name)
        n_rows, n_cols = ws.max_row or 0, ws.max_column or 0
        grid = []
        for r_i, row in enumerate(ws.iter_rows(min_row=1, max_row=n_rows, max_col=n_cols), start=1):
            vals = []
            for c_i, cell in enumerate(row, start=1):
                v = cell.value
                if v is not None:
                    if isinstance(v, str):
                        if v in EXCEL_ERRORS:
                            sd.error_cells += 1
                    elif cell.number_format and cell.number_format != "General":
                        sd.fmt[(r_i, c_i)] = cell.number_format
                vals.append(v)
            grid.append(vals)
        sd.grid, sd.n_rows, sd.n_cols = grid, n_rows, n_cols
        _pad(sd.grid, n_cols)
        # merged cells -> propagate anchor value to every cell of the range
        for rng in ws.merged_cells.ranges:
            mr, mc, xr, xc = rng.min_row, rng.min_col, rng.max_row, rng.max_col
            sd.merged.append((mr, mc, xr, xc))
            anchor = sd.grid[mr - 1][mc - 1] if mr <= n_rows and mc <= n_cols else None
            afmt = sd.fmt.get((mr, mc))
            for r in range(mr, min(xr, n_rows) + 1):
                for c in range(mc, min(xc, n_cols) + 1):
                    if (r, c) != (mr, mc):
                        sd.grid[r - 1][c - 1] = anchor
                        sd.merged_filled.add((r, c))
                        if afmt:
                            sd.fmt[(r, c)] = afmt
        # hidden rows / columns
        for r, dim in ws.row_dimensions.items():
            if dim.hidden and r <= n_rows:
                sd.hidden_rows.add(r)
        for _, dim in ws.column_dimensions.items():
            if dim.hidden and dim.min and dim.max:
                for c in range(dim.min, min(dim.max, n_cols) + 1):
                    sd.hidden_cols.add(c)
    finally:
        wb.close()
    if check_formulas:
        _count_uncached(sd, str(p), name)
    return sd


def _count_uncached(sd: SheetData, path: str, sheet: str):
    """Formula cells that have no cached result (file never calculated/saved by Excel)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = load_workbook(path, read_only=True, data_only=False)
        ws = wb[sheet]
        for r_i, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if r_i > sd.n_rows:
                break
            for c_i, v in enumerate(row, start=1):
                if isinstance(v, str) and v.startswith("=") and c_i <= sd.n_cols:
                    if sd.grid[r_i - 1][c_i - 1] is None:
                        sd.uncached_formulas += 1
        wb.close()
    except Exception:
        pass


def _load_csv(p: Path) -> SheetData:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ReaderError(f"Cannot decode {p.name} (tried UTF-8 and Windows-1252)")
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [[(c if c != "" else None) for c in row] for row in csv.reader(text.splitlines(), dialect)]
    sd = SheetData(str(p), "csv")
    sd.n_rows = len(rows)
    sd.n_cols = max((len(r) for r in rows), default=0)
    sd.grid = rows
    _pad(sd.grid, sd.n_cols)
    return sd


def col_letter(i: int) -> str:
    return get_column_letter(i)
