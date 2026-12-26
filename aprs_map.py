"""A small OpenStreetMap map for the Windows APRS window (v0.9.253), with no
extra packages: tiles are fetched with urllib, kept on disk, and drawn as
Tk images (Tk reads PNG itself). Stations are drawn as APRS symbols (the
aprs.fi set) or as dots.

Mouse: drag to move, wheel or + / - to zoom, double-click to zoom in,
click (or right-click) to set this station's position there.

OpenStreetMap's tile rules: an identifying User-Agent, tiles kept and
reused (here for 30 days), no bulk downloading -- only what is on screen.
"""
from __future__ import annotations

import math
import os
import queue
import threading
import time
import tkinter as tk
import urllib.request

import aprs_engine

TILE = 256
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
USER_AGENT = "SARA-FM/0.9 (PAREDN APRS map; github.com/PAREDN/sara-fm)"
KEEP_DAYS = 30
MIN_Z, MAX_Z = 3, 17


def to_pixel(lat: float, lon: float, z: int):
    n = TILE * (2 ** z)
    x = (lon + 180.0) / 360.0 * n
    la = math.radians(max(-85.0, min(85.0, lat)))
    y = (1.0 - math.log(math.tan(la) + 1.0 / math.cos(la)) / math.pi) / 2.0 * n
    return x, y


def to_latlon(x: float, y: float, z: int):
    n = TILE * (2 ** z)
    lon = x / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lat, lon


class Symbols:
    """APRS symbols cut from the 24 px sprite sheets, cached per symbol."""

    def __init__(self, master):
        self.master = master
        self.sheets = {}
        self.cache = {}
        d = aprs_engine.symbols_dir()
        for i in range(3):
            p = os.path.join(d, aprs_engine.SYMBOL_FILES[i])
            try:
                self.sheets[i] = tk.PhotoImage(master=master, file=p)
            except Exception:
                pass

    def get(self, sym: str):
        if sym in self.cache:
            return self.cache[sym]
        cell = aprs_engine.symbol_cell(sym or "")
        img = None
        if cell is not None and cell[0] in self.sheets:
            sheet, r, c, ov = cell
            try:
                img = tk.PhotoImage(master=self.master, width=24, height=24)
                img.tk.call(img, "copy", self.sheets[sheet], "-from",
                            c * 24, r * 24, c * 24 + 24, r * 24 + 24, "-to", 0, 0)
                if ov is not None and 2 in self.sheets:
                    img.tk.call(img, "copy", self.sheets[2], "-from",
                                ov[1] * 24, ov[0] * 24, ov[1] * 24 + 24, ov[0] * 24 + 24, "-to", 0, 0)
            except Exception:
                img = None
        self.cache[sym] = img
        return img


class TileMap(tk.Canvas):
    def __init__(self, master, cache_dir: str, on_set_position=None, **kw):
        kw.setdefault("background", "#e9eef0")
        kw.setdefault("highlightthickness", 0)
        super().__init__(master, **kw)
        self.cache_dir = cache_dir
        self.on_set_position = on_set_position
        self.z = 10
        self.cx, self.cy = to_pixel(14.6, 121.0, self.z)       # centre, in world pixels
        self.points = []           # (key, lat, lon, label, colour, symbol)
        self.icons = True
        self.symbols = Symbols(self)
        self._tiles = {}           # (z, x, y) -> PhotoImage
        self._want = set()
        self._q = queue.Queue()
        self._jobs = queue.Queue()
        self._fails = 0
        self._ok = 0
        self._fitted = False
        self._drag = None
        for _ in range(3):
            threading.Thread(target=self._fetch_loop, daemon=True).start()
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Double-Button-1>", self._double)
        self.bind("<MouseWheel>", lambda e: self.zoom(+1 if e.delta > 0 else -1, e.x, e.y))
        self.bind("<Button-4>", lambda e: self.zoom(+1, e.x, e.y))
        self.bind("<Button-5>", lambda e: self.zoom(-1, e.x, e.y))
        self.bind("<Button-3>", self._right)
        self.after(150, self._drain)

    # ── view ──
    def center_on(self, lat: float, lon: float, z: int | None = None):
        if z is not None:
            self.z = max(MIN_Z, min(MAX_Z, z))
        self.cx, self.cy = to_pixel(lat, lon, self.z)
        self.redraw()

    def fit(self):
        pts = [(p[1], p[2]) for p in self.points]
        if not pts:
            return
        w, h = max(self.winfo_width(), 200), max(self.winfo_height(), 200)
        if len(pts) == 1:
            self.center_on(pts[0][0], pts[0][1], 12)
            return
        for z in range(14, MIN_Z - 1, -1):
            xs, ys = zip(*(to_pixel(la, lo, z) for la, lo in pts))
            if max(xs) - min(xs) < w - 80 and max(ys) - min(ys) < h - 80:
                self.z = z
                self.cx, self.cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
                break
        self.redraw()

    def zoom(self, step: int, px=None, py=None):
        nz = max(MIN_Z, min(MAX_Z, self.z + step))
        if nz == self.z:
            return
        w, h = self.winfo_width(), self.winfo_height()
        px = w / 2 if px is None else px
        py = h / 2 if py is None else py
        # keep the point under the mouse where it is
        lat, lon = to_latlon(self.cx + px - w / 2, self.cy + py - h / 2, self.z)
        self.z = nz
        x, y = to_pixel(lat, lon, nz)
        self.cx, self.cy = x - (px - w / 2), y - (py - h / 2)
        self.redraw()

    def set_points(self, points, icons: bool = True):
        self.points = list(points)
        self.icons = icons
        if not self._fitted and len(self.points) >= 1 and self.winfo_width() > 50:
            self._fitted = True
            self.fit()
        else:
            self.redraw()

    # ── mouse ──
    def _press(self, e):
        self._drag = (e.x, e.y, self.cx, self.cy)

    def _move(self, e):
        if self._drag:
            x0, y0, cx, cy = self._drag
            self.cx, self.cy = cx - (e.x - x0), cy - (e.y - y0)
            self.redraw()

    # v0.9.254 (DW1IRF): a plain click sets the position, as a tap does on the
    # phone page; a drag moves the map; a double-click zooms (and doesn't set)
    def _release(self, e):
        d, self._drag = self._drag, None
        if d is None or abs(e.x - d[0]) > 4 or abs(e.y - d[1]) > 4:
            return
        if self.find_overlapping(e.x, e.y, e.x, e.y) and any(
                t.startswith("z") for i in self.find_overlapping(e.x, e.y, e.x, e.y) for t in self.gettags(i)):
            return                                    # the + / - buttons
        self._pending = self.after(300, lambda: self._right(e))

    def _double(self, e):
        p = getattr(self, "_pending", None)
        if p is not None:
            self.after_cancel(p)
            self._pending = None
        self.zoom(+1, e.x, e.y)

    def _right(self, e):
        self._pending = None
        if self.on_set_position is None:
            return
        w, h = self.winfo_width(), self.winfo_height()
        lat, lon = to_latlon(self.cx + e.x - w / 2, self.cy + e.y - h / 2, self.z)
        self.on_set_position(lat, lon)

    # ── tiles ──
    def _path(self, z, x, y):
        return os.path.join(self.cache_dir, str(z), str(x), f"{y}.png")

    def _fetch_loop(self):
        while True:
            key = self._jobs.get()
            z, x, y = key
            p = self._path(z, x, y)
            data = None
            try:
                if os.path.isfile(p) and time.time() - os.path.getmtime(p) < KEEP_DAYS * 86400:
                    with open(p, "rb") as fh:
                        data = fh.read()
                else:
                    req = urllib.request.Request(TILE_URL.format(z=z, x=x, y=y),
                                                 headers={"User-Agent": USER_AGENT})
                    with urllib.request.urlopen(req, timeout=10) as r:
                        data = r.read()
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    with open(p, "wb") as fh:
                        fh.write(data)
            except Exception:
                if os.path.isfile(p):                 # old tile beats no tile
                    try:
                        with open(p, "rb") as fh:
                            data = fh.read()
                    except OSError:
                        data = None
            self._q.put((key, data))

    def _drain(self):
        got = False
        try:
            while True:
                key, data = self._q.get_nowait()
                self._want.discard(key)
                if data:
                    try:
                        import base64
                        self._tiles[key] = tk.PhotoImage(master=self, data=base64.b64encode(data))
                        self._ok += 1
                        got = True
                    except Exception:
                        self._fails += 1
                else:
                    self._fails += 1
        except queue.Empty:
            pass
        if got:
            self.redraw()
        if len(self._tiles) > 400:                    # keep memory bounded
            for k in list(self._tiles)[:150]:
                self._tiles.pop(k, None)
        try:
            self.after(150, self._drain)
        except tk.TclError:
            pass

    def online(self) -> bool:
        return self._ok > 0 or self._fails < 6

    # ── drawing ──
    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20 or h < 20:
            return
        left, top = self.cx - w / 2, self.cy - h / 2
        n = 2 ** self.z
        tx0, ty0 = int(math.floor(left / TILE)), int(math.floor(top / TILE))
        tx1, ty1 = int(math.floor((left + w) / TILE)), int(math.floor((top + h) / TILE))
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                if not 0 <= ty < n:
                    continue
                key = (self.z, tx % n, ty)
                img = self._tiles.get(key)
                sx, sy = tx * TILE - left, ty * TILE - top
                if img is not None:
                    self.create_image(sx, sy, image=img, anchor="nw")
                else:
                    self.create_rectangle(sx, sy, sx + TILE, sy + TILE, outline="#d8dee0")
                    if key not in self._want:
                        self._want.add(key)
                        self._jobs.put(key)
        for key, lat, lon, label, colour, sym in self.points:
            x, y = to_pixel(lat, lon, self.z)
            x, y = x - left, y - top
            if not (-30 < x < w + 30 and -30 < y < h + 30):
                continue
            img = self.symbols.get(sym) if self.icons else None
            if img is not None:
                self.create_image(x, y, image=img)
                dx = 14
            else:
                r = 7 if key == "*me" else 5
                self.create_oval(x - r, y - r, x + r, y + r, fill=colour, outline="white", width=2)
                dx = 9
            self.create_text(x + dx + 1, y + 1, text=label, anchor="w", fill="white",
                             font=("Segoe UI", 9, "bold"))
            self.create_text(x + dx, y, text=label, anchor="w", fill="#1d2a30", font=("Segoe UI", 9, "bold"))
        self.create_text(w - 4, h - 4, anchor="se", fill="#4a5a62", font=("Segoe UI", 8),
                         text="© OpenStreetMap contributors · symbols aprs.fi")
        if not self.online():
            self.create_text(w / 2, 16, fill="#8a4b00", font=("Segoe UI", 9),
                             text="No map tiles -- the map needs the internet. Try 'Range rings'.")
        bx = 8
        for txt, st in (("+", 1), ("−", -1)):
            self.create_rectangle(bx, 8, bx + 24, 32, fill="white", outline="#9aa6ab", tags=f"z{st}")
            self.create_text(bx + 12, 20, text=txt, font=("Segoe UI", 12, "bold"), tags=f"z{st}")
            self.tag_bind(f"z{st}", "<Button-1>", lambda e, s=st: (self.zoom(s), "break")[1])
            bx += 28
