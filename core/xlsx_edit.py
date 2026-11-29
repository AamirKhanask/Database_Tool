"""Surgical .xlsx editing.

Why not openpyxl?  A load/save through openpyxl silently DROPS Excel features it does not understand
(cross-sheet dropdown lists stored as x14 extensions, embedded images, printer settings, custom XML ...).
The customer template must stay untouched, so this module edits the sheet XML directly:

  * only the target worksheet part (and one attribute in workbook.xml) is rewritten,
  * every other part of the package is copied byte-for-byte,
  * inside the worksheet only the cells we fill are changed - styles, validations, filters, views are kept.
"""
import copy
import re
import zipfile
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

from lxml import etree
from openpyxl.formula.translate import Translator
from openpyxl.utils import column_index_from_string, get_column_letter

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_Q = lambda t: f"{{{NS}}}{t}"
_CELL_REF = re.compile(r"^([A-Z]+)(\d+)$")
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")
DECL = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'


class XlsxEditError(Exception):
    pass


def split_ref(ref: str) -> Tuple[int, int]:
    m = _CELL_REF.match(ref)
    if not m:
        raise XlsxEditError(f"bad cell reference {ref}")
    return column_index_from_string(m.group(1)), int(m.group(2))


def num_text(v) -> str:
    """Number -> text exactly as Excel stores it (no trailing .0, shortest round-trip digits)."""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return repr(float(v))


@dataclass
class RowOp:
    """One row to write.  row=None means 'append a new row at the end'."""
    row: Optional[int]
    values: Dict[int, Any] = field(default_factory=dict)      # column index -> value (None clears the cell)


@dataclass
class ApplyResult:
    written_rows: List[int] = field(default_factory=list)      # sheet row number per RowOp (same order)
    kept_formula: int = 0                                      # value skipped because the cell holds a formula
    formulas_copied: int = 0
    cells_written: int = 0
    created_rows: set = field(default_factory=set)
    appended: int = 0
    updated: int = 0


class SheetEditor:
    def __init__(self, path: str, sheet_name: str):
        self.path = path
        self.sheet_name = sheet_name
        self._zin = zipfile.ZipFile(path)
        self._infos = self._zin.infolist()
        self.sheet_part = self._find_sheet_part()
        parser = etree.XMLParser(huge_tree=True, remove_blank_text=False, resolve_entities=False)
        self._raw_sheet = self._zin.read(self.sheet_part)
        self.root = etree.fromstring(self._raw_sheet, parser)
        self.sheet_data = self.root.find(_Q("sheetData"))
        if self.sheet_data is None:
            raise XlsxEditError("worksheet has no sheetData")
        self._rows: Dict[int, etree._Element] = {}
        for r in self.sheet_data:
            self._rows[int(r.get("r"))] = r
        self._shared: Optional[Dict[str, Tuple[str, str]]] = None

    # ------------------------------------------------------------------ package structure
    def _find_sheet_part(self) -> str:
        wb = etree.fromstring(self._zin.read("xl/workbook.xml"))
        rid = None
        for s in wb.find(_Q("sheets")):
            if s.get("name") == self.sheet_name:
                rid = s.get(f"{{{REL_NS}}}id")
        if rid is None:
            raise XlsxEditError(f"Sheet '{self.sheet_name}' not found in {self.path}")
        rels = etree.fromstring(self._zin.read("xl/_rels/workbook.xml.rels"))
        for rel in rels:
            if rel.get("Id") == rid:
                tgt = rel.get("Target")
                return tgt.lstrip("/") if tgt.startswith("/") else "xl/" + tgt
        raise XlsxEditError("worksheet relationship not found")

    # ------------------------------------------------------------------ reading
    @property
    def last_row(self) -> int:
        return max(self._rows) if self._rows else 0

    def row(self, r: int):
        return self._rows.get(r)

    def _cell(self, row_el, col: int):
        for c in row_el:
            if split_ref(c.get("r"))[0] == col:
                return c
        return None

    def _shared_masters(self) -> Dict[str, Tuple[str, str]]:
        if self._shared is None:
            self._shared = {}
            for f in self.root.iter(_Q("f")):
                if f.get("t") == "shared" and f.text:
                    self._shared[f.get("si")] = (f.getparent().get("r"), f.text)
        return self._shared

    def formulas_of_row(self, r: int) -> Dict[int, str]:
        """column -> formula text (without '=') of row r; shared formulas are expanded for that row."""
        out: Dict[int, str] = {}
        row_el = self._rows.get(r)
        if row_el is None:
            return out
        for c in row_el:
            f = c.find(_Q("f"))
            if f is None:
                continue
            col, _ = split_ref(c.get("r"))
            text = f.text
            if not text and f.get("t") == "shared":
                master = self._shared_masters().get(f.get("si"))
                if master:
                    text = Translator("=" + master[1], origin=master[0]).translate_formula(c.get("r"))[1:]
            if text:
                out[col] = text
        return out

    def formula_cells(self) -> set:
        """{(row, col)} of every cell that holds a formula."""
        out = set()
        for f in self.root.iter(_Q("f")):
            col, row = split_ref(f.getparent().get("r"))
            out.add((row, col))
        return out

    def has_formula(self, row_el, col: int) -> bool:
        c = self._cell(row_el, col)
        return c is not None and c.find(_Q("f")) is not None

    # ------------------------------------------------------------------ editing primitives
    def _ensure_cell(self, row_el, col: int, style_from=None):
        """Return the <c> element for column col in row_el, creating it in column order if needed."""
        pos = 0
        for i, c in enumerate(row_el):
            ccol = split_ref(c.get("r"))[0]
            if ccol == col:
                return c
            if ccol < col:
                pos = i + 1
        new = etree.Element(_Q("c"))
        new.set("r", f"{get_column_letter(col)}{row_el.get('r')}")
        if style_from:
            new.set("s", style_from)
        row_el.insert(pos, new)
        return new

    @staticmethod
    def _clear(c):
        for ch in list(c):
            c.remove(ch)
        if "t" in c.attrib:
            del c.attrib["t"]

    def _set_cell_value(self, c, value) -> None:
        self._clear(c)
        if value is None or value == "":
            return
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            v = etree.SubElement(c, _Q("v"))
            v.text = num_text(value)
        else:
            text = _BAD_XML.sub("", str(value))
            c.set("t", "inlineStr")
            is_ = etree.SubElement(c, _Q("is"))
            t = etree.SubElement(is_, _Q("t"))
            t.text = text
            if text != text.strip() or "\n" in text:
                t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")

    def new_row_like(self, ref_row: Optional[int], new_row: int, formulas: Dict[int, str]):
        """Append a row that copies the attributes and cell styles of ref_row, empty except for formulas."""
        ref_el = self._rows.get(ref_row) if ref_row else None
        row_el = etree.Element(_Q("row"))
        if ref_el is not None:
            for k, v in ref_el.attrib.items():
                row_el.set(k, v)
            for c in ref_el:
                col, _ = split_ref(c.get("r"))
                nc = etree.SubElement(row_el, _Q("c"))
                nc.set("r", f"{get_column_letter(col)}{new_row}")
                if c.get("s"):
                    nc.set("s", c.get("s"))
                if col in formulas:
                    f = etree.SubElement(nc, _Q("f"))
                    f.text = Translator("=" + formulas[col], origin=f"{get_column_letter(col)}{ref_row}") \
                        .translate_formula(nc.get("r"))[1:]
        row_el.set("r", str(new_row))
        self.sheet_data.append(row_el)
        self._rows[new_row] = row_el
        return row_el

    # ------------------------------------------------------------------ apply a plan
    def apply(self, ops: List[RowOp], ref_row: Optional[int], progress=None) -> ApplyResult:
        res = ApplyResult()
        formulas = self.formulas_of_row(ref_row) if ref_row else {}
        next_row = self.last_row + 1
        n = len(ops)
        for i, op in enumerate(ops):
            if progress and i % 200 == 0:
                progress(i, n)
            if op.row is None:
                row_el = self.new_row_like(ref_row, next_row, formulas)
                res.written_rows.append(next_row)
                res.appended += 1
                res.formulas_copied += len(formulas)
                next_row += 1
            else:
                row_el = self._rows.get(op.row)
                if row_el is None and op.row > self.last_row:        # a brand-new row at the end: copy styles + formulas
                    row_el = self.new_row_like(ref_row, op.row, formulas)
                    res.created_rows.add(op.row)
                    res.appended += 1
                    res.formulas_copied += len(formulas)
                elif row_el is None:                                  # missing row in the middle of the sheet: keep order
                    row_el = etree.Element(_Q("row"))
                    row_el.set("r", str(op.row))
                    after = [r for r in self._rows if r < op.row]
                    idx = (list(self.sheet_data).index(self._rows[max(after)]) + 1) if after else 0
                    self.sheet_data.insert(idx, row_el)
                    self._rows[op.row] = row_el
                    res.created_rows.add(op.row)
                    res.appended += 1
                else:
                    res.updated += 1
                res.written_rows.append(op.row)
            for col, value in op.values.items():
                c = self._cell(row_el, col)
                if c is not None and c.find(_Q("f")) is not None:
                    res.kept_formula += 1                # never overwrite a formula of the template
                    continue
                if c is None:
                    if value is None or value == "":
                        continue
                    c = self._ensure_cell(row_el, col)
                self._set_cell_value(c, value)
                res.cells_written += 1
        if progress:
            progress(n, n)
        return res

    # ------------------------------------------------------------------ save
    def save(self, out_path: str, extend_filter: bool = True) -> None:
        last = self.last_row
        dim = self.root.find(_Q("dimension"))
        if dim is not None and dim.get("ref"):
            a, _, b = dim.get("ref").partition(":")
            if b:
                bc, br = split_ref(b)
                dim.set("ref", f"{a}:{get_column_letter(bc)}{max(br, last)}")
        old_filter = None
        new_filter = None
        af = self.root.find(_Q("autoFilter"))
        if extend_filter and af is not None and af.get("ref"):
            old_filter = af.get("ref")
            a, _, b = old_filter.partition(":")
            bc, br = split_ref(b)
            if last > br:
                new_filter = f"{a}:{get_column_letter(bc)}{last}"
                af.set("ref", new_filter)
        sheet_xml = DECL + etree.tostring(self.root, encoding="UTF-8", xml_declaration=False)

        wb_xml = self._zin.read("xl/workbook.xml").decode("utf-8")
        if "<calcPr" in wb_xml and "fullCalcOnLoad" not in wb_xml:
            wb_xml = re.sub(r"<calcPr", '<calcPr fullCalcOnLoad="1"', wb_xml, count=1)   # Excel recalculates copied formulas
        if old_filter and new_filter:
            sheet_q = re.escape(self.sheet_name)
            esc_old = old_filter.replace(":", r":").replace("$", r"\$")
            ab = lambda ref: "$" + re.sub(r"([A-Z]+)(\d+)", r"\1$\2", ref).replace(":", ":$")
            wb_xml = wb_xml.replace(f"'{self.sheet_name}'!{ab(old_filter)}", f"'{self.sheet_name}'!{ab(new_filter)}")

        with zipfile.ZipFile(out_path, "w") as zout:
            for info in self._infos:
                data = self._zin.read(info.filename)
                if info.filename == self.sheet_part:
                    data = sheet_xml
                elif info.filename == "xl/workbook.xml":
                    data = wb_xml.encode("utf-8")
                zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                zi.compress_type = zipfile.ZIP_DEFLATED if info.compress_type else zipfile.ZIP_STORED
                zi.external_attr = info.external_attr
                zout.writestr(zi, data)

    def close(self):
        self._zin.close()


def untouched_report(original: str, edited: str, sheet_part: str) -> Dict[str, Any]:
    """Compare two packages part by part: which parts differ?"""
    with zipfile.ZipFile(original) as a, zipfile.ZipFile(edited) as b:
        an, bn = [i.filename for i in a.infolist()], [i.filename for i in b.infolist()]
        changed = [n for n in an if n in bn and a.read(n) != b.read(n)]
        return {"same_part_list": an == bn, "changed_parts": changed,
                "other_parts_identical": all(n in (sheet_part, "xl/workbook.xml") for n in changed),
                "parts": len(an)}
