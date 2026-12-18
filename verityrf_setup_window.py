"""Settings > Devices > Modem > "Set up VARA FM..." (v0.9.197; named so in v0.9.217:
the VARA FM side of a gateway, run by BPQ32's VerityRF).

The window for verityrf_setup.py: find the radio by unplugging it, choose
wide/narrow and the port, write VerityRF's settings file, read it back
through VerityRF, and show BPQ32's line.
"""
from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext

import vara_mode as vm
import verityrf_setup as vs

PTT_CHOICES = ("RA-Board (CM108)", "VOX")


class VerityRFSetup(tk.Toplevel):
    def __init__(self, master, exe: str = "", log=print, boards_fn=None, devices_fn=None,
                 radio_lock: str = "", sara_board=None, sara_devices=("", ""), sara_digi: str = "",
                 radio: int = 1, drive=None):
        super().__init__(master)
        self.sara_drive = drive                    # v0.9.236: SARA FM's VARA drive, for a first file
        # v0.9.235: a station's second radio has its own VerityRF, settings file and VARA port
        self.radio = int(radio or 1)
        self.cfg_path = vs.config_path(radio=self.radio)
        self.cfg_arg = self.cfg_path if self.radio > 1 else None
        self.sara_board = sara_board          # v0.9.217: SARA FM's RA-Board (its path): offered first
        self.sara_devices = sara_devices      # v0.9.219: SARA FM's (input, output): the same radio
        self.sara_digi = (sara_digi or "").strip().upper()   # v0.9.223: SARA FM's digipeater alias
        self._prefilled = False
        self.radio_lock = radio_lock          # v0.9.216: a gateway's radio shared with SARA FM
        self.title("Set up VARA FM (BPQ32's VerityRF)" + (f" -- radio {self.radio}" if self.radio > 1 else ""))
        self.transient(master)
        self._log = log
        self._boards_fn = boards_fn or (lambda: [])
        self._devices_fn = devices_fn or vm.list_devices
        self._unplugged = None
        self._plugged_boards = []
        self._done = queue.Queue()        # results from the worker threads, run on Tk's thread
        self.win = sys.platform.startswith("win")
        pad = {"padx": 6, "pady": 3}

        f = ttk.LabelFrame(self, text="1. VerityRF's engine")
        f.pack(fill="x", **pad)
        if self.win and vs.installed_exe():   # v0.9.217: SARA-FM-Setup already put it there
            exe = vs.installed_exe()
        self.exe_var = tk.StringVar(value=exe or "")
        self._board_args = {}                 # label -> --cm108 value
        ttk.Entry(f, textvariable=self.exe_var, width=60).grid(row=0, column=0, sticky="w", padx=4, pady=2)
        ttk.Button(f, text="Browse...", command=self._browse).grid(row=0, column=1, padx=4)
        self.copy_var = tk.BooleanVar(value=self.win and not self._installed(exe))
        if self.win:
            ttk.Checkbutton(f, text=f"Copy it to {vs.INSTALL_DIR_WIN} (where BPQ32 will start it from)",
                            variable=self.copy_var).grid(row=1, column=0, columnspan=2, sticky="w", padx=4)

        f = ttk.LabelFrame(self, text="2. Find the radio's sound card and RA-Board")
        f.pack(fill="x", **pad)
        ttk.Label(f, text="Unplug the radio's USB interface (its sound card and RA-Board), then press:").grid(
            row=0, column=0, sticky="w", padx=4)
        self.b_off = ttk.Button(f, text="It's unplugged", command=lambda: self._read("off"))
        self.b_off.grid(row=0, column=1, sticky="w", padx=4, pady=2)
        ttk.Label(f, text="Plug it back in. When Windows has found it (a few seconds), press:").grid(
            row=1, column=0, sticky="w", padx=4)
        self.b_on = ttk.Button(f, text="It's plugged back in", command=lambda: self._read("on"),
                               state="disabled")
        self.b_on.grid(row=1, column=1, sticky="w", padx=4, pady=2)
        self.find_var = tk.StringVar(value="Or choose them below.")
        ttk.Label(f, textvariable=self.find_var, foreground="#555", wraplength=620, justify="left").grid(
            row=2, column=0, columnspan=2, sticky="w", padx=4)

        f = ttk.LabelFrame(self, text="3. The radio")
        f.pack(fill="x", **pad)
        self.in_var, self.out_var = tk.StringVar(), tk.StringVar()
        self.ptt_var, self.board_var = tk.StringVar(value=PTT_CHOICES[0]), tk.StringVar()
        self.gpio_var = tk.StringVar(value="3")
        self.bw_var, self.port_var = tk.StringVar(value="wide"), tk.StringVar(value=str(vm.DEFAULT_VARA_PORT + 100 * (self.radio - 1)))
        ttk.Label(f, text="Microphone (from the radio):").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.in_box = ttk.Combobox(f, textvariable=self.in_var, width=46, state="readonly")
        self.in_box.grid(row=0, column=1, columnspan=3, sticky="w")
        ttk.Label(f, text="Speakers (to the radio):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self.out_box = ttk.Combobox(f, textvariable=self.out_var, width=46, state="readonly")
        self.out_box.grid(row=1, column=1, columnspan=3, sticky="w")
        ttk.Label(f, text="PTT:").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        ttk.Combobox(f, textvariable=self.ptt_var, width=18, state="readonly", values=PTT_CHOICES).grid(
            row=2, column=1, sticky="w")
        self.board_box = ttk.Combobox(f, textvariable=self.board_var, width=24, state="readonly")
        self.board_box.grid(row=2, column=2, sticky="w", padx=4)
        ttk.Label(f, text="GPIO").grid(row=2, column=3, sticky="e")
        ttk.Combobox(f, textvariable=self.gpio_var, width=3, state="readonly",
                     values=[str(g) for g in vs.GPIOS]).grid(row=2, column=4, sticky="w", padx=4)
        ttk.Label(f, text="Bandwidth:").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        ttk.Radiobutton(f, text="wide", variable=self.bw_var, value="wide").grid(row=3, column=1, sticky="w")
        ttk.Radiobutton(f, text="narrow", variable=self.bw_var, value="narrow").grid(row=3, column=2, sticky="w")
        ttk.Label(f, text="VARA port:").grid(row=4, column=0, sticky="w", padx=4, pady=2)
        ttk.Entry(f, textvariable=self.port_var, width=7).grid(row=4, column=1, sticky="w")
        ttk.Label(f, text="the one in BPQ32's ADDR line for this radio", foreground="#555").grid(
            row=4, column=2, columnspan=3, sticky="w", padx=4)
        # v0.9.223 (K6IRF): VerityRF's own VARA FM digipeater (modem.fm_digipeater) -- SARA FM's
        # digipeater only repeats SARA FM frames
        self.digi_var = tk.StringVar(value="")
        ttk.Label(f, text="VARA FM digipeater:").grid(row=5, column=0, sticky="w", padx=4, pady=2)
        ttk.Entry(f, textvariable=self.digi_var, width=11).grid(row=5, column=1, sticky="w")
        ttk.Label(f, text="callsign VARA FM callers connect via (e.g. DV1UK-8, as SARA FM's alias); "
                          "empty: no digipeater", foreground="#555").grid(
            row=5, column=2, columnspan=3, sticky="w", padx=4)

        # v0.9.236 (DX1FLR: "VARA FM audio is too hot while SARA FM is just right"): VerityRF's
        # own TX level. The Windows volume is SARA FM's and VerityRF's alike -- set it once for
        # SARA FM, and set VARA FM's level here.
        self.drive_var = tk.StringVar(value=str(vm.DEFAULT_VARA_DRIVE))
        ttk.Label(f, text="VARA drive level (dB):").grid(row=6, column=0, sticky="w", padx=4, pady=2)
        ttk.Spinbox(f, textvariable=self.drive_var, from_=-30, to=0, increment=1, width=6).grid(
            row=6, column=1, sticky="w")
        ttk.Label(f, text="VARA FM's TX level, -30 (quiet) to 0 (loud); PAREDN interfaces about -18. "
                          "Leave the Windows volume where SARA FM is right.", foreground="#555").grid(
            row=6, column=2, columnspan=3, sticky="w", padx=4)

        b = ttk.Frame(self)
        b.pack(fill="x", **pad)
        self.b_write = ttk.Button(b, text="4. Write VerityRF's settings", command=self._write)
        self.b_write.pack(side="left")
        ttk.Button(b, text="Close", command=self.destroy).pack(side="right")
        self.out = scrolledtext.ScrolledText(self, height=12, width=90, wrap="word")
        self.out.pack(fill="both", expand=True, **pad)
        self._say(f"Settings file: {self.cfg_path}")
        self._pump()
        self._read("now")

    # ── helpers ──
    @staticmethod
    def _installed(exe):
        return bool(exe) and os.path.normcase(os.path.dirname(os.path.abspath(exe))) == \
            os.path.normcase(vs.INSTALL_DIR_WIN)

    def _say(self, text):
        self.out.insert("end", text + "\n")
        self.out.see("end")

    def _browse(self):
        p = filedialog.askopenfilename(parent=self, title="verityrf.exe",
                                       filetypes=[("VerityRF engine", vm.exe_name()), ("All files", "*")])
        if p:
            self.exe_var.set(p)
            self.copy_var.set(self.win and not self._installed(p))

    def _after(self, fn):
        """From a worker thread: run fn on Tk's thread (Tk is not thread-safe)."""
        self._done.put(fn)

    def _pump(self):
        try:
            while True:
                self._done.get_nowait()()
        except queue.Empty:
            pass
        try:
            self.after(100, self._pump)
        except tk.TclError:                       # closed
            pass

    # ── step 2 ──
    def _read(self, which):
        exe = self.exe_var.get().strip()
        if not exe or not os.path.isfile(exe):
            self.find_var.set("Choose verityrf.exe first (step 1).")
            return
        for w in (self.b_off, self.b_on):
            w.configure(state="disabled")
        self.find_var.set("Reading the sound cards...")

        def work():
            text, boards = self._devices_fn(exe), []
            try:
                boards = self._boards_fn()
            except Exception:
                pass
            self._after(lambda: self._got(which, vs.snapshot(text, boards), text))
        threading.Thread(target=work, daemon=True).start()

    def _got(self, which, snap, text):
        self.b_off.configure(state="normal")
        if not text.strip():
            self.find_var.set("VerityRF did not list any sound cards. Is the path in step 1 right?")
            return
        self._fill(snap)
        if which == "now" and not self._prefilled:
            self._prefill(snap)
        if which == "now":
            self.find_var.set("Or choose them below.")
        elif which == "off":
            self._unplugged = snap
            self.b_on.configure(state="normal")
            self.find_var.set("Got it. Now plug it back in, wait for it, and press \"It's plugged back in\".")
        elif self._unplugged is not None:
            s, problems = vs.choose(vs.found(self._unplugged, snap), snap)
            if "input" in s:
                self.in_var.set(s["input"])
            if "output" in s:
                self.out_var.set(s["output"])
            if "cm108_device" in s:
                self.board_var.set(self._label_of(s["cm108_device"]))
                self.ptt_var.set(PTT_CHOICES[0])
            found = ", ".join(v for v in (s.get("input"), s.get("output"),
                                          s.get("cm108_device") and self._label_of(s["cm108_device"])) if v)
            self.find_var.set(("Found: " + found + ". " if found else "") + " ".join(problems))
            self._say("Radio found: " + (found or "nothing") + ("" if not problems else
                                                                 "\n  " + "\n  ".join(problems)))
            self._unplugged = None

    def _fill(self, snap):
        self.in_box.configure(values=snap["inputs"])
        self.out_box.configure(values=snap["outputs"])
        choices = vs.board_choices(snap["boards"])
        self._board_args = dict(choices)
        labels = [c[0] for c in choices]
        self.board_box.configure(values=labels)
        if self.board_var.get() not in labels:
            self.board_var.set("")
        if not self.board_var.get():
            # SARA FM's own RA-Board first: on a gateway both modems key the same radio
            mine = [lab for (lab, _), b in zip(choices, snap["boards"]) if self.sara_board is not None
                    and b[0] == self.sara_board] if len(choices) == len(snap["boards"]) else []
            if mine:
                self.board_var.set(mine[0])
            elif len(labels) == 1:
                self.board_var.set(labels[0])

    def _prefill(self, snap):
        """v0.9.219 (K6IRF: the radio's fields were blank every time the window
        opened): what verityrf.toml already says; where it says nothing, SARA
        FM's own sound card and RA-Board -- on a gateway, the same radio."""
        self._prefilled = True
        cur = vs.current(self.cfg_path)
        si, so = (tuple(self.sara_devices) + ("", ""))[:2]
        for var, key, names, sara in ((self.in_var, "input", snap["inputs"], si),
                                      (self.out_var, "output", snap["outputs"], so)):
            pick = cur.get(key) if cur.get(key) in names else vs.match_device(sara, names)
            if pick:
                var.set(pick)
        if cur.get("ptt") == "vox":
            self.ptt_var.set(PTT_CHOICES[1])
        if cur.get("cm108_device"):
            lab = self._label_of(str(cur["cm108_device"]))
            if lab in self._board_args:
                self.board_var.set(lab)
        if cur.get("cm108_gpio"):
            self.gpio_var.set(str(cur["cm108_gpio"]))
        if cur.get("bandwidth") in ("wide", "narrow"):
            self.bw_var.set(cur["bandwidth"])
        if cur.get("port"):
            self.port_var.set(str(cur["port"]))
        self.digi_var.set(str(cur.get("digipeater") or ("" if cur else self.sara_digi)))
        drv = cur.get("drive") if cur.get("drive") not in (None, "") else self.sara_drive
        if drv not in (None, ""):
            self.drive_var.set(str(drv))
        if cur:
            self._say("Opened with what verityrf.toml already has" + ("" if cur.get("input") in snap["inputs"]
                      else " (its sound card isn't on this PC now: SARA FM's is chosen instead)") + ".")
        elif si or so:
            self._say("No VerityRF settings yet: SARA FM's own sound card is chosen -- check it's the radio's.")

    def _label_of(self, arg):
        for lab, a in self._board_args.items():
            if a == arg:
                return lab
        return arg

    # ── step 4 ──
    def settings(self) -> dict:
        ptt = "cm108" if self.ptt_var.get() == PTT_CHOICES[0] else "vox"
        s = {"input": self.in_var.get(), "output": self.out_var.get(), "ptt": ptt,
             "bandwidth": self.bw_var.get(), "port": self.port_var.get().strip(),
             "digipeater": self.digi_var.get().strip().upper(),
             "drive": self.drive_var.get().strip()}
        if ptt == "cm108":
            s["cm108_device"] = self._board_args.get(self.board_var.get(), self.board_var.get())
            s["cm108_gpio"] = int(self.gpio_var.get() or 3)
        return s

    def _write(self):
        s = self.settings()
        problems = vs.validate(s)
        exe = self.exe_var.get().strip()
        if not exe or not os.path.isfile(exe):
            problems.insert(0, "verityrf.exe not found (step 1).")
        if problems:
            self._say("Not written:\n  " + "\n  ".join(problems))
            return
        s["port"] = int(s["port"])
        if self.copy_var.get():
            exe2, why = vs.install(exe, vs.INSTALL_DIR_WIN)
            if why:
                # v0.9.217 (K6IRF): BPQ32 running VerityRF from there blocked the copy, and that
                # stopped the settings being written too. The settings don't need the copy.
                have = vs.installed_exe()
                if not have:
                    self._say(why)
                    return
                self._say(f"Not copied: BPQ32 is probably running VerityRF from {vs.INSTALL_DIR_WIN}. "
                          f"Using the one already there; the settings are written all the same.")
                exe2 = have
            else:
                self._say(f"VerityRF copied to {exe2}")
            exe = exe2
            self.exe_var.set(exe)
            self.copy_var.set(False)
        self.b_write.configure(state="disabled")

        def lock_check():
            try:
                knows = bool(self.radio_lock) and vs.knows_radio_lock(vs.print_config(exe, config=self.cfg_arg))
            except Exception:
                knows = False
            self._after(lambda: self._write2(exe, s, knows))
        threading.Thread(target=lock_check, daemon=True).start()

    def _write2(self, exe, s, knows_lock):
        if self.radio_lock:
            if knows_lock:
                s["radio_lock"] = self.radio_lock
            else:
                self._say("This verityrf.exe has no radio lock (PAREDN's 0.1.28-paredn.2 or later has it), "
                          "so it and SARA FM could transmit together. Use the verityrf.exe that comes "
                          "with this SARA FM.")
        path = self.cfg_path
        try:
            old = open(path, encoding="utf-8", errors="replace").read() if os.path.exists(path) else ""
            backup = vs.write(s, path)
        except OSError as e:
            self._say(f"Could not write {path}: {e}")
            self.b_write.configure(state="normal")
            return
        self._say(f"Written: {path}" + (f"\nThe old one is kept as {backup}" if backup else ""))
        dropped = vs.kept_out(old, s)
        if dropped:
            self._say("The old file also set " + ", ".join(dropped) + " -- now VerityRF's defaults. "
                      "Copy any you need back from the kept copy.")
        self.b_write.configure(state="disabled")
        self._say("Asking VerityRF to read it back...")

        def work():
            text = vs.print_config(exe, config=self.cfg_arg)
            self._after(lambda: self._checked(exe, s, text))
        threading.Thread(target=work, daemon=True).start()

    def _checked(self, exe, s, text):
        self.b_write.configure(state="normal")
        bad = vs.verify(text, s)
        if bad:
            self._say("VerityRF does NOT show these settings:\n  " + "\n  ".join(bad))
            self._log("VerityRF setup: settings written but not read back: " + "; ".join(bad))
            return
        self._say("VerityRF reads them back correctly.\n")
        for ln in vs.bpq_lines(exe, s["port"], self.cfg_arg):
            self._say(ln)
        self._log(f"VerityRF setup: {self.cfg_path} written and checked ({s['bandwidth']}, port "
                  f"{s['port']}, {s['input']}, PTT {s.get('cm108_device') or s['ptt']}"
                  + (f", radio lock {s['radio_lock']}" if s.get("radio_lock") else "") + ")")
