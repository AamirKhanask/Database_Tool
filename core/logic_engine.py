"""Editable logic rules, evaluated in a SAFE sandbox (simpleeval - never eval()).

Rules live in two YAML files:
  config/logic_default.yaml  shipped with the tool (never edited by the app)
  config/logic_user.yaml     only the rules the user changed + which uncertain rules were confirmed
Reset = delete the user's version of a rule, the default shows again.
"""
import ast
import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import yaml
from simpleeval import EvalWithCompoundTypes as SimpleEval

from .normalize import clean_label, is_blank, site_code, to_text


class LogicError(Exception):
    pass


_NO = object()
Ref = Tuple[str, str]          # (source alias or join name, label_id)
KINDS = ("auto", "text", "number", "integer")


# ----------------------------------------------------------------------------- helpers ported from main.py
def transform_id(x) -> str:
    """main.py transform_id: 'CR_0206' -> 'C0206' (removes 'R_')."""
    s = to_text(x).strip()
    return re.sub(r"R_", "", s) if s else ""


def items(text) -> List[str]:
    """main.py: split a multi-value cell on commas / line breaks."""
    return [p.strip() for p in re.split(r"[,\n\r]+", to_text(text)) if p.strip()]


def find_item(text, *needles) -> int:
    """Position of the first item that contains ALL needles (case-insensitive), -1 if none (main.py find_128qam_pos)."""
    for i, p in enumerate(items(text)):
        up = p.upper()
        if all(str(n).upper() in up for n in needles):
            return i
    return -1


def pick_at(text, pos) -> str:
    parts = items(text)
    pos = int(pos)
    return parts[pos] if 0 <= pos < len(parts) else ""


def _num(x):
    if isinstance(x, bool):
        raise LogicError("boolean is not a number")
    if isinstance(x, (int, float)):
        return x
    if is_blank(x):
        raise LogicError("blank value used as a number")
    s = str(x).strip().replace("\u00a0", "")
    try:
        f = float(s)
    except ValueError:
        raise LogicError(f"'{s}' is not a number")
    return int(f) if f == int(f) and "." not in s and "e" not in s.lower() else f


def _num_or(x, default):
    try:
        return _num(x)
    except LogicError:
        return default


def _regex_extract(text, pattern, group=None, default=_NO):
    m = re.search(pattern, to_text(text))
    if not m:
        if default is _NO:
            raise LogicError(f"pattern '{pattern}' not found in '{to_text(text)}'")
        return default
    try:
        return m.group(group if group is not None else (1 if m.re.groups else 0))
    except IndexError:
        raise LogicError(f"pattern '{pattern}' has no group {group}")


def _format_date(d, fmt):
    if isinstance(d, (datetime, date)):
        return d.strftime(fmt)
    raise LogicError(f"'{to_text(d)}' is not a date cell")


def _mid(t, start, n):
    return to_text(t)[int(start) - 1:int(start) - 1 + int(n)]


def base_functions() -> Dict[str, Callable]:
    return {
        "CONCAT": lambda *a: "".join(to_text(x) for x in a),
        "JOIN": lambda sep, *a: str(sep).join(to_text(x) for x in a if not is_blank(x)),
        "LEFT": lambda t, n: to_text(t)[:int(n)],
        "RIGHT": lambda t, n: to_text(t)[-int(n):] if int(n) > 0 else "",
        "MID": _mid,
        "UPPER": lambda t: to_text(t).upper(),
        "LOWER": lambda t: to_text(t).lower(),
        "TRIM": lambda t: re.sub(r"\s+", " ", to_text(t)).strip(),
        "LEN": lambda t: len(to_text(t)),
        "REPLACE": lambda t, a, b: to_text(t).replace(a, b),
        "SUBSTITUTE": lambda t, a, b: to_text(t).replace(a, b),
        "REGEX_REPLACE": lambda t, p, r: re.sub(p, r, to_text(t), flags=re.IGNORECASE),
        "IF": lambda c, a, b: a if c else b,
        "AND": lambda *a: all(a),
        "OR": lambda *a: any(a),
        "NOT": lambda a: not a,
        "ISBLANK": is_blank,
        "CONTAINS": lambda t, s: to_text(s).casefold() in to_text(t).casefold(),
        "STARTSWITH": lambda t, s: to_text(t).casefold().startswith(to_text(s).casefold()),
        "ENDSWITH": lambda t, s: to_text(t).casefold().endswith(to_text(s).casefold()),
        "REGEX_EXTRACT": _regex_extract,
        "TO_NUMBER": _num,
        "TO_NUMBER_OR": _num_or,
        "TO_TEXT": to_text,
        "ROUND": lambda x, n=0: round(_num(x), int(n)) if int(n) > 0 else int(round(_num(x), int(n))),
        "ABS": lambda x: abs(_num(x)),
        "MIN": lambda *a: min(_num(x) for x in a),
        "MAX": lambda *a: max(_num(x) for x in a),
        "FORMAT_DATE": _format_date,
        "SITE_CODE": lambda t: site_code(to_text(t)),
        "TRANSFORM_ID": transform_id,
        "ITEM_COUNT": lambda t: len(items(t)),
        "FIND_ITEM": find_item,
        "PICK_AT": pick_at,
    }


FUNCTION_HELP = [
    ("CONCAT(a, b, ...)", "Join pieces of text:  CONCAT([Link Info.Site 1 ID], \"-\", [Link Info.Site 2 ID])"),
    ("JOIN(sep, a, b, ...)", "Join the non-blank pieces with a separator"),
    ("LEFT / RIGHT(text, n)   MID(text, start, n)", "Part of a text (MID starts at 1)"),
    ("UPPER / LOWER / TRIM / LEN(text)", "Case, spaces, length"),
    ("REPLACE(text, old, new)   REGEX_REPLACE(text, pattern, new)", "Replace text"),
    ("CONTAINS / STARTSWITH / ENDSWITH(text, x)", "True/False tests (ignore case)"),
    ("REGEX_EXTRACT(text, pattern[, group[, default]])", "Pull part of a text; error if not found unless a default is given"),
    ("TO_NUMBER(x)   TO_NUMBER_OR(x, fallback)   TO_TEXT(x)", "Conversions"),
    ("ROUND(x, n)   ABS(x)   MIN(a, b)   MAX(a, b)", "Maths"),
    ("ISBLANK(x)", "True when empty"),
    ("TRANSFORM_ID(text)", "Site id the way the old tool wrote it: CR_0206 -> C0206"),
    ("FIND_ITEM(list_text, \"128\", \"QAM\")", "Position of the first list item containing all words (-1 if none)"),
    ("PICK_AT(list_text, position)", "Item at that position of a comma/line-break separated cell (empty if none)"),
    ("ITEM_COUNT(list_text)", "How many items a comma/line-break separated cell holds"),
    ("COUNT_SAME(\"Site 1 ID\", \"Site 2 ID\")", "How many Link Information rows have the same values in those columns"),
    ("RULE(\"NAME\")", "Result of another rule for the same link"),
    ("APPLY(\"NAME\", value)", "Run a pattern/map table rule on any value"),
    ("a if condition else b", "Conditional - only the chosen branch is evaluated"),
]


# ----------------------------------------------------------------------------- rules
@dataclass
class Rule:
    name: str
    type: str = "expression"                 # expression | map | patterns
    column: str = ""                         # template column this rule fills ("" = helper rule used by other rules)
    description: str = ""
    expression: str = ""                     # expression: the formula;  map/patterns: the input value
    table: Dict[str, Any] = field(default_factory=dict)             # map
    patterns: List[Dict[str, Any]] = field(default_factory=list)    # patterns: [{match: regex, result: value}]
    default: Optional[Any] = None
    has_default: bool = False
    allow_blank_inputs: bool = False
    case_insensitive: bool = True
    kind: str = "auto"                       # how to write the result: auto | text | number | integer
    required: bool = False
    confirm: bool = False                    # uncertain - the user must confirm it once
    evidence: str = ""                       # why the rule is/was uncertain (shown in the editor)
    example: str = ""                        # short "how the cell will look" text
    update: str = "overwrite"                # on rows already in the template: overwrite | keep (keep the existing value if there is one)

    def to_yaml_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {}
        if self.column:
            d["column"] = self.column
        d["description"] = self.description
        d["type"] = self.type
        d["expression" if self.type == "expression" else "input"] = self.expression
        if self.type == "map":
            d["table"] = {str(k): v for k, v in self.table.items()}
            d["case_insensitive"] = self.case_insensitive
        if self.type == "patterns":
            d["patterns"] = [{"match": p["match"], "result": p["result"]} for p in self.patterns]
        if self.has_default:
            d["default"] = self.default if self.default is not None else ""
        if self.allow_blank_inputs:
            d["allow_blank_inputs"] = True
        if self.kind != "auto":
            d["kind"] = self.kind
        if self.required:
            d["required"] = True
        if self.confirm:
            d["confirm"] = True
        if self.evidence:
            d["evidence"] = self.evidence
        if self.example:
            d["example"] = self.example
        if self.update != "overwrite":
            d["update"] = self.update
        return d


def rule_hash(rule: Rule) -> str:
    """Fingerprint of the exact rule text - a confirmation is only valid for the text that was confirmed."""
    keep = rule.to_yaml_dict()
    for k in ("confirm", "evidence", "description", "example"):
        keep.pop(k, None)
    return hashlib.sha256(json.dumps(keep, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]


def rule_from_body(name: str, body: Dict[str, Any]) -> Rule:
    if not isinstance(body, dict):
        raise LogicError(f"Rule {name}: must contain 'expression:' (or 'type: map' / 'type: patterns')")
    typ = str(body.get("type", "expression")).lower()
    if typ not in ("expression", "map", "patterns"):
        raise LogicError(f"Rule {name}: type must be expression, map or patterns")
    expr = body.get("expression") if typ == "expression" else body.get("input", body.get("expression"))
    table = body.get("table") or {}
    if typ == "map" and not isinstance(table, dict):
        raise LogicError(f"Rule {name}: 'table' must be key: value pairs")
    pats = body.get("patterns") or []
    if typ == "patterns":
        if not pats or any(not isinstance(p, dict) or "match" not in p or "result" not in p for p in pats):
            raise LogicError(f"Rule {name}: 'patterns' must be a list of  match: / result:  pairs")
    kind = str(body.get("kind", "auto")).lower()
    if kind not in KINDS:
        raise LogicError(f"Rule {name}: kind must be one of {', '.join(KINDS)}")
    return Rule(name=str(name), type=typ, column=str(body.get("column", "") or ""),
                description=str(body.get("description", "") or ""),
                expression=str(expr if expr is not None else ""), table=dict(table), patterns=[dict(p) for p in pats],
                default=body.get("default"), has_default="default" in body,
                allow_blank_inputs=bool(body.get("allow_blank_inputs", False)),
                case_insensitive=bool(body.get("case_insensitive", True)), kind=kind,
                required=bool(body.get("required", False)), confirm=bool(body.get("confirm", False)),
                evidence=str(body.get("evidence", "") or ""), example=str(body.get("example", "") or ""),
                update=("keep" if str(body.get("update", "overwrite")).lower() == "keep" else "overwrite"))


def parse_expression(expr: str) -> Tuple[str, List[Ref]]:
    """Replace [Ref.Label] tokens by variables V0, V1... (string literals are left alone)."""
    out: List[str] = []
    refs: List[Ref] = []
    i, n = 0, len(expr)
    while i < n:
        ch = expr[i]
        if ch in "\"'":
            j = i + 1
            while j < n and expr[j] != ch:
                j += 2 if expr[j] == "\\" else 1
            if j >= n:
                raise LogicError("Unclosed quote in expression")
            out.append(expr[i:j + 1])
            i = j + 1
        elif ch == "[" and expr[i + 1:].lstrip()[:1] in set("\"'0123456789-+([]") and expr[i + 1:].lstrip()[:1] != "":
            out.append(ch)                                   # a list literal such as ["a", "b"], not a column reference
            i += 1
        elif ch == "[":
            j = expr.find("]", i + 1)
            if j < 0:
                raise LogicError("Missing ']' in expression")
            token = expr[i + 1:j]
            if "." not in token:
                raise LogicError(f"Reference [{token}] must look like [File.Label]")
            ref, label = token.split(".", 1)
            key = (ref.strip(), clean_label(label))
            if key not in refs:
                refs.append(key)
            out.append(f"V{refs.index(key)}")
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out), refs


def _norm_key(s: Any, ci: bool) -> str:
    s = re.sub(r"\s+", " ", to_text(s)).strip()
    return s.casefold() if ci else s


class CompiledRule:
    def __init__(self, rule: Rule, lib: "LogicLibrary"):
        self.rule, self.lib = rule, lib
        functions = lib.functions()
        text = rule.expression.strip()
        if not text:
            raise LogicError(f"Rule {rule.name}: expression is empty")
        py, own_refs = parse_expression(text)
        try:
            tree = ast.parse(py, mode="eval")
        except SyntaxError as e:
            raise LogicError(f"Rule {rule.name}: syntax error - {e.msg} (near '{(e.text or '').strip()[:40]}'). "
                             f"Use == for equals, 'and'/'or', quotes around text.")
        deps: List[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if not isinstance(node.func, ast.Name) or node.func.id not in functions:
                    nm = getattr(node.func, "id", "?")
                    raise LogicError(f"Rule {rule.name}: unknown function '{nm}'")
                fid = node.func.id
                if fid in ("RULE", "APPLY") and (not node.args or not isinstance(node.args[0], ast.Constant)):
                    raise LogicError(f"Rule {rule.name}: {fid}() needs the rule name in quotes, e.g. {fid}(\"NAME\")")
                if fid in ("RULE", "APPLY"):
                    target = str(node.args[0].value)
                    if target not in lib.rules:
                        raise LogicError(f"Rule {rule.name}: {fid}(\"{target}\") - no such rule")
                    if fid == "RULE":
                        deps.append(target)
        self._own: List[Ref] = list(own_refs)
        self.refs: List[Ref] = list(own_refs)
        for d in deps:                                   # inputs of called rules are inputs of this rule too
            if d == rule.name or d in lib._compiling:
                raise LogicError(f"Rule {rule.name}: rules call each other in a circle ({d})")
            lib._compiling.append(rule.name)
            try:
                sub = lib.compile(d)
            finally:
                lib._compiling.pop()
            for r in sub.refs:
                if r not in self.refs:
                    self.refs.append(r)
        self._tree, self._py = tree.body, py
        self._ev = SimpleEval(functions=functions)
        self.pure_ref = bool(re.fullmatch(r"\[[^\[\]]+\]", text)) and rule.type == "expression"
        self._table = {_norm_key(k, rule.case_insensitive): v for k, v in rule.table.items()} if rule.type == "map" else None
        self._pats = None
        if rule.type == "patterns":
            self._pats = []
            for p in rule.patterns:
                try:
                    self._pats.append((re.compile(str(p["match"]), re.IGNORECASE), p["result"]))
                except re.error as e:
                    raise LogicError(f"Rule {rule.name}: bad pattern '{p['match']}' - {e}")

    @property
    def blank_ok(self) -> bool:
        """A plain copy of one cell may be blank; any rule that combines cells blocks on blanks unless told otherwise."""
        return self.rule.allow_blank_inputs or self.pure_ref

    def evaluate(self, getter: Callable[[str, str], Any]) -> Any:
        self.lib._stack.append(getter)
        try:
            self._ev.names = {f"V{i}": getter(r, l) for i, (r, l) in enumerate(self._own)}
            try:
                value = self._ev.eval(self._py, previously_parsed=self._tree)
            except LogicError:
                raise
            except Exception as e:
                raise LogicError(f"{type(e).__name__}: {e}")
        finally:
            self.lib._stack.pop()
        if self.rule.type in ("map", "patterns"):
            return self.apply_value(value)
        return value

    def apply_value(self, value: Any) -> Any:
        """Map / patterns tables applied to a value."""
        r = self.rule
        if r.type == "map":
            if is_blank(value):
                return ""
            key = _norm_key(value, r.case_insensitive)
            if key in self._table:
                return self._table[key]
            if r.has_default:
                return to_text(value) if r.default == "@input" else r.default
            raise LogicError(f"'{to_text(value)}' is not in map table {r.name}")
        if r.type == "patterns":
            text = to_text(value)
            if text.strip() == "":
                return ""
            for pat, res in self._pats:
                if pat.search(text):
                    return res
            if r.has_default:
                return text.strip() if r.default == "@input" else r.default
            raise LogicError(f"'{text}' matches none of the patterns of {r.name}")
        raise LogicError(f"{r.name} is not a map/patterns rule")


class LogicLibrary:
    def __init__(self, default_path: Path, user_path: Optional[Path] = None, history_dir: Optional[Path] = None):
        self.default_path = Path(default_path)
        self.user_path = Path(user_path) if user_path else None
        self.history_dir = Path(history_dir) if history_dir else None
        self.defaults: Dict[str, Rule] = {}
        self.user_rules: Dict[str, Rule] = {}
        self.confirmed: Dict[str, str] = {}
        self.rules: Dict[str, Rule] = {}
        self.sha = ""
        self._cache: Dict[str, CompiledRule] = {}
        self._functions: Optional[Dict[str, Callable]] = None
        self._stack: List[Callable] = []
        self._compiling: List[str] = []
        self._extra: Dict[str, Callable] = {}
        self.load()

    # ------------------------------------------------------------------ loading
    @staticmethod
    def _read(path: Optional[Path]) -> Dict[str, Any]:
        if not path or not Path(path).exists():
            return {}
        try:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            raise LogicError(f"{Path(path).name} is not valid YAML: {e}")
        if not isinstance(data, dict):
            raise LogicError(f"{Path(path).name} must be a list of 'NAME:' entries")
        return data

    def load(self):
        self._cache, self._functions = {}, None
        self.defaults = {str(n): rule_from_body(str(n), b) for n, b in self._read(self.default_path).items()
                         if not str(n).startswith("_")}
        user = self._read(self.user_path)
        self.user_rules = {str(n): rule_from_body(str(n), b) for n, b in user.items() if not str(n).startswith("_")}
        self.confirmed = {str(k): str(v) for k, v in (user.get("_confirmed") or {}).items()}
        self.rules = dict(self.defaults)
        self.rules.update(self.user_rules)
        blob = json.dumps({n: r.to_yaml_dict() for n, r in sorted(self.rules.items())}, sort_keys=True, default=str)
        self.sha = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    # ------------------------------------------------------------------ queries
    def names(self) -> List[str]:
        return sorted(self.rules)

    def column_rules(self) -> Dict[str, Rule]:
        return {r.column: r for r in self.rules.values() if r.column}

    def is_modified(self, name: str) -> bool:
        return name in self.user_rules and name in self.defaults

    def is_custom(self, name: str) -> bool:
        return name in self.user_rules and name not in self.defaults

    def pending_confirmation(self) -> List[str]:
        return [n for n, r in sorted(self.rules.items()) if r.confirm and self.confirmed.get(n) != rule_hash(r)]

    # ------------------------------------------------------------------ functions
    def add_function(self, name: str, fn: Callable):
        self._extra[name] = fn
        self._functions = None
        self._cache = {}

    def functions(self) -> Dict[str, Callable]:
        if self._functions is None:
            f = base_functions()

            def lookup(table, key, default=_NO):
                t = self.rules.get(str(table))
                if t is None or t.type != "map":
                    raise LogicError(f"LOOKUP: map table '{table}' not found")
                try:
                    return self.compile(str(table)).apply_value(key)
                except LogicError:
                    if default is not _NO:
                        return default
                    raise

            def rule_fn(name):
                if not self._stack:
                    raise LogicError("RULE() can only be used inside a rule")
                return self.compile(str(name)).evaluate(self._stack[-1])

            def apply_fn(name, value):
                return self.compile(str(name)).apply_value(value)
            f["LOOKUP"], f["RULE"], f["APPLY"] = lookup, rule_fn, apply_fn
            f.update(self._extra)
            self._functions = f
        return self._functions

    def compile(self, name: str) -> CompiledRule:
        if name not in self.rules:
            raise LogicError(f"Logic rule '{name}' does not exist")
        if name not in self._cache:
            self._cache[name] = CompiledRule(self.rules[name], self)
        return self._cache[name]

    def compile_rule(self, rule: Rule) -> CompiledRule:
        """Compile an edited rule without saving it (editor 'Test')."""
        saved = self.rules.get(rule.name)
        cached = self._cache.pop(rule.name, None)
        self.rules[rule.name] = rule
        try:
            return CompiledRule(rule, self)
        finally:
            if saved is None:
                self.rules.pop(rule.name, None)
            else:
                self.rules[rule.name] = saved
            if cached is not None:
                self._cache[rule.name] = cached

    # ------------------------------------------------------------------ saving / reset / confirm
    def _write_user(self):
        if not self.user_path:
            return
        if self.user_path.exists() and self.history_dir:
            self.history_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            shutil.copy2(self.user_path, self.history_dir / f"logic_user_{stamp}.yaml")
        data: Dict[str, Any] = {n: r.to_yaml_dict() for n, r in sorted(self.user_rules.items())}
        data["_confirmed"] = dict(sorted(self.confirmed.items()))
        text = ("# YOUR changes to the logic rules (the shipped defaults are in logic_default.yaml).\n"
                "# Delete a rule here - or press 'Reset to default' in the app - to get the default back.\n"
                + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000))
        self.user_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.user_path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.user_path)
        self.load()

    def set_rule(self, rule: Rule):
        """Save the user's version of a rule (saving counts as confirming it)."""
        default = self.defaults.get(rule.name)
        if default is not None and default.to_yaml_dict() == rule.to_yaml_dict():
            self.user_rules.pop(rule.name, None)
        else:
            self.user_rules[rule.name] = rule
        self.confirmed[rule.name] = rule_hash(rule)
        self._write_user()

    def confirm(self, name: str):
        self.confirmed[name] = rule_hash(self.rules[name])
        self._write_user()

    def reset(self, name: str):
        self.user_rules.pop(name, None)
        self.confirmed.pop(name, None)
        self._write_user()

    def reset_all(self):
        self.user_rules, self.confirmed = {}, {}
        self._write_user()

    def delete_custom(self, name: str):
        if name in self.user_rules and name not in self.defaults:
            self.user_rules.pop(name)
            self.confirmed.pop(name, None)
            self._write_user()
