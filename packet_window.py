"""The Packet window on the Windows desktop (v0.9.255) -- the same as the
phone page's Packet section: switch on/off, the two KISS ports, what's
connected, and a monitor of the frames heard and sent."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class PacketWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("SARA FM -- Packet 1200 / 2400")
        self.geometry("680x560")
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        pk = app.packet
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.state_var = tk.StringVar(value="Packet is off")
        ttk.Label(top, textvariable=self.state_var, font=("Segoe UI", 10, "bold")).pack(side="left")
        self.onoff = ttk.Button(top, text="Switch on", command=self._onoff)
        self.onoff.pack(side="right")

        sf = ttk.LabelFrame(self, text="Settings", padding=8)
        sf.pack(fill="x", padx=8)
        c = pk.cfg
        self.p1200 = tk.StringVar(value=str(c["port_1200"]))
        self.use2400 = tk.BooleanVar(value=bool(c["use_2400"]))
        self.p2400 = tk.StringVar(value=str(c["port_2400"]))
        self.centre = tk.StringVar(value=str(c["centre_2400"]))
        self.level = tk.StringVar(value=str(c["tx_level_db"]))
        self.remote = tk.BooleanVar(value=bool(c["remote"]))
        r = 0
        ttk.Label(sf, text="1200 baud KISS TCP port").grid(row=r, column=0, sticky="w")
        ttk.Entry(sf, textvariable=self.p1200, width=8).grid(row=r, column=1, sticky="w", padx=4)
        ttk.Label(sf, text="Bell 202 -- UZ7HO 1200, radios with a built-in TNC").grid(row=r, column=2, sticky="w")
        r += 1
        ttk.Checkbutton(sf, text="2400 baud KISS TCP port", variable=self.use2400).grid(row=r, column=0, sticky="w")
        ttk.Entry(sf, textvariable=self.p2400, width=8).grid(row=r, column=1, sticky="w", padx=4)
        ttk.Label(sf, text="UZ7HO \"AFSK AX.25 2400bd\"").grid(row=r, column=2, sticky="w")
        r += 1
        ttk.Label(sf, text="2400 centre (Hz)").grid(row=r, column=0, sticky="w")
        ttk.Entry(sf, textvariable=self.centre, width=8).grid(row=r, column=1, sticky="w", padx=4)
        ttk.Label(sf, text="the same as the centre box in UZ7HO (PAREDN: 1700)").grid(row=r, column=2, sticky="w")
        r += 1
        ttk.Label(sf, text="Packet TX level (dB)").grid(row=r, column=0, sticky="w")
        ttk.Entry(sf, textvariable=self.level, width=8).grid(row=r, column=1, sticky="w", padx=4)
        ttk.Label(sf, text="above SARA FM's TX level; raise it if the far station misses you").grid(
            row=r, column=2, sticky="w")
        r += 1
        ttk.Checkbutton(sf, text="Allow programs on other computers (KISS has no password)",
                        variable=self.remote).grid(row=r, column=0, columnspan=3, sticky="w")
        r += 1
        ttk.Button(sf, text="Save", command=self._save).grid(row=r, column=0, sticky="w", pady=(6, 0))

        st = ttk.LabelFrame(self, text="Ports", padding=8)
        st.pack(fill="x", padx=8, pady=8)
        self.port_vars = {b: tk.StringVar(value="") for b in (1200, 2400)}
        for b in (1200, 2400):
            ttk.Label(st, textvariable=self.port_vars[b]).pack(anchor="w")
        ttk.Label(st, text="In Winlink Express: Packet Winlink, TNC type KISS, TCP to 127.0.0.1 and the port above. "
                           "In BPQ32: a KISS port with IPADDR 127.0.0.1 and TCPPORT.",
                  wraplength=630, foreground="#555555").pack(anchor="w", pady=(4, 0))

        mf = ttk.LabelFrame(self, text="Monitor", padding=6)
        mf.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.mon = tk.Text(mf, height=12, wrap="none", state="disabled", font=("Consolas", 9))
        self.mon.pack(fill="both", expand=True)
        self.mon.tag_configure("TX", foreground="#1f6f3f")
        self._last_mon = None
        self._refresh()

    def _onoff(self):
        on = not self.app.packet.enabled()
        if on:
            self._save(quiet=True)
        self.app._packet_enable(on)
        self._refresh(once=True)

    def _save(self, quiet=False):
        err = self.app._packet_save(port_1200=self.p1200.get(), use_2400=self.use2400.get(),
                                    port_2400=self.p2400.get(), centre_2400=self.centre.get(),
                                    tx_level_db=self.level.get(), remote=self.remote.get())
        if err:
            self.state_var.set(f"Not saved: {err}")

    def _refresh(self, once=False):
        try:
            s = self.app.packet.snapshot()
        except Exception:
            s = None
        if s:
            on = s["cfg"]["enabled"]
            self.onoff.configure(text="Switch off" if on else "Switch on")
            if not on:
                self.state_var.set("Packet is off")
            elif not s["decoder"]:
                self.state_var.set("Packet on -- receive starts with the modem (press Start)")
            else:
                self.state_var.set("Packet on -- listening")
            for b in (1200, 2400):
                p = s["ports"][str(b)]
                if b == 2400 and not s["cfg"]["use_2400"]:
                    t = "2400: off"
                elif p["err"]:
                    t = f"{b}: not open -- {p['err']}"
                elif p["open"]:
                    t = (f"{b}: port {p['port']} open -- {p['clients']} program(s) connected, "
                         f"{p['rx']} frames heard, {p['tx']} sent")
                else:
                    t = f"{b}: port {p['port']} (opens when packet is on)"
                self.port_vars[b].set(t)
            mon = s["monitor"]
            key = tuple((m["dir"], m["text"], m["ago"] // 5) for m in mon[:3])
            if key != self._last_mon:
                self._last_mon = key
                self.mon.configure(state="normal")
                self.mon.delete("1.0", "end")
                for m in mon:
                    self.mon.insert("end", f"{m['dir']} {m['baud']}  {m['text']}\n", m["dir"])
                self.mon.configure(state="disabled")
        if not once:
            try:
                self.after(1000, self._refresh)
            except Exception:
                pass
