"""Verbatim copies of the helper functions of the ORIGINAL main.py - used to prove the new rules behave the same."""
import re
import pandas as pd


def _blank(v) -> bool:
    if v is None:
        return True
    try:
        if pd.isna(v):
            return True
    except (TypeError, ValueError):
        pass
    return str(v).strip().lower() in ("", "nan", "none", "nat", "#n/a")


def _s(v) -> str:
    return "" if _blank(v) else str(v).strip()


def _num(v):
    s = _s(v)
    if not s:
        return ""
    try:
        return float(s)
    except ValueError:
        return s


def transform_id(raw_id: str) -> str:
    s = _s(raw_id)
    return re.sub(r'R_', '', s) if s else ""


def map_type(v: str) -> str:
    t = _s(v).lower()
    if not t:
        return ""
    if "optical" in t:
        return "FON"
    if "access" in t:
        return "MW"
    return _s(v)


def map_region(v: str) -> str:
    r = _s(v)
    rl = r.lower()
    for kw, label in [("central", "Central"), ("north", "North"), ("south", "South"),
                      ("east", "East"), ("west", "West")]:
        if kw in rl:
            return label
    return r


def clean_tx_freq(raw: str) -> list:
    if not raw:
        return []
    parts = [p.strip() for p in re.split(r'[,\n\r]+', raw) if p.strip()]
    seen = []
    seen_set = set()
    for p in parts:
        freq = re.sub(r'_[HVhv]$', '', p).strip()
        if freq and freq not in seen_set:
            seen.append(freq)
            seen_set.add(freq)
    return seen


def pick_at(cell_text: str, position: int) -> str:
    if not cell_text:
        return ""
    parts = [p.strip() for p in re.split(r'[,\n\r]+', str(cell_text)) if p.strip()]
    if 0 <= position < len(parts):
        return parts[position]
    return ""


def find_128qam_pos(all_mod_text: str) -> int:
    if not all_mod_text:
        return -1
    parts = [p.strip() for p in re.split(r'[,\n\r]+', str(all_mod_text)) if p.strip()]
    for i, p in enumerate(parts):
        if "128" in p.upper() and "QAM" in p.upper():
            return i
    return -1


def map_modulation(v: str) -> str:
    s = _s(v)
    if not s:
        return ""
    return re.sub(r'(\d)(QAM)', r'\1 QAM', s, flags=re.IGNORECASE)


def is_sd_link(protection_raw: str) -> bool:
    s = _s(protection_raw).upper().replace(" ", "")
    if not s:
        return False
    if "SD" not in s:
        return False
    if "HSB" in s:
        return False
    return True


def map_protection(v: str) -> str:
    s = _s(v)
    if not s:
        return ""
    su = s.upper()

    if re.search(r'4\s*\*\s*\(.*1\+1.*\)\s*HSB', s, re.IGNORECASE) or \
       re.search(r'4\s*\*\s*\(.*1\+1\s*HSB\s*\)', s, re.IGNORECASE) or \
       "4+4 HSB" in su or "4+4HSB" in su:
        return "4+4 HSB"

    if re.search(r'2\s*\*\s*\(.*1\+1.*\)\s*HSB', s, re.IGNORECASE) or \
       re.search(r'2\s*\*\s*\(.*1\+1\s*HSB\s*\)', s, re.IGNORECASE) or \
       "2+2 HSB" in su or "2+2HSB" in su:
        return "2+2 HSB"

    if re.search(r'1\+1\s*HSB', s, re.IGNORECASE) or \
       re.search(r'1\s*\*\s*\(.*1\+1.*\)\s*HSB', s, re.IGNORECASE) or \
       re.search(r'1\s*\*\s*\(.*1\+1\s*HSB\s*\)', s, re.IGNORECASE) or \
       "1+1 HSB" in su or "1+1HSB" in su:
        return "1+1 HSB"

    if re.search(r'4\s*\*\s*\(.*1\+1\s*SD.*\)', s, re.IGNORECASE) or \
       "4+4 SD" in su or "4+4SD" in su:
        return "4+4 SD"

    if re.search(r'2\s*\*\s*\(.*1\+1\s*SD.*\)', s, re.IGNORECASE) or \
       "2+2 SD" in su or "2+2SD" in su:
        return "2+2 SD"

    if re.search(r'1\+1\s*SD', s, re.IGNORECASE) or "1+1 SD" in su:
        return "1+1 SD"

    if s.strip() == "1+0":
        return "1+0"

    return s


def map_link_aggregation(v: str) -> str:
    s = _s(v)
    if not s:
        return ""
    mapped = map_protection(s)
    if mapped in ("1+0", "1+1 HSB", "1+1 SD"):
        return "Single"
    return "Carrier Aggregation"


def map_polarization(v: str) -> str:
    s = _s(v).upper()
    if s == "H":
        return "H"
    if s == "V":
        return "V"
    if "H+V" in s or "H/V" in s or "XPIC" in s:
        return "XPIC"
    return _s(v)


def map_link_type(freq_band: str) -> str:
    s = _s(freq_band)
    try:
        fb = float(s)
        return "E Band" if fb >= 70 else "K Band"
    except ValueError:
        if "80" in s or "70" in s or "e" in s.lower():
            return "E Band"
        return "K Band"
