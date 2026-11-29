"""Registers the bundled Nothing-style fonts for THIS program only (nothing is installed on the PC).

Doto       - dot-matrix display font (close to Nothing's Ndot 57)       OFL licence
Space Mono - monospaced text font (close in spirit to Lettera Mono)      OFL licence
Windows: GDI private fonts.  Linux: fontconfig application fonts.  Anything else: falls back gracefully.
"""
import sys
from pathlib import Path

import paths

FONT_DIR = paths.ASSETS_DIR / "fonts"
_done = False
registered = 0


def register_private_fonts() -> int:
    global _done, registered
    if _done:
        return registered
    _done = True
    files = sorted(FONT_DIR.glob("*.ttf")) if FONT_DIR.exists() else []
    n = 0
    try:
        if sys.platform.startswith("win"):
            import ctypes
            for f in files:
                if ctypes.windll.gdi32.AddFontResourceExW(str(f), 0x10, 0):      # FR_PRIVATE
                    n += 1
        elif sys.platform.startswith("linux"):
            import ctypes
            import ctypes.util
            lib = ctypes.CDLL(ctypes.util.find_library("fontconfig") or "libfontconfig.so.1")
            lib.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            for f in files:
                if lib.FcConfigAppFontAddFile(None, str(f).encode()):
                    n += 1
    except Exception:
        n = 0
    registered = n
    return n
