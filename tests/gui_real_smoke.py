"""Drives the real GUI on the user's four files.   xvfb-run -a python tests/gui_real_smoke.py <dir with the 4 xlsx files>"""
import os, sys, tempfile, time, traceback, shutil, glob
from pathlib import Path
os.environ["TF_NO_SPLASH"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tkinter as tk
from tkinter import messagebox
shown = []
for n in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, n, lambda *a, _n=n, **k: shown.append((_n, a)))
messagebox.askyesno = lambda *a, **k: True
import paths
tmp = Path(tempfile.mkdtemp())
paths.LOGIC_USER, paths.SESSION_FILE = tmp / "logic_user.yaml", tmp / "session.json"
paths.LOGIC_HISTORY_DIR = tmp / "hist"
D = Path(sys.argv[1] if len(sys.argv) > 1 else "/mnt/user-data/uploads")
FILES = {"template": D / "MW_Design_Database_All_Region-20261110.xlsx", "Link Info": next(D.glob("Link_Information*.xlsx")),
         "Site Data": next(D.glob("SiteData*.xlsx")), "Service Route": next(D.glob("Service_Route*.xlsx"))}
from gui.app import App
from PIL import ImageGrab
OUT = Path(os.environ.get("SHOTS", "/tmp/gshots")); OUT.mkdir(parents=True, exist_ok=True)
root = tk.Tk(); root.geometry("1500x880+0+0")
app = App(root); S = app.state
S.output_dir = str(tmp / "out")

def pump(sec=0.3):
    end = time.time() + sec
    while time.time() < end: root.update(); time.sleep(0.01)
def until(c, t=120):
    end = time.time() + t
    while time.time() < end:
        root.update()
        if c(): return True
        time.sleep(0.02)
    return False
def shot(name):
    pump(0.5); x, y = root.winfo_rootx(), root.winfo_rooty()
    ImageGrab.grab(bbox=(x, y, x + root.winfo_width(), y + root.winfo_height()), xdisplay=os.environ["DISPLAY"]).save(OUT / f"{name}.png")
try:
    shot("1_files_empty")
    for role, p in FILES.items(): app.files.load(role, str(p))
    assert until(S.all_loaded), "files did not load"
    pump(1.0); shot("2_files_loaded")
    assert not any(S.missing_labels(r) for r in FILES), {r: S.missing_labels(r) for r in FILES}
    # ---- mapping
    app.goto("Mapping"); pump(0.5)
    assert until(lambda: app.mapping.tree.get_children() and app.mapping._examples), "no examples"
    rows = app.mapping.tree.get_children(); print("mapping rows:", len(rows))
    reg = app.mapping.tree.item("c:Region")["values"]; print("Region row:", reg)
    app.mapping.tree.selection_set("c:Region"); pump(0.5); shot("3_mapping_region_confirm")
    assert app.mapping.banner.winfo_ismapped(), "confirmation banner not shown"
    assert S.lib.pending_confirmation(), "expected pending rules"
    app.mapping.tree.selection_set("c:Path Length (Km)"); pump(0.4)
    app.mapping.test_n.set(2); app.mapping.test(); txt = app.mapping.out.get("1.0", "end"); print(txt); assert "RESULT" in txt
    shot("4_mapping_pathlength")
    # edit + save + reset a rule
    app.mapping.tree.selection_set("c:Link Function"); pump(0.3)
    app.mapping._set_text(app.mapping.t_expr, '"Mobile 2"'); app.mapping.save(); pump(0.5)
    assert "Link Function" in S.lib.user_rules and S.lib.user_rules["Link Function"].expression == '"Mobile 2"'
    assert (tmp / "logic_user.yaml").exists()
    assert app.mapping.tree.item("c:Link Function")["values"][3] == "Mobile 2", app.mapping.tree.item("c:Link Function")["values"]
    app.mapping.tree.selection_set("c:Link Function"); pump(0.3); app.mapping.reset_one(); pump(0.4)
    assert "Link Function" not in S.lib.user_rules
    assert app.mapping.tree.item("c:Link Function")["values"][3] == "Mobile"
    # confirm all
    pend = S.lib.pending_confirmation(); print("pending:", pend)
    for n in pend: S.lib.confirm(n)
    S.rules_changed(); app.rules_changed(); app.mapping.refresh(); pump(0.3)
    # ---- run
    app.goto("Run"); pump(0.5)
    assert app.runp.has_data() > 6000
    assert not app.runp.can_run, "should wait for the mode choice"
    shot("5_run_choose_mode")
    app.runp.mode.set("update"); app.runp._mode_changed(); pump(0.2); assert app.runp.can_run
    app.runp.start(True)
    assert until(lambda: app.runp.summary is not None and app.runp.summary.dry_run, 120), "dry run stuck"
    Sm = app.runp.summary; print("DRY:", Sm.message); assert Sm.ok and not Sm.output_path
    assert app.runp.t_changes.get_children()
    shot("6_run_dry")
    app.runp.summary = None; app.runp.start(False)
    assert until(lambda: app.runp.summary is not None, 180), "run stuck"
    Sm = app.runp.summary; print("RUN:", Sm.message)
    assert Sm.ok and Path(Sm.output_path).exists() and Path(Sm.audit_path).exists(), Sm.message
    app.runp.toggle_log(); shot("7_run_done")
    print("GUI REAL SMOKE PASSED | dialogs:", [(s[0], str(s[1])[:60]) for s in shown])
except Exception:
    traceback.print_exc(); shot("zz_failure"); print("DIALOGS:", shown); sys.exit(1)
finally:
    root.destroy()
