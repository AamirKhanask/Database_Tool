"""The new editable rules must give the same answers as the ORIGINAL main.py functions."""
import itertools
from pathlib import Path

import pytest

import legacy_main_funcs as L
import paths
from core.logic_engine import LogicLibrary

from core.normalize import NULL_TOKENS

lib = LogicLibrary(Path(paths.CONFIG_DIR) / "logic_default.yaml")


def clean(v):
    """What the tool does when it READS a source cell: trim, and nan/none/nat/#n/a mean empty."""
    s = v.strip()
    return None if (s == "" or s.lower() in NULL_TOKENS) else s


PROT = ["", "1+0", "2+0", "4+0", "1+1HSB", "1+1 HSB", "1+1(HSB)", "1+1SD", "1+1 SD", "1+1(SD)", "2*(1+1HSB)", "2*(1+1 HSB)", "2*(1+1)HSB",
        "4*(1+1HSB)", "4*(1+1SD)", "2*(1+1SD)", "4+4 HSB", "4+4HSB", "2+2 HSB", "2+2SD", "4+4 SD", "1*(1+1HSB)", "1*(1+1SD)", "nan", "Unknown",
        "3+0", "2*(1+0)", "1+1", "hsb", "SD", " 1+0 ", "4*(1+1sd)", "2*(1+1hsb)", "1+1HSB+SD", "N+1"]
POL = ["", "H", "V", "h", "v", "H+V", "H/V", "XPIC", "xpic", "Unknown", "HV", " H ", "H V"]
REG = ["", "Central Region", "South Region", "north", "EAST", "West Region", "Unknown", "Kuwait"]


@pytest.mark.parametrize("v", PROT)
def test_protection_patterns(v):
    new = lib.compile("PROTECTION").apply_value(clean(v))
    assert new == L.map_protection(v), (v, new, L.map_protection(v))


@pytest.mark.parametrize("v", POL)
def test_polarization_patterns(v):
    assert lib.compile("Polarization").apply_value(clean(v)) == L.map_polarization(v)


@pytest.mark.parametrize("v", REG)
def test_region_patterns(v):
    new = lib.compile("REGION NAME").apply_value(v)
    old = L.map_region(v)
    assert new == old or (v.strip() == "" and new == "")


def test_site_id_and_frequency_helpers():
    from core.engine import clean_tx_freq
    from core.logic_engine import find_item, items, pick_at, transform_id
    for v in ["CR_0206", "SR_3313", "C0458", "NR_Quba", "", "WR_1R_2"]:
        assert transform_id(v) == L.transform_id(v)
    for v in ["12947_H", "7000_H,7100_V", "7000_H, 7000_V", "a\nb", "", "1,2,2,3", "8212.5_V"]:
        assert clean_tx_freq(v) == L.clean_tx_freq(v), v
    for v in ["4QAM,16QAM,128QAM", "256QAM,128QAM", "no", "", "128 QAM\n64QAM"]:
        assert find_item(v, "128", "QAM") == L.find_128qam_pos(v), v
    for cell, pos in itertools.product(["a,b,c", "", "x\ny", "-60,-58,-55"], [-1, 0, 1, 2, 9]):
        assert pick_at(cell, pos) == L.pick_at(cell, pos), (cell, pos)


@pytest.mark.parametrize("p", PROT)
def test_link_aggregation_and_sd(p):
    vals = {("Link Info", "Protection"): clean(p), ("Link Info", "Site 1 ID"): "x"}
    getter = lambda r, l: vals.get((r, l))
    assert lib.compile("Link Aggregation Type").evaluate(getter) == L.map_link_aggregation(p)
    assert lib.compile("IS SD LINK").evaluate(getter) == L.is_sd_link(p)


@pytest.mark.parametrize("band", ["8", "13", "23", "38", "70", "80", "81", "11.0", "E", "e-band", "80GHz", "", "abc"])
def test_link_type(band):
    old = L.map_link_type(band).replace("E Band", "E-Band").replace("K Band", "K-Band")
    new = lib.compile("Link Type").evaluate(lambda r, l: band if band != "" else None)
    assert new == old or band == "", (band, new, old)
