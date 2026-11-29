"""Side-widget logic with NO GUI code (so it can be unit-tested): weather, messages, reminders, settings."""
import json
import random
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import paths

CONFIG_FILE = paths.CONFIG_DIR / "widget.json"
USER_AGENT = "TemplateFiller/1.0"

# --------------------------------------------------------------------------- weather codes (WMO)
_KIND = {0: "clear", 1: "clear", 2: "partly", 3: "cloud", 45: "fog", 48: "fog",
         51: "rain", 53: "rain", 55: "rain", 56: "rain", 57: "rain", 61: "rain", 63: "rain", 65: "rain",
         66: "rain", 67: "rain", 71: "snow", 73: "snow", 75: "snow", 77: "snow", 80: "rain", 81: "rain",
         82: "rain", 85: "snow", 86: "snow", 95: "storm", 96: "storm", 99: "storm"}
_TEXT = {0: "Clear sky", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Icy fog",
         51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
         61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
         71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Rain showers",
         81: "Rain showers", 82: "Violent showers", 85: "Snow showers", 86: "Snow showers",
         95: "Thunderstorm", 96: "Thunderstorm, hail", 99: "Thunderstorm, hail"}


def condition(code: int) -> Tuple[str, str]:
    return _KIND.get(int(code), "cloud"), _TEXT.get(int(code), "Unknown")


def c_to_f(c: float) -> float:
    return c * 9 / 5 + 32


def fmt_temp(c: Optional[float], units: str = "C") -> str:
    if c is None:
        return "--"
    return f"{round(c_to_f(c) if units == 'F' else c):d}\u00b0"


# --------------------------------------------------------------------------- network (stdlib only)
def fetch_json(url: str, timeout: float = 8.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def geocode(name: str) -> Dict[str, Any]:
    url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
        {"name": name, "count": 1, "language": "en", "format": "json"})
    res = (fetch_json(url).get("results") or [])
    if not res:
        raise ValueError(f"City '{name}' was not found.")
    r = res[0]
    place = ", ".join(x for x in (r.get("name"), r.get("country")) if x)
    return {"lat": float(r["latitude"]), "lon": float(r["longitude"]), "place": place}


def locate_by_ip() -> Dict[str, Any]:
    errors = []
    for url, parse in (
        ("https://ipwho.is/", lambda d: (d["latitude"], d["longitude"], d.get("city"), d.get("country")) if d.get("success", True) else None),
        ("https://ipapi.co/json/", lambda d: (d["latitude"], d["longitude"], d.get("city"), d.get("country_name"))),
    ):
        try:
            got = parse(fetch_json(url, 6))
            if got and got[0] is not None:
                lat, lon, city, country = got
                return {"lat": float(lat), "lon": float(lon), "place": ", ".join(x for x in (city, country) if x) or "My location"}
        except Exception as e:
            errors.append(str(e))
    raise RuntimeError("Could not detect your location automatically. Use 'City...' to type it.")


def fetch_weather(lat: float, lon: float) -> Dict[str, Any]:
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 4, "wind_speed_unit": "kmh",
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min"})
    return parse_weather(fetch_json(url))


def parse_weather(p: Dict[str, Any]) -> Dict[str, Any]:
    cur, daily = p["current"], p["daily"]
    kind, text = condition(cur["weather_code"])
    days = []
    for i in range(1, min(4, len(daily["time"]))):             # next 3 days (index 0 is today)
        d = date.fromisoformat(daily["time"][i])
        k, _ = condition(daily["weather_code"][i])
        days.append({"day": d.strftime("%a"), "kind": k, "hi": daily["temperature_2m_max"][i],
                     "lo": daily["temperature_2m_min"][i]})
    return {"temp": cur["temperature_2m"], "feels": cur.get("apparent_temperature"),
            "humidity": cur.get("relative_humidity_2m"), "wind": cur.get("wind_speed_10m"),
            "code": cur["weather_code"], "kind": kind, "text": text, "is_day": bool(cur.get("is_day", 1)),
            "hi": daily["temperature_2m_max"][0], "lo": daily["temperature_2m_min"][0],
            "utc_offset": int(p.get("utc_offset_seconds", 0)), "forecast": days,
            "fetched": datetime.now().isoformat(timespec="seconds")}


def city_time(w: Optional[Dict[str, Any]]) -> Optional[datetime]:
    if not w:
        return None
    return datetime.now(timezone.utc) + timedelta(seconds=w.get("utc_offset", 0))


# --------------------------------------------------------------------------- settings file
def load_config() -> Dict[str, Any]:
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_config(cfg: Dict[str, Any]):
    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CONFIG_FILE)
    except Exception:
        pass


# --------------------------------------------------------------------------- reminders
REPEATS = {                                    # python weekday: Monday=0 ... Sunday=6
    "Once": None,
    "Every day": {0, 1, 2, 3, 4, 5, 6},
    "Mon - Fri": {0, 1, 2, 3, 4},
    "Sun - Thu": {6, 0, 1, 2, 3},
}


def parse_hhmm(s: str) -> dtime:
    try:
        h, m = s.strip().split(":")
        return dtime(int(h), int(m))
    except Exception:
        raise ValueError("Time must look like 08:30 (24-hour).")


def new_reminder(text: str, hhmm: str, day: str, repeat: str) -> Dict[str, Any]:
    text = text.strip()
    if not text:
        raise ValueError("Write the reminder text.")
    parse_hhmm(hhmm)
    if repeat not in REPEATS:
        raise ValueError("Unknown repeat option.")
    if repeat == "Once":
        try:
            date.fromisoformat(day)
        except Exception:
            raise ValueError("Date must look like 2026-11-30.")
    return {"id": uuid.uuid4().hex[:8], "text": text, "time": hhmm.strip(), "date": day if repeat == "Once" else "",
            "repeat": repeat, "last_fired": "", "snooze": ""}


def _target(rem: Dict[str, Any], now: datetime) -> datetime:
    t = parse_hhmm(rem["time"])
    d = date.fromisoformat(rem["date"]) if rem["repeat"] == "Once" and rem.get("date") else now.date()
    return datetime.combine(d, t)


def reminder_due(rem: Dict[str, Any], now: datetime) -> bool:
    if rem.get("snooze"):
        return now >= datetime.fromisoformat(rem["snooze"])
    if rem["repeat"] == "Once":
        return now >= _target(rem, now) and not rem.get("last_fired")
    days = REPEATS.get(rem["repeat"]) or set()
    return (now.weekday() in days and now >= _target(rem, now)
            and rem.get("last_fired", "")[:10] != now.date().isoformat())


def minutes_late(rem: Dict[str, Any], now: datetime) -> int:
    return max(0, int((now - _target(rem, now)).total_seconds() // 60))


def mark_done(rem: Dict[str, Any], now: datetime) -> bool:
    """Record that it fired. Returns True if the reminder should be kept (it repeats)."""
    rem["last_fired"] = now.isoformat(timespec="seconds")
    rem["snooze"] = ""
    return rem["repeat"] != "Once"


def snooze(rem: Dict[str, Any], now: datetime, minutes: int = 10):
    rem["snooze"] = (now + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def describe(rem: Dict[str, Any]) -> str:
    when = rem["time"]
    if rem["repeat"] == "Once":
        d = rem.get("date", "")
        return f"{d[5:]} {when}" if d and d != date.today().isoformat() else when
    return f"{when}  {rem['repeat']}"


# --------------------------------------------------------------------------- friendly messages
_TIME = {
    "morning": ["Good morning. A clean Dry run first, then the real thing.",
                "New day, fresh data. Let's keep every cell traceable.",
                "Morning! Coffee first, flags second."],
    "afternoon": ["Afternoon check: any flagged cells left to review?",
                  "Steady pace beats rushing - especially with customer data.",
                  "Halfway through the day. Save your profile before you forget."],
    "evening": ["Evening. Verify twice, close once.",
                "Wrap-up time: save your profile, back up the output.",
                "Good evening. Tomorrow-you will thank you for the audit report."],
    "night": ["Late night? Double-check before you send anything.",
              "Tired eyes miss things - the verifier doesn't. Still, get some rest.",
              "The network never sleeps, but you should."],
}
_TIPS = [
    "Labels, not letters: reorder source columns all you like - the mapping follows the label.",
    "A blank, flagged cell is always better than a confident wrong one.",
    "Dry run costs nothing and catches almost everything.",
    "Duplicate IDs in a lookup sheet? They get flagged, never guessed.",
    "Check the red header band in the Labels tab for every new file layout.",
    "Use the Text box in Mapping for IDs - it keeps leading zeros safe.",
    "Logic rules live in a YAML file. Change a rule, rerun, done - no code.",
    "Save a profile once; next month is a one-click job.",
    "Strict mode refuses to write output if even one error is flagged.",
    "Click the audit report - every filled cell shows where it came from.",
]
_COOL = [
    "Precision is a habit, not a feature.",
    "Small checks, big trust.",
    "Good data is quiet. Bad data is loud - luckily, we flag it.",
    "Every verified cell is one less late-night phone call.",
    "Clean inputs, clean outputs. Be the cleaner.",
    "Slow is smooth, smooth is fast.",
    "Today's careful mapping is next month's free afternoon.",
    "Measure twice, fill once.",
]


def _weather_line(w: Dict[str, Any], units: str) -> Optional[str]:
    t, kind, wind = w.get("temp"), w.get("kind"), w.get("wind") or 0
    shown = fmt_temp(t, units)
    if kind == "storm":
        return "Thunderstorm outside - a good day to stay in and fill templates."
    if kind == "rain":
        return "Rain outside. Perfect excuse to stay in and validate links."
    if kind == "snow":
        return "Snow outside. Warm drink, careful data."
    if kind == "fog":
        return "Foggy out there - at least your data has perfect visibility."
    if t is not None and t >= 38:
        return f"{shown} out there - hydrate, and spare a thought for the outdoor units."
    if t is not None and t <= 5:
        return f"{shown} outside. Stay warm."
    if wind >= 40:
        return "Windy today - hoping every antenna alignment holds."
    if kind == "clear" and not w.get("is_day", True):
        return "Clear night sky - proper link-budget weather."
    if kind == "clear":
        return "Clear skies today. Smooth sailing for the data too."
    return None


def pick_message(now: datetime, weather: Optional[Dict[str, Any]] = None, units: str = "C",
                 last: str = "", rng: Optional[random.Random] = None) -> str:
    rng = rng or random
    h = now.hour
    period = "morning" if 5 <= h < 12 else "afternoon" if 12 <= h < 17 else "evening" if 17 <= h < 22 else "night"
    pools: List[List[str]] = [_TIME[period], _TIPS, _COOL, _TIPS]
    if weather:
        wl = _weather_line(weather, units)
        if wl:
            pools += [[wl], [wl]]
    for _ in range(8):
        pool = rng.choice(pools)
        msg = rng.choice(pool)
        if msg != last:
            return msg
    return msg
