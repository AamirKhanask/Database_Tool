"""Side dashboard: live weather card, city clock, rotating messages, reminders with pop-up toasts."""
import math
import tkinter as tk
from datetime import datetime, timezone
from tkinter import messagebox, ttk

from core import widget_logic as W
from . import theme as T
from .worker import BackgroundJob

WIDTH = 284
CARD_H = 236
REFRESH_MS = 15 * 60 * 1000
SKY = {                                    # (top, bottom) gradient per condition
    ("clear", True): ("#1b6fd8", "#7cc8ff"), ("clear", False): ("#0a0f2e", "#33307a"),
    ("partly", True): ("#3a74c9", "#9cc4e8"), ("partly", False): ("#101638", "#3c3f7c"),
    ("cloud", True): ("#4b5a70", "#9aa8ba"), ("cloud", False): ("#1c2230", "#4a5468"),
    ("fog", True): ("#59626c", "#b4bbc2"), ("fog", False): ("#262a30", "#565c64"),
    ("rain", True): ("#2b4258", "#6f8fab"), ("rain", False): ("#0f1a26", "#34485c"),
    ("snow", True): ("#64788f", "#d3deea"), ("snow", False): ("#26303d", "#6b7c90"),
    ("storm", True): ("#1f1f38", "#58487a"), ("storm", False): ("#0b0b18", "#3a2f55"),
}


def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _mix(a, b, t):
    ra, rb = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(int(ra[i] + (rb[i] - ra[i]) * t) for i in range(3))


# ------------------------------------------------------------------ icon drawing (no fonts / images needed)
def _cloud(c, cx, cy, s, fill="#ffffff"):
    for x1, y1, x2, y2 in ((-.50, -.05, -.05, .30), (-.30, -.35, .25, .25), (0, -.15, .50, .30)):
        c.create_oval(cx + x1 * s, cy + y1 * s, cx + x2 * s, cy + y2 * s, fill=fill, outline="")
    c.create_rectangle(cx - .28 * s, cy, cx + .28 * s, cy + .30 * s, fill=fill, outline="")


def _sun(c, cx, cy, s):
    r = .26 * s
    for k in range(8):
        a = k * math.pi / 4
        c.create_line(cx + math.cos(a) * r * 1.4, cy + math.sin(a) * r * 1.4,
                      cx + math.cos(a) * r * 1.9, cy + math.sin(a) * r * 1.9, fill="#ffd54a", width=max(2, s // 14),
                      capstyle="round")
    c.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#ffd54a", outline="#ffe38a", width=2)


def _moon(c, cx, cy, s, bg):
    r = .30 * s
    c.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#f6f2c8", outline="")
    c.create_oval(cx - r * .35, cy - r * 1.15, cx + r * 1.45, cy + r * .85, fill=bg, outline="")


def draw_icon(c, kind, day, cx, cy, s, bg="#000000"):
    if kind == "clear":
        _sun(c, cx, cy, s) if day else _moon(c, cx, cy, s, bg)
    elif kind == "partly":
        (_sun(c, cx - .18 * s, cy - .14 * s, s * .8) if day else _moon(c, cx - .18 * s, cy - .14 * s, s * .8, bg))
        _cloud(c, cx + .08 * s, cy + .12 * s, s * .85)
    elif kind == "cloud":
        _cloud(c, cx, cy, s, "#e6ebf2")
    elif kind == "fog":
        _cloud(c, cx, cy - .1 * s, s * .8, "#dfe4ea")
        for i, w in enumerate((.55, .4, .5)):
            y = cy + (.22 + i * .13) * s
            c.create_line(cx - w * s / 2, y, cx + w * s / 2, y, fill="#cfd6de", width=max(2, s // 14), capstyle="round")
    elif kind == "rain":
        _cloud(c, cx, cy - .12 * s, s * .9, "#dfe6ee")
        for i in (-1, 0, 1):
            x = cx + i * .2 * s
            c.create_line(x, cy + .24 * s, x - .07 * s, cy + .44 * s, fill="#8fd0ff", width=max(2, s // 14), capstyle="round")
    elif kind == "snow":
        _cloud(c, cx, cy - .12 * s, s * .9, "#e9eef5")
        for i in (-1, 0, 1):
            x, r = cx + i * .2 * s, max(2, s // 16)
            c.create_oval(x - r, cy + .30 * s - r, x + r, cy + .30 * s + r, fill="white", outline="")
            c.create_oval(x - r + 3, cy + .44 * s - r, x + r + 3, cy + .44 * s + r, fill="white", outline="")
    else:                                                       # storm
        _cloud(c, cx, cy - .12 * s, s * .9, "#bfc7d4")
        c.create_polygon(cx + .02 * s, cy + .12 * s, cx - .14 * s, cy + .42 * s, cx - .02 * s, cy + .40 * s,
                         cx - .08 * s, cy + .62 * s, cx + .16 * s, cy + .30 * s, cx + .03 * s, cy + .32 * s,
                         fill="#ffd54a", outline="")


# ------------------------------------------------------------------ dialogs
class _ReminderDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.result = None
        self.title("New reminder")
        self.configure(bg=T.SURFACE)
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        now = datetime.now()
        self.text, self.h, self.m = tk.StringVar(), tk.StringVar(value=f"{now.hour:02d}"), tk.StringVar(value=f"{(now.minute // 5 * 5 + 5) % 60:02d}")
        self.day, self.rep = tk.StringVar(value=now.date().isoformat()), tk.StringVar(value="Once")
        f = ttk.Frame(self)
        f.pack(padx=14, pady=12)
        T.label(f, "Remind me to").grid(row=0, column=0, sticky="w")
        e = T.entry(f, self.text, 34)
        e.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(2, 8))
        e.focus_set()
        T.label(f, "At").grid(row=2, column=0, sticky="w")
        ttk.Spinbox(f, from_=0, to=23, width=3, textvariable=self.h, format="%02.0f", wrap=True).grid(row=2, column=1, sticky="w")
        ttk.Spinbox(f, from_=0, to=59, width=3, textvariable=self.m, format="%02.0f", wrap=True).grid(row=2, column=2, sticky="w", padx=4)
        T.label(f, "Repeat").grid(row=3, column=0, sticky="w", pady=(8, 0))
        cb = ttk.Combobox(f, textvariable=self.rep, values=list(W.REPEATS), state="readonly", width=12)
        cb.grid(row=3, column=1, columnspan=3, sticky="w", pady=(8, 0))
        self.l_day = T.label(f, "On date")
        self.e_day = T.entry(f, self.day, 12)
        self.l_day.grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.e_day.grid(row=4, column=1, columnspan=3, sticky="w", pady=(8, 0))
        cb.bind("<<ComboboxSelected>>", lambda _e: self._rep())
        bb = ttk.Frame(f)
        bb.grid(row=5, column=0, columnspan=4, pady=(14, 0))
        T.button(bb, "Add reminder", self._ok, primary=True).pack(side="left", padx=4)
        T.button(bb, "Cancel", self.destroy).pack(side="left", padx=4)
        self.bind("<Return>", lambda _e: self._ok())
        self.geometry(f"+{parent.winfo_rootx() - 300}+{parent.winfo_rooty() + 200}")

    def _rep(self):
        st = "normal" if self.rep.get() == "Once" else "disabled"
        self.e_day.configure(state=st)

    def _ok(self):
        try:
            self.result = W.new_reminder(self.text.get(), f"{int(self.h.get()):02d}:{int(self.m.get()):02d}",
                                         self.day.get().strip(), self.rep.get())
        except ValueError as e:
            messagebox.showwarning("Reminder", str(e), parent=self)
            return
        self.destroy()


class _CityDialog(tk.Toplevel):
    def __init__(self, parent, place, units):
        super().__init__(parent)
        self.result = None
        self.title("Weather location")
        self.configure(bg=T.SURFACE)
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        self.city, self.units = tk.StringVar(value=""), tk.StringVar(value=units)
        f = ttk.Frame(self)
        f.pack(padx=14, pady=12)
        T.label(f, f"Now showing: {place or 'not set'}", T.TEXT_SUB).grid(row=0, column=0, columnspan=3, sticky="w")
        T.label(f, "City").grid(row=1, column=0, sticky="w", pady=(10, 0))
        e = T.entry(f, self.city, 26)
        e.grid(row=1, column=1, columnspan=2, sticky="w", pady=(10, 0), padx=6)
        e.focus_set()
        T.label(f, "Units").grid(row=2, column=0, sticky="w", pady=(8, 0))
        r = ttk.Frame(f)
        r.grid(row=2, column=1, sticky="w", padx=6, pady=(8, 0))
        ttk.Radiobutton(r, text="\u00b0C", variable=self.units, value="C").pack(side="left")
        ttk.Radiobutton(r, text="\u00b0F", variable=self.units, value="F").pack(side="left", padx=10)
        bb = ttk.Frame(f)
        bb.grid(row=3, column=0, columnspan=3, pady=(14, 0))
        T.button(bb, "Use this city", lambda: self._done("city"), primary=True).pack(side="left", padx=3)
        T.button(bb, "Detect automatically", lambda: self._done("auto")).pack(side="left", padx=3)
        T.button(bb, "Cancel", self.destroy).pack(side="left", padx=3)
        self.bind("<Return>", lambda _e: self._done("city"))
        self.geometry(f"+{parent.winfo_rootx() - 260}+{parent.winfo_rooty() + 60}")

    def _done(self, mode):
        if mode == "city" and not self.city.get().strip():
            if not messagebox.askyesno("Weather", "No city typed. Keep the current location and only change units?", parent=self):
                return
            mode = "units"
        self.result = (mode, self.city.get().strip(), self.units.get())
        self.destroy()


# ------------------------------------------------------------------ the widget
class SideWidget:
    def __init__(self, parent, app):
        self.app, self.root, self.parent = app, app.root, parent
        self.cfg = W.load_config()
        self.units = self.cfg.get("units", "C")
        self.weather = self.cfg.get("cache")
        self.status, self.error = "", ""
        self._busy, self._next, self._type_job, self._msg = False, None, None, ""
        self._open = set()
        self._toasts = {}
        self._tick_n = 0
        self.frame = tk.Frame(parent, bg=T.BG, width=WIDTH)
        self.frame.pack_propagate(False)
        self.tab = tk.Button(parent, text="\u00ab", command=lambda: self.set_collapsed(False), bg=T.SURFACE2, fg=T.TEXT,
                             relief="flat", cursor="hand2", width=2, activebackground=T.RED, activeforeground="white")
        self._build()
        collapsed = self.cfg.get("collapsed", self.root.winfo_screenwidth() < 1500)
        self.set_collapsed(bool(collapsed), save=False)
        self._draw_weather()
        self._refresh_list()
        self.root.after(900, self.refresh_weather)
        self.root.after(400, self._next_message)
        self._clock_tick()

    # ---------------------------------------------------------------- layout
    def _card(self, title=None):
        c = tk.Frame(self.frame, bg=T.SURFACE, highlightthickness=1, highlightbackground=T.BORDER)
        c.pack(fill="x", pady=(0, 8))
        return c

    def _build(self):
        f = self.frame
        hdr = tk.Frame(f, bg=T.BG)
        hdr.pack(fill="x", pady=(0, 6))
        tk.Label(hdr, text="Dashboard", bg=T.BG, fg=T.TEXT_SUB, font=T.FONT_B).pack(side="left")
        for txt, cmd in (("\u00bb", lambda: self.set_collapsed(True)), ("Refresh", self.refresh_weather), ("City\u2026", self.change_city)):
            T.button(hdr, txt, cmd, small=True).pack(side="right", padx=(4, 0))

        wc = tk.Frame(f, bg=T.SURFACE, highlightthickness=1, highlightbackground=T.BORDER)
        wc.pack(fill="x", pady=(0, 8))
        self.canvas = tk.Canvas(wc, width=WIDTH - 4, height=CARD_H, highlightthickness=0, bg=T.SURFACE)
        self.canvas.pack()

        cc = self._card()
        self.clock_big = tk.Label(cc, text="--:--:--", bg=T.SURFACE, fg=T.TEXT, font=T.dot(27))
        self.clock_big.pack(pady=(6, 0))
        self.clock_sub = tk.Label(cc, text="", bg=T.SURFACE, fg=T.TEXT_MUT, font=T.FONT_S, justify="center")
        self.clock_sub.pack(pady=(0, 6))

        mc = self._card()
        tk.Label(mc, text="Message", bg=T.SURFACE, fg=T.GOLD, font=T.FONT_S).pack(anchor="w", padx=10, pady=(6, 0))
        self.msg = tk.Label(mc, text="", bg=T.SURFACE, fg=T.TEXT, font=T.ui(8), wraplength=WIDTH - 36,
                            justify="left", anchor="nw", height=5, cursor="hand2")
        self.msg.pack(fill="x", padx=10, pady=(2, 6))
        self.msg.bind("<Button-1>", lambda _e: self._next_message())

        rc = self._card()
        top = tk.Frame(rc, bg=T.SURFACE)
        top.pack(fill="x", padx=8, pady=(6, 2))
        tk.Label(top, text="Reminders", bg=T.SURFACE, fg=T.GOLD, font=T.FONT_S).pack(side="left")
        T.button(top, "Delete", self.delete_reminder, small=True).pack(side="right", padx=(4, 0))
        T.button(top, "+ Add", self.add_reminder, small=True).pack(side="right")
        self.rem_tree = ttk.Treeview(rc, columns=("When", "What"), show="headings", height=5, selectmode="browse")
        self.rem_tree.heading("When", text="When")
        self.rem_tree.heading("What", text="Reminder")
        self.rem_tree.column("When", width=122, stretch=False)
        self.rem_tree.column("What", width=128, stretch=True)
        self.rem_tree.pack(fill="x", padx=8, pady=(2, 8))
        self.rem_tree.bind("<Delete>", lambda _e: self.delete_reminder())

    def set_collapsed(self, collapsed, save=True):
        if collapsed:
            self.frame.pack_forget()
            nb = getattr(self.app, "nb", None)
            kw = {"before": nb} if nb is not None and nb.winfo_manager() else {}
            self.tab.pack(side="right", fill="y", padx=(0, 4), pady=(0, 4), **kw)
        else:
            self.tab.pack_forget()
            nb = getattr(self.app, "nb", None)
            kw = {"before": nb} if nb is not None and nb.winfo_manager() else {}
            self.frame.pack(side="right", fill="y", padx=(0, 10), pady=(0, 4), **kw)
        if save:
            self.cfg["collapsed"] = collapsed
            W.save_config(self.cfg)

    # ---------------------------------------------------------------- weather
    def refresh_weather(self):
        if self._busy:
            return
        if self._next:
            self.root.after_cancel(self._next)
            self._next = None
        self._busy, self.status, self.error = True, "Updating\u2026", ""
        self._draw_weather()
        loc = {k: self.cfg.get(k) for k in ("lat", "lon", "place")}

        def job(_prog, _cancel):
            where = loc if loc.get("lat") is not None else W.locate_by_ip()
            return where, W.fetch_weather(where["lat"], where["lon"])
        BackgroundJob(job, lambda p, m: None, self._weather_done, self.root).start()

    def _weather_done(self, result, err, _tb):
        self._busy = False
        if err is not None:
            self.error = str(err)
            self.status = "Offline \u2013 last data" if self.weather else "Weather unavailable"
        else:
            where, w = result
            self.cfg.update(lat=where["lat"], lon=where["lon"], place=where["place"], cache=w)
            W.save_config(self.cfg)
            self.weather, self.error = w, ""
            self.status = "Updated " + datetime.now().strftime("%H:%M")
        self._draw_weather()
        self._next = self.root.after(REFRESH_MS, self.refresh_weather)

    def change_city(self):
        d = _CityDialog(self.frame, self.cfg.get("place", ""), self.units)
        self.frame.wait_window(d)
        if not d.result:
            return
        mode, city, units = d.result
        self.units = self.cfg["units"] = units
        if mode == "units":
            W.save_config(self.cfg)
            self._draw_weather()
            return
        self.status = "Looking up\u2026"
        self._draw_weather()

        def job(_p, _c):
            return W.geocode(city) if mode == "city" else W.locate_by_ip()

        def done(res, err, _tb):
            if err is not None:
                messagebox.showwarning("Weather location", str(err))
                self.status = ""
                self._draw_weather()
                return
            self.cfg.update(lat=res["lat"], lon=res["lon"], place=res["place"])
            W.save_config(self.cfg)
            self._busy = False
            self.refresh_weather()
        BackgroundJob(job, lambda p, m: None, done, self.root).start()

    def _draw_weather(self):
        c, w = self.canvas, self.weather
        c.delete("all")
        cw = WIDTH - 4
        kind, day = (w["kind"], w["is_day"]) if w else ("cloud", False)
        top, bot = SKY[(kind, day)]
        for y in range(CARD_H):
            c.create_line(0, y, cw, y, fill=_mix(top, bot, y / CARD_H))
        light = _mix(top, "#ffffff", .35)
        bg_at = lambda y: _mix(top, bot, y / CARD_H)
        if not w:
            c.create_text(cw // 2, 70, text=self.status or "Weather", fill="white", font=T.ui(11, True))
            if self.error:
                c.create_text(cw // 2, 125, text=self.error, fill="#ffd0d0", font=T.FONT_S, width=cw - 30)
                c.create_text(cw // 2, 190, text="Check the internet, or press City\u2026", fill=light, font=T.FONT_S)
            return
        dark = _mix(bot, "#000000", .42)
        c.create_rectangle(0, 166, cw, CARD_H, fill=dark, outline="")          # darker band = readable forecast
        soft = _mix(top, "#000000", .55)

        def txt(x, y, text, size=9, bold=False, anchor="w", color="white", width=None):
            font = T.dot(size) if size >= 30 else T.ui(max(6, size - 1), bold)
            kw = {"width": width} if width else {}
            c.create_text(x + 1, y + 1, text=text, anchor=anchor, fill=soft, font=font, **kw)     # shadow
            c.create_text(x, y, text=text, anchor=anchor, fill=color, font=font, **kw)

        txt(14, 16, self.cfg.get("place", ""), 10, True, width=cw - 120)
        txt(cw - 10, 16, self.status, 7, False, "e")
        draw_icon(c, kind, day, 62, 82, 66, bg_at(70))
        txt(116, 66, W.fmt_temp(w["temp"], self.units), 34, True)
        txt(118, 106, w["text"], 10, True)
        txt(118, 126, f"Feels {W.fmt_temp(w['feels'], self.units)}   H {W.fmt_temp(w['hi'], self.units)}  L {W.fmt_temp(w['lo'], self.units)}", 8)
        hum = f"Humidity {w['humidity']:.0f}%" if w.get("humidity") is not None else ""
        wind = f"Wind {w['wind']:.0f} km/h" if w.get("wind") is not None else ""
        txt(14, 150, f"{hum}      {wind}", 8)
        for i, d in enumerate(w.get("forecast", [])[:3]):
            x = cw * (2 * i + 1) / 6
            txt(x, 178, d["day"], 9, True, "center")
            draw_icon(c, d["kind"], True, x, 202, 30, dark)
            txt(x, 224, f"{W.fmt_temp(d['hi'], self.units)} / {W.fmt_temp(d['lo'], self.units)}", 8, False, "center")

    # ---------------------------------------------------------------- clock + messages
    def _clock_tick(self):
        try:
            now = datetime.now()
            ct = W.city_time(self.weather)
            if ct:
                self.clock_big.configure(text=ct.strftime("%H:%M:%S"))
                self.clock_sub.configure(text=f"{self.cfg.get('place', '').split(',')[0]}  \u2022  {ct.strftime('%a %d %b')}\nyour PC {now.strftime('%H:%M')}")
            else:
                self.clock_big.configure(text=now.strftime("%H:%M:%S"))
                self.clock_sub.configure(text=now.strftime("Local time  \u2022  %a %d %b"))
            self._tick_n += 1
            if self._tick_n % 15 == 0:
                self._check_reminders()
            if self._tick_n % 40 == 0:
                self._next_message()
            self.root.after(1000, self._clock_tick)
        except tk.TclError:
            pass                                                # window closed

    def say(self, text):
        """Show a custom message (other pages can call app.side.say('...'))."""
        self._type(text)

    def _next_message(self):
        self._type(W.pick_message(datetime.now(), self.weather, self.units, self._msg))

    def _type(self, text, i=0):
        if i == 0:
            if self._type_job:
                self.root.after_cancel(self._type_job)
            self._msg = text
        try:
            self.msg.configure(text=text[:i])
            if i < len(text):
                self._type_job = self.root.after(16, self._type, text, i + 1)
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- reminders
    def _refresh_list(self):
        self.rem_tree.delete(*self.rem_tree.get_children())
        rems = sorted(self.cfg.get("reminders", []), key=lambda r: (0 if r["repeat"] == "Once" else 1,
                                                                      r.get("date", "") if r["repeat"] == "Once" else "", r["time"]))
        for r in rems:
            self.rem_tree.insert("", "end", iid=r["id"], values=(W.describe(r), r["text"]))

    def add_reminder(self):
        d = _ReminderDialog(self.frame)
        self.frame.wait_window(d)
        if d.result:
            self.cfg.setdefault("reminders", []).append(d.result)
            W.save_config(self.cfg)
            self._refresh_list()
            self._check_reminders()

    def delete_reminder(self):
        sel = self.rem_tree.selection()
        if sel:
            self.cfg["reminders"] = [r for r in self.cfg.get("reminders", []) if r["id"] != sel[0]]
            W.save_config(self.cfg)
            self._refresh_list()

    def _check_reminders(self):
        now = datetime.now()
        for rem in list(self.cfg.get("reminders", [])):
            if rem["id"] in self._open:
                continue
            try:
                due = W.reminder_due(rem, now)
            except Exception:
                continue
            if due:
                self._open.add(rem["id"])
                self._toast(rem, W.minutes_late(rem, now))

    def _toast(self, rem, late):
        t = tk.Toplevel(self.root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(bg=T.RED)
        body = tk.Frame(t, bg=T.SURFACE, padx=14, pady=10)
        body.pack(fill="both", expand=True, padx=1, pady=(3, 1))
        tk.Label(body, text="Reminder", bg=T.SURFACE, fg=T.GOLD, font=T.FONT_B).pack(anchor="w")
        tk.Label(body, text=rem["text"], bg=T.SURFACE, fg=T.TEXT, font=T.ui(10, True), wraplength=300,
                 justify="left").pack(anchor="w", pady=(2, 0))
        sub = f"{rem['time']}" + (f"   (missed by {late} min)" if late > 5 else "")
        tk.Label(body, text=sub, bg=T.SURFACE, fg=T.TEXT_MUT, font=T.FONT_S).pack(anchor="w", pady=(0, 8))
        row = tk.Frame(body, bg=T.SURFACE)
        row.pack(anchor="e")
        T.button(row, "Snooze 10 min", lambda: self._toast_act(rem, "snooze")).pack(side="left", padx=4)
        T.button(row, "Done", lambda: self._toast_act(rem, "done"), primary=True).pack(side="left", padx=4)
        t.update_idletasks()
        n = len(self._toasts)
        x = self.root.winfo_rootx() + self.root.winfo_width() - t.winfo_width() - 24
        y = self.root.winfo_rooty() + self.root.winfo_height() - t.winfo_height() - 50 - n * (t.winfo_height() + 8)
        t.geometry(f"+{x}+{y}")
        self._toasts[rem["id"]] = t
        try:
            self.root.bell()
        except tk.TclError:
            pass

    def _toast_act(self, rem, action):
        now = datetime.now()
        if action == "done":
            if not W.mark_done(rem, now):
                self.cfg["reminders"] = [r for r in self.cfg.get("reminders", []) if r["id"] != rem["id"]]
        else:
            W.snooze(rem, now, 10)
        W.save_config(self.cfg)
        t = self._toasts.pop(rem["id"], None)
        if t:
            t.destroy()
        self._open.discard(rem["id"])
        self._refresh_list()
