# MW Design Database Filler

Fills your **MW Design Database** (the customer template) from the **Link Information**, **Site Data** and
**Service Route** exports - using the logic of your old `main.py`, but reading every column by its **name**, editing
the Excel file **without disturbing anything else in it**, and checking its own work.

## Run
```
pip install -r requirements.txt
python main.py
```
Windows program: `build_exe.bat` (keep the `config` folder next to the .exe).

## The three tabs
1. **Files** - pick the four files. Each sheet and its header rows are found automatically (title rows, merged group
   headers and the "Vendor | List" tag row are understood). The card turns red and names the label if a column the
   rules need is missing, with the closest label it did find. *View labels...* shows what was read and lets you correct the
   header rows.
2. **Mapping & Logic** - every template column in order: *where it is filled from*, a **real example value** (change the
   link number to see other links), and a status. Click a column to see the template's own description/example (from its
   *Fields Dictionary* sheet), the editable logic, and a **Test** button that shows the input cells and the result for any
   link. *Save changes* stores your version, *Reset to default* brings the shipped one back, *Reset ALL* resets everything.
   Rules marked **CONFIRM** are ones where `main.py`, the template and your master disagree - each shows the evidence; the
   Run tab will not start until you confirmed or edited them.
3. **Run** - a checklist of what is still to do, then:
   * if the template already holds data you must choose: **Update** the links that are already there (matched by *Vendor
     Link ID + NE TX Frequency Channel*) and add the new ones at the end, or **only add** new rows at the end;
   * **Dry run** shows exactly what would change - per column, with an old -> new example - and writes nothing;
   * **Run** writes a NEW file and an audit report.

## Your files stay untouched
* The four input files are only read (their checksums are re-checked after the run).
* The template is **not opened and re-saved through Excel libraries** (that silently deletes things like the cross-sheet
  dropdown lists, the logo and printer settings). The tool edits the sheet's XML directly: only the cells it fills change.
  Verification proves every other part of the file is byte-identical and every untouched row/cell is unchanged.
* Formulas of the template are never overwritten; new rows copy the formulas and formats of the last row.

## Logic rules
Defaults are in `config/logic_default.yaml` (never edited by the app). Your changes are saved in `config/logic_user.yaml`;
every save keeps a backup in `config/logic_history/`. A rule is plain text, e.g.
`[Link Info.Distance(km)]`, or `'"E-Band" if TO_NUMBER([Link Info.Frequency Band(GHz)]) >= 70 else "K-Band"'`.
Names to use: `Link Info`, `NE Site`, `FE Site`, `NE Route`, `FE Route`, `Channel`. *Show functions* lists everything available.
Rule types: formula, **pattern table** (regex => result, first match wins - used for Protection, Polarization, Region ...) and map table.
Each rule can be set to **keep** the value already in an existing row (used for constants like Vendor / Link Function).

## How accuracy is protected
* Each value comes from the row of **exactly that link / site** - Link Information row -> Site Data / Service Route row by the
  site id (exact id first, then without `R_`, like the old tool). Identical duplicate rows are one row; conflicting
  duplicates are flagged, never guessed.
* A value that cannot be found/derived is left **empty and flagged** (never a guess). A rule that combines cells is not
  evaluated if one input is empty.
* Values are checked against the template's own lists (*Data Lists* sheet) - e.g. a Region that is not Central/East/North/South/West.
* Numbers are written as numbers (the template's `FE TX Frequency Channel` formula needs a numeric channel).
* After writing, an **independent pass** re-reads the new file and the sources: untouched rows identical, every written value
  read back, a complete second computation from freshly loaded files, every id match and direct copy re-checked.
* The audit report (xlsx) lists the summary, every changed cell (old -> new), every flag, and the exact rules used; a CSV lists the source
  cell of every written value.

## Limits
* `.xlsx` / `.xlsm` only (save an old `.xls` as `.xlsx` first).
* The dropdown lists of the template already extend below the data in your file; the tool does not create new validation ranges.
* Header detection is a heuristic with a confidence score - check *View labels...* when a new export layout appears.
* Tested on Linux with your real files; the filled workbook was also opened and recalculated in LibreOffice (formulas in new rows evaluate correctly). It was not opened in Microsoft Excel or run on Windows - open the first output in Excel and tell me if it shows any repair message.

## Tests
```
python -m pytest tests -q                          # 113 tests: equivalence with main.py functions, append/update/adaptivity, rule save/reset
xvfb-run -a python tests/gui_real_smoke.py <folder with the 4 real files>     # Linux: drives the real GUI
```
