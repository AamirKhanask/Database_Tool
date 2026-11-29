"""Locations of config / assets. Works from source and from a PyInstaller .exe."""
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).parent          # next to the .exe (user-editable)
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent
    BUNDLE_DIR = APP_DIR

CONFIG_DIR = APP_DIR / "config"
LOGIC_DEFAULT = CONFIG_DIR / "logic_default.yaml"       # shipped rules (never edited by the app)
LOGIC_USER = CONFIG_DIR / "logic_user.yaml"             # the user's changes
LOGIC_HISTORY_DIR = CONFIG_DIR / "logic_history"
PRESET_FILE = CONFIG_DIR / "preset.yaml"
FIELD_LISTS_FILE = CONFIG_DIR / "field_lists.yaml"
SESSION_FILE = CONFIG_DIR / "last_session.json"
ASSETS_DIR = BUNDLE_DIR / "assets"
DEFAULT_OUTPUT_DIR = APP_DIR / "outputs"


def ensure_dirs():
    for d in (CONFIG_DIR, LOGIC_HISTORY_DIR, DEFAULT_OUTPUT_DIR):
        d.mkdir(parents=True, exist_ok=True)
