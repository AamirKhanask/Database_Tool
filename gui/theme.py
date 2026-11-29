"""Dark theme - same palette and fonts as the old MicroWave Validator GUI."""
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from tkinter import ttk

from .fonts import register_private_fonts

BG, SURFACE, SURFACE2, BORDER = "#0f0f0f", "#1a1a1a", "#222222", "#2e2e2e"
RED, RED_DRK, RED_TRGH = "#CF0A2C", "#a30822", "#3a0810"
GOLD, TEXT, TEXT_MUT, TEXT_SUB = "#f0b429", "#f0f0f0", "#888888", "#aaaaaa"
GREEN, AMBER, BTN_BRW = "#27ae60", "#e8a317", "#2d2d2d"
# ---- fonts: Nothing-phone look = dot-matrix display (Doto ~ Ndot) + monospaced text (Space Mono ~ Lettera Mono)
UI_FAMILY, DOT_FAMILY = "Space Mono", "Doto"
_UI_FALLBACKS = ("Consolas", "Menlo", "DejaVu Sans Mono", "Courier New")
BASE = 8                                       # Space Mono is wide - 8 pt matches the old 9 pt Segoe layout


def ui(size=BASE, bold=False, italic=False):
    f = [UI_FAMILY, size]
    if bold:
        f.append("bold")
    if italic:
        f.append("italic")
    return tuple(f)


def dot(size=16, bold=True):
    """Dot-matrix display font - use for big text only (clock, temperature, titles)."""
    return (DOT_FAMILY, size, "bold") if bold else (DOT_FAMILY, size)


FONT, FONT_B, FONT_S = ui(BASE), ui(BASE, True), ui(BASE - 1)


def init_fonts(root: tk.Misc):
    """Register bundled fonts, pick fallbacks if they are missing, restyle every default Tk font."""
    global UI_FAMILY, DOT_FAMILY, FONT, FONT_B, FONT_S
    register_private_fonts()
    have = set(tkfont.families(root))
    if "Space Mono" in have:
        UI_FAMILY = "Space Mono"
    else:
        UI_FAMILY = next((f for f in _UI_FALLBACKS if f in have), "TkFixedFont")
    DOT_FAMILY = "Doto" if "Doto" in have else UI_FAMILY
    FONT, FONT_B, FONT_S = ui(BASE), ui(BASE, True), ui(BASE - 1)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont",
                 "TkTooltipFont", "TkIconFont", "TkFixedFont"):
        try:
            tkfont.nametofont(name, root).configure(family=UI_FAMILY, size=BASE)
        except tk.TclError:
            pass
    return {"ui": UI_FAMILY, "dot": DOT_FAMILY}

BLESSINGS = [
    "\u0628\u0633\u0645 \u0627\u0644\u0644\u0647 \u0627\u0644\u0631\u062d\u0645\u0646 \u0627\u0644\u0631\u062d\u064a\u0645  \u2014  In the name of Allah, the Most Gracious, the Most Merciful.",
    "May your work be fruitful, your data flawless, and your day filled with barakah.",
    "\u201cAnd whoever relies upon Allah \u2014 then He is sufficient for him.\u201d  (Quran 65:3)",
]


def greeting():
    h = datetime.now().hour
    if h < 12:
        return "Good Morning", "\U0001f305"
    if h < 17:
        return "Good Afternoon", "\u2600\ufe0f"
    return "Good Evening", "\U0001f319"


def apply_style(root: tk.Misc):
    init_fonts(root)
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=SURFACE, foreground=TEXT, bordercolor=BORDER, relief="flat", font=FONT)
    for w in ("TEntry", "TCombobox", "TSpinbox", "TCheckbutton", "TRadiobutton", "TLabel"):
        st.configure(w, font=FONT)
    st.configure("TFrame", background=SURFACE)
    st.configure("TLabel", background=SURFACE, foreground=TEXT)
    st.configure("TEntry", fieldbackground=SURFACE2, foreground=TEXT, insertcolor=TEXT, bordercolor=BORDER, padding=4)
    st.map("TEntry", fieldbackground=[("focus", "#2a2a2a")])
    st.configure("TCombobox", fieldbackground=SURFACE2, background=BTN_BRW, foreground=TEXT, arrowcolor=TEXT,
                 bordercolor=BORDER, padding=3, selectbackground=SURFACE2, selectforeground=TEXT)
    st.map("TCombobox", fieldbackground=[("readonly", SURFACE2), ("disabled", SURFACE)],
           foreground=[("disabled", TEXT_MUT)], selectbackground=[("readonly", SURFACE2)],
           selectforeground=[("readonly", TEXT)])
    root.option_add("*TCombobox*Listbox.background", SURFACE2)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", RED)
    root.option_add("*TCombobox*Listbox.selectForeground", "white")
    root.option_add("*TCombobox*Listbox.font", FONT)
    st.configure("Red.Horizontal.TProgressbar", troughcolor=RED_TRGH, background=RED, thickness=16, bordercolor=BORDER)
    st.configure("TLabelframe", background=SURFACE, bordercolor=BORDER, relief="groove")
    st.configure("TLabelframe.Label", background=SURFACE, foreground=TEXT_SUB, font=FONT_B)
    st.configure("TCheckbutton", background=SURFACE, foreground=TEXT, indicatorcolor=SURFACE2)
    st.map("TCheckbutton", background=[("active", SURFACE)], foreground=[("active", TEXT)],
           indicatorcolor=[("selected", RED)])
    st.configure("TRadiobutton", background=SURFACE, foreground=TEXT)
    st.map("TRadiobutton", background=[("active", SURFACE)], indicatorcolor=[("selected", RED)])
    st.configure("TScrollbar", background=SURFACE2, troughcolor=BG, bordercolor=BORDER, arrowcolor=TEXT_MUT)
    st.configure("TNotebook", background=BG, bordercolor=BORDER, tabmargins=(8, 6, 8, 0))
    st.configure("TNotebook.Tab", background=SURFACE2, foreground=TEXT_SUB, padding=(16, 7), font=FONT_B)
    st.map("TNotebook.Tab", background=[("selected", RED), ("active", BTN_BRW)],
           foreground=[("selected", "white")])
    st.configure("Treeview", background=SURFACE2, fieldbackground=SURFACE2, foreground=TEXT,
                 bordercolor=BORDER, rowheight=21, font=FONT)
    st.configure("Treeview.Heading", background=BTN_BRW, foreground=TEXT, font=FONT_B, relief="flat")
    st.map("Treeview", background=[("selected", RED_DRK)], foreground=[("selected", "white")])
    st.map("Treeview.Heading", background=[("active", RED)])
    st.configure("TSpinbox", fieldbackground=SURFACE2, foreground=TEXT, arrowcolor=TEXT, bordercolor=BORDER)


def button(parent, text, cmd, primary=False, width=None, small=False):
    return tk.Button(parent, text=text, command=cmd, width=width,
                     font=FONT_S if small else FONT_B, bg=RED if primary else BTN_BRW, fg="white" if primary else TEXT,
                     relief="flat", cursor="hand2", activebackground=RED_DRK if primary else RED,
                     activeforeground="white", disabledforeground=TEXT_MUT,
                     padx=14 if primary else 9, pady=5 if primary else 2)


def entry(parent, var=None, width=40, **kw):
    return tk.Entry(parent, textvariable=var, width=width, font=FONT, bg=SURFACE2, fg=TEXT,
                    insertbackground=TEXT, relief="flat", highlightthickness=1,
                    highlightbackground=BORDER, highlightcolor=RED, disabledbackground=SURFACE,
                    disabledforeground=TEXT_MUT, readonlybackground=SURFACE2, **kw)


def label(parent, text="", fg=TEXT, font=FONT, bg=SURFACE, **kw):
    return tk.Label(parent, text=text, fg=fg, font=font, bg=bg, **kw)


def textbox(parent, height=6, width=60, **kw):
    return tk.Text(parent, height=height, width=width, font=FONT, bg="#0d0d0d", fg="#d4d4d4",
                   insertbackground="white", relief="flat", borderwidth=0, highlightthickness=1,
                   highlightbackground=BORDER, highlightcolor=RED, selectbackground="#4a1520", **kw)


def labelframe(parent, title, **kw):
    return ttk.LabelFrame(parent, text=f" {title} ", padding=(10, 6), **kw)


def tree(parent, columns, widths, height=8, stretch_col=None):
    frm = ttk.Frame(parent)
    t = ttk.Treeview(frm, columns=columns, show="headings", height=height, selectmode="browse")
    for c, w in zip(columns, widths):
        t.heading(c, text=c)
        t.column(c, width=w, anchor="w", stretch=(c == stretch_col))
    sy = ttk.Scrollbar(frm, orient="vertical", command=t.yview)
    sx = ttk.Scrollbar(frm, orient="horizontal", command=t.xview)
    t.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
    t.grid(row=0, column=0, sticky="nsew")
    sy.grid(row=0, column=1, sticky="ns")
    sx.grid(row=1, column=0, sticky="ew")
    frm.rowconfigure(0, weight=1)
    frm.columnconfigure(0, weight=1)
    return frm, t
