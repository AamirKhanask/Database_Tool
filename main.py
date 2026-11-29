"""Template Filler - entry point."""
import os
import sys
import tkinter as tk

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from gui.fonts import register_private_fonts
register_private_fonts()              # before any window exists
from gui.app import App
from gui.splash import SplashScreen


def launch():
    if os.environ.get("TF_NO_SPLASH"):
        root = tk.Tk()
        App(root)
        root.mainloop()
        return
    splash_root = tk.Tk()

    def open_main():
        root = tk.Tk()
        App(root)
        root.mainloop()
    SplashScreen(splash_root, on_done=open_main)
    splash_root.mainloop()


if __name__ == "__main__":
    launch()
