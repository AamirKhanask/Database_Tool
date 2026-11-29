import shutil
import zipfile
from pathlib import Path

import pytest
from openpyxl import load_workbook

import make_data
import paths
from core.header_detect import make_schema
from core.logic_engine import LogicLibrary
from core.preset import build_profile, expected_labels, load_preset, pick_sheet
from core.reader import load_sheet
from core.runner import run

CFG = Path(paths.CONFIG_DIR)
LISTS = CFG / "field_lists.yaml"


def build(tmp, files, lib, preset):
    exp = expected_labels(preset, lib)
    exp["template"] = {r.column for r in lib.rules.values() if r.column}
    hints = {"template": preset["template"]["sheet_hint"], **{s["alias"]: s["sheet_hint"] for s in preset["sources"]}}
    schemas = {}
    for alias, p in files.items():
        sheet, _ = pick_sheet(str(p), hints[alias], exp.get(alias, set()))
        schemas[alias] = make_schema(alias, load_sheet(str(p), sheet), is_template=(alias == "template"))
    return build_profile(preset, lib, schemas.pop("template"), schemas)


@pytest.fixture()
def env(tmp_path):
    lib = LogicLibrary(CFG / "logic_default.yaml", tmp_path / "user.yaml", tmp_path / "hist")
    for n in lib.pending_confirmation():
        lib.confirm(n)
    preset = load_preset(CFG / "preset.yaml")
    files = make_data.make_inputs(tmp_path, preset, lib)
    make_data.make_template(tmp_path / "tpl.xlsx", lib)
    files["template"] = tmp_path / "tpl.xlsx"
    return tmp_path, lib, preset, files


def cell_map(path, sheet="MW Design Database"):
    ws = load_workbook(path)[sheet]
    hdr = {str(c.value).strip(): c.column for c in ws[3] if c.value}
    return ws, hdr


def test_labels_and_header_detection(env):
    tmp, lib, preset, files = env
    prof = build(tmp, files, lib, preset)
    assert (prof.template.header_first, prof.template.header_last, prof.template.data_first, prof.template.meta_rows) == (2, 3, 5, [4])
    li = prof.source("Link Info")
    assert li.header_last == 2 and li.data_first == 3 and "Site 1 ID" in li.labels()


def test_append_mode_exact_values_and_untouched_parts(env):
    tmp, lib, preset, files = env
    # one unrelated row already in the template (also gives the formulas/styles that new rows copy)
    make_data.make_template(tmp / "tpl.xlsx", lib, [{"Vendor": "Huawei", "Vendor Link ID": "OTHER", "NE TX Frequency Channel": 1, "Scope": "keep"}])
    prof = build(tmp, files, lib, preset)
    S = run(prof, lib, str(tmp / "out"), LISTS, mode="append")
    assert S.ok, S.message + str(S.verify_problems) + str([i.message for i in S.issues if i.severity == "error"])
    assert S.result.error_count() == 0 and S.verified and not S.verify_problems
    ws, h = cell_map(S.output_path)
    r0 = 6                                                       # first free row after the existing one
    assert ws.cell(5, h["Scope"]).value == "keep" and ws.cell(5, h["Vendor Link ID"]).value == "OTHER"
    # 6 links, link 1 has two frequencies -> 7 new rows
    assert S.plan.new_rows == 7 and ws.cell(r0 + 6, h["Vendor"]).value == "Huawei" and ws.cell(r0 + 7, h["Vendor"]).value is None
    assert ws.cell(r0, h["Near End"]).value == "C0000" and ws.cell(r0, h["Far End"]).value == "C0500"
    assert ws.cell(r0, h["FON"]).value == "C9000"
    assert ws.cell(r0, h["Near End Type"]).value == "MW" and ws.cell(r0 + 1, h["Near End Type"]).value == "Fiber"   # Access / Optical
    assert ws.cell(r0, h["Region"]).value == "South" and ws.cell(r0, h["Link Type"]).value == "K-Band"
    assert ws.cell(r0 + 3, h["Link Type"]).value == "E-Band"                                  # link 2 is 80 GHz
    assert ws.cell(r0, h["NE TX Frequency Channel"]).value == 12000 and isinstance(ws.cell(r0, h["NE TX Frequency Channel"]).value, int)
    assert ws.cell(r0 + 1, h["NE TX Frequency Channel"]).value == 7000 and ws.cell(r0 + 2, h["NE TX Frequency Channel"]).value == 7100
    assert ws.cell(r0 + 1, h["Vendor Link ID"]).value == ws.cell(r0 + 2, h["Vendor Link ID"]).value      # one row per frequency
    assert ws.cell(r0, h["Protection"]).value == "1+0" and ws.cell(r0 + 1, h["Protection"]).value == "2+2 HSB"
    assert ws.cell(r0 + 1, h["Link Aggregation Type"]).value == "Carrier Aggregation" and ws.cell(r0, h["Link Aggregation Type"]).value == "Single"
    assert ws.cell(r0, h["Main RSL (dBm)"]).value == -55 and ws.cell(r0, h["Max Modulation"]).value == "1024 QAM"
    assert ws.cell(r0, h["Parallel Links Flag"]).value == "Single"
    assert str(ws.cell(r0, h["Unified Link Name"]).value).startswith("=")         # formula copied into the new row
    assert str(ws.cell(r0 + 1, h["Unified Link Name"]).value).startswith("=")
    assert ws.cell(r0, h["NE SD Antenna Model"]).value == 0                          # not an SD link -> NO SD VALUE
    assert ws.cell(r0 + 3, h["NE SD Antenna Model"]).value == "MODEL2"              # SD link: the real SD antenna value
    # the package: only the sheet part and workbook.xml differ; extension, image and custom xml survive
    with zipfile.ZipFile(files["template"]) as a, zipfile.ZipFile(S.output_path) as b:
        changed = [n for n in a.namelist() if a.read(n) != b.read(n)]
        assert sorted(changed) == ["xl/workbook.xml", "xl/worksheets/sheet1.xml"], changed
        assert b"x14:dataValidations" in b.read("xl/worksheets/sheet1.xml")
        assert b.read("xl/media/image1.png") == b"\x89PNG-fake-logo-bytes"
        assert b.read("customXml/item1.xml") == b"<root>keep me</root>"


def test_update_mode_keeps_manual_values_and_adds_new(env):
    tmp, lib, preset, files = env
    # a template that already holds link 0 (with an old distance + hand-edited constants) and an unrelated link
    existing = [{"Vendor": "Huawei", "Vendor Link ID": "CR_0000-CR_0500-X", "NE TX Frequency Channel": 12000, "Path Length (Km)": 99.9,
                 "Link Function": "Old Route", "Scope": "WBB 2025", "Near End": "C0000"},
                {"Vendor": "Huawei", "Vendor Link ID": "OTHER-LINK", "NE TX Frequency Channel": 1, "Path Length (Km)": 1, "Scope": "keep me"}]
    make_data.make_template(tmp / "tpl.xlsx", lib, existing)
    prof = build(tmp, files, lib, preset)
    S = run(prof, lib, str(tmp / "out"), LISTS, mode="update")
    assert S.ok, S.message + str(S.verify_problems)
    ws, h = cell_map(S.output_path)
    assert ws.cell(5, h["Path Length (Km)"]).value == 1                     # refreshed from Link Information ("1")
    assert ws.cell(5, h["Link Function"]).value == "Old Route"              # constant rule = keep what the team entered
    assert ws.cell(5, h["Scope"]).value == "WBB 2025"                       # column the tool does not fill
    assert ws.cell(6, h["Scope"]).value == "keep me" and ws.cell(6, h["Vendor Link ID"]).value == "OTHER-LINK"
    assert S.plan.updated_rows == 1 and S.plan.new_rows == 6                # link 0 updated; other 5 links (6 rows) added
    assert ws.cell(7, h["Vendor Link ID"]).value is not None                # new rows start after the last existing row
    assert S.plan.protected >= 1


def test_dry_run_writes_nothing_and_confirmation_gate(env):
    tmp, lib, preset, files = env
    prof = build(tmp, files, lib, preset)
    S = run(prof, lib, str(tmp / "out"), LISTS, mode="append", dry_run=True)
    assert S.ok and not S.output_path and not (tmp / "out").exists() and S.plan.new_rows == 7
    lib.reset_all()                                                          # confirmations are gone -> must stop
    S2 = run(prof, lib, str(tmp / "out"), LISTS, mode="append")
    assert not S2.ok and S2.stage == "confirm" and not S2.output_path


def test_existing_data_requires_a_mode(env):
    tmp, lib, preset, files = env
    make_data.make_template(tmp / "tpl.xlsx", lib, [{"Vendor": "Huawei", "Vendor Link ID": "X", "NE TX Frequency Channel": 1}])
    prof = build(tmp, files, lib, preset)
    S = run(prof, lib, str(tmp / "out"), LISTS, mode="")
    assert not S.ok and S.stage == "mode" and not S.output_path


def test_missing_label_stops_with_a_clear_message(env):
    tmp, lib, preset, files = env
    wb = load_workbook(files["Link Info"]); ws = wb["Link"]
    for c in ws[2]:
        if c.value == "Distance(km)":
            c.value = "Dist"
    wb.save(files["Link Info"])
    prof = build(tmp, files, lib, preset)
    S = run(prof, lib, str(tmp / "out"), LISTS, mode="append")
    assert not S.ok and S.stage == "validate" and not S.output_path
    assert any("Distance(km)" in i.message and i.severity == "error" for i in S.issues)


def test_shifted_columns_and_extra_rows_give_identical_output(env):
    tmp, lib, preset, files = env
    S1 = run(build(tmp, files, lib, preset), lib, str(tmp / "o1"), LISTS, mode="append", dry_run=True)
    d2 = tmp / "shift"; d2.mkdir()
    files2 = make_data.make_inputs(d2, preset, lib, shift=True)
    files2["template"] = files["template"]
    S2 = run(build(d2, files2, lib, preset), lib, str(tmp / "o2"), LISTS, mode="append", dry_run=True)
    assert S2.ok and S2.result.values == S1.result.values and S2.result.error_count() == 0


def test_user_rule_save_reset_and_confirmation_hash(tmp_path):
    lib = LogicLibrary(CFG / "logic_default.yaml", tmp_path / "user.yaml", tmp_path / "hist")
    base_sha = lib.sha
    r = lib.rules["Link Function"]
    import dataclasses
    lib.set_rule(dataclasses.replace(r, expression='"Mobile X"'))
    assert lib.is_modified("Link Function") and lib.sha != base_sha and (tmp_path / "user.yaml").exists()
    lib2 = LogicLibrary(CFG / "logic_default.yaml", tmp_path / "user.yaml", tmp_path / "hist")      # survives a restart
    assert lib2.rules["Link Function"].expression == '"Mobile X"'
    lib2.reset("Link Function")
    assert lib2.sha == base_sha and not lib2.is_modified("Link Function")
    assert (tmp_path / "hist").exists()                                                             # a backup was kept
    # confirmation is tied to the exact rule text
    n = lib2.pending_confirmation()[0]
    lib2.confirm(n)
    assert n not in lib2.pending_confirmation()
    lib2.set_rule(dataclasses.replace(lib2.rules[n], expression=lib2.rules[n].expression + " "))
    assert n not in lib2.pending_confirmation()           # saving = confirming the edited text
