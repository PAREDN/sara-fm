# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""SARA Terminal (v0.9.90): a plain text terminal, like VARA Terminal, that
connects to a BPQ32 node over SARA FM -- e.g. DX1PRD-12, then CHAT.

v0.9.260 (DW1IRF): channels, as in UZ7HO's EasyTerm, and BPQ32 Chat Server
colours shown as colours.
v0.9.261 (DW1IRF): "add our SARA FM Terminal some personality similar to the
UZ7HO EasyTerm" -- a toolbar, wide coloured channel buttons (grey idle, amber
connecting, green connected, blue on screen, red with new text), a Monitor
channel with every frame SARA FM hears and sends, MHeard, and the terminal's
own Mailbox other stations can connect to.

The AX.25 connections are ax25_term.Session; the Monitor and MHeard are
term_monitor; the Mailbox is term_mailbox. This file is the window."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText
import time

import ax25_term
import term_core
# v0.9.192: the parts that are not widgets live in term_core, so the phone
# page can use them -- importing this file needs tkinter.
from term_core import (SETTINGS_FILE, DEFAULT_SSID, MAX_TARGETS,
                       default_call, parse_target)

CHANNELS = 8
MONITOR = CHANNELS            # the index of the Monitor "channel"

# colours -- EasyTerm-ish, on the terminal's dark screen
BG = "#101418"
FG = "#d8e0e8"
BAR = "#1d3557"
BTN = {"idle": ("#e6e9ed", "#222"), "connecting": ("#ffcf66", "#222"), "connected": ("#7bd88f", "#102010"),
       "unread": ("#ff5c5c", "#fff"), "unread2": ("#ffe066", "#300"), "monitor": ("#b39ddb", "#201030")}
SEL_BORDER = "#3a86ff"


class _Channel:
    def __init__(self, n: int, text):
        self.n = n
        self.text = text
        self.session = None
        self.unread = False
        self.target = ""


class TerminalWindow(tk.Toplevel):
    def __init__(self, app, folder: str):
        super().__init__(app)
        self.app = app
        self.folder = folder
        self.title("SARA Terminal")
        self.geometry("900x620")
        self.minsize(700, 420)
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        st = term_core.load_settings(folder)
        self.targets = [t for t in st.get("targets", []) if ax25_term.valid_call(t)][:MAX_TARGETS]
        self.mycall_var = tk.StringVar(value=st.get("my_call") or default_call(app.call_var.get()))
        self.target_var = tk.StringVar(value=self.targets[0] if self.targets else "")
        self.channels = []
        self.sel = 0
        self._blink = True
        self._mon_seq = 0
        self._mheard_win = None
        self._mbx_win = None
        self.beep_var = tk.BooleanVar(value=bool(st.get("beep_new")))
        self._build()
        self.select(0)
        self._hook_incoming()
        self._tick()

    # the channel on screen -- and what older code and the tests call
    # .session and .text
    @property
    def current(self) -> _Channel:
        return self.channels[self.sel if self.sel < CHANNELS else 0]

    @property
    def session(self):
        return self.current.session

    @property
    def text(self):
        return self.current.text

    # ── settings ──
    def _save(self):
        term_core.save_settings(self.folder, {"my_call": ax25_term.norm(self.mycall_var.get()),
                                              "targets": self.targets})

    # ── layout ──
    def _build(self):
        bar = tk.Frame(self, bg=BAR)
        bar.pack(fill="x")

        def tbtn(text, cmd, colour):
            b = tk.Button(bar, text=text, command=cmd, bg=colour, fg="#111", activebackground="#ffffff",
                          relief="flat", font=("Segoe UI", 10, "bold"), padx=12, pady=4, bd=0,
                          cursor="hand2")
            b.pack(side="left", padx=(6, 0), pady=6)
            return b
        self.connect_btn = tbtn("\u26a1 Connect", self.connect, "#ffd166")
        self.disc_btn = tbtn("\u2716 Disconnect", self.disconnect, "#ef8a8a")
        tbtn("\U0001F4E1 MHeard", self.open_mheard, "#8ecae6")
        self.mbx_btn = tbtn("\U0001F4EC Mailbox", self.open_mailbox, "#b8e0a0")
        tk.Checkbutton(bar, text="Beep on new text", variable=self.beep_var, bg=BAR, fg="#f1faee",
                       selectcolor=BAR, activebackground=BAR, activeforeground="#f1faee",
                       command=lambda: term_core.save_settings(self.folder, {"beep_new": bool(self.beep_var.get())})
                       ).pack(side="left", padx=10)
        self.calls_var = tk.StringVar()
        tk.Label(bar, textvariable=self.calls_var, bg=BAR, fg="#f1faee",
                 font=("Segoe UI", 10, "bold")).pack(side="right", padx=10)

        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=(6, 2))
        ttk.Label(top, text="My call:").pack(side="left")
        self.mycall_entry = ttk.Entry(top, textvariable=self.mycall_var, width=11)
        self.mycall_entry.pack(side="left", padx=(4, 12))
        ttk.Label(top, text="Connect to:").pack(side="left")
        self.target_combo = ttk.Combobox(top, textvariable=self.target_var, values=self.targets, width=22)
        self.target_combo.pack(side="left", padx=4)
        self.target_combo.bind("<Return>", lambda e: self.connect())
        self.state_var = tk.StringVar(value="Not connected")
        ttk.Label(top, textvariable=self.state_var, font=("TkDefaultFont", 10, "bold")).pack(side="right")
        ttk.Label(self, text="e.g. DX1PRD-12, then CHAT  (via a digipeater: DX1PRD-12 via DW1IRF).  "
                             "Each channel is its own connection.",
                  foreground="#666").pack(fill="x", padx=8)

        chbar = tk.Frame(self, bg="#cfd8dc")
        chbar.pack(fill="x", padx=8, pady=(6, 0))
        self.channel_buttons = []
        for i in range(CHANNELS + 1):
            label = f"  {i + 1}  " if i < CHANNELS else "  Monitor  "
            b = tk.Button(chbar, text=label, width=7 if i < CHANNELS else 9, relief="flat", bd=0,
                          font=("Segoe UI", 9, "bold"), cursor="hand2", highlightthickness=2,
                          command=lambda i=i: self.select(i))
            b.pack(side="left", padx=1, pady=2, fill="x", expand=True)
            self.channel_buttons.append(b)

        bottom = ttk.Frame(self)
        bottom.pack(side="bottom", fill="x", padx=8, pady=(4, 8))
        self.line_var = tk.StringVar()
        self.line_entry = ttk.Entry(bottom, textvariable=self.line_var, font=("Consolas", 11))
        self.line_entry.pack(side="left", fill="x", expand=True)
        self.line_entry.bind("<Return>", lambda e: self.send_line())
        add_copy_menu(self.line_entry, entry=True)
        self.send_btn = ttk.Button(bottom, text="Send", command=self.send_line)
        self.send_btn.pack(side="left", padx=(6, 0))

        self.stack = tk.Frame(self, bg=BG)
        self.stack.pack(fill="both", expand=True, padx=8, pady=(0, 2))
        self.stack.rowconfigure(0, weight=1)
        self.stack.columnconfigure(0, weight=1)
        for n in range(1, CHANNELS + 1):
            t = self._screen()
            t.tag_configure("me", foreground="#7fd4ff")
            t.tag_configure("sys", foreground="#f0c060")
            self.channels.append(_Channel(n, t))
        mon = tk.Frame(self.stack, bg=BG)
        mon.grid(row=0, column=0, sticky="nsew")
        mbar = tk.Frame(mon, bg="#2b2140")
        mbar.pack(fill="x")
        tk.Label(mbar, text="Monitor -- every AX.25 frame SARA FM hears (RX) and sends (TX)", bg="#2b2140",
                 fg="#e0d4ff", font=("Segoe UI", 9, "bold")).pack(side="left", padx=6, pady=2)
        self.mon_on = tk.BooleanVar(value=True)
        tk.Checkbutton(mbar, text="on", variable=self.mon_on, bg="#2b2140", fg="#e0d4ff",
                       selectcolor="#2b2140", activebackground="#2b2140",
                       command=self._mon_toggle).pack(side="right", padx=4)
        tk.Button(mbar, text="Clear", relief="flat", bg="#b39ddb", command=self._mon_clear).pack(
            side="right", padx=4, pady=2)
        self.mon_text = ScrolledText(mon, wrap="none", font=("Consolas", 10), state="disabled",
                                     background="#0b0d12", foreground="#c8d0d8")
        self.mon_text.pack(fill="both", expand=True)
        add_copy_menu(self.mon_text)
        self.mon_text.tag_configure("RX", foreground="#8ee08e")
        self.mon_text.tag_configure("TX", foreground="#ffb86b")
        self.mon_text.tag_configure("info", foreground="#9aa5b1")
        self.mon_text.tag_configure("sys", foreground="#f0c060")
        self.mon_frame = mon

    def _screen(self):
        t = ScrolledText(self.stack, wrap="word", font=("Consolas", 11), state="disabled",
                         background=BG, foreground=FG, insertbackground=FG)
        add_copy_menu(t)
        getattr(t, "frame", t).grid(row=0, column=0, sticky="nsew")
        return t

    # ── channels ──
    def select(self, i: int):
        self.sel = i
        if i == MONITOR:
            self.mon_frame.tkraise()
        else:
            ch = self.channels[i]
            getattr(ch.text, "frame", ch.text).tkraise()      # ScrolledText sits in a frame
            ch.unread = False
            if ch.session is not None and ch.session.state != ax25_term.DISCONNECTED:
                self.target_var.set(ch.target)
        self._paint()
        self._update_state()

    def _paint(self):
        for i, b in enumerate(self.channel_buttons):
            if i == MONITOR:
                bg, fg = BTN["monitor"]
                label = "  Monitor  "
            else:
                ch = self.channels[i]
                s = ch.session.state if ch.session else ax25_term.DISCONNECTED
                key = (("unread" if self._blink else "unread2") if ch.unread and i != self.sel else
                       "connected" if s == ax25_term.CONNECTED else
                       "connecting" if s in (ax25_term.CONNECTING, ax25_term.DISCONNECTING) else "idle")
                bg, fg = BTN[key]
                peer = ch.session.peer if ch.session and s != ax25_term.DISCONNECTED else ""
                label = f" {i + 1}: {peer} " if peer else f"  {i + 1}  "
                if ch.unread and i != self.sel:
                    label = label.rstrip() + " *"
            b.configure(text=label, bg=bg, fg=fg, activebackground=bg,
                        highlightbackground=SEL_BORDER if i == self.sel else bg,
                        highlightcolor=SEL_BORDER if i == self.sel else bg,
                        relief="sunken" if i == self.sel else "flat")
        mb = getattr(self.app, "mailbox_srv", None)
        mcall = mb.call if mb and mb.call else "off"
        mux = getattr(self, "_mux", None)
        if mux is not None:
            mux.term_call = ax25_term.norm(self.mycall_var.get())
        self.calls_var.set(f"Terminal: {ax25_term.norm(self.mycall_var.get())}    MBX: {mcall}")
        self.mailbox_changed()

    # kept for older code
    def _label(self, ch: _Channel):
        self._paint()

    def _write(self, s: str, tag: str | None = None, ch: _Channel | None = None):
        ch = ch or self.current
        t = ch.text
        t.configure(state="normal")
        t.insert("end", s, tag)
        if int(t.index("end-1c").split(".")[0]) > 3000:
            t.delete("1.0", "500.0")
        t.see("end")
        t.configure(state="disabled")
        if (self.channels.index(ch) != self.sel) and tag != "me":
            if not ch.unread and self.beep_var.get():
                try:
                    self.bell()
                except Exception:
                    pass
            ch.unread = True
            self._paint()

    def _write_segments(self, ch: _Channel, segs):
        """Text from the node with its Chat Server colours."""
        for text, colour in segs:
            tag = None
            if colour:
                tag = "c" + colour[1:]
                if tag not in ch.text.tag_names():
                    ch.text.tag_configure(tag, foreground=colour)
            self._write(text, tag, ch)

    def _sys(self, msg: str, ch: _Channel | None = None):
        ch = ch or self.current
        tail = ch.text.get("end-2c", "end-1c")
        self._write(("" if tail in ("", "\n") else "\n") + msg + "\n", "sys", ch)
        try:
            self.app._log(f"Terminal {ch.n}: {msg.strip('* ').strip()}")
        except Exception:
            pass
        self._paint()
        self._update_state()

    def _update_state(self):
        if self.sel == MONITOR:
            self.connect_btn.configure(state="disabled")
            self.disc_btn.configure(state="disabled")
            self.send_btn.configure(state="disabled")
            self.state_var.set("Monitor")
            return
        ch = self.current
        s = ch.session.state if ch.session else ax25_term.DISCONNECTED
        busy = s != ax25_term.DISCONNECTED
        any_busy = any(c.session and c.session.state != ax25_term.DISCONNECTED for c in self.channels)
        self.connect_btn.configure(state="disabled" if busy else "normal")
        self.disc_btn.configure(state="normal" if busy else "disabled")
        self.send_btn.configure(state="normal")
        self.mycall_entry.configure(state="disabled" if any_busy else "normal")
        peer = ch.session.peer if ch.session else ""
        self.state_var.set(f"Channel {ch.n}: " + {
            ax25_term.CONNECTED: f"connected to {peer}",
            ax25_term.CONNECTING: f"connecting to {peer} ...",
            ax25_term.DISCONNECTING: "disconnecting ..."}.get(s, "not connected"))

    # ── actions ──
    parse_target = staticmethod(parse_target)      # v0.9.192: from term_core

    def connect(self):
        if self.sel == MONITOR:
            return
        ch = self.current
        if ch.session and ch.session.state != ax25_term.DISCONNECTED:
            return
        my = ax25_term.norm(self.mycall_var.get())
        if not ax25_term.valid_call(my):
            self._sys("*** Enter a valid callsign for the terminal, e.g. "
                      f"{default_call(self.app.call_var.get()) or 'DW1IRF-7'}", ch)
            return
        station = ax25_term.norm(self.app.call_var.get())
        if my == station:
            self._sys(f"*** Use an SSID for the terminal (e.g. {default_call(station)}): {station} is "
                      f"this station's own callsign, which BPQ32 / Winlink Express may be using", ch)
            return
        mb = getattr(self.app, "mailbox_srv", None)
        if mb and mb.call and my == mb.call:
            self._sys(f"*** {my} is the Mailbox's callsign -- give the terminal another SSID", ch)
            return
        others = {ax25_term.norm(c.session.my_call) for c in self.channels
                  if c is not ch and c.session and c.session.state != ax25_term.DISCONNECTED}
        if others and my not in others:
            self._sys(f"*** All channels use one callsign -- {sorted(others)[0]} is in use on another "
                      f"channel", ch)
            return
        tgt = self.parse_target(self.target_var.get())
        if tgt is None:
            self._sys("*** Enter the station to connect to, e.g. DX1PRD-12  (or DX1PRD-12 via DW1IRF)", ch)
            return
        for c in self.channels:
            if c is not ch and c.session and c.session.state != ax25_term.DISCONNECTED \
                    and c.session.peer == ax25_term.norm(tgt[0]):
                self._sys(f"*** Channel {c.n} is already connected to {tgt[0]} -- one link per station "
                          f"(switch to that channel)", ch)
                return
        if getattr(self.app, "engine", None) is None:
            self._sys("*** SARA FM isn't running yet -- check Settings (sound card, PTT)", ch)
            return
        label = self.target_var.get().strip().upper()
        self.targets = [label] + [t for t in self.targets if t != label]
        self.targets = self.targets[:MAX_TARGETS]
        self.target_combo.configure(values=self.targets)
        self._save()
        old = ch.session
        ch.target = label
        ch.session = ax25_term.Session(my, self.app._term_send, on_text=lambda s: None,
                                       on_status=lambda m, c=ch: self._sys(m, c),
                                       on_segments=lambda segs, c=ch: self._write_segments(c, segs))
        ax25_term.register(self.app, ch.session, old)
        ch.session.connect(tgt[0], tgt[1])
        self._paint()
        self.line_entry.focus_set()

    # ── calls to the terminal's callsign (v0.9.262) ──
    def _hook_incoming(self):
        mux = getattr(self.app, "term", None)
        if not isinstance(mux, ax25_term.TermMux):
            mux = ax25_term.TermMux()
            try:
                self.app.term = mux
                mb = getattr(self.app, "mailbox_srv", None)
                if mb is not None:
                    mux.mailbox = mb
            except Exception:
                return
        mux.on_incoming = self._incoming
        mux.term_call = ax25_term.norm(self.mycall_var.get())
        self._mux = mux

    def _incoming(self, frame: bytes) -> bool:
        """Another station connects to the terminal's callsign: it goes on a
        free channel, as in EasyTerm. All channels busy: refused."""
        p = ax25_term.parse(frame)
        busy = [c.session.my_call for c in self.channels
                if c.session and c.session.state != ax25_term.DISCONNECTED]
        my = busy[0] if busy else ax25_term.norm(self.mycall_var.get())
        if not p or p["dest"] != my:
            return False
        free = [c for c in self.channels if not c.session or c.session.state == ax25_term.DISCONNECTED]
        if not free:
            return False
        ch = free[0]
        old = ch.session
        ch.target = p["src"]
        ch.session = ax25_term.Session(my, self.app._term_send, on_text=lambda s: None,
                                       on_status=lambda m, c=ch: self._sys(m, c),
                                       on_segments=lambda segs, c=ch: self._write_segments(c, segs))
        ax25_term.register(self.app, ch.session, old)
        ch.session.accept(frame, f"*** {p['src']} connected to you on channel {ch.n}")
        if self.channels.index(ch) != self.sel:
            ch.unread = True
        self._paint()
        try:
            self.bell()
        except Exception:
            pass
        return True

    def disconnect(self):
        if self.sel == MONITOR:
            return
        ch = self.current
        if ch.session:
            ch.session.disconnect()
        self._update_state()

    def send_line(self):
        if self.sel == MONITOR:
            return
        ch = self.current
        line = self.line_var.get()
        if not ch.session or ch.session.state != ax25_term.CONNECTED:
            self._sys(f"*** Channel {ch.n} is not connected -- press Connect first", ch)
            return
        self.line_var.set("")
        if ch.session.send_text(line):
            self._write(line + "\n", "me", ch)

    def _tick(self):
        for ch in self.channels:
            try:
                if ch.session:
                    ch.session.tick()
            except Exception as e:
                try:
                    self.app._log(f"Terminal {ch.n} error: {e}")
                except Exception:
                    pass
        self._ticks = getattr(self, "_ticks", 0) + 1
        if self._ticks % 2 == 0 and any(c.unread for c in self.channels):
            self._blink = not self._blink            # a channel with new text flashes
            self._paint()
        if self._ticks % 2 == 0:
            try:
                self._mon_pull()
            except Exception:
                pass
        self.after(250, self._tick)

    # ── Monitor ──
    def _mon_toggle(self):
        mon = getattr(self.app, "monitor", None)
        if mon is not None:
            mon.enabled = bool(self.mon_on.get())

    def _mon_clear(self):
        self.mon_text.configure(state="normal")
        self.mon_text.delete("1.0", "end")
        self.mon_text.configure(state="disabled")

    def _mon_pull(self):
        mon = getattr(self.app, "monitor", None)
        if mon is None:
            return
        new = mon.since(self._mon_seq)
        if not new:
            return
        self._mon_seq = new[-1][0]
        t = self.mon_text
        at_end = t.yview()[1] > 0.98
        t.configure(state="normal")
        for _, text, kind in new:
            t.insert("end", text + "\n", kind)
        if int(t.index("end-1c").split(".")[0]) > 4000:
            t.delete("1.0", "1000.0")
        if at_end:
            t.see("end")
        t.configure(state="disabled")

    # ── MHeard ──
    def open_mheard(self):
        if self._mheard_win is not None and self._mheard_win.winfo_exists():
            self._mheard_win.deiconify()
            self._mheard_win.lift()
            return
        w = self._mheard_win = tk.Toplevel(self)
        w.title("SARA FM -- MHeard")
        w.geometry("760x340")
        cols = ("call", "last", "frames", "snr", "best", "mode", "via", "to")
        names = ("Callsign", "Last heard", "Frames", "S/N", "Best", "Mode", "Via", "Last to")
        tv = ttk.Treeview(w, columns=cols, show="headings")
        for c, n, wd in zip(cols, names, (100, 140, 60, 55, 55, 90, 110, 100)):
            tv.heading(c, text=n)
            tv.column(c, width=wd, anchor="w")
        tv.pack(fill="both", expand=True, padx=6, pady=6)
        row = ttk.Frame(w)
        row.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Label(row, text="Double-click a station to put it in Connect to.  Digipeaters that repeated "
                            "a frame are listed too.", foreground="#666").pack(side="left")
        ttk.Button(row, text="Clear", command=lambda: (self.app.monitor.clear_heard(), fill())).pack(side="right")

        def pick(_e=None):
            sel = tv.selection()
            if sel:
                self.target_var.set(tv.item(sel[0], "values")[0])
                self.lift()

        def fill():
            if not w.winfo_exists():
                return
            mon = getattr(self.app, "monitor", None)
            keep = tv.selection()
            tv.delete(*tv.get_children())
            for e in (mon.mheard() if mon else []):
                ago = time.strftime("%m-%d %H:%M:%S", time.localtime(e.get("last", 0)))
                snr = f"{e['snr']:+.0f}" if e.get("snr") is not None else ""
                best = f"{e['best']:+.0f}" if e.get("best") is not None else ""
                tv.insert("", "end", iid=e["call"], values=(
                    e["call"] + (" (digi)" if e.get("digi") and not e.get("frames") else ""), ago,
                    e.get("frames", 0), snr, best, e.get("mode", ""), e.get("via", ""), e.get("to", "")))
            for k in keep:
                if tv.exists(k):
                    tv.selection_add(k)
            w.after(3000, fill)
        tv.bind("<Double-1>", pick)
        fill()

    # ── Mailbox ──
    def mailbox_changed(self):
        mb = getattr(self.app, "mailbox_srv", None)
        if mb is None:
            return
        n = mb.mailbox.unread_for_owner()
        try:
            self.mbx_btn.configure(text=f"\U0001F4EC Mailbox ({n} new)" if n else "\U0001F4EC Mailbox",
                                   bg="#ffb703" if n else "#b8e0a0")
        except Exception:
            pass
        w = self._mbx_win
        if w is not None and w.winfo_exists():
            w.refresh()

    def open_mailbox(self):
        if self._mbx_win is not None and self._mbx_win.winfo_exists():
            self._mbx_win.deiconify()
            self._mbx_win.lift()
            return
        self._mbx_win = MailboxWindow(self)


def add_copy_menu(widget, entry=False):
    """v0.9.262 (DW1IRF): right-click to copy, so volunteers can relay what
    they read. Works on the read-only screens too."""
    m = tk.Menu(widget, tearoff=0)

    def copy(all_text=False):
        try:
            if entry:
                txt = widget.selection_get() if widget.selection_present() else widget.get()
            elif all_text:
                txt = widget.get("1.0", "end-1c")
            else:
                txt = widget.get("sel.first", "sel.last")
        except tk.TclError:
            txt = "" if all_text else (widget.get("1.0", "end-1c") if not entry else "")
        if txt:
            widget.clipboard_clear()
            widget.clipboard_append(txt)

    def select_all():
        if entry:
            widget.select_range(0, "end")
        else:
            widget.tag_add("sel", "1.0", "end-1c")
    m.add_command(label="Copy", command=copy)
    if not entry:
        m.add_command(label="Copy all", command=lambda: copy(True))
    m.add_command(label="Select all", command=select_all)
    if entry:
        def paste():
            try:
                widget.insert("insert", widget.clipboard_get())
            except tk.TclError:
                pass
        m.add_command(label="Paste", command=paste)

    def show(e):
        if not entry:
            widget.focus_set()            # a read-only Text still keeps its selection
        m.tk_popup(e.x_root, e.y_root)
    widget.bind("<Button-3>", show)
    widget.bind("<Control-c>", lambda e: (copy(), "break")[1])
    return m


TYPE_COLOURS = {"P": "#7fd4ff", "B": "#8ee08e", "T": "#ff8a80"}
FOLDERS = ("All", "Mine", "Personal", "Bulletins", "PTS")


class MailboxWindow(tk.Toplevel):
    """The operator's side of the Mailbox, laid out like EasyTerm's: folders
    on the left, a toolbar, the message list, the message, and who is
    connected right now. v0.9.262: Personal, Bulletins and PTS."""

    def __init__(self, term: TerminalWindow):
        super().__init__(term)
        self.term = term
        self.app = term.app
        self.srv = self.app.mailbox_srv
        self.title("SARA FM -- Mailbox")
        self.geometry("960x600")
        self.configure(bg=BAR)
        st = term_core.load_settings(term.folder)
        station = ax25_term.norm(self.app.call_var.get())
        self.on_var = tk.BooleanVar(value=bool(st.get("mbx_on")))
        self.call_var = tk.StringVar(value=st.get("mbx_call") or (f"{station}-6" if station else ""))
        self.folder = "All"
        self._filling = False
        self._shown = None

        sty = ttk.Style(self)
        sty.configure("Mbx.Treeview", background="#0f1720", fieldbackground="#0f1720", foreground=FG,
                      rowheight=22, font=("Consolas", 10))
        sty.configure("Mbx.Treeview.Heading", font=("Segoe UI", 9, "bold"))
        sty.map("Mbx.Treeview", background=[("selected", "#3a86ff")], foreground=[("selected", "white")])

        bar = tk.Frame(self, bg=BAR)
        bar.pack(fill="x")

        def tbtn(text, cmd, colour):
            b = tk.Button(bar, text=text, command=cmd, bg=colour, fg="#111", relief="flat", bd=0,
                          font=("Segoe UI", 10, "bold"), padx=10, pady=4, cursor="hand2")
            b.pack(side="left", padx=(6, 0), pady=6)
            return b
        tbtn("\u2709 New", lambda: self.compose("", "", "P"), "#ffd166")
        tbtn("\u21a9 Reply", self.reply, "#8ecae6")
        tbtn("\u27a1 Forward", self.forward, "#b8e0a0")
        tbtn("\U0001F4E2 Bulletin", lambda: self.compose("ALL", "", "B"), "#cdeac0")
        tbtn("\U0001F198 PTS", lambda: self.compose("PTSCENTRAL", "", "T"), "#ffb3a7")
        tbtn("\u2716 Delete", self.delete, "#ef8a8a")
        self.state_var = tk.StringVar()
        tk.Label(bar, textvariable=self.state_var, bg=BAR, fg="#f1faee",
                 font=("Segoe UI", 10, "bold")).pack(side="right", padx=10)

        cfg = tk.Frame(self, bg="#e9eef3")
        cfg.pack(fill="x")
        ttk.Checkbutton(cfg, text="Mailbox on -- other stations can connect to", variable=self.on_var).pack(
            side="left", padx=6, pady=4)
        ttk.Entry(cfg, textvariable=self.call_var, width=11).pack(side="left")
        ttk.Button(cfg, text="Save", command=self.save).pack(side="left", padx=6)
        ttk.Label(cfg, text="Visitors: L list, LB bulletins, R n read, SP / SB / ST send, K n delete, B bye",
                  foreground="#555").pack(side="right", padx=6)

        body = tk.Frame(self, bg=BAR)
        body.pack(fill="both", expand=True)
        left = tk.Frame(body, bg="#16253d", width=170)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        tk.Label(left, text="Folders", bg="#16253d", fg="#a8dadc", font=("Segoe UI", 9, "bold")).pack(
            anchor="w", padx=6, pady=(6, 2))
        self.folder_list = tk.Listbox(left, bg="#0f1720", fg=FG, selectbackground="#3a86ff",
                                      font=("Segoe UI", 10), height=6, activestyle="none", bd=0,
                                      highlightthickness=0, exportselection=False)
        self.folder_list.pack(fill="x", padx=6)
        self.folder_list.bind("<<ListboxSelect>>", lambda e: self._pick_folder())
        tk.Label(left, text="Active connections", bg="#16253d", fg="#a8dadc",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=6, pady=(10, 2))
        self.conn_list = tk.Listbox(left, bg="#0f1720", fg="#8ee08e", font=("Consolas", 10), bd=0,
                                    highlightthickness=0, activestyle="none")
        self.conn_list.pack(fill="both", expand=True, padx=6, pady=(0, 6))

        pan = ttk.PanedWindow(body, orient="vertical")
        pan.pack(side="left", fill="both", expand=True, padx=(4, 6), pady=4)
        cols = ("id", "type", "from", "to", "time", "size", "subject")
        self.tv = ttk.Treeview(pan, columns=cols, show="headings", height=10, style="Mbx.Treeview")
        for c, n, wd in zip(cols, ("MSG#", "Type", "From", "To", "Date/time (UTC)", "Size", "Title"),
                            (55, 90, 95, 105, 135, 50, 290)):
            self.tv.heading(c, text=n)
            self.tv.column(c, width=wd, anchor="w")
        for t, col in TYPE_COLOURS.items():
            self.tv.tag_configure(t, foreground=col)
            self.tv.tag_configure(t + "new", foreground=col, font=("Consolas", 10, "bold"))
        self.tv.bind("<<TreeviewSelect>>", lambda e: None if self._filling else self.show())
        pan.add(self.tv, weight=1)
        self.body = ScrolledText(pan, wrap="word", font=("Consolas", 11), height=10, state="disabled",
                                 background=BG, foreground=FG)
        self.body.tag_configure("head", foreground="#f0c060")
        add_copy_menu(self.body)
        pan.add(self.body, weight=2)
        self.refresh()
        self.folder_list.selection_set(0)
        self._tick()

    def _tick(self):
        if self.winfo_exists():
            self._conns()
            self.after(2000, self._tick)

    def _conns(self):
        self.conn_list.delete(0, "end")
        for v in self.srv.visits:
            if v.s.state == ax25_term.CONNECTED:
                self.conn_list.insert("end", f"{v.s.peer}")
        n = self.conn_list.size()
        on = f"answering {self.srv.call}" if self.srv.call else "Mailbox off"
        self.state_var.set(on + (f"  \u2022  {n} connected" if n else ""))

    def _pick_folder(self):
        sel = self.folder_list.curselection()
        if sel:
            self.folder = FOLDERS[sel[0]]
            self._shown = None
            self.refresh(keep_folder=True)

    def save(self):
        call = ax25_term.norm(self.call_var.get())
        on = bool(self.on_var.get())
        station = ax25_term.norm(self.app.call_var.get())
        if on:
            if not ax25_term.valid_call(call):
                messagebox.showerror("Mailbox", "Enter a valid callsign with SSID, e.g. DW1IRF-6", parent=self)
                return
            if call == station or call == ax25_term.norm(self.term.mycall_var.get()):
                messagebox.showerror("Mailbox", "Give the Mailbox its own SSID -- not the station's callsign "
                                     "(BPQ32 uses it) and not the terminal's.", parent=self)
                return
        term_core.save_settings(self.term.folder, {"mbx_on": on, "mbx_call": call})
        self.srv.set_call(call if on else "")
        self.app._log(f"Mailbox: {'answering ' + call if on else 'off'}.")
        self.term._paint()
        self.refresh()

    def refresh(self, keep_folder=False):
        if not self.winfo_exists():
            return
        mb = self.srv.mailbox
        # folder names with their counts (new ones in brackets)
        sel = self.folder_list.curselection()
        self.folder_list.delete(0, "end")
        for name in FOLDERS:
            msgs = mb.folder(name)
            new = sum(1 for m in msgs if not m["read"] and m["from"] != mb.owner)
            self.folder_list.insert("end", f" {name}  ({len(msgs)})" + (f"  \u2022{new} new" if new else ""))
        self.folder_list.selection_set(sel[0] if sel else FOLDERS.index(self.folder))
        keep = self.tv.selection()
        self._filling = True          # re-selecting must not open the message again
        self.tv.delete(*self.tv.get_children())
        for m in reversed(mb.folder(self.folder)):
            t = mb.mtype(m)
            new = not m["read"] and m["from"] != mb.owner
            self.tv.insert("", "end", iid=str(m["id"]), tags=(t + ("new" if new else ""),),
                           values=(m["id"], term_mailbox_types().get(t, t) + (" *" if new else ""),
                                   m["from"], m["to"], m["time"], len(m["text"]), m["subject"]))
        for k in keep:
            if self.tv.exists(k):
                self.tv.selection_add(k)
        self.after_idle(lambda: setattr(self, "_filling", False))
        self._conns()

    def _sel(self):
        s = self.tv.selection()
        return self.srv.mailbox.get(int(s[0])) if s else None

    def show(self):
        m = self._sel()
        if m is not None and m.get("id") == self._shown:
            return
        self._shown = m.get("id") if m else None
        self.body.configure(state="normal")
        self.body.delete("1.0", "end")
        if m:
            t = term_mailbox_types().get(self.srv.mailbox.mtype(m), "")
            self.body.insert("end", f"{t} {m['id']}   From: {m['from']}   To: {m['to']}   {m['time']} UTC\n"
                                    f"Subject: {m['subject']}\n\n", "head")
            self.body.insert("end", m["text"] + "\n")
            if m["from"] != self.srv.mailbox.owner and not m["read"]:
                self.srv.mailbox.mark_read(m["id"])
                self.after_idle(self.term.mailbox_changed)
        self.body.configure(state="disabled")

    def delete(self):
        m = self._sel()
        if m and messagebox.askyesno("Mailbox", f"Delete message {m['id']} from {m['from']}?", parent=self):
            self.srv.mailbox.delete(m["id"])
            self._shown = None
            self.term.mailbox_changed()

    def reply(self):
        m = self._sel()
        if m:
            subj = m["subject"] if m["subject"].upper().startswith("RE:") else "Re: " + m["subject"]
            self.compose(m["from"], subj, "P")

    def forward(self):
        m = self._sel()
        if m:
            subj = m["subject"] if m["subject"].upper().startswith("FW:") else "Fw: " + m["subject"]
            text = (f"\n\n----- {term_mailbox_types().get(self.srv.mailbox.mtype(m), '')} {m['id']} "
                    f"from {m['from']} to {m['to']}, {m['time']} UTC -----\n{m['text']}")
            self.compose("", subj, self.srv.mailbox.mtype(m), text)

    def compose(self, to: str, subject: str, mtype: str = "P", text: str = ""):
        d = tk.Toplevel(self)
        names = term_mailbox_types()
        d.title(f"New {names.get(mtype, 'message')}")
        d.geometry("560x400")
        to_v, sub_v, typ_v = tk.StringVar(value=to), tk.StringVar(value=subject), tk.StringVar(value=names[mtype])
        f = ttk.Frame(d, padding=8)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Type:").grid(row=0, column=0, sticky="w")
        ttk.Combobox(f, textvariable=typ_v, values=list(names.values()), state="readonly", width=12).grid(
            row=0, column=1, sticky="w")
        ttk.Label(f, text="To:").grid(row=1, column=0, sticky="w")
        e_to = ttk.Entry(f, textvariable=to_v, width=20)
        e_to.grid(row=1, column=1, sticky="w")
        add_copy_menu(e_to, entry=True)
        ttk.Label(f, text="Subject:").grid(row=2, column=0, sticky="w")
        e_sub = ttk.Entry(f, textvariable=sub_v, width=50)
        e_sub.grid(row=2, column=1, sticky="we")
        add_copy_menu(e_sub, entry=True)
        txt = ScrolledText(f, wrap="word", height=10)
        txt.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=6)
        txt.insert("1.0", text)
        txt.mark_set("insert", "1.0")
        f.rowconfigure(3, weight=1)
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="Personal: waits here until that station connects and reads it.  Bulletin: for "
                          "everyone.  PTS: traffic to pass on.", foreground="#666").grid(
            row=4, column=0, columnspan=2, sticky="w")

        def go():
            t = next(k for k, v in names.items() if v == typ_v.get())
            to = to_v.get().strip().upper()
            if t == "P" and not ax25_term.valid_call(to.split("@")[0]):
                messagebox.showerror("Mailbox", "Enter the station's callsign", parent=d)
                return
            mb = self.srv.mailbox
            mb.add(mb.owner or self.srv.call, to or ("ALL" if t == "B" else "PTSCENTRAL"),
                   sub_v.get().strip(), txt.get("1.0", "end").rstrip(), t)
            self.term.mailbox_changed()
            d.destroy()
        ttk.Button(f, text="Save message", command=go).grid(row=5, column=1, sticky="e")


def term_mailbox_types():
    import term_mailbox
    return term_mailbox.TYPES
