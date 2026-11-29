"""Small synthetic files with the same STRUCTURE as the real exports (merged header band, tag row, formulas,
Excel extensions and an image inside the template)."""
import re
import zipfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

PROT = ["1+0", "2*(1+1HSB)", "1+1SD", "4*(1+1SD)", "1+1 HSB", "2+0"]
EXT = ('<extLst><ext uri="{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}" xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main" '
       'xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main"><x14:dataValidations count="1"><x14:dataValidation type="list" allowBlank="1">'
       "<x14:formula1><xm:f>'Data Lists'!$A$2:$A$6</xm:f></x14:formula1><xm:sqref>B5:B500</xm:sqref></x14:dataValidation></x14:dataValidations></ext></extLst>")


def _val(label, i):
    lo = label.lower()
    table = {
        "Link ID": f"CR_{i:04d}-CR_{i + 500:04d}-X", "Site 1 ID": f"CR_{i:04d}", "Site 2 ID": f"CR_{i + 500:04d}",
        "Protection": PROT[i % len(PROT)], "Region": "South Region", "Polarization Direction": "H",
        "Site 1 TX Freq(MHz)": "7000_H,7100_V" if i == 1 else f"{12000 + i}_H", "Site 2 TX Freq(MHz)": "7500_H,7600_V" if i == 1 else f"{13000 + i}_H",
        "All Modulation Mode": "4QAM,16QAM,128QAM,512QAM", "Frequency Band(GHz)": "80" if i == 2 else "13",
        "Site 1 High Modulation Mode": "1024QAM",
        "Site 1 RX Signal(dBm)(All Modulation Mode)": "-60,-58,-55,-50", "Site 1 Thermal Fade Margin(dB)(All Modulation Mode)": "30,31,32,33",
        "Site 1 Annual Availability(%)(All Modulation Mode)": "99.9,99.95,99.99,99.999",
    }
    if label in table:
        return table[label]
    return f"MODEL{i}" if "model" in lo else str(i + 1)


def make_inputs(d: Path, preset, lib, n=6, shift=False):
    from core.preset import expected_labels
    exp = expected_labels(preset, lib)
    out = {}
    # ---- Link Information: band row + label row
    labels = sorted(exp["Link Info"])
    wb = Workbook(); ws = wb.active; ws.title = "Link"
    extra = 3 if shift else 0
    top = 4 if shift else 0
    for r in range(1, top + 1):
        ws.cell(r, 1, "Exported by NMS" if r == 1 else None)
    ws.cell(top + 1, 1 + extra, "Link Information"); ws.merge_cells(start_row=top + 1, start_column=1 + extra, end_row=top + 1, end_column=len(labels) + extra)
    for c, l in enumerate(["Junk"] * extra):
        ws.cell(top + 2, 1 + c, l)
    for c, l in enumerate(labels):
        ws.cell(top + 2, 1 + extra + c, l)
    for i in range(n):
        for c, l in enumerate(labels):
            ws.cell(top + 3 + i, 1 + extra + c, _val(l, i))
    wb.create_sheet("LogicLink").append(["something", "else"])
    p = d / "link.xlsx"; wb.save(p); out["Link Info"] = p
    # ---- Site Data
    sl = sorted(exp["Site Data"])
    wb = Workbook(); ws = wb.active; ws.title = "Site"
    for c, l in enumerate(sl):
        ws.cell(1, 1 + c, l)
    r = 2
    for i in range(n):
        for sid in (f"CR_{i:04d}", f"CR_{i + 500:04d}"):
            for c, l in enumerate(sl):
                v = {"Site ID": sid, "Site Type": "Optical" if i % 2 else "Access", "Region": "South Region", "Latitude": f"29.{i}", "Longitude": f"47.{i}"}.get(l, "1")
                ws.cell(r, 1 + c, v)
            r += 1
    p = d / "site.xlsx"; wb.save(p); out["Site Data"] = p
    # ---- Service Route
    wb = Workbook(); ws = wb.active; ws.title = "Service Route"
    ws.append(["Site ID", "Root Site"])
    for i in range(n):
        ws.append([f"CR_{i:04d}", f"CR_{9000 + i}"])
    p = d / "route.xlsx"; wb.save(p); out["Service Route"] = p
    return out


def make_template(path: Path, lib, existing=None):
    """existing: list of dicts {label: value} to pre-fill (rows start at 5)."""
    cols = [r.column for r in lib.rules.values() if r.column]
    labels = ["Unified Link Name"] + cols + ["Scope"]
    wb = Workbook(); ws = wb.active; ws.title = "MW Design Database"
    ws["A1"] = "Test database"; ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=4)
    half = len(labels) // 2                       # two header groups, like the real template
    ws.cell(2, 1, "Connectivity"); ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=half)
    ws.cell(2, half + 1, "Antenna"); ws.merge_cells(start_row=2, start_column=half + 1, end_row=2, end_column=len(labels))
    for c, l in enumerate(labels, 1):
        ws.cell(3, c, l)
        ws.cell(4, c, "Auto | Calculated" if l == "Unified Link Name" else "Vendor | Auto")
    pos = {l: c for c, l in enumerate(labels, 1)}
    for i, row in enumerate(existing or []):
        r = 5 + i
        for l, v in row.items():
            ws.cell(r, pos[l], v)
        ws.cell(r, 1, f'=C{r}&"-"&D{r}')
        for c in range(1, len(labels) + 1):
            ws.cell(r, c).number_format = "General"
    ws.auto_filter.ref = f"A4:{get_column_letter(len(labels))}{4 + max(len(existing or []), 1)}"
    dl = wb.create_sheet("Data Lists")
    dl.append(["Regions", "Site Types", "Protections", "Link Types"])
    for row in zip(["Central", "East", "North", "South", "West"], ["MW", "Fiber", "Repeater", "VSAT", "Cable"],
                   ["1+0", "1+1 HSB", "1+1 SD", "2+2 HSB", "4+4 SD"], ["K-Band", "E-Band", None, None, None]):
        dl.append(list(row))
    wb.save(path)
    # inject what openpyxl cannot write: an x14 dropdown extension, an image part, custom XML
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                data = data.decode().replace("</worksheet>", EXT + "</worksheet>").encode()
            zout.writestr(info.filename, data)
        zout.writestr("xl/media/image1.png", b"\x89PNG-fake-logo-bytes")
        zout.writestr("customXml/item1.xml", b"<root>keep me</root>")
    tmp.replace(path)
    return pos
