"""Plain data classes stored in the profile JSON."""
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Any, Optional


@dataclass
class ColumnInfo:
    index: int            # 1-based physical column
    letter: str
    label_id: str         # UNIQUE label inside the file - this is what mappings store
    label: str            # full detected label ("Group | Sub-label")
    path: List[str] = field(default_factory=list)
    leaf: str = ""


@dataclass
class FileSchema:
    alias: str                       # name used in mappings / logic, e.g. "Links"
    path: str = ""
    sheet: str = ""
    header_first: int = 1            # 1-based sheet rows
    header_last: int = 1
    data_first: int = 2
    columns: List[ColumnInfo] = field(default_factory=list)
    confidence: float = 0.0
    header_source: str = "auto"      # auto | manual | stored
    fingerprint: str = ""
    propagate_merged: bool = True    # merged cells in DATA rows repeat their value
    skip_hidden_rows: bool = False
    meta_rows: List[int] = field(default_factory=list)   # e.g. "Vendor | List" ownership-tag rows under the header

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "FileSchema":
        d = dict(d)
        cols = [ColumnInfo(**c) for c in d.pop("columns", [])]
        known = FileSchema.__dataclass_fields__.keys()
        return FileSchema(columns=cols, **{k: v for k, v in d.items() if k in known})

    def col(self, label_id: str) -> Optional[ColumnInfo]:
        for c in self.columns:
            if c.label_id == label_id:
                return c
        return None

    def labels(self) -> List[str]:
        return [c.label_id for c in self.columns]


@dataclass
class Join:
    name: str                        # usable in mappings / logic as [Name.Label]
    target: str                      # source alias to look up in
    from_ref: str                    # driver alias or an EARLIER join name
    from_labels: List[str] = field(default_factory=list)
    to_labels: List[str] = field(default_factory=list)
    normalizer: str = "exact"
    unordered: bool = False          # A-B equals B-A (link end pairs)
    on_duplicate: str = "error"      # error | first | last   (identical duplicate rows are always fine)
    fallback: str = ""               # second key normalizer tried when the first finds nothing
    missing: str = "error"           # error | warn   (severity when no matching row exists)


@dataclass
class Mapping:
    column: str                      # template label_id
    ref: str = ""                    # driver alias or join name   (direct copy)
    label: str = ""                  # label_id inside that source (direct copy)
    logic: str = ""                  # rule name from logic_library.yaml
    constant: str = ""               # fixed text
    as_text: bool = False
    required: bool = False
    kind: str = "auto"               # auto | text | number | integer

    def mode(self) -> str:
        if self.logic:
            return "logic"
        if self.constant != "":
            return "constant"
        if self.ref and self.label:
            return "direct"
        return "none"


@dataclass
class Options:
    clear_existing: bool = False
    extend_filter: bool = True
    highlight_flags: bool = True
    strict: bool = False
    full_provenance: bool = True
    verify: bool = True


@dataclass
class Profile:
    version: int = 1
    template: Optional[FileSchema] = None
    sources: List[FileSchema] = field(default_factory=list)
    driver: str = ""
    joins: List[Join] = field(default_factory=list)
    mappings: List[Mapping] = field(default_factory=list)
    options: Options = field(default_factory=Options)
    output_dir: str = ""
    expansion: Optional[Dict[str, str]] = None      # one output row per item of a list cell {"ref","near","far"}
    driver_key: str = ""                            # driver rows with a blank value here are skipped
    update_keys: List[str] = field(default_factory=list)   # template columns that identify an existing row
    write_mode: str = ""                            # "" (ask) | update | append | fill

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "template": self.template.to_dict() if self.template else None,
            "sources": [s.to_dict() for s in self.sources],
            "driver": self.driver,
            "joins": [asdict(j) for j in self.joins],
            "mappings": [asdict(m) for m in self.mappings],
            "options": asdict(self.options),
            "output_dir": self.output_dir,
            "expansion": self.expansion, "driver_key": self.driver_key,
            "update_keys": self.update_keys, "write_mode": self.write_mode,
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Profile":
        p = Profile()
        p.version = d.get("version", 1)
        if d.get("template"):
            p.template = FileSchema.from_dict(d["template"])
        p.sources = [FileSchema.from_dict(s) for s in d.get("sources", [])]
        p.driver = d.get("driver", "")
        p.joins = [Join(**{k: v for k, v in j.items() if k in Join.__dataclass_fields__}) for j in d.get("joins", [])]
        p.mappings = [Mapping(**{k: v for k, v in m.items() if k in Mapping.__dataclass_fields__}) for m in d.get("mappings", [])]
        p.options = Options(**{k: v for k, v in d.get("options", {}).items()
                               if k in Options.__dataclass_fields__})
        p.output_dir = d.get("output_dir", "")
        p.expansion = d.get("expansion")
        p.driver_key = d.get("driver_key", "")
        p.update_keys = list(d.get("update_keys", []))
        p.write_mode = d.get("write_mode", "")
        return p

    def source(self, alias: str) -> Optional[FileSchema]:
        for s in self.sources:
            if s.alias == alias:
                return s
        return None

    def join(self, name: str) -> Optional[Join]:
        for j in self.joins:
            if j.name == name:
                return j
        return None
