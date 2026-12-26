"""The APRS window on the Windows desktop (v0.9.248) -- the same as the phone
page's APRS tab: switch on/off, messages, stations heard, position beacon."""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import ttk

import aprs_map

PATHS = ["WIDE1-1", "WIDE1-1,WIDE2-1", "WIDE1-1,WIDE2-2", ""]
SYMBOLS = [("/-", "House"), ("/>", "Car"), ("/j", "Jeep"), ("/k", "Truck"),
           ("/[", "Person (walking)"), ("/r", "Antenna / repeater"), ("/o", "EOC"), ("/+", "Red Cross")]


def _ago(s: int) -> str:
    return f"{s} s" if s < 60 else f"{round(s / 60)} min" if s < 3600 else f"{round(s / 3600)} h"


class AprsWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("SARA FM -- APRS")
        self.geometry("720x620")
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.state_var = tk.StringVar(value="APRS is off")
        ttk.Label(top, textvariable=self.state_var, font=("Segoe UI", 10, "bold")).pack(side="left")
        self.onoff = ttk.Button(top, text="Switch on", command=self._onoff)
        self.onoff.pack(side="right")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        # messages
        mf = ttk.Frame(nb, padding=6)
        nb.add(mf, text="Messages")
        self.msgs = tk.Text(mf, height=18, wrap="word", state="disabled")
        self.msgs.pack(fill="both", expand=True)
        self.msgs.tag_configure("out", foreground="#1f6f3f")
        self.msgs.tag_configure("small", foreground="#777777")
        row = ttk.Frame(mf)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="To").pack(side="left")
        self.to_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.to_var, width=12).pack(side="left", padx=4)
        self.text_var = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.text_var)
        e.pack(side="left", fill="x", expand=True, padx=4)
        e.bind("<Return>", lambda _e: self._send())
        # v0.9.252: room left in one APRS message
        self.count = tk.Label(row, text="67 left", width=8, anchor="e")
        self.count.pack(side="left", padx=(0, 4))
        self.text_var.trace_add("write", lambda *_: self._count())
        ttk.Button(row, text="Send", command=self._send).pack(side="left")
        ttk.Button(row, text="DX1PRD-1 bot", command=lambda: self.to_var.set("DX1PRD-1")).pack(side="left", padx=4)
        # heard
        hf = ttk.Frame(nb, padding=6)
        nb.add(hf, text="Stations heard")
        cols = ("call", "ago", "where", "path", "comment")
        self.heard = ttk.Treeview(hf, columns=cols, show="headings")
        for c, w, t in (("call", 90, "Station"), ("ago", 70, "Heard"), ("where", 110, "Distance"),
                        ("path", 170, "Path"), ("comment", 240, "Comment")):
            self.heard.heading(c, text=t)
            self.heard.column(c, width=w, anchor="w")
        self.heard.pack(fill="both", expand=True)
        # map (v0.9.253): OpenStreetMap with APRS symbols; range rings as the
        # view without the internet (v0.9.249)
        pf = ttk.Frame(nb, padding=6)
        nb.add(pf, text="Map")
        bar = ttk.Frame(pf)
        bar.pack(fill="x", pady=(0, 4))
        self.view_var = tk.StringVar(value="map")
        ttk.Radiobutton(bar, text="Map", value="map", variable=self.view_var,
                        command=self._switch_view).pack(side="left")
        ttk.Radiobutton(bar, text="Range rings", value="rings", variable=self.view_var,
                        command=self._switch_view).pack(side="left", padx=8)
        ttk.Button(bar, text="Fit all", command=lambda: self.tiles.fit()).pack(side="left", padx=8)
        ttk.Label(bar, text="Click the map to set your position").pack(side="right")
        holder = ttk.Frame(pf)
        holder.pack(fill="both", expand=True)
        self.tiles = aprs_map.TileMap(holder, os.path.join(app.aprs.folder, "aprs", "tiles"),
                                      on_set_position=self._set_here)
        self.map = tk.Canvas(holder, background="#ffffff", highlightthickness=0)
        self.tiles.pack(fill="both", expand=True)
        self.map_note = tk.StringVar()
        ttk.Label(pf, textvariable=self.map_note).pack(anchor="w")
        # settings
        sf = ttk.Frame(nb, padding=8)
        nb.add(sf, text="Settings")
        self.v = {k: tk.StringVar() for k in ("callsign", "path", "interval_min", "lat", "lon", "comment", "tx_level_db")}
        self.beacon_var = tk.BooleanVar()
        self.sounds_var = tk.BooleanVar()
        self.symbol_var = tk.StringVar()
        r = 0
        for k, label in (("callsign", "APRS callsign (blank: this station's)"), ("path", "Path"),
                         ("lat", "Latitude (degrees)"), ("lon", "Longitude (degrees)"),
                         ("comment", "Comment"), ("interval_min", "Position every (minutes, 10+)"),
                         ("tx_level_db", "APRS TX level (dB from the TX level)")):
            ttk.Label(sf, text=label).grid(row=r, column=0, sticky="w", pady=2)
            if k == "path":                        # v0.9.253: pick one, or type another
                ttk.Combobox(sf, textvariable=self.v[k], width=27,
                             values=["WIDE1-1", "WIDE1-1,WIDE2-1", "WIDE1-1,WIDE2-2"]).grid(
                    row=r, column=1, sticky="w", pady=2)
            else:
                ttk.Entry(sf, textvariable=self.v[k], width=30).grid(row=r, column=1, sticky="w", pady=2)
            r += 1
        ttk.Label(sf, text="Symbol").grid(row=r, column=0, sticky="w", pady=2)
        ttk.Combobox(sf, textvariable=self.symbol_var, state="readonly", width=27,
                     values=[f"{n}  {c}" for c, n in SYMBOLS]).grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Checkbutton(sf, text="Send my position", variable=self.beacon_var).grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Checkbutton(sf, text="Sounds (1 beep: heard back, 2: acked, 3: message in)",
                        variable=self.sounds_var).grid(row=r, column=1, sticky="w")
        r += 1
        self.icons_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(sf, text="Map shows APRS symbols (off: dots)",
                        variable=self.icons_var).grid(row=r, column=1, sticky="w")
        r += 1
        b = ttk.Frame(sf)
        b.grid(row=r, column=1, sticky="w", pady=8)
        ttk.Button(b, text="Save", command=self._save).pack(side="left")
        ttk.Button(b, text="Send position now", command=self._beacon).pack(side="left", padx=6)
        self._fill_settings()
        self._tick()

    def _fill_settings(self):
        c = self.app.aprs.cfg
        for k in self.v:
            val = c.get(k)
            self.v[k].set("" if val is None else str(val))
        self.beacon_var.set(bool(c.get("beacon")))
        self.sounds_var.set(c.get("sounds", True) is not False)
        self.icons_var.set(c.get("map_icons", True) is not False)
        name = next((n for code, n in SYMBOLS if code == c.get("symbol")), SYMBOLS[0][1])
        self.symbol_var.set(f"{name}  {c.get('symbol') or '/-'}")

    def _switch_view(self):
        if self.view_var.get() == "map":
            self.map.pack_forget()
            self.tiles.pack(fill="both", expand=True)
        else:
            self.tiles.pack_forget()
            self.map.pack(fill="both", expand=True)

    def _set_here(self, lat, lon):
        """A click on the map: this station's position (saved at once)."""
        self.v["lat"].set(f"{lat:.4f}")
        self.v["lon"].set(f"{lon:.4f}")
        err = self.app.aprs.set(lat=f"{lat:.4f}", lon=f"{lon:.4f}")
        self.app._log(f"APRS position not set: {err}" if err else f"APRS position set from the map: {lat:.4f}, {lon:.4f}")

    def _count(self):
        left = 67 - len(self.text_var.get())
        self.count.configure(text=f"{left} left",
                             fg="#c0392b" if left < 0 else "#c27a0a" if left <= 10 else "#5d6870")

    def _onoff(self):
        self.app._aprs_enable(not self.app.aprs.cfg.get("enabled"))

    def _send(self):
        err = self.app.aprs.send_message(self.to_var.get(), self.text_var.get())
        if err:
            self.app._log(f"APRS message not sent: {err}")
        else:
            self.text_var.set("")

    def _save(self):
        sym = self.symbol_var.get().split()[-1] if self.symbol_var.get() else "/-"
        err = self.app.aprs.set(beacon=self.beacon_var.get(), symbol=sym, sounds=self.sounds_var.get(),
                                map_icons=self.icons_var.get(),
                                **{k: v.get().strip() for k, v in self.v.items()})
        self.app._log(f"APRS settings not saved: {err}" if err else "APRS settings saved.")

    def _beacon(self):
        a = self.app.aprs
        err = a.beacon_now(self.v["lat"].get().strip(), self.v["lon"].get().strip())
        self.app._log(f"APRS position not sent: {err}" if err else
                      f"APRS position queued: {a.cfg['lat']:.4f}, {a.cfg['lon']:.4f}.")

    def _tick(self):
        if not self.winfo_exists():
            return
        try:
            self._render(self.app.aprs.snapshot())
        except Exception:
            pass
        self.after(1000, self._tick)

    def _render(self, a):
        on = a["cfg"]["enabled"]
        self.onoff.configure(text="Switch off" if on else "Switch on")
        if on:
            st = a["status"] if a["running"] else "waiting for the modem (Start)"
            nb = a.get("next_beacon_s")
            self.state_var.set(f"APRS {st} as {a['mycall'] or '?'}"
                               + ("  ·  position not set" if a["cfg"].get("lat") is None else "")
                               + (f"  ·  next position in {_ago(max(0, nb))}" if nb is not None else ""))
        else:
            self.state_var.set("APRS is off")
        if self.state() == "normal" and a["unread"]:
            self.app.aprs.mark_read()
        sig = tuple((m["peer"], m["text"], m["state"]) for m in a["msgs"])
        if sig != getattr(self, "_sig", None):
            self._sig = sig
            self.msgs.configure(state="normal")
            self.msgs.delete("1.0", "end")
            for m in a["msgs"]:
                out = m["dir"] == "out"
                self.msgs.insert("end", ("to " if out else "") + m["peer"] + ": ", "out" if out else ())
                self.msgs.insert("end", m["text"])
                self.msgs.insert("end", f"   ({m['state']})\n" if out else "\n", "small")
            self.msgs.configure(state="disabled")
            self.msgs.see("end")
        self._draw_map(a)
        self.heard.delete(*self.heard.get_children())
        for h in a["heard"]:
            where = f"{h['km']} km {h['deg']}°" if h.get("km") is not None else ""
            self.heard.insert("", "end", values=(h["call"], _ago(h["ago"]), where, h["path"], h["comment"]))


    def _draw_map(self, a):
        cfg = a["cfg"]
        icons = cfg.get("map_icons", True) is not False
        pts = []
        if cfg.get("lat") is not None and cfg.get("lon") is not None:
            pts.append(("*me", cfg["lat"], cfg["lon"], a.get("mycall") or "me", "#2563a6", cfg.get("symbol")))
        for h in a["heard"]:
            if h.get("lat") is not None:
                pts.append((h["call"], h["lat"], h["lon"], h["call"],
                            "#2f8a4e" if h.get("direct") else "#c27a0a", h.get("sym")))
        sig = (tuple((p[0], round(p[1], 4), round(p[2], 4), p[5]) for p in pts), icons)
        if sig != getattr(self, "_map_sig", None):
            self._map_sig = sig
            self.tiles.set_points(pts, icons)
        if self.view_var.get() == "rings":
            self._draw_rings(a, icons)
        n = sum(1 for p in pts if p[0] != "*me")
        self.map_note.set(f"{n} station(s) with a position -- green: heard direct, orange: through a digipeater or igate")

    def _draw_rings(self, a, icons=True):
        """Stations with a position, by distance and bearing from this one."""
        import math
        c = self.map
        c.delete("all")
        w, h = max(c.winfo_width(), 200), max(c.winfo_height(), 200)
        cx, cy, R = w / 2, h / 2, min(w, h) / 2 - 24
        cfg = a["cfg"]
        if cfg.get("lat") is None or cfg.get("lon") is None:
            c.create_text(cx, cy, text="Set this station's latitude and longitude (Settings tab)\n"
                                       "to see the stations heard around it.", justify="center")
            self.map_note.set("")
            return
        pts = [x for x in a["heard"] if x.get("km") is not None]
        maxk = max([5.0] + [x["km"] for x in pts])
        step = next((s for s in (5, 10, 20, 25, 50, 100, 200, 500) if maxk / s <= 4), 1000)
        top = math.ceil(maxk / step) * step
        for r in range(step, top + 1, step):
            rr = R * r / top
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, outline="#d5dad8")
            c.create_text(cx + 4, cy - rr + 8, text=f"{r} km", anchor="w", fill="#5d6870")
        c.create_text(cx, cy - R - 12, text="N", fill="#5d6870")
        me_img = self.tiles.symbols.get(cfg.get("symbol")) if icons else None
        if me_img is not None:
            c.create_image(cx, cy, image=me_img)
        else:
            c.create_oval(cx - 5, cy - 5, cx + 5, cy + 5, fill="#2563a6", outline="")
        c.create_text(cx + 14, cy, text=a.get("mycall") or "me", anchor="w", fill="#2563a6")
        used = []
        for x in pts:
            rr = R * x["km"] / top
            t = math.radians(x["deg"])
            px, py = cx + rr * math.sin(t), cy - rr * math.cos(t)
            col = "#2f8a4e" if x.get("direct") else "#c27a0a"
            img = self.tiles.symbols.get(x.get("sym")) if icons else None
            if img is not None:
                c.create_image(px, py, image=img)
            else:
                c.create_oval(px - 4, py - 4, px + 4, py + 4, fill=col, outline="")
            ly = py                               # v0.9.253: labels don't print over each other
            while any(abs(ux - px) < 120 and abs(uy - ly) < 13 for ux, uy in used):
                ly += 13
            used.append((px, ly))
            c.create_text(px + 14, ly, text=f"{x['call']}  {x['km']} km", anchor="w")
