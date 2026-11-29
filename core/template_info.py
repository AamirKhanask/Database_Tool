"""What the template itself says: allowed value lists (Data Lists sheet) and the Fields Dictionary."""
import difflib
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import yaml

from .header_detect import make_schema
from .normalize import clean_label, is_blank, label_key, to_text
from .reader import load_sheet


def _norm(v: Any) -> str:
    return to_text(v).strip().casefold()


class ListChecker:
    """Checks written values against the template's own dropdown lists."""

    def __init__(self, template_path: str, cfg_path: Path):
        try:
            cfg = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8")) or {}
        except Exception:
            cfg = {}
        self.lists: Dict[str, Set[str]] = {}
        self.display: Dict[str, List[str]] = {}
        self.fields: Dict[str, Dict[str, Any]] = {}
        try:
            sd = load_sheet(template_path, "Data Lists", check_formulas=False)
        except Exception:
            return
        heads = {}
        for c in range(1, sd.n_cols + 1):
            h = sd.raw(1, c)
            if not is_blank(h):
                heads[label_key(clean_label(h))] = c
        for field, spec in cfg.items():
            col = heads.get(label_key(spec.get("list", "")))
            if col is None:
                continue
            vals = [sd.raw(r, col) for r in range(2, sd.n_rows + 1) if not is_blank(sd.raw(r, col))]
            self.lists[field] = {_norm(v) for v in vals}
            self.display[field] = [to_text(v) for v in vals[:12]]
            self.fields[field] = {"list": spec["list"], "allow": {_norm(a) for a in spec.get("allow", [])}}

    def check(self, column: str, value: Any) -> Optional[str]:
        if column not in self.lists or is_blank(value):
            return None
        n = _norm(value)
        if n in self.lists[column] or n in self.fields[column]["allow"]:
            return None
        shown = ", ".join(self.display[column])
        return f"'{to_text(value)}' is not in the template list '{self.fields[column]['list']}' ({shown}{', ...' if len(self.lists[column]) > 12 else ''})"


def read_dictionary(template_path: str) -> Dict[str, Dict[str, str]]:
    """Fields Dictionary: template column label -> {owner, type, description, entry, example, remark}."""
    out: Dict[str, Dict[str, str]] = {}
    try:
        sd = load_sheet(template_path, "Fields Dictionary", check_formulas=False)
        sch = make_schema("dict", sd)
    except Exception:
        return out
    idx = {}
    for c in sch.columns:
        k = label_key(c.leaf)
        for want, key in (("field", "field"), ("owner", "owner"), ("data type", "type"), ("type", "type"), ("description", "description"),
                          ("entry", "entry"), ("example", "example"), ("remark", "remark")):
            if k == want or (want in ("entry",) and want in k):
                idx.setdefault(key, c.index)
    if "field" not in idx:
        return out
    for r in range(sch.data_first, sd.n_rows + 1):
        name = clean_label(sd.raw(r, idx["field"]))
        if name:
            out[name] = {k: to_text(sd.raw(r, c)).strip() for k, c in idx.items() if k != "field"}
    return out


def dictionary_for(label: str, dic: Dict[str, Dict[str, str]]) -> Optional[Dict[str, str]]:
    if label in dic:
        return dic[label]
    keys = {label_key(k): k for k in dic}
    if label_key(label) in keys:
        return dic[keys[label_key(label)]]
    m = difflib.get_close_matches(label_key(label), list(keys), n=1, cutoff=0.86)
    return dic[keys[m[0]]] if m else None
