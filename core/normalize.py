"""Text / key normalisation. Used for MATCHING only - written values stay untouched."""
import re
import unicodedata
from datetime import date, datetime

_WS = re.compile(r"\s+")
_ZW = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)
EXCEL_ERRORS = {"#N/A", "#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#NULL!", "#NUM!", "#SPILL!", "#CALC!"}


def is_blank(v) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def to_text(v) -> str:
    """Canonical text of a cell value (no '.0' on whole numbers)."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v == v and v not in (float("inf"), float("-inf")) and v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return format(v, ".15g")
    if isinstance(v, datetime):
        return v.isoformat(sep=" ") if (v.hour or v.minute or v.second) else v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def clean_label(v) -> str:
    """Header label: collapse line-breaks / repeated spaces. Case is preserved."""
    s = unicodedata.normalize("NFKC", to_text(v)).translate(_ZW).replace("\xa0", " ")
    return _WS.sub(" ", s).strip()


def label_key(s: str) -> str:
    return clean_label(s).casefold()


def _exact(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).translate(_ZW).replace("\xa0", " ")
    return _WS.sub(" ", s).strip().casefold()


def _alnum(s: str) -> str:
    return re.sub(r"[^0-9a-z]", "", _exact(s))


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def site_code(site_name: str) -> str:
    """Ported from the old tool's normalize_site_name (XR_NNNN / XR-NNNN / XRNNNN -> XR_NNNN)."""
    if not site_name or str(site_name).strip().lower() in ("", "nan"):
        return ""
    s = str(site_name).strip()
    up = s.upper()
    m = re.search(r"([A-Z]{1,2})[_-]?(\d{4,5})", up)
    if m:
        letters, digits = m.group(1), m.group(2)
        if len(letters) == 1:
            letters += "R"
        return f"{letters}_{digits}"
    base = s.split("-")[0].strip() if "-" in s else s.strip()
    if "_" in base:
        base = base.split("_", 1)[1]
    else:
        m2 = re.match(r"^[A-Z]{1,2}([A-Z][a-z]+)", base)
        if m2:
            base = m2.group(1)
    return re.sub(r"[_\s]", "", base.upper())


def _site_id(s: str) -> str:
    """main.py transform_id as a matching key: CR_0206 == C0206 (case-insensitive)."""
    return re.sub(r"r_", "", _exact(s))


NULL_TOKENS = {"nan", "none", "nat", "#n/a"}          # the old tool treated these texts as empty


NORMALIZERS = {
    "exact": _exact,       # trim, collapse spaces, ignore case
    "alnum": _alnum,       # letters+digits only ("AB-12" == "ab_12" == "AB 12")
    "digits": _digits,     # digits only
    "site_id": _site_id,   # CR_0206 and C0206 are the same site
    "site_code": lambda s: site_code(s),  # telecom site-id style (old tool logic)
}
NORMALIZER_HELP = {
    "exact": "Trim + ignore case + collapse spaces (safest, default)",
    "alnum": "Ignore case, spaces, dashes, underscores",
    "digits": "Compare digits only",
    "site_id": "Site id without the R_ (CR_0206 = C0206)",
    "site_code": "Telecom site code (XR_1234 / XR-1234 / XR1234 are equal)",
}


def normalize_key(text: str, kind: str) -> str:
    return NORMALIZERS[kind](text)
