"""Builds the engine Profile from the shipped preset + the logic rules + the files the user picked."""
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import warnings
import yaml
from openpyxl import load_workbook

from .logic_engine import LogicLibrary, LogicError
from .models import FileSchema, Join, Mapping, Options, Profile
from .normalize import label_key
from .engine import CHANNEL


def load_preset(path: Path) -> Dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def load_field_lists(path: Path) -> Dict[str, Dict[str, Any]]:
    try:
        return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def expected_labels(preset: Dict[str, Any], lib: LogicLibrary) -> Dict[str, Set[str]]:
    """Labels each source file must contain, derived from the rules, joins, expansion and driver key."""
    join_target = {j["name"]: j["target"] for j in preset.get("joins", [])}
    out: Dict[str, Set[str]] = {s["alias"]: set() for s in preset.get("sources", [])}
    drv = preset.get("driver")
    if preset.get("driver_key"):
        out.setdefault(drv, set()).add(preset["driver_key"])
    for j in preset.get("joins", []):
        out[j["from"] if j["from"] in out else drv].update(j["from_labels"])
        out[j["target"]].update(j["to_labels"])
    ex = preset.get("expansion")
    if ex:
        out[ex["ref"]].update([ex["near"], ex["far"]])
    for r in lib.rules.values():
        if not r.column and not any(r.name in x.expression for x in lib.rules.values() if x.column):
            continue                                                # helper never used - ignore
        try:
            refs = lib.compile(r.name).refs
        except LogicError:
            continue
        for ref, label in refs:
            alias = join_target.get(ref, ref)
            if alias in out:
                out[alias].add(label)
    return out


def pick_sheet(path: str, hint: str, wanted: Set[str]) -> Tuple[str, List[str]]:
    """Choose the worksheet: the one whose first rows contain most of the labels we need (name hint breaks ties)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            names = list(wb.sheetnames)
            if len(names) == 1:
                return names[0], names
            want = {label_key(w) for w in wanted}
            best, best_score = names[0], (-1, 0)
            for n in names:
                ws = wb[n]
                seen: Set[str] = set()
                for i, row in enumerate(ws.iter_rows(min_row=1, max_row=8, values_only=True)):
                    for v in row:
                        if v is not None:
                            seen.add(label_key(str(v)))
                score = len(want & seen) if want else 0
                bonus = 2 if n.casefold() == hint.casefold() else (1 if hint.casefold() in n.casefold() else 0)
                if (score, bonus) > best_score:
                    best, best_score = n, (score, bonus)
            return best, names
        finally:
            wb.close()


def build_profile(preset: Dict[str, Any], lib: LogicLibrary, template: FileSchema,
                  sources: Dict[str, FileSchema], options: Optional[Options] = None, output_dir: str = "") -> Profile:
    p = Profile()
    p.template = template
    p.sources = [sources[s["alias"]] for s in preset.get("sources", []) if s["alias"] in sources]
    p.driver = preset.get("driver", "")
    p.driver_key = preset.get("driver_key", "")
    p.joins = [Join(name=j["name"], target=j["target"], from_ref=j["from"], from_labels=list(j["from_labels"]),
                    to_labels=list(j["to_labels"]), normalizer=j.get("normalizer", "exact"),
                    fallback=j.get("fallback", ""), unordered=bool(j.get("unordered", False)),
                    on_duplicate=j.get("on_duplicate", "error"), missing=j.get("missing", "error"))
               for j in preset.get("joins", [])]
    p.expansion = preset.get("expansion")
    p.update_keys = list(preset.get("update_keys", []))
    p.mappings = [Mapping(column=r.column, logic=r.name, kind=r.kind, required=r.required)
                  for r in lib.rules.values() if r.column]
    p.options = options or Options()
    p.output_dir = output_dir
    return p
