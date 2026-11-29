import os
import subprocess
import sys
from tkinter import messagebox


def open_path(path: str):
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)                                  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception as e:
        messagebox.showerror("Open", str(e))
