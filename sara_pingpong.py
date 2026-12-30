#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""
sara_pingpong.py — SARA-PP: OFDM link tester, now also a BPQ32 TNC.

A deliberately small VARA-FM-style GUI: pick your audio devices, enter
your callsign, hit Ping, see whether the other station's Pong comes
back. Two modes, selected by radio button, sharing the same audio
engine, PTT, GPIO pin, TX delay, and modulation settings:

- Ping/Pong Test: this file's original purpose. Manual or batch pings,
  pass/fail/RTT, nothing else.
- BPQ32/KISS Bridge: starts a TCP server (bpq_bridge.py) that a real
  BPQ32 node connects to as a KISS TNC. Frames BPQ32 sends go out over
  the OFDM physical layer; frames decoded off the air go back to BPQ32.
  See README.md and BPQ32.cfg.example for the BPQ32-side port config.

Every ping/pong test result and every bridge TX/RX event is appended to
sara_pingpong_log.csv next to this script, so a session leaves a record
you can scan for patterns afterward instead of relying on memory.

Run:
    python sara_pingpong.py
"""

from __future__ import annotations
import os
# v0.9.86: numpy's maths library (OpenBLAS) starts one worker thread per core
# and lets idle workers spin for a while. On a slow 4-core gateway PC (DX1FLR,
# 0.9.85: decoder peaking at 108% of a core, "decoder waited for a free core")
# that spinning competes with the sound card. SARA FM's matrices are small,
# so one thread is as fast and leaves the other cores free. Must be set
# before numpy is first imported.
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")


def _early_vara_door(main: bool):
    """v0.9.204 (K6IRF, installed 0.9.203): a Winlink Express VARA FM session
    launches SARA FM and tries the VARA port within seconds. A cold start
    (first run after installing or after a reboot, antivirus scanning every
    file) took longer than that, so the session failed and only the second
    try worked. So in Auto the VARA port is opened here, before the modem,
    numpy and the window are even loaded; the program's connection waits in
    it, and the window takes the port over (App._door_open) once it is up."""
    if not main:
        return None
    try:
        import json as _j
        import sys as _s
        here = os.path.dirname(_s.executable if getattr(_s, "frozen", False) else os.path.abspath(__file__))
        try:
            with open(os.path.join(here, "sara_pp_settings.json")) as fh:
                st = _j.load(fh)
        except (OSError, ValueError):
            st = {}
        mode = st.get("modem_mode")
        # v0.9.216: a PAREDN gateway's VARA port belongs to BPQ32's VerityRF
        role = st.get("station_role")
        if role is None:
            try:
                with open(os.path.join(here, "station-role.txt"), encoding="utf-8-sig") as fh:
                    role = fh.read().strip().lower()
            except OSError:
                role = None
        if role in ("gateway", "always_on"):        # v0.9.243: so is an always-on station's
            return None
        base = os.environ.get("LOCALAPPDATA") or ""
        installed = (bool(base) and os.path.normcase(here) == os.path.normcase(
            os.path.join(base, "Programs", "SARA FM"))) or os.path.isfile(
            os.path.join(here, "station-role.txt"))                 # v0.9.229: C:\SARA-FM
        auto = (isinstance(mode, str) and mode.startswith("Auto")) or mode is None or \
            (mode == "SARA" and installed and not st.get("auto_once_done"))
        if not auto:
            return None
        import vara_door as _vd
        port = int(st.get("vara_port") or 8300)
        d = _vd.VaraDoor(port, bind="0.0.0.0" if st.get("vara_remote") else "127.0.0.1",
                         ready_timeout=_vd.READY_TIMEOUT_COLD_S)
        d.on_call = bool(st.get("vara_on_call", _s.platform.startswith("linux")))   # v0.9.225
        return d.start()
    except Exception:
        return None          # the window opens it later, as before


EARLY_DOOR = _early_vara_door(__name__ == "__main__")
import collections
import csv
import json
import glob
import sys
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox

import ofdm_core as ofdm
import protocol as proto
import audio_io
import bpq_bridge
import throughput
import tuning
import ping_window
import log_bundle
import caller_levels
import channel_share
import clock_stats
import link_adapt
import b2check
import session_stats
import gauges
import chat
import chat_window
import aprs_engine       # v0.9.248: APRS (Direwolf receives, SARA FM sends)
import aprs_window
import packet_kiss        # v0.9.255: packet 1200 / 2400 on KISS TCP ports
import term_monitor       # v0.9.261: the terminal's Monitor and MHeard
import term_mailbox       # v0.9.261: the terminal's own Mailbox
import packet_window
import ax25_term          # v0.9.90: SARA Terminal
import term_core          # v0.9.192: the same terminal, without a window
import term_window
import update_check      # v0.9.96: new-version notice
import web_ui
import chat_remote
import vara_mode         # v0.9.194: VARA FM through the VerityRF engine
import gateway_role      # v0.9.216: volunteer station / PAREDN gateway
import vara_door         # v0.9.199: Auto -- the modem follows the Winlink session
import vara_ping         # v0.9.203: VARA Ping (a link test through VerityRF)
import pi_mixer          # v0.9.246: the RA-Board's levels on the Pi
from audio_io import AudioEngine, list_devices
from bpq_bridge import BpqBridge
import ptt as ptt_mod
from ptt import (PTT_VOX, PTT_CM108, PTT_RTS, PTT_DTR, PTT_PIGPIO, PTT_HAMLIB, PTT_CIV,
                 PI_GPIO_DEFAULT_PIN,
                 PTTController, enumerate_ra_boards, follow_renumbered)

def minimize_own_console(platform: str = sys.platform, k32=None, u32=None) -> bool:
    """v0.9.202 (K6IRF): the console window that opens with SARA-FM.exe goes
    to the taskbar at once -- still there for its messages, not in the way.
    Only SARA FM's own console: started from a Command Prompt, the console is
    that window's, and it is left alone. -> True if minimized."""
    if not platform.startswith("win"):
        return False
    try:
        import ctypes
        k32 = k32 or ctypes.windll.kernel32
        u32 = u32 or ctypes.windll.user32
        hwnd = k32.GetConsoleWindow()
        if not hwnd:
            return False
        pids = (ctypes.c_uint32 * 8)()
        n = k32.GetConsoleProcessList(pids, 8)
        if n != 1 or pids[0] != os.getpid():                 # someone else's console too
            return False
        u32.ShowWindow(hwnd, 7)                              # SW_SHOWMINNOACTIVE: no focus taken
        return True
    except Exception:
        return False


CARRY_OVER = ("sara_pp_settings.json", "sara_pp_speed.json", "sara_chat.json")


def is_installed_copy(here: str, env=None) -> bool:
    """v0.9.203: SARA FM installed by SARA-FM-Setup (the volunteers' copy), not
    unzipped (gateways)."""
    env = os.environ if env is None else env
    # v0.9.229 (K6IRF): installed in C:\SARA-FM, not the hidden AppData folder. SARA-FM-Setup
    # writes station-role.txt (since 0.9.216), so that marks an installed copy wherever it is.
    if os.path.isfile(os.path.join(here, "station-role.txt")):
        return True
    base = env.get("LOCALAPPDATA")
    if not base:
        return False
    want = os.path.normcase(os.path.abspath(os.path.join(base, "Programs", "SARA FM")))
    return os.path.normcase(os.path.abspath(here)) == want


def find_previous_install(here: str, roots, max_dirs: int = 1500, depth: int = 4, deadline_s: float = 8.0,
                          clock=time.monotonic):
    """v0.9.202: the folder of the SARA FM used last, so a fresh install (Setup
    puts SARA FM in its own folder) starts with the station's callsign, sound
    card, PTT, levels and chat. Looks under the given folders for
    sara_pp_settings.json with a callsign in it; the newest wins.
    roots: folders, or (folder, depth) pairs. v0.9.203 (K6IRF: the window
    never came up): each folder searched in turn with a budget of its own --
    0.9.202 began with all of C:\\ and spent everything there -- and the whole
    search stops after deadline_s. -> folder or None."""
    here_n = os.path.normcase(os.path.abspath(here))
    best = None
    t_end = clock() + deadline_s
    for root in roots:
        r, dmax = (root if isinstance(root, tuple) else (root, depth))
        if not r or not os.path.isdir(r):
            continue
        stack, seen = [(r, 0)], 0
        while stack and seen < max_dirs and clock() < t_end:
            d, lvl = stack.pop()
            seen += 1
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            for e in entries:
                try:
                    if e.is_file() and e.name == CARRY_OVER[0]:
                        if os.path.normcase(os.path.abspath(d)) == here_n:
                            continue
                        with open(e.path, encoding="utf-8") as fh:
                            st = json.load(fh)
                        if not str(st.get("my_call") or st.get("callsign") or "").strip():
                            continue
                        mt = e.stat().st_mtime
                        if best is None or mt > best[0]:
                            best = (mt, d)
                    elif e.is_dir(follow_symlinks=False) and lvl < dmax and not e.name.startswith((".", "$")) \
                            and e.name.lower() not in ("windows", "program files", "program files (x86)",
                                                       "programdata", "appdata", "node_modules", "build",
                                                       "__pycache__", "site-packages", "_internal"):
                        stack.append((e.path, lvl + 1))
                except (OSError, ValueError):
                    continue
    return best[1] if best else None


def carry_over_settings(here: str, env=None, platform: str = sys.platform) -> str:
    """At the first start of an installed SARA FM (no settings yet): copy the
    station's settings from the SARA FM used before. -> a line for the log."""
    if os.path.exists(os.path.join(here, CARRY_OVER[0])):
        return ""
    env = os.environ if env is None else env
    home = env.get("USERPROFILE") or os.path.expanduser("~")
    roots = [(os.path.join(home, n), 4) for n in ("Downloads", "Desktop", "Documents")]
    roots += [(os.path.join(home, "OneDrive", n), 3) for n in ("Desktop", "Documents")]
    if env.get("LOCALAPPDATA"):                    # v0.9.229: the copy SARA-FM-Setup used to put there
        roots.append((os.path.join(env["LOCALAPPDATA"], "Programs"), 1))
    if platform.startswith("win"):
        roots.append(("C:\\", 2))                 # C:\SARA-FM, C:\BPQ32\SARA-FM -- not the whole disk
    print("SARA FM: first start here -- looking for an earlier SARA FM's settings (a few seconds)...",
          flush=True)
    src = find_previous_install(here, roots)
    if not src:
        return ""
    import shutil
    got = []
    for name in CARRY_OVER:
        s = os.path.join(src, name)
        if os.path.isfile(s):
            try:
                shutil.copy2(s, os.path.join(here, name))
                got.append(name)
            except OSError:
                pass
    return (f"First start of this SARA FM: brought over the station's settings from {src} "
            f"({', '.join(got)}).") if got else ""


def app_dir() -> str:
    """Folder to keep logs in: next to SARA-FM.exe when running as the
    standalone build (where __file__ points inside the bundle's internal
    folder, which nobody would ever look in), next to this script otherwise."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


LOG_CSV = os.path.join(app_dir(), "sara_pingpong_log.csv")
PONG_REPLY_DELAY_S = 0.4     # let the sender release PTT and switch to RX
PING_TIMEOUT_S = 6.0

CSV_FIELDS = ["timestamp", "version", "my_call", "peer_call", "seq",
              "event", "rtt_ms", "quality", "note"]


def log_csv_row(**fields):
    is_new = not os.path.exists(LOG_CSV)
    with open(LOG_CSV, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if is_new:
            w.writeheader()
        row = {k: fields.get(k, "") for k in CSV_FIELDS}
        row["timestamp"] = time.strftime("%Y-%m-%d %H:%M:%S")
        row["version"] = ofdm.VERSION
        w.writerow(row)


class SelfEchoFilter:
    """
    Tracks what we've recently transmitted in BPQ32/KISS Bridge mode, so a
    self-heard echo of our own transmission (local audio bleed-back --
    the same phenomenon Ping/Pong mode already filters by comparing
    callsigns) can be recognized and dropped instead of being forwarded
    to BPQ32 as if it were real incoming data from the other station.

    Bridge mode has no callsign concept of its own (it only ever sees raw
    AX.25 bytes), so this works differently and more generally: an echo
    is, by definition, an exact byte-for-byte copy of something we just
    sent, so comparing raw payload bytes against a short recent-TX
    history catches it regardless of what protocol is actually inside
    those bytes. Found via a field log where every single TX was
    immediately followed by an RX of the identical byte count, at a
    distinctly lower quality (local bleed) than genuine remote traffic.

    window_s was originally 2.0s, validated against short ping/pong-
    style traffic -- but a real field log then showed it silently
    failing specifically for larger real data frames (256 bytes): small
    control frames (19-63 bytes) were correctly tagged as self-heard,
    while every 256-byte one was decoded and forwarded to BPQ32 as if
    real. The transmission itself (lead-in + burst + tail) for a frame
    that size takes ~1.96s -- almost the entire 2.0s window consumed
    before the echo is even fully received and decoded, leaving no
    margin at all, and none for carrier sense (v0.5.0) potentially
    adding up to another 4s of wait before the transmission even starts.
    Resized to 10.0s: comfortably above the worst realistic case (a
    maximal coalesced batch at BPSK, the slower modulation, plus the
    full carrier-sense wait, plus lead/tail) which computes to under 8s.
    """

    def __init__(self, window_s: float = 10.0):
        self.window_s = window_s
        self._recent: list[tuple] = []   # [(timestamp, payload), ...]
        # Bridge mode spawns a new thread per transmission (on_air_frame
        # in sara_pingpong.py's _connect), so multiple _bridge_transmit
        # calls can be alive concurrently once BPQ32 sends frames close
        # together -- which real bursts do throughout, not just rarely.
        # Found via a field log: the first several frames in each burst
        # were correctly tagged as self-heard, but consistently the LAST
        # one or two were not -- matching a read-modify-write race on
        # self._recent (one thread's record_sent() appending while
        # another thread's _prune() is mid-rebuild loses that append the
        # moment the rebuild is reassigned). Without this lock, the
        # filter silently becomes less reliable exactly when a burst is
        # busiest -- the opposite of when it matters most.
        self._lock = threading.Lock()

    def record_sent(self, payload: bytes, now: float = None):
        now = time.time() if now is None else now
        with self._lock:
            self._recent.append((now, payload))
            self._prune_locked(now)

    def is_echo(self, payload: bytes, now: float = None) -> bool:
        now = time.time() if now is None else now
        with self._lock:
            self._prune_locked(now)
            return any(p == payload for (_, p) in self._recent)

    def _prune_locked(self, now: float):
        """Caller must hold self._lock."""
        self._recent = [(t, p) for (t, p) in self._recent if now - t < self.window_s]


class App(tk.Tk):
    # v0.9.68: field (0.9.66, DX1FLR): the window froze for good ("Not
    # Responding") right as the KISS client reconnected. With Tcl built for
    # threads (Windows), a Tk call such as after() made from another thread
    # is handed to the window's thread and the caller WAITS for it. The bridge
    # thread did that while holding the Auto-speed lock (the "New connection"
    # log line), and the window's thread was waiting for that same lock to
    # update the speed display: each waited for the other forever. after()
    # from any other thread now just queues the call; the window's own loop
    # runs it (every XQ_POLL_MS).
    XQ_POLL_MS = 40

    def after(self, ms, func=None, *args):
        if func is None or threading.current_thread() is threading.main_thread():
            return super().after(ms, func, *args)
        q = getattr(self, "_xq", None)
        if q is None:
            return super().after(ms, func, *args)
        q.put((time.time() + max(0, int(ms or 0)) / 1000.0, func, args))
        return None

    def _drain_xq(self):
        q = self._xq
        later = []
        now = time.time()
        try:
            while True:
                due, func, args = q.get_nowait()
                if due > now:
                    later.append((due, func, args))
                    continue
                try:
                    func(*args)
                except Exception as e:
                    try:
                        import traceback
                        traceback.print_exc()
                    except Exception:
                        pass
        except queue.Empty:
            pass
        for item in later:
            q.put(item)
        try:
            super().after(self.XQ_POLL_MS, self._drain_xq)
        except tk.TclError:
            pass

    def __init__(self):
        super().__init__()
        self._xq = queue.Queue()          # v0.9.68: calls from other threads, see after()
        super().after(self.XQ_POLL_MS, self._drain_xq)
        self.title(f"SARA FM  ({ofdm.VERSION})")
        self.geometry("880x720")
        self.resizable(True, True)

        self.engine: AudioEngine | None = None
        self.seq_counter = 0
        self.outstanding: dict[int, float] = {}   # seq -> send_time
        self.own_devices = []

        self.batch_running = False     # v0.9.36: Auto-ping removed; kept for the ping guards

        self.bridge: BpqBridge | None = None
        self.self_echo_filter = SelfEchoFilter()
        # Link speed meters (v0.6.2), bridge mode -- see throughput.py for
        # exactly what is counted. Only touched on the GUI thread.
        self.rx_meter = throughput.ThroughputMeter()
        self.retry_stats = session_stats.SessionRetryStats()   # v0.9.30
        self.tx_meter = throughput.ThroughputMeter()
        self._speed_tick = 0
        self.autotune = None           # Auto-Tune state (v0.7.0), None when idle
        self._last_session_activity = 0.0   # last BPQ32 data in either direction (v0.7.3)
        self.ping_win = None                # graphical ping window (v0.7.3)
        # v0.9.111: the same picture as plain data, so the web page can draw
        # it on a phone, where there is no window to open at all.
        self.ping_state = {"state": "idle", "seq": None, "local": "", "remote": "",
                           "you": None, "they": None, "carriers": [None, None],
                           "rtt": None, "advice": [], "t": 0.0}
        # v0.8.8: every log line also goes to a file in logs/ -- v0.9.2: named
        # sara_pp_<CALL>_YYYY-MM-DD_HHMMSS.log (see log_bundle.SessionLog)
        self.session_log = log_bundle.SessionLog(
            app_dir(), ofdm.VERSION,
            call_fn=lambda: self.call_var.get() if hasattr(self, "call_var") else "")
        # v0.9.0 automatic speed selection (see link_adapt.py)
        self.link_stats = link_adapt.RxStats()
        self.level_loop = link_adapt.LevelLoop()          # v0.9.239: the far station sets our level
        self.speed = link_adapt.SpeedController(on_change=self._on_speed_change)
        self.retx = link_adapt.RetransmitDetector()
        self.stale = link_adapt.StaleFrames()          # v0.9.61
        self._start_freeze_watch()                     # v0.9.67
        self.relay_watch = link_adapt.RelayWatch()     # v0.9.61
        # v0.9.163: per-station sound-card offset, averaged over the
        # session. Measures only -- see clock_stats.py for why the live
        # correction cannot act on one frame's figure, and why longer
        # transmissions wait on this evidence.
        self.clock_stats = clock_stats.ClockStats()
        self.channel_share = channel_share.ChannelShare()
        self._last_peer_rx_s = None
        self._carrier_total = {}       # v0.9.165: per-carrier health for the whole run
        # v0.9.171: what every station that calls here sounds like, before
        # this station's own RX gain. A gateway's gain governs every caller
        # and is set today from one ping against one partner; this is the
        # evidence for judging it against the stations that really call.
        self.caller_levels = caller_levels.CallerLevels()
        self.via_map = link_adapt.ViaMap()             # v0.9.71
        self.b2watch = b2check.B2Watch()               # v0.9.71
        self.direct_fb = link_adapt.DirectFallback()   # v0.9.72
        self._client_calls = set()                     # v0.9.72: callsigns the KISS client sends as
        self._own_relay_heard = {}                     # v0.9.72: relay_key -> when we heard it repeated
        self._verbose_rx = False
        self._mod_choice = "BPSK"            # thread-safe copy of the Modulation setting
        self._last_tx_peer = None
        self._dcd_busy_since = None         # DCD stuck-busy diagnostic (v0.7.7)
        self._dcd_frames_at_start = 0
        self._dcd_logged = False
        self._frames_seen = 0
        self._carrier_acc = {}              # per-carrier check (v0.8.1)
        self._sent_seqs = collections.deque(maxlen=64)   # (seq, time) of our recent PINGs
        self._dup_call_warned = False
        self._ping_win_seq = None

        # v0.9.202: an installed SARA FM starts with the last one's settings
        self._carried_over = ""
        if getattr(sys, "frozen", False):
            try:
                self._carried_over = carry_over_settings(app_dir())
            except Exception as e:
                self._carried_over = f"Could not look for an earlier SARA FM's settings: {e}"
        self._build_ui()
        if self._carried_over:
            self.after(300, lambda: self._log(self._carried_over))
        # v0.9.38: SARA Chat (chat.py) -- shares the radio with BPQ32
        self.chat = chat.ChatEngine(lambda: self.call_var.get(), self._chat_transmit,
                                    can_send=self._chat_can_send, on_event=self._on_chat_event,
                                    store_path=os.path.join(self._chat_dir(), "sara_chat.json"),
                                    files_dir=os.path.join(self._chat_dir(), "chat_files"))
        self.chat_win = None
        # v0.9.248: APRS on the same radio (aprs_engine.py) -- off until switched on
        self.aprs = aprs_engine.AprsStation(app_dir(), app_dir(),
                                            lambda m: self.after(0, lambda: self._log(m)),
                                            lambda: self.call_var.get(), self._aprs_transmit)
        self.aprs_win = None
        self.after(2000, lambda: App._aprs_sound_tick(self))      # v0.9.252
        # v0.9.255: packet 1200 / 2400 -- KISS TCP ports, received by APRS's Direwolf
        self.packet = packet_kiss.PacketPorts(app_dir(), lambda m: self.after(0, lambda: self._log(m)),
                                              self._packet_transmit, decoder=self.aprs)
        self.packet_win = None
        self.monitor = term_monitor.Monitor()                    # v0.9.261
        App._mailbox_setup(self)
        if self.packet.enabled():
            self.after(1500, lambda: App._packet_open_ports(self))
        # v0.9.39: chat drives Auto speed like Winlink traffic does
        self.chat.report_fn = self._chat_report
        self.chat.on_report = self._chat_on_report
        self.chat.on_resend = lambda peer: self._auto() and self.speed.on_retransmit(peer)
        self.chat.burst_plan = self._chat_burst_plan              # v0.9.40
        # v0.9.75: SARA Chat through a remote SARA FM station (chat_remote)
        self.chat_server = None
        self.chat_client = chat_remote.ChatClient(
            lambda: self.call_var.get(),
            on_rx=lambda p, snr, mode: self.after(0, lambda: self._on_remote_chat_rx(p, snr, mode)),
            on_heard=lambda c, snr, mode, how: self.after(0, lambda: self.chat.on_heard(c, snr, mode, how)),
            on_status=lambda m: self.after(0, lambda: self._on_remote_chat_status(m)))
        self._chat_remote_on = False
        self._mod_choice = self.modulation_var.get()   # v0.9.33: the trace only fires on change
        self._update_mode_controls()
        self._refresh_devices()
        self._load_settings()
        App._packet_role(self)         # v0.9.258: a gateway's packet ports, radio 2's Direwolf ports
        self._load_speed_memory()      # v0.9.19
        self.after(100, self._poll_engine)

    # ── UI layout ─────────────────────────────────────────────────────
    def _build_ui(self):
        """v0.9.33: VARA FM-style layout. The main window holds what is used
        while operating (target, gauge, lamps, buttons, status, log); setup
        lives in Settings > SARA Setup and Settings > Devices, logs and
        diagnostics under Log, documents under Help. Every control keeps
        its name, so the rest of the program is unchanged."""
        pad = {"padx": 8, "pady": 4}
        self._build_menu()
        self.setup_win = self._make_dialog("SARA Setup")
        self.devices_win = self._make_dialog("Devices")

        # ── SARA Setup dialog ────────────────────────────────────────
        sw = self.setup_win
        top = ttk.LabelFrame(sw, text="Station")
        top.pack(fill="x", **pad)
        ttk.Label(top, text="My callsign:").grid(row=0, column=0, sticky="w", padx=4, pady=3)
        self.call_var = tk.StringVar(value="")
        ttk.Entry(top, textvariable=self.call_var, width=12).grid(row=0, column=1, sticky="w")
        # v0.9.36: a title line shown above the gauges in the Gauges-only view
        ttk.Label(top, text="Gauge title:").grid(row=0, column=2, sticky="w", padx=(16, 4))
        self.gauge_title_var = tk.StringVar(value="")
        ttk.Entry(top, textvariable=self.gauge_title_var, width=30).grid(row=0, column=3, sticky="w")
        ttk.Label(top, text="(shown above the gauges in View > Gauges only)", foreground="#555").grid(
            row=1, column=2, columnspan=2, sticky="w", padx=(16, 4))
        # v0.9.218 (K6IRF): a gateway answers SARA FM pings to its gateway callsign too (DV1UK-10,
        # the one VARA FM callers use), so callers ping one callsign on both modems
        ttk.Label(top, text="Also answer pings to:").grid(row=2, column=0, sticky="w", padx=4, pady=3)
        self.ping_also_var = tk.StringVar(value="")
        ttk.Entry(top, textvariable=self.ping_also_var, width=24).grid(row=2, column=1, columnspan=2, sticky="w")
        ttk.Label(top, text="a gateway: its callsign with SSID (e.g. DV1UK-10), as VARA FM callers use it; "
                            "several: separate with commas", foreground="#555").grid(
            row=3, column=0, columnspan=4, sticky="w", padx=4)

        # v0.9.36: always the BPQ32/KISS bridge (the Ping/Pong Test mode is gone;
        # PING and Auto-Tune work while bridged, as in VARA FM)
        self.mode_var = tk.StringVar(value="bpq")

        bridge = ttk.LabelFrame(sw, text="BPQ32 / Winlink Express (KISS TCP)")
        bridge.pack(fill="x", **pad)
        row = ttk.Frame(bridge)
        row.pack(fill="x", padx=4, pady=3)
        ttk.Label(row, text="KISS TCP port:").pack(side="left")
        self.kiss_port_var = tk.StringVar(value=str(bpq_bridge.DEFAULT_PORT))
        ttk.Entry(row, textvariable=self.kiss_port_var, width=8).pack(side="left", padx=4)
        self.bridge_status_var = tk.StringVar(value="Bridge starts with Start.")
        ttk.Label(row, textvariable=self.bridge_status_var).pack(side="left", padx=8)
        kiss_row = row                       # v0.9.221: the simple view keeps just this row
        row2 = ttk.Frame(bridge)
        row2.pack(fill="x", padx=4, pady=3)
        self.remote_kiss_var = tk.BooleanVar(value=False)
        self.remote_kiss_chk = ttk.Checkbutton(row2, text="Allow network KISS clients",
                                               variable=self.remote_kiss_var)
        self.remote_kiss_chk.pack(side="left")
        ttk.Label(row2, text="   Allow from:").pack(side="left")
        self.kiss_allow_var = tk.StringVar(value="private")
        self.kiss_allow_entry = ttk.Entry(row2, textvariable=self.kiss_allow_var, width=20)
        self.kiss_allow_entry.pack(side="left", padx=4)
        ttk.Label(bridge, text="The bridge runs whenever the modem is started; port and network "
                               "changes restart SARA FM when you close this window.", foreground="#555").pack(
            anchor="w", padx=4, pady=(0, 3))
        # v0.9.78: a gateway keeps one set of audio levels for every caller
        self.gateway_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(bridge, text="This station is a gateway: one set of audio levels for every "
                                     "caller (callers tune to it)", variable=self.gateway_var,
                        command=self._on_gateway_change).pack(anchor="w", padx=4, pady=(0, 3))
        # v0.9.96: like VARA FM -- say when a newer SARA FM is out
        self.update_check_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(bridge, text="Check for a new SARA FM version when it starts (needs internet; "
                                     "nothing is sent but the version number)",
                        variable=self.update_check_var, command=self._save_settings).pack(anchor="w", padx=4,
                                                                                         pady=(0, 3))
        if sys.platform == "win32":                        # v0.9.89; here since v0.9.93
            self.win_start_var = tk.BooleanVar(value=os.path.exists(self._startup_link_path()))
            ttk.Checkbutton(bridge, text="Start SARA FM with Windows (it starts the modem by itself)",
                            variable=self.win_start_var,
                            command=self._toggle_start_with_windows).pack(anchor="w", padx=4, pady=(0, 3))

        # v0.9.75: SARA Chat over the network, like VARA Chat with VARA FM
        rc = ttk.LabelFrame(sw, text="SARA Chat over the network")
        rc.pack(fill="x", **pad)
        row = ttk.Frame(rc)
        row.pack(fill="x", padx=4, pady=3)
        self.chat_serve_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Let operators on other computers chat through this station's radio",
                        variable=self.chat_serve_var, command=self._save_settings).pack(side="left")
        ttk.Label(row, text="  port:").pack(side="left")
        self.chat_port_var = tk.StringVar(value=str(chat_remote.DEFAULT_PORT))
        ttk.Entry(row, textvariable=self.chat_port_var, width=7).pack(side="left", padx=4)
        row = ttk.Frame(rc)
        row.pack(fill="x", padx=4, pady=3)
        self.chat_use_remote_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Chat through a remote SARA FM station:", variable=self.chat_use_remote_var,
                        command=self._apply_remote_chat).pack(side="left")
        self.chat_remote_host_var = tk.StringVar(value="")
        ttk.Entry(row, textvariable=self.chat_remote_host_var, width=18).pack(side="left", padx=4)
        ttk.Label(row, text="port:").pack(side="left")
        self.chat_remote_port_var = tk.StringVar(value=str(chat_remote.DEFAULT_PORT))
        ttk.Entry(row, textvariable=self.chat_remote_port_var, width=7).pack(side="left", padx=4)
        ttk.Label(rc, text="Station: allowed from the addresses in KISS \"Allow from\" (private = Tailscale, AREDN, "
                           "LAN); starts with Start. Operator: no radio needed -- you chat under this window's "
                           "callsign through that station's radio.", foreground="#555", wraplength=640,
                  justify="left").pack(anchor="w", padx=4, pady=(0, 3))

        link = ttk.LabelFrame(sw, text="Link")
        link.pack(fill="x", **pad)
        row = ttk.Frame(link)
        row.pack(fill="x", padx=4, pady=3)
        ttk.Label(row, text="DCD mode:").pack(side="left")
        self.dcd_mode_var = tk.StringVar(value=self.DCD_LABELS["sara"])   # v0.9.32: field default
        ttk.Combobox(row, textvariable=self.dcd_mode_var, state="readonly", width=22,
                     values=[self.DCD_LABELS[m] for m in audio_io.DCD_MODES]).pack(side="left", padx=4)
        self.dcd_mode_var.trace_add("write", lambda *a: self._apply_dcd_mode())
        # v0.9.18: let Auto climb to the experimental 64QAM Wide
        self.allow64_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="Auto may use 64QAM (test)", variable=self.allow64_var,
                        command=self._apply_allow64).pack(side="left", padx=(16, 0))
        # v0.9.83: more slack for slow PCs that lose sound-card input
        row = ttk.Frame(link)
        row.pack(fill="x", padx=4, pady=(0, 3))
        self.slow_pc_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Slow PC mode", variable=self.slow_pc_var,
                        command=self._on_slow_pc_change).pack(side="left")
        ttk.Label(row, text="  larger audio buffer + lighter window (buffer takes effect at Start)",
                  foreground="#555").pack(side="left")
        row = ttk.Frame(link)
        row.pack(fill="x", padx=4, pady=(0, 3))
        self.no_coded_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="No C modes", variable=self.no_coded_var,
                        command=self._on_no_coded_change).pack(side="left")
        ttk.Label(row, text="  ask other stations not to send 16QAM / 64QAM Wide C here -- only if Slow PC "
                  "mode is on and 'sound card input lost' still appears", foreground="#555").pack(side="left")

        # v0.9.239: the far station sets our level (after Aether FM, KK4ODA)
        row = ttk.Frame(link)
        row.pack(fill="x", padx=4, pady=(0, 3))
        self.auto_level_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="Automatic TX level", variable=self.auto_level_var,
                        command=self._on_auto_level_change).pack(side="left")
        ttk.Label(row, text="  in every session the other station measures our level and we follow it, "
                  "for each station on its own (both need 0.9.239+)", foreground="#555").pack(side="left")
        row = ttk.Frame(link)
        row.pack(fill="x", padx=4, pady=(0, 3))
        self.scatter_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Scatter bit order", variable=self.scatter_var,
                        command=self._on_scatter_change).pack(side="left")
        ttk.Label(row, text="  experimental: spreads each carrier's bits across the codeword so one "
                  "damaged carrier cannot become a burst. Both stations must have it on.",
                  foreground="#555").pack(side="left")

        # v0.9.37: SARA FM's own digipeater
        digi = ttk.LabelFrame(sw, text="Digipeater")
        digi.pack(fill="x", **pad)
        row = ttk.Frame(digi)
        row.pack(fill="x", padx=4, pady=3)
        self.digi_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Repeat frames sent via this station", variable=self.digi_var,
                        command=self._on_digi_change).pack(side="left")
        ttk.Label(row, text="   Also answer to alias:").pack(side="left")
        self.digi_alias_var = tk.StringVar(value="")
        ttk.Entry(row, textvariable=self.digi_alias_var, width=14).pack(side="left", padx=4)
        ttk.Label(digi, text="Other stations connect \"<gateway> via <this callsign>\". Leave this off "
                             "if BPQ32 on this PC digipeats (DIGIFLAG=1) -- not both.",
                  foreground="#555").pack(anchor="w", padx=4, pady=(0, 3))
        # v0.9.71: see link_adapt.ViaMap
        self.gw_direct_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(digi, text="Gateway: show callers that come through a digipeater to BPQ32 as "
                                   "direct (SARA FM keeps the path)",
                        variable=self.gw_direct_var, command=self._save_settings).pack(anchor="w", padx=4, pady=(0, 3))
        # v0.9.221 (K6IRF): VARA FM users expect few settings -- the rest behind this box
        self.advanced_var = tk.BooleanVar(value=False)
        sw_bottom = ttk.Frame(sw)
        sw_bottom.pack(fill="x", **pad)
        ttk.Checkbutton(sw_bottom, text="Show advanced settings", variable=self.advanced_var,
                        command=self._on_advanced_change).pack(side="left")
        ttk.Button(sw_bottom, text="Close", command=lambda: self._close_dialog(sw)).pack(side="right")

        # ── Devices dialog ───────────────────────────────────────────
        dw = self.devices_win
        dev = ttk.LabelFrame(dw, text="Sound card and PTT")
        dev.pack(fill="x", **pad)
        ttk.Label(dev, text="Input device:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.in_dev_var = tk.StringVar()
        self.in_dev_combo = ttk.Combobox(dev, textvariable=self.in_dev_var, width=44, state="readonly")
        self.in_dev_combo.grid(row=0, column=1, columnspan=2, sticky="w")
        ttk.Label(dev, text="Output device:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self.out_dev_var = tk.StringVar()
        self.out_dev_combo = ttk.Combobox(dev, textvariable=self.out_dev_var, width=44, state="readonly")
        self.out_dev_combo.grid(row=1, column=1, columnspan=2, sticky="w")
        ttk.Label(dev, text="PTT:").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self.ptt_var = tk.StringVar(value=PTT_VOX)
        ptt_combo = ttk.Combobox(dev, textvariable=self.ptt_var, width=12, state="readonly",
                                 values=[PTT_VOX, PTT_CM108, PTT_RTS, PTT_DTR, PTT_PIGPIO,
                                         PTT_CIV, PTT_HAMLIB])
        ptt_combo.grid(row=2, column=1, sticky="w")
        ptt_combo.bind("<<ComboboxSelected>>", lambda e: self._on_ptt_method_change())
        ttk.Label(dev, text="RA-Board:").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self.ra_board_var = tk.StringVar()
        self.ra_board_combo = ttk.Combobox(dev, textvariable=self.ra_board_var, width=30, state="disabled")
        self.ra_board_combo.grid(row=3, column=1, sticky="w")
        self._ra_boards: list[tuple[str, object, str]] = []
        ttk.Button(dev, text="Detect", command=self._refresh_ra_boards).grid(row=3, column=2, sticky="w", padx=4)
        # GPIO pin varies by board -- GPIO3 (0x04) on the RA-Board / DX1PRD interface.
        ttk.Label(dev, text="GPIO pin:").grid(row=4, column=0, sticky="w", padx=4, pady=2)
        self.gpio_pin_var = tk.StringVar(value="GPIO3 (0x04)")
        self.gpio_pin_combo = ttk.Combobox(dev, textvariable=self.gpio_pin_var, width=20, state="disabled",
                                           values=["GPIO4 (0x08)", "GPIO3 (0x04)", "GPIO2 (0x02)", "GPIO1 (0x01)"])
        self.gpio_pin_combo.grid(row=4, column=1, sticky="w")
        ttk.Button(dev, text="Test PTT (2s)", command=self._test_ptt).grid(row=4, column=2, sticky="w", padx=4)
        # v0.9.93: the 10-second test tone (was TUNE 10s on the main window) lives
        # here now, beside Test PTT -- the other station watches its RX meter
        ttk.Button(dev, text="Test tone (10 s)", command=self._test_tone).grid(row=4, column=3, sticky="w",
                                                                              padx=4)
        # v0.9.81: the serial port for RTS / DTR keying (e.g. a Digirig: COM5 on
        # Windows, /dev/ttyUSB0 on Linux) -- it was never passed on before, so
        # RTS / DTR could not key anything -- and the Raspberry Pi GPIO pin.
        ttk.Label(dev, text="Serial port:").grid(row=5, column=0, sticky="w", padx=4, pady=2)
        self.serial_port_var = tk.StringVar(value="")
        self.serial_port_combo = ttk.Combobox(dev, textvariable=self.serial_port_var, width=20,
                                              postcommand=self._refresh_serial_ports)
        self.serial_port_combo.grid(row=5, column=1, sticky="w")
        ttk.Label(dev, text="for RTS / DTR", foreground="#555").grid(row=5, column=2, sticky="w", padx=4)
        ttk.Label(dev, text="Pi GPIO pin:").grid(row=6, column=0, sticky="w", padx=4, pady=2)
        self.pi_gpio_var = tk.StringVar(value=str(PI_GPIO_DEFAULT_PIN))
        ttk.Entry(dev, textvariable=self.pi_gpio_var, width=6).grid(row=6, column=1, sticky="w")
        ttk.Label(dev, text="BCM number, for PTT = Pi GPIO", foreground="#555").grid(
            row=6, column=2, sticky="w", padx=4)
        # v0.9.189: CAT keying through rigctld, for the radios that have no
        # RTS/DTR line to key. The IC-7100 is the case that prompted this
        # (DU2UXH): its USB port presents RTS and DTR but the radio does not
        # use them -- the USB SEND menu item that makes an IC-7300 watch them
        # does not exist on the 7100 -- so PTT there has to be a CAT command.
        # The same is true of the IC-9700, the IC-705 and others.
        #
        # The controller has spoken rigctld since it was written: it sends
        # "T 1" and "T 0" over TCP. It was simply never offered in the list,
        # so the capability sat unreachable.
        # v0.9.190: CI-V keying needs the same serial port field above, plus
        # which radio is on it and how fast. Icom's default addresses are in
        # the list; a radio whose address has been changed in its menu, or one
        # not listed, takes a bare hex address instead.
        ttk.Label(dev, text="CI-V radio:").grid(row=7, column=0, sticky="w", padx=4, pady=2)
        self.civ_addr_var = tk.StringVar(value="IC-7100 (88)")
        ttk.Combobox(dev, textvariable=self.civ_addr_var, width=18,
                     values=ptt_mod.civ_labels()).grid(row=7, column=1, sticky="w")
        self.civ_baud_var = tk.StringVar(value="19200")
        ttk.Combobox(dev, textvariable=self.civ_baud_var, width=8,
                     values=["4800", "9600", "19200", "38400", "115200"]).grid(
                         row=7, column=2, sticky="w", padx=4)
        ttk.Label(dev, text="and the serial port above, for PTT = CI-V",
                  foreground="#555").grid(row=7, column=3, sticky="w", padx=4)
        ttk.Label(dev, text="Hamlib (rigctld):").grid(row=8, column=0, sticky="w", padx=4, pady=2)
        self.hamlib_host_var = tk.StringVar(value="127.0.0.1")
        ttk.Entry(dev, textvariable=self.hamlib_host_var, width=14).grid(row=8, column=1, sticky="w")
        self.hamlib_port_var = tk.StringVar(value="4532")
        ttk.Entry(dev, textvariable=self.hamlib_port_var, width=6).grid(row=8, column=2, sticky="w", padx=4)
        ttk.Label(dev, text="host and port, for PTT = HAMLIB", foreground="#555").grid(
            row=8, column=3, sticky="w", padx=4)

        # v0.9.194: VARA FM through VerityRF, as a second mode -- one radio,
        # one sound card, one modem at a time (see vara_mode)
        mm = ttk.LabelFrame(dw, text="Modem")
        mm.pack(fill="x", **pad)
        ttk.Label(mm, text="Mode:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.modem_mode_var = tk.StringVar(value=vara_mode.DEFAULT_MODE)          # v0.9.202
        mm_combo = ttk.Combobox(mm, textvariable=self.modem_mode_var, width=28, state="readonly",
                                values=list(vara_mode.MODES))
        mm_combo.grid(row=0, column=1, sticky="w")
        mm_combo.bind("<<ComboboxSelected>>", lambda e: self._on_modem_mode_change())
        ttk.Label(mm, text="VerityRF engine:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self.verityrf_path_var = tk.StringVar(value="")
        ttk.Entry(mm, textvariable=self.verityrf_path_var, width=46).grid(row=1, column=1, columnspan=2,
                                                                           sticky="w")
        ttk.Button(mm, text="Check VerityRF", command=self._check_verityrf).grid(row=1, column=3, sticky="w",
                                                                                 padx=4)
        # v0.9.195: the VARA port, and SARA FM's sound card and PTT handed to VerityRF
        ttk.Label(mm, text="VARA port:").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self.vara_port_var = tk.StringVar(value=str(vara_mode.DEFAULT_VARA_PORT))
        ttk.Entry(mm, textvariable=self.vara_port_var, width=7).grid(row=2, column=1, sticky="w")
        ttk.Label(mm, text="Winlink Express / Pat / BPQ32 connect here (data port: the next one). Not the "
                           "KISS port.", foreground="#555").grid(row=2, column=2, columnspan=2, sticky="w", padx=4)
        # v0.9.208: VerityRF's transmit drive, on VARA FM's scale (its own default, -5 dB, overdrove K6IRF)
        ttk.Label(mm, text="VARA drive level:").grid(row=7, column=0, sticky="w", padx=4, pady=2)
        self.vara_drive_var = tk.StringVar(value=str(vara_mode.DEFAULT_VARA_DRIVE))
        ttk.Spinbox(mm, from_=-30, to=0, increment=1, textvariable=self.vara_drive_var, width=5).grid(
            row=7, column=1, sticky="w")
        ttk.Label(mm, text="dB, as in VARA FM (Settings > TX drive). For stations without their own: VARA Tune "
                           "saves the best level for each station it tunes to.", foreground="#555", wraplength=520,
                  justify="left").grid(row=7, column=2, columnspan=2, sticky="w", padx=4)
        self.vara_use_sara_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(mm, text="Use SARA FM's sound card and PTT for VerityRF (otherwise VerityRF's own "
                                 "settings)", variable=self.vara_use_sara_var).grid(
            row=3, column=0, columnspan=4, sticky="w", padx=4)
        self.vara_remote_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(mm, text="Allow Winlink programs on other computers to use the VARA port (no password "
                                 "on it: anyone who can reach this PC could key the radio)",
                        variable=self.vara_remote_var).grid(row=4, column=0, columnspan=4, sticky="w", padx=4)
        # v0.9.225: VerityRF only for a call (a program that stays on the VARA port: LinBPQ, BPQ32)
        self.vara_on_call_var = tk.BooleanVar(value=sys.platform.startswith("linux"))
        ttk.Checkbutton(mm, text="Auto: start VerityRF only when the VARA program makes a call (for LinBPQ / "
                                 "BPQ32, which stay connected; this station can't be called on VARA FM)",
                        variable=self.vara_on_call_var).grid(row=9, column=0, columnspan=4, sticky="w", padx=4)
        # v0.9.197: VerityRF's own settings file, for a gateway where BPQ32 starts it
        ttk.Button(mm, text="Set up VARA FM...", command=self._verityrf_setup).grid(
            row=6, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 4))
        # v0.9.216: volunteer station or PAREDN gateway (gateway_role)
        ttk.Label(mm, text="This station is:").grid(row=8, column=0, sticky="w", padx=4, pady=2)
        self.role_var = tk.StringVar(value=self.ROLE_LABELS[gateway_role.ROLE_VOLUNTEER])
        role_combo = ttk.Combobox(mm, textvariable=self.role_var, width=28, state="readonly",
                                  values=list(self.ROLE_LABELS.values()))
        role_combo.grid(row=8, column=1, sticky="w")
        role_combo.bind("<<ComboboxSelected>>", lambda e: App._set_role(
            self, {v: k for k, v in self.ROLE_LABELS.items()}.get(self.role_var.get(), gateway_role.ROLE_VOLUNTEER)))
        ttk.Label(mm, text="Always on: SARA and VARA FM both listen all the time; Winlink Express's Packet and "
                           "VARA FM sessions connect without restarting SARA FM. Gateway: BPQ32's VerityRF "
                           "answers VARA FM on the same radio.", foreground="#555", wraplength=420, justify="left").grid(
            row=8, column=2, columnspan=2, sticky="w", padx=4)
        # v0.9.235: which of the station's radios this copy runs (VHF and UHF gateways)
        ttk.Label(mm, text="Radio on this PC:").grid(row=10, column=0, sticky="w", padx=4, pady=2)
        self.radio_var = tk.StringVar(value=self.RADIO_LABELS[1])
        radio_combo = ttk.Combobox(mm, textvariable=self.radio_var, width=28, state="readonly",
                                   values=list(self.RADIO_LABELS.values()))
        radio_combo.grid(row=10, column=1, sticky="w")
        radio_combo.bind("<<ComboboxSelected>>", lambda e: App._set_radio(
            self, {v: k for k, v in self.RADIO_LABELS.items()}.get(self.radio_var.get(), 1)))
        ttk.Button(mm, text="Add a second radio on this PC...", command=self._make_second_radio).grid(
            row=10, column=2, sticky="w", padx=4)
        ttk.Label(mm, text="VerityRF engine blank: SARA FM looks next to itself, in a 'verityrf' folder there, on "
                           "the PATH and where VerityRF installs. In VARA mode SARA FM's own modem, Chat, "
                           "Terminal and Ping are off.", foreground="#555", wraplength=620,
                  justify="left").grid(row=5, column=0, columnspan=4, sticky="w", padx=4, pady=(0, 3))

        lv = ttk.LabelFrame(dw, text="Levels and timing")
        lv.pack(fill="x", **pad)
        # TX delay: fill tone before the burst so the radio has keyed up.
        ttk.Label(lv, text="TX delay (ms):").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.tx_delay_var = tk.StringVar(value=str(audio_io.DEFAULT_TX_LEAD_MS))
        tx_delay_entry = ttk.Entry(lv, textvariable=self.tx_delay_var, width=8)
        tx_delay_entry.grid(row=0, column=1, sticky="w")
        tx_delay_entry.bind("<FocusOut>", lambda e: self._apply_tx_delay())
        tx_delay_entry.bind("<Return>", lambda e: self._apply_tx_delay())
        ttk.Label(lv, text="600 for the DX1PRD interface; raise it if the radio clips the start").grid(
            row=0, column=2, sticky="w", padx=8)
        # Per-program audio levels (v0.6.5) -- for sharing a sound card with VARA FM.
        ttk.Label(lv, text="RX gain (dB):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self.rx_gain_db_var = tk.StringVar(value="0")
        ttk.Spinbox(lv, from_=-20, to=40, increment=1, width=6,
                    textvariable=self.rx_gain_db_var).grid(row=1, column=1, sticky="w")
        ttk.Label(lv, text=f"Auto-Tune sets this; frames should land near {tuning.TARGET_LEVEL_DBFS:.0f} dBFS "
                           f"(leave the Windows level set for VARA)").grid(row=1, column=2, sticky="w", padx=8)
        ttk.Label(lv, text="TX level (%):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self.tx_level_var = tk.StringVar(value=str(int(audio_io.DEFAULT_TX_LEVEL * 100)))
        ttk.Spinbox(lv, from_=5, to=100, increment=5, width=6,
                    textvariable=self.tx_level_var).grid(row=2, column=1, sticky="w")
        ttk.Label(lv, text="Auto-Tune (Tune TX) sets this from the other station's report").grid(
            row=2, column=2, sticky="w", padx=8)
        self.rx_gain_db_var.trace_add("write", lambda *a: self._apply_levels())
        self.tx_level_var.trace_add("write", lambda *a: self._apply_levels())
        # v0.9.168: and say at once when the sliders have moved away from
        # what is saved -- the levels that are SAVED are the ones this
        # station answers callers with.
        self.rx_gain_db_var.trace_add("write", self._mark_levels_unsaved)
        self.tx_level_var.trace_add("write", self._mark_levels_unsaved)

        # RX level bar (v0.7.0) -- here for setting levels while watching it
        meter_frame = ttk.LabelFrame(dw, text="RX level now")
        meter_frame.pack(fill="x", **pad)
        self.meter = tk.Canvas(meter_frame, width=self.METER_W, height=16, bg="black", highlightthickness=0)
        self.meter.pack(side="left", padx=8, pady=4)
        lo = self._meter_x(tuning.TARGET_LEVEL_DBFS - tuning.TARGET_WINDOW_DB)
        hi = self._meter_x(tuning.TARGET_LEVEL_DBFS + tuning.TARGET_WINDOW_DB)
        self.meter.create_rectangle(lo, 0, hi, 16, fill="#123d12", outline="")
        self.meter.create_rectangle(self._meter_x(-3), 0, self.METER_W, 16, fill="#4a1010", outline="")
        self.meter_bar = self.meter.create_rectangle(0, 4, 0, 12, fill="green", outline="")
        self.rx_meter_var = tk.StringVar(value="")
        ttk.Label(meter_frame, textvariable=self.rx_meter_var, width=42).pack(side="left")
        dbtn = ttk.Frame(dw)
        dbtn.pack(fill="x", **pad)
        ttk.Button(dbtn, text="Close", command=lambda: self._close_dialog(dw)).pack(side="right")
        # v0.9.93: moved here from the Settings menu -- e.g. after replugging the RA-Board
        ttk.Button(dbtn, text="Restart SARA FM",
                   command=lambda: self._restart(why="Restart from Settings > Devices")).pack(side="right", padx=6)
        ttk.Checkbutton(dbtn, text="Show advanced settings", variable=self.advanced_var,
                        command=self._on_advanced_change).pack(side="left")
        # v0.9.221: what the simple view shows -- the rest waits for "Show advanced settings"
        self._simple_layout = []
        for box, keep in ((sw, (top, bridge, sw_bottom)), (bridge, (kiss_row,)), (dw, (dev, dbtn))):
            self._simple_layout.append(
                (box, [(w, {k: v for k, v in w.pack_info().items() if k != "in"}, w in keep)
                       for w in box.pack_slaves()]))
        App._apply_advanced(self)

        # ── Main window ──────────────────────────────────────────────
        # v0.9.34: two views, like VARA FM. "Gauges only" is a short strip
        # (meters, lamps, status bar) that sits above or below VARA FM's own
        # window; "Full" adds the target row, buttons, Auto-Tune bar and log.
        self._full_only = []            # (widget, pack options), in screen order
        head = ttk.Frame(self)
        # v0.9.32: Target is a list of stations (callsign + location).
        # v0.9.95: picked, located, saved and removed in the Ping window (Ping on
        # the menu bar or PING here), so it works from the Gauges-only view too;
        # the combobox below is the list behind it and is not shown here.
        self.target_var = tk.StringVar(value="*")
        self.targets: list = [[c, "", None] for c in self.DEFAULT_TARGETS]
        self.target_combo = ttk.Combobox(head, textvariable=self.target_var, width=14)
        self.target_combo.bind("<<ComboboxSelected>>", lambda e: self._on_target_selected())
        self.target_var.trace_add("write", lambda *a: self._show_target_location())
        self.target_loc_var = tk.StringVar(value="")
        ttk.Label(head, text="Modulation:").grid(row=0, column=6, sticky="w", padx=(0, 0))
        self.modulation_var = tk.StringVar(value="Auto")      # v0.9.32: default Auto
        ttk.Combobox(head, textvariable=self.modulation_var, width=12, state="readonly",
                     values=["Auto", "BPSK", "QPSK", "QPSK Wide", "16QAM Wide C", "16QAM Wide",
                             "64QAM Wide C", "64QAM Wide"]).grid(row=0, column=7, sticky="w", padx=4)
        self.modulation_var.trace_add("write", lambda *a: setattr(self, "_mod_choice", self.modulation_var.get()))
        # v0.9.35: this station's saved audio levels (Auto-Tune saves them)
        self.target_prof_var = tk.StringVar(value="")
        self._refresh_target_list()
        self._full_only.append((head, dict(fill="x", **pad)))

        # gauge row (both views)
        self.gauge_row = ttk.Frame(self)
        self.gauge_row.pack(fill="x", padx=6, pady=(4, 2))
        # v0.9.202: the gauge title (SARA Setup) goes in the window's title bar, next
        # to the version, instead of a line of its own above the gauges
        self.gauge_title_var.trace_add("write", lambda *a: self._apply_gauge_title())
        self.lamps_frame = lamps = ttk.Frame(self.gauge_row)
        App._make_gauges(self, "flex")
        lamps.pack(side="left", fill="y", padx=(8, 0))
        # v0.9.202: lamps two by two -- the Flex-style gauges are half as tall
        self.tx_lamp = gauges.Lamp(lamps, "TX", "#e03131")
        self.tx_lamp.grid(row=0, column=0, sticky="w", pady=2)
        self.rx_lamp = gauges.Lamp(lamps, "RX", "#2f9e44")
        self.rx_lamp.grid(row=0, column=1, sticky="w", pady=2)
        dcd_l = gauges.Lamp(lamps, "DCD", "#3c3")
        dcd_l.grid(row=1, column=0, sticky="w", pady=2)
        # DCD (v0.7.7): the existing code colours self._dcd_dot on self.dcd_lamp
        self.dcd_lamp, self._dcd_dot = dcd_l, dcd_l._dot
        self.tcp_lamp = gauges.Lamp(lamps, "TCP", "#3c3")      # a KISS client is connected
        self.tcp_lamp.grid(row=1, column=1, sticky="w", pady=2)
        # v0.9.202: "TX anyway" is no longer shown under the lamps (K6IRF: clutter);
        # the button still exists for the code that enables it, and the web page has it
        self.dcd_override_btn = ttk.Button(lamps, text="TX anyway", width=10, command=self._dcd_override,
                                           state="disabled")

        info = ttk.Frame(self)
        self.signal_var = tk.StringVar(value="Last frame: (none yet)")
        ttk.Label(info, textvariable=self.signal_var).pack(side="left")
        self.clip_var = tk.StringVar(value="")
        ttk.Label(info, textvariable=self.clip_var, foreground="red").pack(side="left", padx=8)
        self._full_only.append((info, dict(fill="x", padx=8, pady=(0, 2))))
        self.snr_big_var = tk.StringVar(value="")     # (v0.9.33 big S/N -- now the S/N gauge)

        speed = ttk.Frame(self)
        self.speed_var = tk.StringVar(value="Speed: (starts when a KISS client connects)")
        ttk.Label(speed, textvariable=self.speed_var, font=("TkDefaultFont", 10, "bold")).pack(side="left")
        self._full_only.append((speed, dict(fill="x", **pad)))

        ctrl = ttk.Frame(self)
        # v0.9.89: no Start button -- SARA FM starts by itself when it opens,
        # like VARA FM, and restarts by itself after a sound card / PTT / KISS
        # port change (Settings > Restart SARA FM does it by hand). The button
        # object stays (not shown) for code that updates its label.
        self.connect_btn = ttk.Button(ctrl, text="Start", command=self._toggle_connect)
        # v0.9.96: no button row on the main window -- Ping and Chat are on the
        # menu bar. The buttons stay (not shown) for code that updates them.
        self.ping_btn = ttk.Button(ctrl, text="PING", command=self._send_ping, state="disabled")
        # v0.9.78: ONE Tune button (RX gain, then TX level) ending in one
        # verdict, like VARA FM's drive calibration. "Tune TX level only" is
        # in the Settings menu.
        # v0.9.93: Tune / TUNE 10s left the main window -- PING opens the Ping
        # window, which has Auto-Tune, the station picker and level sliders
        self.autotune_btn = ttk.Button(ctrl, text="Tune", command=self._start_autotune, state="disabled")
        # v0.9.14: find the loudest TX level the other station still receives clean
        self.txtune_btn = ttk.Button(ctrl, text="Tune TX", command=self._start_txtune, state="disabled")
        self.tune_btn = ttk.Button(ctrl, text="TUNE 10s", command=self._start_tune, state="disabled")
        self.chat_btn = ttk.Button(ctrl, text="Chat", command=self.open_chat)     # v0.9.38

        # v0.9.32: Auto-Tune / Tune TX status in large type
        self.tune_status_var = tk.StringVar(value="")
        try:
            import tkinter.font as tkfont
            big = tkfont.nametofont("TkDefaultFont").copy()
            big.configure(size=14, weight="bold")
        except Exception:
            big = ("Segoe UI", 14, "bold")
        self._tune_font = big
        self.tune_status_lbl = tk.Label(self, textvariable=self.tune_status_var, anchor="w",
                                        font=big, padx=10, pady=6, justify="left", wraplength=880,
                                        bg=self.TUNE_COLORS["idle"][0], fg=self.TUNE_COLORS["idle"][1])
        # v0.9.96: the big Tune banner is no longer shown -- the Ping window and
        # the log carry Auto-Tune's result; the status bar shows it while it runs
        self._set_tune_status("idle", "")

        self.verbose_rx_var = tk.BooleanVar(value=False)     # Log menu
        self.log_box = scrolledtext.ScrolledText(self, height=12, state="disabled", font=("Consolas", 9))
        self._full_only.append((self.log_box, dict(fill="both", expand=True, **pad)))

        # status bar (both views), like VARA FM's bottom line
        sb = tk.Frame(self, bd=1, relief="sunken")
        sb.pack(side="bottom", fill="x", before=self.gauge_row)   # packed first: always visible
        self.status_bar = sb
        self.status_var = tk.StringVar(value="Not started")
        tk.Label(sb, textvariable=self.status_var, anchor="w", width=18).pack(side="left", padx=(6, 0))
        ttk.Separator(sb, orient="vertical").pack(side="left", fill="y", padx=4)
        self.dcd_text_var = tk.StringVar(value="(audio not started)")
        tk.Label(sb, textvariable=self.dcd_text_var, anchor="w", width=24).pack(side="left")
        ttk.Separator(sb, orient="vertical").pack(side="left", fill="y", padx=4)
        self.sb_tune_var = tk.StringVar(value="")
        tk.Label(sb, textvariable=self.sb_tune_var, anchor="w", width=1).pack(side="left", fill="x", expand=True)
        self.sb_mode_var = tk.StringVar(value="")
        tk.Label(sb, textvariable=self.sb_mode_var, anchor="e").pack(side="right", padx=6)
        # v0.9.96: "A new SARA FM version is available" (shown only when one is)
        self.update_var = tk.StringVar(value="")
        self.update_lbl = tk.Label(sb, textvariable=self.update_var, anchor="e", fg="#0b57d0",
                                   cursor="hand2", font=("TkDefaultFont", 9, "bold underline"))
        self.update_lbl.bind("<Button-1>", lambda e: self._open_update_page())
        # v0.9.44: CPU meter (like VARA FM's), in both views
        ttk.Separator(sb, orient="vertical").pack(side="right", fill="y", padx=4)
        self.cpu_bar = gauges.CpuBar(sb)
        self.cpu_bar.pack(side="right")
        self._view = "full"
        self._apply_view("full", resize=False)

    # ── menus and dialogs (v0.9.33) ──────────────────────────────────
    def _build_menu(self):
        # v0.9.93: laid out like VARA FM for the volunteers --
        # Settings  View  Ping  Log  Chat  Terminal  Help
        mb = tk.Menu(self)
        self._menubar = mb
        st = tk.Menu(mb, tearoff=0)
        st.add_command(label="SARA Setup...", command=lambda: self._show_dialog(self.setup_win))
        st.add_command(label="Devices...", command=lambda: self._show_dialog(self.devices_win))
        mb.add_cascade(label="Settings", menu=st)
        vw = tk.Menu(mb, tearoff=0)
        self.view_var = tk.StringVar(value="full")
        vw.add_radiobutton(label="Full (gauges, buttons and log)", value="full", variable=self.view_var,
                           command=lambda: self._apply_view("full"))
        vw.add_radiobutton(label="Gauges only", value="gauges",
                           variable=self.view_var, command=lambda: self._apply_view("gauges"))
        vw.add_separator()                                       # v0.9.202
        self.gauge_style_var = tk.StringVar(value="flex")
        vw.add_radiobutton(label="Gauges: Flex-style bars", value="flex", variable=self.gauge_style_var,
                           command=lambda: App._set_gauge_style(self, "flex"))
        vw.add_radiobutton(label="Gauges: classic needles", value="classic", variable=self.gauge_style_var,
                           command=lambda: App._set_gauge_style(self, "classic"))
        mb.add_cascade(label="View", menu=vw)
        mb.add_command(label="Ping", command=self._open_ping_window)
        lg = tk.Menu(mb, tearoff=0)
        lg.add_command(label="Save Report (one file for a test run)", command=self._save_report)
        lg.add_command(label="Save Logs (zip of everything)", command=self._save_logs)
        lg.add_command(label="Open log folder", command=self._open_log_folder)
        lg.add_command(label="Record received audio (60 s)", command=self._start_rx_recording)   # v0.9.47
        lg.add_command(label="Record received audio (4 min -- a whole connection)",
                       command=self._start_rx_recording_long)                                    # v0.9.179
        lg.add_separator()
        lg.add_checkbutton(label="Verbose RX diagnostics", command=self._toggle_verbose_menu,
                           variable=tk.BooleanVar(value=False))
        lg.add_command(label="Clear window", command=self._clear_log_window)
        mb.add_cascade(label="Log", menu=lg)
        self._log_menu = lg
        mb.add_command(label="Chat", command=self.open_chat)            # CQ / Check in are in the window
        self._chat_menu_index = mb.index("end")
        mb.add_command(label="Terminal", command=self.open_terminal)
        mb.add_command(label="APRS", command=self.open_aprs)               # v0.9.248
        mb.add_command(label="Packet", command=self.open_packet)           # v0.9.255
        hp = tk.Menu(mb, tearoff=0)
        hp.add_command(label="Quick Start (gateway)", command=lambda: self._open_doc("QUICKSTART_GATEWAY.txt"))
        hp.add_command(label="README", command=lambda: self._open_doc("README.md"))
        hp.add_command(label="Version history", command=lambda: self._open_doc("HISTORY.md"))
        hp.add_separator()
        hp.add_command(label="Check for a new version", command=lambda: self._check_update(manual=True))
        hp.add_command(label="About SARA FM", command=self._about)
        mb.add_cascade(label="Help", menu=hp)
        self.config(menu=mb)

    def _apply_gauge_title(self):
        """v0.9.202: the gauge title (SARA Setup) shows in the title bar next
        to the version -- in both views -- rather than as a line of its own
        above the gauges, which made the window taller."""
        t = self.gauge_title_var.get().strip() if hasattr(self, "gauge_title_var") else ""
        try:
            self.title(f"SARA FM  ({ofdm.VERSION})" + (f"  \u2014  {t}" if t else ""))
        except Exception:
            pass

    def _apply_role(self, st: dict, here: str = None):
        """v0.9.216: the station's role from its settings, or -- first start
        after SARA-FM-Setup -- the installer's answer (gateway_role)."""
        here = here or app_dir()
        role = st.get("station_role")
        if role in gateway_role.ROLES:
            self.station_role = role
            self.radio_lock_name = str(st.get("radio_lock") or "")
            self.watch_verityrf = bool(st.get("watch_verityrf", False))
            App._show_role(self)
            return None
        role, preset = gateway_role.role_to_apply(st, here)
        self.station_role = role or gateway_role.ROLE_VOLUNTEER
        self.radio_lock_name = App._radio_lock_for(self, (preset or {}).get("radio_lock", ""))
        self.watch_verityrf = bool((preset or {}).get("watch_verityrf", False))
        App._show_role(self)
        if role is None:
            return None
        if "modem_mode" in preset and hasattr(self, "modem_mode_var"):
            self.modem_mode_var.set(preset["modem_mode"])
        if role == gateway_role.ROLE_GATEWAY and getattr(self, "gateway_var", None) is not None:
            self.gateway_var.set(True)          # one set of levels for every caller (v0.9.78)
        if role == gateway_role.ROLE_GATEWAY:
            self.after(400, lambda: self._log(
                "PAREDN gateway: SARA FM answers SARA FM callers (Modem: SARA); BPQ32's VerityRF answers "
                "VARA FM callers on the same radio. The two take turns keying it (radio lock "
                f"{self.radio_lock_name}), and VerityRF's sessions show here."))
        if role == gateway_role.ROLE_ALWAYS_ON:
            self.after(400, lambda: App._always_on_hello(self))
        try:
            self.after(1000, self._save_settings)
        except Exception:
            pass
        return role

    # ── v0.9.235: a station with two radios (VHF and UHF) ───────────────
    def _radio_lock_for(self, name) -> str:
        """The gateway's radio lock, one per radio: PAREDN-RADIO, PAREDN-RADIO-2."""
        name = str(name or "")
        if name == gateway_role.RADIO_LOCK_NAME:
            return gateway_role.lock_name(getattr(self, "radio_number", 1))
        return name

    def _apply_radio(self, st: dict, here: str = None):
        """Which of the station's radios this copy runs: its settings, else the
        folder's station-radio.txt (written when the second copy was made). A
        copy new to radio 2 moves its VARA port (8400) and, if it still has the
        first copy's default, its KISS port, so the two copies share nothing."""
        n = st.get("radio_number")
        known = n in gateway_role.RADIOS
        if not known:
            n = gateway_role.read_install_radio(here or app_dir())
        self.radio_number = n
        if known or n <= 1:
            return
        vp = getattr(self, "vara_port_var", None)
        if vp is not None and str(vp.get()).strip() in ("", str(vara_mode.DEFAULT_VARA_PORT)):
            vp.set(str(gateway_role.vara_port_for(n)))
        kp = getattr(self, "kiss_port_var", None)
        if kp is not None and str(kp.get()).strip() in ("", str(bpq_bridge.DEFAULT_PORT)):
            kp.set(str(bpq_bridge.DEFAULT_PORT + n - 1))
        try:
            self.after(500, lambda: self._log(
                f"This copy of SARA FM runs the station's radio {n}: VARA port "
                f"{App._vara_port(self)}, KISS port {self.kiss_port_var.get()}"
                + (f", radio lock {gateway_role.lock_name(n)}" if getattr(self, "station_role", None)
                   == gateway_role.ROLE_GATEWAY else "") + ". Pick this radio's sound card and RA-Board "
                "in Settings > Devices."))
            self.after(1500, self._save_settings)
        except Exception:
            pass

    def _set_radio(self, n: int):
        """Settings > Devices > Modem > Radio on this PC."""
        if n not in gateway_role.RADIOS or n == getattr(self, "radio_number", 1):
            return
        old = getattr(self, "radio_number", 1)
        self.radio_number = n
        vp = getattr(self, "vara_port_var", None)
        if vp is not None and str(vp.get()).strip() == str(gateway_role.vara_port_for(old)):
            vp.set(str(gateway_role.vara_port_for(n)))
        if getattr(self, "radio_lock_name", "") == gateway_role.lock_name(old):
            self.radio_lock_name = gateway_role.lock_name(n)
        App._stop_gateway_watch(self)
        self._log(f"This copy now runs radio {n}: VARA port {App._vara_port(self)}"
                  + (f", radio lock {self.radio_lock_name}" if getattr(self, "radio_lock_name", "") else "")
                  + ". Check the KISS port (each radio's copy needs its own), then Stop and Start the modem.")
        self._save_settings()

    def _make_second_radio(self):
        """Settings > Devices > Modem > Add a second radio on this PC: a copy of
        this SARA FM in C:\\SARA-FM-2 for the station's other radio."""
        import second_radio
        if not getattr(sys, "frozen", False) or not sys.platform.startswith("win"):
            messagebox.showinfo("SARA FM", "A second radio's copy is made from the installed SARA FM on "
                                "Windows. Elsewhere, copy the SARA FM folder and put a file called "
                                f"{gateway_role.RADIO_FILE} in the copy holding the number 2.")
            return
        if getattr(self, "radio_number", 1) != 1:
            messagebox.showinfo("SARA FM", "This copy is already the second radio's.")
            return
        dest = gateway_role.SECOND_RADIO_DIR_WIN
        if not messagebox.askyesno(
                "Add a second radio",
                f"Make a copy of SARA FM in {dest} for this station's second radio (e.g. UHF)?\n\n"
                f"It gets its own settings: VARA port {gateway_role.vara_port_for(2)}, KISS port "
                f"{bpq_bridge.DEFAULT_PORT + 1} (change it to the one BPQ32 uses), its own sound card and "
                "RA-Board"
                + (f", radio lock {gateway_role.lock_name(2)}, and it starts with Windows"
                   if getattr(self, "station_role", None) == gateway_role.ROLE_GATEWAY else "")
                + ".\n\nSARA-FM-Setup updates both copies from then on."):
            return
        gw = getattr(self, "station_role", None) == gateway_role.ROLE_GATEWAY
        made, why = second_radio.make(app_dir(), dest, role=getattr(self, "station_role", None) or "volunteer",
                                      startup=gw)
        if why:
            self._log(f"Second radio: {why}")
            messagebox.showerror("SARA FM", why)
            return
        self._log(f"Second radio: SARA FM copied to {dest}" + (" (starts with Windows)" if gw else "")
                  + ". Starting it -- pick the second radio's sound card and RA-Board there"
                  + (", then Set up VARA FM for its own VerityRF." if gw else "."))
        try:
            second_radio.launch(made)
        except OSError as e:
            self._log(f"Second radio: could not start {made}: {e}")

    def _show_role(self):
        rd = getattr(self, "radio_var", None)                       # v0.9.235
        if rd is not None:
            rd.set(self.RADIO_LABELS.get(getattr(self, "radio_number", 1), self.RADIO_LABELS[1]))
        rv = getattr(self, "role_var", None)
        if rv is not None:
            rv.set(self.ROLE_LABELS.get(getattr(self, "station_role", None) or gateway_role.ROLE_VOLUNTEER,
                                        self.ROLE_LABELS[gateway_role.ROLE_VOLUNTEER]))

    def _set_role(self, role: str):
        """v0.9.216: Settings > Devices > Modem > This station is."""
        if role not in gateway_role.ROLES or role == getattr(self, "station_role", None):
            return
        if role == gateway_role.ROLE_ALWAYS_ON:                  # v0.9.243
            why = gateway_role.always_on_problem(getattr(getattr(self, "ptt_var", None), "get", lambda: "")())
            if why:
                self._log("Always on: " + why)
                try:
                    messagebox.showinfo("SARA FM", why)
                except Exception:
                    pass
                App._show_role(self)
                return
            mode = App._modem_mode(self) if hasattr(self, "modem_mode_var") else vara_mode.DEFAULT_MODE
            if vara_mode.is_auto(mode) or vara_mode.is_vara(mode):
                self.own_vrf_bw = vara_mode.bandwidth(mode)     # VARA FM narrow or wide, as Auto had it
        old = getattr(self, "station_role", None)
        self.station_role = role
        App._show_role(self)
        preset = gateway_role.preset_for(role)
        self.radio_lock_name = App._radio_lock_for(self, preset["radio_lock"])
        self.watch_verityrf = preset["watch_verityrf"]
        gv = getattr(self, "gateway_var", None)
        if gv is not None:
            gv.set(role == gateway_role.ROLE_GATEWAY)   # v0.9.217: one set of levels for every caller
        if old == gateway_role.ROLE_ALWAYS_ON:
            App._own_vrf_stop(self)
        # v0.9.218 (DW1IRF): back to a volunteer station -> Auto again, or Winlink Express's VARA FM
        # session finds nothing on port 8300 ("cannot open connection")
        if role == gateway_role.ROLE_VOLUNTEER and hasattr(self, "modem_mode_var") \
                and App._modem_mode(self) == vara_mode.MODE_SARA:
            self.modem_mode_var.set(vara_mode.MODE_AUTO_WIDE if getattr(self, "own_vrf_bw", "narrow") == "wide"
                                    else vara_mode.DEFAULT_MODE)
            try:
                self._on_modem_mode_change()
            except Exception:
                pass
        if gateway_role.shares_radio(role) and hasattr(self, "modem_mode_var") \
                and App._modem_mode(self) != vara_mode.MODE_SARA:
            self.modem_mode_var.set(vara_mode.MODE_SARA)
            try:
                self._on_modem_mode_change()
            except Exception:
                pass
        if role == gateway_role.ROLE_ALWAYS_ON:
            App._always_on_hello(self)
            self._log("Restart the modem (Stop, Start) for the radio lock to take effect; VerityRF then starts "
                      "beside SARA's modem by itself.")
        else:
            self._log(f"This station: {'PAREDN gateway' if role == gateway_role.ROLE_GATEWAY else 'volunteer station'}"
                      + (f" (radio lock {self.radio_lock_name}, watching BPQ32's VerityRF). Restart the modem "
                         f"(Stop, Start) for the radio lock to take effect." if self.radio_lock_name else "."))
        if not self.watch_verityrf:
            App._stop_gateway_watch(self)
        self._save_settings()

    def _always_on_hello(self):
        port = App._vara_port(self)
        self._log(f"Always on: SARA FM keeps both modems listening on this radio -- SARA on KISS port "
                  f"{self.kiss_port_var.get() if hasattr(self, 'kiss_port_var') else ''}, and its own VerityRF "
                  f"(VARA FM {getattr(self, 'own_vrf_bw', 'narrow')}) on VARA port {port}. They take turns keying "
                  f"it (radio lock {self.radio_lock_name}). In Winlink Express, open Packet or VARA FM sessions "
                  f"as you like with SARA FM left running; turn off the sessions' auto-launch (SARA FM is already "
                  f"running), and VARA FM's own TNC address stays 127.0.0.1 port {port}.")

    # ── v0.9.243: an always-on volunteer station's own VerityRF ──────
    def _is_always_on(self) -> bool:
        return getattr(self, "station_role", None) == gateway_role.ROLE_ALWAYS_ON

    def _own_vrf_make(self):
        """Start the always-on VerityRF (gateway_role.Keeper calls this) -> the engine."""
        exe = self._verityrf_exe()
        if exe is None:
            raise RuntimeError("its engine (verityrf.exe) is not in SARA FM's verityrf folder")
        why = gateway_role.always_on_problem(getattr(getattr(self, "ptt_var", None), "get", lambda: "")())
        if why:
            raise RuntimeError(why)
        ok_lock = getattr(self, "_gw_lock_ok", {})
        if exe not in ok_lock:
            import verityrf_setup
            ok_lock[exe] = verityrf_setup.knows_radio_lock(verityrf_setup.print_config(exe))
            self._gw_lock_ok = ok_lock
        if not ok_lock[exe]:
            raise RuntimeError(f"{exe} has no radio lock (PAREDN's 0.1.28-paredn.2 or later has it), so it "
                               f"could transmit over SARA FM")
        self._vara_inner = None
        extra, env, problems = App._vara_sara_args(self, exe)
        if problems:
            raise RuntimeError("SARA FM's settings can't be handed to it: " + " ".join(problems))
        port = App._vara_port(self)
        extra = gateway_role.always_on_args(extra, port, gateway_role.status_port(port))
        env = dict(env, VERITYRF_PTT_RADIO_LOCK=self.radio_lock_name or gateway_role.RADIO_LOCK_NAME)
        bw = getattr(self, "own_vrf_bw", "narrow")
        mode = vara_mode.MODE_VARA_WIDE if bw == "wide" else vara_mode.MODE_VARA_NARROW
        v = vara_mode.VerityEngine(exe, mode, extra_args=extra, env=env)
        v.start()
        self._log(f"VARA FM: VerityRF running on VARA port {port} (VARA FM {bw}), beside SARA's modem: "
                  f"{vara_mode.command_text(v.cmd)}")
        return v

    def _own_vrf_poll(self):
        """About once a second: keep the always-on VerityRF running while SARA's modem runs."""
        k = getattr(self, "_own_vrf", None)
        if not App._is_always_on(self) or self.engine is None:
            if k is not None and k.engine is not None:
                App._own_vrf_stop(self)
            return
        if k is None:
            k = self._own_vrf = gateway_role.Keeper(lambda: App._own_vrf_make(self))
        idle = (not getattr(self.engine, "_ptt_keyed", False)
                and getattr(self, "_gw_ping_engine", None) is None
                and getattr(self, "_vping", None) is None)
        for ln in k.poll(idle):
            self._log(ln)
        if k.engine is not None:
            App._drain_vara(self, k.engine)

    def _own_vrf_stop(self):
        k = getattr(self, "_own_vrf", None)
        if k is None or k.engine is None:
            return
        e = k.engine
        how = k.stop()
        try:
            App._drain_vara(self, e)
        except Exception:
            pass
        self._log(f"VARA FM: VerityRF stopped ({how or 'done'}).")

    # ── v0.9.246: the RA-Board's mixer levels on the Pi (pi_mixer.py) ──
    def _mixer(self):
        m = getattr(self, "_mixer_obj", None)
        if m is None:
            m = self._mixer_obj = pi_mixer.Mixer(app_dir())
        return m

    def _mixer_card(self):
        try:
            return pi_mixer.card_of(self.in_dev_var.get())
        except Exception:
            return None

    def _mixer_tick(self, at_start: bool = False, again: bool = True):
        try:
            card = App._mixer_card(self)
            if card is not None:
                res = App._mixer(self).check(card, at_start)
                App._mixer_note(self, res)
        except Exception as e:
            self._log(f"RA-Board levels: could not check them ({e})")
        if again:
            self.after(int(pi_mixer.CHECK_S * 1000), lambda: App._mixer_tick(self, False))

    def _mixer_note(self, res: dict):
        """Keep the latest result for the page; log only when it changes."""
        self._mixer_state = res
        key = (res.get("state"), pi_mixer.describe(res.get("live") or {}))
        if res.get("text") and key != getattr(self, "_mixer_said", None):
            self._log(res["text"] + ("" if res["state"] in ("ok", "restored") else
                                     "  (Setup page: 'Put the levels back' or 'Keep these levels'.)"))
        self._mixer_said = key

    def _mixer_put_back(self):
        card = App._mixer_card(self)
        if card is None:
            self._log("RA-Board levels: no sound card picked in Setup.")
            return
        ok, txt = App._mixer(self).put_back(card)
        self._log(f"RA-Board levels put back: {txt}." if ok else f"RA-Board levels: {txt}.")
        App._mixer_tick(self, False, again=False)

    def _mixer_keep(self):
        card = App._mixer_card(self)
        if card is None:
            self._log("RA-Board levels: no sound card picked in Setup.")
            return
        ok, txt = App._mixer(self).keep(card)
        self._log(f"RA-Board levels kept as this station's own: {txt}." if ok else f"RA-Board levels: {txt}.")
        App._mixer_tick(self, False, again=False)

    def _poll_gateway(self):
        """v0.9.216: on a gateway, BPQ32's VerityRF: its sessions in the log,
        and its lamps and gauges while it is linked or transmitting."""
        if not getattr(self, "watch_verityrf", False) or getattr(self, "vara", None) is not None:
            App._stop_gateway_watch(self)
            return
        App._own_vrf_poll(self)                                   # v0.9.243
        w = getattr(self, "_gw_watch", None)
        aon = App._is_always_on(self)
        if w is None:
            if not aon and not getattr(self, "_gw_drive_checked", False):     # v0.9.237: once a run
                self._gw_drive_checked = True
                try:
                    msg = gateway_role.drive_warning(radio=getattr(self, "radio_number", 1))
                except Exception:
                    msg = None
                if msg:
                    self._log(msg)
            w = self._gw_watch = gateway_role.GatewayWatch(           # v0.9.235: this radio's VerityRF
                port=gateway_role.status_port(App._vara_port(self)),
                role=getattr(self, "station_role", None) or gateway_role.ROLE_GATEWAY).start()
        lines, st = w.poll()
        for ln in ([] if aon else lines):           # v0.9.243: SARA FM's own VerityRF logs its sessions itself
            self._log(ln)
        if gateway_role.GatewayWatch.busy(st):
            App._vara_live(self, w)
            self._gw_showing = True
        elif getattr(self, "_gw_showing", False):
            self._gw_showing = False
            App._speed_reset(self)

    def _stop_gateway_watch(self):
        w, self._gw_watch = getattr(self, "_gw_watch", None), None
        if w is not None:
            w.stop()

    def _auto_once(self, st: dict, here: str = None):
        """v0.9.203 (K6IRF): settings brought into an installed SARA FM still
        said Modem: SARA (the only choice before 0.9.199), so Auto never came
        up. An installed copy -- the volunteers' SARA FM -- switches a saved
        SARA to Auto narrow, once. Gateways run from the zip, keep their
        setting, and keep VARA FM's port 8300 free."""
        here = here or app_dir()
        if st.get("auto_once_done") or not is_installed_copy(here):
            return False
        if gateway_role.shares_radio(getattr(self, "station_role", None)):     # v0.9.216, v0.9.243
            return False
        self._auto_once_done = True
        if st.get("modem_mode") not in (None, vara_mode.MODE_SARA):
            return False
        self.modem_mode_var.set(vara_mode.DEFAULT_MODE)
        self.after(400, lambda: self._log(
            f"Modem set to {vara_mode.DEFAULT_MODE} (once, for this installed SARA FM): Winlink Express's Packet "
            f"and VARA FM sessions both work with it. Settings > Devices > Modem to change it."))
        try:
            self.after(1000, self._save_settings)
        except Exception:
            pass
        return True

    def _make_gauges(self, style: str):
        """v0.9.202: the three meters, Flex-style bars or the classic needles
        (View > Gauge style). Rebuilt in place; the lamps stay."""
        G = gauges.GAUGE_STYLES.get(style, gauges.FlexMeter)
        for name in ("gauge", "snr_gauge", "speed_gauge"):
            old = getattr(self, name, None)
            if old is not None:
                try:
                    old.destroy()
                except Exception:
                    pass
        flex = G is gauges.FlexMeter
        size = dict(width=240, height=76) if flex else dict(width=210, height=140)
        lamps = getattr(self, "lamps_frame", None)
        place = dict(side="left", padx=(0, 4))
        if lamps is not None and lamps.winfo_manager():
            place["before"] = lamps
        self.gauge = G(self.gauge_row, target_db=tuning.TARGET_LEVEL_DBFS,
                       target_window_db=tuning.TARGET_WINDOW_DB, title="RX LEVEL", unit="dBFS",
                       caption="Last frame: ---", **size)
        self.gauge.pack(**place)
        self.snr_gauge = G(self.gauge_row, lo_db=0, hi_db=40, title="S/N",
                           unit="dB", majors=(0, 10, 20, 30, 40),
                           zones=[(0, 8, G.RED), (8, 12, G.AMBER), (12, 40, G.GREEN)],
                           caption="S/N ---", **size)
        self.snr_gauge.pack(**dict(place, padx=4))
        hi, majors = vara_mode.SPEED_SCALES[0]
        self.speed_gauge = G(self.gauge_row, lo_db=0, hi_db=hi, title="SPEED",
                             unit="bps", majors=majors,
                             zones=[], label_fmt=lambda v: (f"{v / 1000:g}k" if v else "0"),
                             caption="idle", **size)
        self.speed_gauge.pack(**dict(place, padx=4))
        self._gauge_style = "flex" if flex else "classic"

    def _set_gauge_style(self, style: str):
        App._make_gauges(self, style)
        try:
            self._save_settings()
        except Exception:
            pass
        if getattr(self, "_view", "full") == "gauges":
            self.update_idletasks()
            self.geometry("")

    def _apply_view(self, view: str, resize: bool = True):
        """v0.9.34: 'full' or 'gauges' (only the meter strip and status bar)."""
        for w, _ in self._full_only:
            w.pack_forget()
        if view == "full":
            prev = None
            for w, opts in self._full_only:
                if prev is None:                   # the target row sits above the gauges
                    w.pack(before=self.gauge_row, **opts)
                    prev = self.gauge_row
                else:
                    w.pack(after=prev, **opts)
                    prev = w
        self._view = view
        self._apply_gauge_title()
        if hasattr(self, "view_var"):
            self.view_var.set(view)
        if resize:
            self.update_idletasks()
            if view == "gauges":
                self._full_geometry = self.geometry().split("+")[0]
                self.geometry("")             # natural size of the strip (menu included)
            else:
                self.geometry(getattr(self, "_full_geometry", "880x720"))
            self.resizable(True, view == "full")

    def _make_dialog(self, title: str) -> tk.Toplevel:
        w = tk.Toplevel(self)
        w.title(f"SARA FM -- {title}")
        w.withdraw()
        w.resizable(False, False)
        w.protocol("WM_DELETE_WINDOW", lambda: self._close_dialog(w))
        return w

    def _show_dialog(self, w: tk.Toplevel):
        w.deiconify()
        w.lift()
        w.focus_set()

    def _close_dialog(self, w: tk.Toplevel):
        w.withdraw()
        try:
            self._apply_tx_delay()
            self._save_settings()
        except Exception:
            pass
        try:
            self._settings_closed()            # v0.9.89
        except Exception:
            pass

    # ── runs by itself, like VARA FM (v0.9.89) ───────────────────────
    def _engine_sig(self) -> tuple:
        """Everything that only takes effect when the sound card, PTT and KISS
        port are opened -- a change means a restart."""
        def g(name):
            v = getattr(self, name, None)
            try:
                return v.get() if v is not None else None
            except Exception:
                return None
        return tuple(g(n) for n in ("call_var", "in_dev_var", "out_dev_var", "ptt_var", "ra_board_var",
                                    "gpio_pin_var", "serial_port_var", "pi_gpio_var", "kiss_port_var",
                                    "remote_kiss_var", "kiss_allow_var", "slow_pc_var",
                                    # v0.9.189: a changed rigctld host or port has to reopen
                                    # PTT, or the new value sits in the settings doing nothing
                                    # until someone restarts by hand.
                                    "hamlib_host_var", "hamlib_port_var",
                                    "civ_addr_var", "civ_baud_var",
                                    # v0.9.194: switching modem means stopping one, starting the other
                                    "modem_mode_var", "verityrf_path_var",
                                    "vara_port_var", "vara_use_sara_var", "vara_remote_var",
                                    "vara_drive_var"))                       # v0.9.208

    def _setup_missing(self) -> str:
        if not self.call_var.get().strip():
            return "callsign"
        if vara_mode.is_vara(App._modem_mode(self)):
            return ""          # v0.9.194: VerityRF has its own sound card settings
        try:
            int(self.in_dev_var.get().split(":")[0])
            int(self.out_dev_var.get().split(":")[0])
        except Exception:
            return "devices"
        return ""

    def _auto_start(self):
        """When SARA FM opens: start at once if the station is set up;
        otherwise open the settings that are missing (no error box)."""
        if App._running(self):
            return
        missing = self._setup_missing()
        if missing == "callsign":
            self._log("Welcome: enter your callsign in Settings > SARA Setup. "
                      "SARA FM starts by itself when you close that window.")
            self._show_dialog(self.setup_win)
            return
        if missing == "devices":
            self._log("Pick the sound card (input and output) and PTT in Settings > Devices. "
                      "SARA FM starts by itself when you close that window.")
            self._show_dialog(self.devices_win)
            return
        if not vara_mode.is_auto(App._modem_mode(self)):
            d = App._take_early_door(self)                      # v0.9.204: not Auto after all
            if d is not None:
                d.stop()
        if vara_mode.is_auto(App._modem_mode(self)):
            # v0.9.200, field (K6IRF): Winlink Express's VARA FM session launches
            # SARA FM and tries the VARA port at once -- before SARA's own modem
            # had started and opened it ("cannot open connection to VARA FM TNC
            # command port"). So the VARA port opens first, and SARA starts
            # only if no VARA program has turned up meanwhile.
            App._door_open(self)
            if getattr(self, "door", None) is not None and not self.door.events.empty():
                App._poll_door(self)                            # a VARA session is already waiting
                if getattr(self, "vara", None) is not None:
                    return
            self._auto_pending = True
            try:
                self.status_var.set("Starting — Auto")
                self.connect_btn.configure(text="Stop")
            except Exception:
                pass
            self.after(self.AUTO_SARA_DELAY_MS, lambda: App._auto_start_sara(self))
            return
        self._connect()

    AUTO_SARA_DELAY_MS = 1500

    def _auto_start_sara(self):
        if not getattr(self, "_auto_pending", False):           # Stop pressed meanwhile
            return
        self._auto_pending = False
        if getattr(self, "door", None) is not None:
            App._poll_door(self)                                # a VARA program already here?
            if getattr(self, "vara", None) is not None or self.door.active:
                return
        if self.engine is None and getattr(self, "vara", None) is None:
            self._connect()                                     # (retries the VARA port if it was taken)

    # v0.9.89: a shortcut in the Windows Startup folder, so a gateway PC has
    # SARA FM running (and waiting for BPQ32 / Winlink Express) after a reboot
    STARTUP_LINK = "SARA FM.lnk"

    @staticmethod
    def _startup_link_path() -> str:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "Microsoft", "Windows", "Start Menu", "Programs", "Startup",
                            App.STARTUP_LINK)

    @staticmethod
    def _startup_target() -> tuple:
        """(program, arguments, folder) the shortcut runs."""
        if getattr(sys, "frozen", False):
            return sys.executable, "", os.path.dirname(os.path.abspath(sys.executable))
        exe = sys.executable
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        script = os.path.abspath(__file__)
        return (w if os.path.exists(w) else exe), f'"{script}"', os.path.dirname(script)

    def _toggle_start_with_windows(self, run=None):
        import subprocess
        link = self._startup_link_path()
        want = bool(self.win_start_var.get())
        try:
            if want:
                target, args, folder = self._startup_target()
                q = lambda x: x.replace("'", "''")
                ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(link)}');"
                      f"$s.TargetPath='{q(target)}';$s.Arguments='{q(args)}';"
                      f"$s.WorkingDirectory='{q(folder)}';$s.Save()")
                (run or subprocess.run)(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                                        check=True, capture_output=True, timeout=20,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self._log(f"SARA FM will start with Windows (shortcut: {link}). It starts the "
                          f"modem by itself and waits for BPQ32 / Winlink Express on KISS port "
                          f"{self.kiss_port_var.get()}.")
            else:
                if os.path.exists(link):
                    os.remove(link)
                self._log("SARA FM no longer starts with Windows.")
        except Exception as e:
            self.win_start_var.set(not want)
            self._log(f"Could not {'add' if want else 'remove'} the Windows Startup shortcut: {e}")

    def _restart(self, why: str):
        self._log(f"{why}: restarting the sound card, PTT and KISS port.")
        if App._running(self) or getattr(self, "vara", None) is not None:
            self._disconnect()
        self._auto_start()

    def _settings_closed(self):
        """A settings window was closed (or the phone page changed a setting):
        start if not running yet; restart if something that needs it changed.
        A Winlink session moving data is left to finish first.
        v0.9.92: only when SARA FM was opened to run (main() sets _autorun) --
        field (DW1IRF build test): the offline tests open and close Settings
        on a PC with a real settings file, sound card and RA-Board, and
        closing a window started the real modem in the middle of a test."""
        if not getattr(self, "_autorun", False):
            return
        if not App._running(self):
            if not self._setup_missing():
                self._auto_start()
            return
        if self._engine_sig() == getattr(self, "_run_sig", None):
            return
        v = getattr(self, "vara", None)
        if self._session_busy() or (v is not None and v.running and v.peer):    # v0.9.194
            if not getattr(self, "_restart_waiting", False):
                self._restart_waiting = True
                self._log("Settings changed: SARA FM restarts when the Winlink session is idle.")
            self.after(5000, self._retry_pending_restart)
            return
        self._restart_waiting = False
        self._restart(why="Settings changed")

    def _retry_pending_restart(self):
        if getattr(self, "_restart_waiting", False):
            self._restart_waiting = False
            self._settings_closed()

    def _toggle_verbose_menu(self):
        self.verbose_rx_var.set(not self.verbose_rx_var.get())
        self._on_verbose_rx_change()

    def _clear_log_window(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _open_path(self, path: str):
        try:
            if sys.platform == "win32":
                os.startfile(path)            # noqa -- Windows only
            elif sys.platform == "darwin":
                os.system(f'open "{path}"')
            else:
                os.system(f'xdg-open "{path}" >/dev/null 2>&1 &')
        except Exception as e:
            self._log(f"Could not open {path}: {e}")

    def _open_log_folder(self):
        folder = os.path.join(app_dir(), "logs")
        os.makedirs(folder, exist_ok=True)
        self._open_path(folder)

    def _open_doc(self, name: str):
        for base in (app_dir(), os.path.dirname(os.path.abspath(__file__)),
                     getattr(sys, "_MEIPASS", "")):
            p = os.path.join(base, name) if base else ""
            if p and os.path.exists(p):
                self._open_path(p)
                return
        messagebox.showinfo("SARA FM", f"{name} was not found next to the program.")

    def _about(self):
        messagebox.showinfo("About SARA FM",
                            f"SARA FM  ({ofdm.VERSION})\n\nOFDM FM modem for Winlink over BPQ32 / "
                            f"Winlink Express (KISS TCP).\nPAREDN -- Philippine Amateur Radio "
                            f"Emergency Data Network.\n\n"
                            f"Copyright (c) 2026 PAREDN / DW1IRF. Free software under the GNU "
                            f"General Public License v3 or later (see LICENSE.txt); it comes "
                            f"with NO WARRANTY. The on-air protocol is documented in the "
                            f"SARA FM Protocol Specification (CC BY 4.0).")


    # ── Target list (v0.9.32) + saved audio levels per station (v0.9.35) ──
    # Each entry is [callsign, location, levels or None]; levels is
    # {"rx_gain_db": int, "tx_level_pct": int, "saved": "YYYY-MM-DD"}.
    # Auto-Tune / Tune TX save the levels they found for their Target;
    # picking a station from the list (or a new Winlink connection with it)
    # puts those levels back.
    DEFAULT_TARGETS = ("DV1UK", "DX1CW", "DX1FLR", "DX1PAR")

    @staticmethod
    def _base_call(call: str) -> str:
        return call.strip().upper().split("-", 1)[0]

    @staticmethod
    def _target_display(call: str, loc: str, prof: dict | None = None) -> str:
        s = f"{call}  --  {loc}" if loc else call
        if prof:
            s += f"   [RX {int(prof.get('rx_gain_db', 0)):+d} dB, TX {int(prof.get('tx_level_pct', 0))}%]"
        return s

    def _norm_targets(self):
        for t in self.targets:
            while len(t) < 3:
                t.append("" if len(t) == 1 else None)

    def _refresh_target_list(self):
        self._norm_targets()
        self.target_combo["values"] = [self._target_display(c, l, p) for c, l, p in self.targets]
        self._show_target_location()
        w = getattr(self, "ping_win", None)                 # v0.9.95: the Ping window's list too
        if w is not None:
            try:
                if w.winfo_exists():
                    w.set_targets(list(self.target_combo["values"]))
            except Exception:
                pass

    def _find_target(self, call: str, base_ok: bool = False):
        call = call.strip().upper()
        for t in self.targets:
            if t[0].upper() == call:
                return t
        if base_ok:
            b = self._base_call(call)
            for t in self.targets:
                if self._base_call(t[0]) == b:
                    return t
        return None

    def _target_lookup(self, call: str) -> str | None:
        t = self._find_target(call)
        return t[1] if t else None

    def _on_scatter_change(self):
        """Turn the scatter bit ordering on or off for this station.

        It governs both directions at once: with it off we stop advertising
        the capability, so nobody scatters towards us either, and the station
        behaves exactly as v0.9.174 did on the air. The receiver still accepts
        both orderings regardless, so turning it off mid-session can never
        make an arriving frame undecodable.
        """
        try:
            on = bool(self.scatter_var.get())
        except Exception:
            on = False
        link_adapt.SCATTER_ENABLED = on
        # Called during settings restore too, before the log pane exists, so
        # the log is also the signal that the UI is up and there is something
        # worth saving back. self.__dict__ rather than getattr(): on a Tk
        # subclass getattr() falls through to Tk and recurses (v0.9.168).
        log = self.__dict__.get("log")
        if callable(log):
            self._save_settings()
            note = ("frames to stations that also have it on will use it" if on
                    else "on-air format is identical to v0.9.174")
            log("Scatter bit order: " + ("ON" if on else "off") + " (" + note + ")")

    def _scatter_summary(self) -> str:
        """Whether the scatter ordering (v0.9.175) is actually being used.

        Field (DW1IRF, 2026-11-29): after v0.9.176 restored sane throughput it
        was impossible to tell from a report whether scatter was engaging at
        all, so there was no way to judge whether it was helping. Coded frames
        only -- uncoded modes have no interleaver to reorder.
        """
        eng = getattr(self, "engine", None)
        rx = getattr(eng, "receiver", None) if eng else None
        txs = int(getattr(eng, "tx_scattered", 0) or 0)
        txb = int(getattr(eng, "tx_block", 0) or 0)
        rxs = int(getattr(rx, "rx_scattered", 0) or 0)
        rxb = int(getattr(rx, "rx_block", 0) or 0)
        if not (txs or txb or rxs or rxb):
            return "no coded frames yet"
        out = (f"sent {txs} scattered / {txb} block, "
               f"received {rxs} scattered / {rxb} block")
        if txs and not txb:
            out += "  -- in use both ways" if rxs else "  -- we scatter; they do not"
        elif txb and not txs:
            out += ("  -- they scatter, we do not (no capability seen from them yet)"
                    if rxs else "  -- not in use; the far station has not advertised it")
        return out

    def _is_gateway(self) -> bool:
        v = getattr(self, "gateway_var", None)
        try:
            return bool(v is not None and v.get())
        except Exception:
            return False

    def _on_gateway_change(self):
        if self._is_gateway():
            p = self._current_profile()
            self._log(f"Gateway: one set of audio levels for every caller -- RX gain {p['rx_gain_db']:+d} dB, "
                      f"TX level {p['tx_level_pct']}%. Callers tune to this station and save their own "
                      f"levels for it; this station no longer switches levels per caller.")
        else:
            self._log("Gateway levels off: saved levels per station are used again.")
        self._save_settings()

    def _on_target_selected(self):
        call = self.target_var.get().split("  --  ", 1)[0].split("   [", 1)[0].strip()
        self.target_var.set(call)
        t = self._find_target(call)
        if t and t[2] and not self._is_gateway():       # v0.9.78: a gateway keeps its levels
            self._apply_profile(call, t[2], why="selected")

    def _show_target_location(self):
        t = self._find_target(self.target_var.get())
        if t is not None:
            self.target_loc_var.set(t[1])
        pv = self.__dict__.get("target_prof_var")
        if pv is not None:
            p = t[2] if t is not None and len(t) > 2 else None
            pv.set(self._saved_levels_text(p))
        self._mark_levels_unsaved()

    def _saved_levels_text(self, p) -> str:
        if not p:
            return "No saved levels for this station yet"
        return (f"Saved levels: RX {int(p['rx_gain_db']):+d} dB, "
                f"TX {int(p['tx_level_pct'])}%  ({p.get('saved', '')})")

    def _unsaved_levels(self):
        """What is on the sliders that is NOT what is saved (v0.9.168).

        Field (DW1IRF, 2026-11-27): he ran Auto-Tune to DV1UK, dialled in TX
        28% / RX 24 dB, and did not press Save. The header still read
        "Saved levels: RX +27 dB, TX 12%", so when DV1UK pinged BACK his
        station answered at the saved 12% -- and DV1UK saw him at S/N +12
        with data carriers in the red, against S/N +24 and green from the
        other direction minutes earlier. Twelve dB, on the same link, in the
        same evening, because of one unpressed button.

        A gateway auto-saves and announces APPROVED in bold. Everyone else
        gets a grey hint that reads like boilerplate. That asymmetry is how a
        station ends up running yesterday's levels all day without knowing,
        and the levels it runs are the ones every caller hears.

        Returns (rx_saved, tx_saved) of whichever differ, or None.
        """
        t = self._find_target(self.target_var.get())
        p = t[2] if (t is not None and len(t) > 2) else None
        if not p:
            return None
        now = self._current_profile()
        rx = int(p.get("rx_gain_db", 0)) if int(p.get("rx_gain_db", 0)) != now["rx_gain_db"] else None
        tx = int(p.get("tx_level_pct", 0)) if int(p.get("tx_level_pct", 0)) != now["tx_level_pct"] else None
        return None if rx is None and tx is None else (rx, tx)

    def _mark_levels_unsaved(self, *_a):
        try:
            self._mark_levels_unsaved_inner()
        except Exception:
            pass      # a warning label must never break the window

    def _mark_levels_unsaved_inner(self):
        """Say plainly, where the saved levels are shown, that they are not
        the ones on the sliders -- and therefore not the ones the station
        will transmit with (v0.9.168)."""
        # v0.9.168: read these out of __dict__, never with getattr. On a Tk
        # subclass a missing attribute goes through Tk's own __getattr__,
        # which delegates to self.tk and recurses until the stack ends -- and
        # these traces fire while the window is still being built.
        d = self.__dict__
        pv = d.get("target_prof_var")
        lab = d.get("target_prof_label")
        if pv is None or d.get("target_var") is None:
            return
        t = self._find_target(self.target_var.get())
        p = t[2] if (t is not None and len(t) > 2) else None
        diff = self._unsaved_levels()
        base = self._saved_levels_text(p)
        if not diff:
            pv.set(base)
            if lab is not None:
                try:
                    lab.configure(foreground=self._prof_fg_normal)
                except Exception:
                    pass
            return
        rx, tx = diff
        now = self._current_profile()
        bits = []
        if rx is not None:
            bits.append(f"RX {now['rx_gain_db']:+d} dB")
        if tx is not None:
            bits.append(f"TX {now['tx_level_pct']}%")
        pv.set(f"{base}  --  NOT SAVED: the sliders say {', '.join(bits)}. "
               f"Press Save, or this station keeps transmitting at the saved levels.")
        if lab is not None:
            try:
                lab.configure(foreground="#c0392b")
            except Exception:
                pass

    def _current_profile(self) -> dict:
        try:
            rx = int(round(float(self.rx_gain_db_var.get())))
        except ValueError:
            rx = 0
        try:
            tx = int(round(float(self.tx_level_var.get())))
        except ValueError:
            tx = int(audio_io.DEFAULT_TX_LEVEL * 100)
        return {"rx_gain_db": rx, "tx_level_pct": tx, "saved": time.strftime("%Y-%m-%d")}

    def _remember_target(self, call: str) -> bool:
        """v0.9.114, field (DW1IRF-5): a station you pinged was never added to
        the list -- the old dropdown only faked it in while it was the current
        target, so it looked saved and then vanished when the next callsign
        was entered. Pinging a station now remembers it, with no levels until
        Save or Auto-Tune sets them."""
        call = (call or "").split("  --  ", 1)[0].split("   [", 1)[0].strip().upper()
        if not call or call == "*" or call == proto.BROADCAST:
            return False
        if self._find_target(call) is not None:
            return False
        self.targets.append([call, "", None])
        self.targets.sort(key=lambda x: x[0])
        try:
            self._refresh_target_list()
            self._save_settings()
            self._log(f"Target list: added {call} (pinged for the first time)")
        except Exception:
            pass
        return True

    def _store_profile(self, call: str, why: str = "Auto-Tune"):
        """Remember the current RX gain / TX level for this station."""
        call = call.split("  --  ", 1)[0].strip().upper()
        if not call or call == "*":
            return
        ll = App._ll(self)
        if ll is not None:
            ll.forget(call)            # v0.9.239: a fresh TX level -- the automatic offset starts again
        t = self._find_target(call)
        if t is None:
            t = [call, "", None]
            self.targets.append(t)
            self.targets.sort(key=lambda x: x[0])
        self._norm_targets()
        t[2] = self._current_profile()
        getattr(self, "_pong_level", {}).pop(call, None)   # v0.9.50: tuned now -- no reply override
        self._refresh_target_list()
        self._save_settings()
        self._log(f"Levels saved for {call} ({why}): RX gain {t[2]['rx_gain_db']:+d} dB, "
                  f"TX level {t[2]['tx_level_pct']}%")
        # v0.9.168: saved now, so clear the unsaved warning at once.
        self._mark_levels_unsaved()

    def _apply_profile(self, call: str, prof: dict, why: str):
        rx, tx = int(prof.get("rx_gain_db", 0)), int(prof.get("tx_level_pct", 40))
        cur = self._current_profile()
        if cur["rx_gain_db"] == rx and cur["tx_level_pct"] == tx:
            return
        self.rx_gain_db_var.set(str(rx))
        self.tx_level_var.set(str(tx))
        self._log(f"Levels for {call} ({why}): RX gain {cur['rx_gain_db']:+d} -> {rx:+d} dB, "
                  f"TX level {cur['tx_level_pct']} -> {tx}%  (saved {prof.get('saved', '?')})")

    def _apply_profile_for_peer(self, peer: str, incoming: bool = True):
        """New Winlink connection: use that station's saved levels, if any.
        v0.9.87: a gateway keeps one set of levels for its CALLERS only; when
        this station makes the call itself it uses the levels saved for the
        station it calls, and goes back to its gateway levels afterwards."""
        gw = self._is_gateway()
        if gw and incoming:
            self._restore_gateway_levels(why=f"{peer} calling in")
            return          # v0.9.78: the same levels for every caller
        t = self._find_target(peer, base_ok=True)
        prof = t[2] if t and t[2] else None
        src = ""
        if prof is None:
            prof, src = self._levels_from_other_installs(peer)
            if prof is not None:
                if t is None:
                    t = [peer.upper(), "", None]
                    self.targets.append(t)
                    self.targets.sort(key=lambda x: x[0])
                t[2] = dict(prof)
                self._refresh_target_list()
                self._save_settings()
                self._log(f"Saved levels for {peer} copied from your other SARA FM folder {src} "
                          f"(same sound card): RX gain {int(prof['rx_gain_db']):+d} dB, "
                          f"TX level {int(prof['tx_level_pct'])}%")
        if prof is None:
            cur = self._current_profile()
            self._log(f"No saved levels for {peer} on this PC -- using the current ones "
                      f"(RX gain {cur['rx_gain_db']:+d} dB, TX level {cur['tx_level_pct']}%). "
                      f"If the speed stays low, pick {self._base_call(peer)} as Target and run "
                      f"Auto-Tune once; the levels are then used every time you connect.")
            return
        if gw and getattr(self, "_gw_levels", None) is None:
            self._gw_levels = self._current_profile()
        self._apply_profile(peer, prof, why="new connection" + (", called from this gateway" if gw else ""))

    def _restore_gateway_levels(self, why: str):
        """v0.9.87: back to the gateway's own levels after it called out."""
        prof = getattr(self, "_gw_levels", None)
        self._gw_levels = None
        if prof is not None and self._is_gateway():
            self._apply_profile("gateway", prof, why=why)

    def _levels_from_other_installs(self, peer: str):
        """v0.9.87: each new version is usually unzipped into a new folder with
        its own settings file. When this one has no saved levels for `peer`,
        look in the other SARA FM folders next to it (same sound card only)."""
        try:
            here = os.path.normcase(os.path.abspath(self._settings_path()))
            mine_in = self._dev_name(self.in_dev_var.get())
            mine_out = self._dev_name(self.out_dev_var.get())
        except Exception:
            return None, ""
        base = os.path.dirname(app_dir())
        roots = [base, os.path.dirname(base)]
        found = []
        for r in roots:
            for pat in ("*", os.path.join("*", "*")):
                try:
                    found += glob.glob(os.path.join(r, pat, self._SETTINGS_FILE))
                except Exception:
                    pass
        best = None
        for f in set(os.path.normcase(os.path.abspath(x)) for x in found):
            if f == here:
                continue
            try:
                with open(f) as fh:
                    st = json.load(fh)
                mt = os.path.getmtime(f)
            except (OSError, ValueError):
                continue
            if (st.get("input_device", "") or "") != mine_in or (st.get("output_device", "") or "") != mine_out:
                continue
            b = self._base_call(peer)
            for t in st.get("targets") or []:
                if (isinstance(t, (list, tuple)) and len(t) > 2 and isinstance(t[2], dict)
                        and self._base_call(str(t[0])) == b
                        and "rx_gain_db" in t[2] and "tx_level_pct" in t[2]):
                    if best is None or mt > best[0]:
                        best = (mt, t[2], os.path.basename(os.path.dirname(os.path.dirname(f)))
                                if os.path.basename(os.path.dirname(f)).lower() == "sara-fm"
                                else os.path.basename(os.path.dirname(f)))
        if best is None:
            return None, ""
        return best[1], best[2]

    def _save_target(self):
        call = self.target_var.get().split("  --  ", 1)[0].split("   [", 1)[0].strip().upper()
        if not call or call == "*":
            return
        loc = self.target_loc_var.get().strip()
        t = self._find_target(call)
        if t is None:
            self.targets.append([call, loc, None])
        else:
            t[1] = loc
        self.targets.sort(key=lambda x: x[0])
        self.target_var.set(call)
        self._store_profile(call, why="Save")     # also refreshes the list and saves settings
        self._log(f"Target list: saved {self._target_display(call, loc)}")

    def _remove_target(self):
        call = self.target_var.get().split("  --  ", 1)[0].split("   [", 1)[0].strip().upper()
        before = len(self.targets)
        self.targets = [t for t in self.targets if t[0].upper() != call]
        if len(self.targets) != before:
            self._refresh_target_list()
            self.target_loc_var.set("")
            self._save_settings()
            self._log(f"Target list: removed {call}")

    # ── Auto-Tune status banner (v0.9.32) ────────────────────────────
    TUNE_COLORS = {"idle": ("#e6e6e6", "#333333"), "running": ("#f2c94c", "#1a1a1a"),
                   "warn": ("#f2994a", "#1a1a1a"),
                   "done": ("#2e8b57", "#ffffff"), "failed": ("#c0392b", "#ffffff")}

    def _set_tune_status(self, state: str, text: str):
        lbl = getattr(self, "tune_status_lbl", None)
        if lbl is None:
            return
        if getattr(self, "sb_tune_var", None) is not None:
            self.sb_tune_var.set("" if state == "idle" else text.replace("  --  ", ": "))
        bg, fg = self.TUNE_COLORS.get(state, self.TUNE_COLORS["idle"])
        self.tune_status_var.set(text)
        lbl.configure(bg=bg, fg=fg)

    @staticmethod
    def _device_index(entry: str, want_input: bool):
        """v0.9.101: the sound card's number, from "1: USB PnP Sound Device:
        Audio (hw:3,0)" -- or, when the number is missing, by name.

        Field (v0.9.100, first Pi, DW1IRF): the web page's device list is
        empty until 'Find devices' is pressed, and the name saved without a
        number could then never be opened again. A Linux device name has
        colons of its own, so the number cannot simply be guessed back."""
        entry = (entry or "").strip()
        if not entry:
            return None
        head = entry.split(":")[0].strip()
        if head.isdigit():
            return int(head)
        name = entry.split(":", 1)[1].strip() if ":" in entry and not head.isdigit() else entry
        try:
            devices = list_devices()
        except Exception:
            return None
        for want in (entry, name):
            for i, dev_name, ic, oc, rate in devices:
                if dev_name == want and (ic > 0 if want_input else oc > 0):
                    return i
        return None

    def _refresh_devices(self):
        try:
            self._all_devices = list_devices()
            devices = list_devices(all_apis=False) or self._all_devices
        except Exception as e:
            self._log(f"Could not list audio devices: {e}")
            return
        in_list = [f"{i}: {name}" for i, name, ic, oc, rate in devices if ic > 0]
        out_list = [f"{i}: {name}" for i, name, ic, oc, rate in devices if oc > 0]
        self.in_dev_combo["values"] = in_list
        self.out_dev_combo["values"] = out_list
        if in_list:
            self.in_dev_combo.current(0)
        if out_list:
            self.out_dev_combo.current(0)

    def _on_ptt_method_change(self):
        if self.ptt_var.get() == PTT_CM108:
            self.ra_board_combo.configure(state="readonly")
            self.gpio_pin_combo.configure(state="readonly")
            self._refresh_ra_boards()
        else:
            self.ra_board_combo.configure(state="disabled")
            self.gpio_pin_combo.configure(state="disabled")

    def _refresh_serial_ports(self):
        try:
            self.serial_port_combo["values"] = PTTController.list_serial_ports()
        except Exception:
            pass

    def _serial_ptt_kwargs(self, method: str) -> dict | None:
        """v0.9.81: PTT settings for the RTS / DTR / Pi GPIO methods, or None
        (after telling the user) if one is missing."""
        if method in (PTT_RTS, PTT_DTR):
            port = self.serial_port_var.get().strip()
            if not port:
                messagebox.showwarning("Serial port", "Pick the serial port for RTS / DTR PTT "
                                       "(Settings > Devices > Serial port).")
                return None
            return {"port": port}
        if method == PTT_CIV:
            port = self.serial_port_var.get().strip()
            if not port:
                messagebox.showwarning("Serial port", "Pick the radio's CAT / CI-V port "
                                       "(Settings > Devices > Serial port). On an Icom with "
                                       "one USB lead this is the same port your other software "
                                       "uses for CAT.")
                return None
            addr = ptt_mod.civ_address_from(self.civ_addr_var.get()
                                            if hasattr(self, "civ_addr_var") else "")
            if addr is None:
                messagebox.showwarning("CI-V radio", "Choose the radio, or type its CI-V "
                                       "address in hex (the IC-7100's default is 88).")
                return None
            try:
                baud = int((self.civ_baud_var.get() or "19200").strip())
            except (ValueError, AttributeError):
                messagebox.showwarning("CI-V", "The CI-V speed must be a number, e.g. 19200. "
                                       "It has to match the radio's own CI-V baud setting.")
                return None
            return {"port": port, "baudrate": baud, "civ_address": addr}
        if method == PTT_HAMLIB:
            host = (self.hamlib_host_var.get().strip()
                    if hasattr(self, "hamlib_host_var") else "")
            raw = (self.hamlib_port_var.get().strip()
                   if hasattr(self, "hamlib_port_var") else "")
            if not host:
                messagebox.showwarning("Hamlib", "Enter the host rigctld is running on "
                                       "(127.0.0.1 if it is this machine) in "
                                       "Settings > Devices.")
                return None
            try:
                port = int(raw or 4532)
            except ValueError:
                messagebox.showwarning("Hamlib", "The rigctld port must be a number "
                                       "(4532 unless you changed it).")
                return None
            return {"hamlib_host": host, "hamlib_port": port}
        if method == PTT_PIGPIO:
            try:
                return {"pi_gpio_pin": int(self.pi_gpio_var.get().strip())}
            except ValueError:
                messagebox.showwarning("Pi GPIO pin", "Enter the GPIO pin number (BCM), e.g. 17.")
                return None
        return {}

    def _refresh_ra_boards(self):
        try:
            self._ra_boards = enumerate_ra_boards()
        except Exception as e:
            self._log(f"RA-Board detection failed: {e}")
            self._ra_boards = []
        if self._ra_boards:
            self.ra_board_combo["values"] = [f"{name} ({chip})" for name, path, chip in self._ra_boards]
            self.ra_board_combo.current(0)
            self._log(f"Detected {len(self._ra_boards)} RA-Board(s): "
                       + ", ".join(n for n, p, c in self._ra_boards))
        else:
            self.ra_board_combo["values"] = []
            self.ra_board_var.set("")
            hint = ("" if getattr(sys, "frozen", False)
                    else ", or 'pip install hidapi' if this is a fresh install")
            self._log(f"No RA-Board (CM108) detected. Check USB connection{hint}.")

    # ── logging helper ───────────────────────────────────────────────
    LOG_MAX_LINES = 3000
    LOG_KEEP_LINES = 2000

    def _log_from_thread(self, msg: str):
        """v0.9.216: a log line from a worker thread (the PTT's radio lock):
        Tk's widgets only from Tk's thread, so it waits for the next poll."""
        q = getattr(self, "_thread_log", None)
        if q is None:
            q = self._thread_log = queue.Queue()
        q.put(str(msg))

    def _drain_thread_log(self):
        q = getattr(self, "_thread_log", None)
        while q is not None:
            try:
                self._log(q.get_nowait())
            except queue.Empty:
                break

    def _log(self, msg: str):
        self.log_box.configure(state="normal")
        # v0.8.7: milliseconds, so two stations' logs can be lined up closely
        # enough to see collisions (1-s stamps couldn't separate them).
        now = time.time()
        stamp = time.strftime('%H:%M:%S', time.localtime(now)) + f".{int((now % 1) * 1000):03d}"
        self.log_box.insert("end", f"{stamp}  {msg}\n")
        # v0.9.26: keep the on-screen log short -- a Text widget with tens of
        # thousands of lines (hours of verbose diagnostics) slows the whole
        # program on a low-power PC. The daily log file keeps everything.
        try:
            n = int(self.log_box.index("end-1c").split(".")[0])
            lite = getattr(self, "_lite", False)
            if n > (self.LITE_LOG_MAX if lite else self.LOG_MAX_LINES):
                self.log_box.delete("1.0", f"{n - (self.LITE_LOG_KEEP if lite else self.LOG_KEEP_LINES)}.0")
        except Exception:
            pass
        sl = getattr(self, "session_log", None)
        if sl is not None:
            sl.write(f"{stamp}  {msg}")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _report_error(self, context: str, exc: BaseException):
        """Log an exception from ANY thread (v0.8.9).

        Field (v0.8.8): transmissions failed and the radio stayed keyed, but
        the console showed only "NameError: cannot access free variable 'e'":
        the error was logged with  self.after(0, lambda: ...{e}...)  and
        Python deletes 'e' when the except block ends -- by the time the
        lambda ran, the real error was gone. The message and traceback are
        now formatted HERE, immediately, then handed to the GUI thread; the
        traceback also goes to the daily session log file."""
        import traceback
        msg = f"{context}: {type(exc).__name__}: {exc}"
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).rstrip()

        def show(m=msg, t=tb):
            self._log(m)
            sl = getattr(self, "session_log", None)
            if sl is not None:
                sl.write("    " + t.replace("\n", "\n    "))
        try:
            self.after(0, show)
        except Exception:
            pass

    PTT_WATCHDOG_EVERY_S = 1.0
    PTT_WARN_EVERY_S = 15.0

    def _ptt_watchdog(self):
        """If a PTT release failed (see ptt.PTTController.release_failed),
        keep retrying about once a second while nothing is transmitting, and
        warn clearly until it succeeds (v0.8.9).

        v0.9.193: also the PTT of a modem that has been STOPPED, or of a PTT
        test, whose release failed (_adopt_stuck_ptt). Field (DW3IRF,
        DW1IRF): the radio stayed keyed after Stop, because this only ever
        looked at the running modem's PTT. It now runs with no modem at all.
        When the stuck line belongs to the radio the running modem now
        holds, the release goes through the modem (force_release, under its
        own lock) rather than through a second handle that could cut off
        its next transmission."""
        e = self.engine
        p = getattr(e, "ptt", None) if e is not None else None
        stuck = getattr(self, "_stuck_ptts", None) or []
        if getattr(p, "release_failed", False) is not True and not stuck:
            return
        now = time.time()
        if now - getattr(self, "_ptt_wd_last", 0.0) < self.PTT_WATCHDOG_EVERY_S:
            return
        self._ptt_wd_last = now
        lock = getattr(e, "_tx_lock", None) if e is not None else None
        busy = lock is not None and lock.locked()      # a transmission is in progress
        failing = []
        if getattr(p, "release_failed", False) is True and not busy:
            if p.ensure_released():
                self._log("PTT released (an earlier PTT release had failed -- see the error above).")
            else:
                failing.append("this modem's PTT")
        try:
            mine = p.device_id() if p is not None else None
        except Exception:
            mine = None
        for item in list(stuck):
            ctl, label = item
            try:
                theirs = ctl.device_id()
            except Exception:
                theirs = None
            if theirs is not None and theirs == mine:
                ok = not busy and p.force_release()
                how = " through the running modem, which now holds that radio"
            else:
                ok = ctl.ensure_released()
                how = ""
            if ok:
                stuck.remove(item)
                self._log(f"PTT released{how} ({label}, whose release had failed).")
            else:
                failing.append(label)
        if not failing:
            self._ptt_wd_warned = 0.0
        elif now - getattr(self, "_ptt_wd_warned", 0.0) >= self.PTT_WARN_EVERY_S:
            self._ptt_wd_warned = now
            self._log("WARNING: PTT release is FAILING (" + ", ".join(failing) + ") -- the radio "
                      "may be stuck transmitting. Check the RA-Board USB cable (RF getting into "
                      "it?). Retrying every second, with SARA FM started or stopped; if it doesn't "
                      "clear, unplug/replug the RA-Board.")

    def _adopt_stuck_ptt(self, ctl, label: str):
        """v0.9.193: keep retrying the release of a PTT controller nobody
        else holds any more (a stopped modem, a finished PTT test). GUI
        thread only."""
        if not getattr(ctl, "release_failed", False):
            return
        if not hasattr(self, "_stuck_ptts"):
            self._stuck_ptts = []
        self._stuck_ptts.append((ctl, label))
        self._log(f"WARNING: {label}: the PTT release failed -- the radio may still be "
                  f"transmitting. SARA FM keeps trying to release it, started or stopped.")

    def _ptt_stuck_anywhere(self) -> bool:
        e = getattr(self, "engine", None)
        p = getattr(e, "ptt", None) if e is not None else None
        return bool(getattr(p, "release_failed", False) is True or getattr(self, "_stuck_ptts", None))

    AUDIO_HEALTH_EVERY_S = 10.0
    # v0.9.53: was 0.5. Field (DX1BBC, Wyse 3040 + 4 VARA FM + BPQ32): 0.5-0.9 s
    # behind while 275-byte frames arrived -- warned every 10 s through the whole
    # transfer, though no audio was lost (that is RX_BACKLOG_DROP_S, 3 s, and is
    # always reported) and both messages went through.
    AUDIO_BACKLOG_WARN_S = 1.0

    # v0.9.67: field (0.9.66, DX1FLR): SARA FM showed "Not Responding" after a
    # dropped session and had to be closed -- no report could be saved, so
    # nothing showed what it was stuck on. A watchdog thread notices when the
    # window's loop stops for FREEZE_DUMP_S and writes what every thread is
    # doing to logs/sara_pp_freeze_<CALL>_<time>.txt (it never touches the
    # window itself, so it works while the window is frozen).
    FREEZE_DUMP_S = 8.0
    FREEZE_CHECK_S = 1.0

    def _start_freeze_watch(self):
        def run():
            dumped_for = None
            while True:
                time.sleep(self.FREEZE_CHECK_S)
                try:
                    tick = getattr(self, "_health_tick", None)
                    if tick is None or getattr(self, "engine", None) is None:
                        continue
                    stuck = time.time() - tick
                    if stuck >= self.FREEZE_DUMP_S and dumped_for != tick:
                        dumped_for = tick
                        App.write_freeze_dump(app_dir(), getattr(self, "_call_cache", ""), stuck)
                except Exception:
                    pass
        threading.Thread(target=run, daemon=True, name="freeze-watch").start()

    @staticmethod
    def write_freeze_dump(base_dir: str, call: str, stuck_s: float) -> str | None:
        """Every thread's current stack, to a file in logs/. Returns the path."""
        import traceback
        try:
            names = {t.ident: t.name for t in threading.enumerate()}
            out = [f"SARA FM window not responding for {stuck_s:.0f} s -- {ofdm.VERSION}",
                   time.strftime("%Y-%m-%d %H:%M:%S"), ""]
            for ident, frame in sys._current_frames().items():
                out.append(f"--- thread {names.get(ident, ident)} ---")
                out.extend(l.rstrip() for l in traceback.format_stack(frame))
                out.append("")
            d = os.path.join(base_dir, log_bundle.LOG_DIR_NAME)
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, f"sara_pp_freeze_{log_bundle.safe_call(call or 'NOCALL')}_"
                                   f"{time.strftime('%Y-%m-%d_%H%M%S')}.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(out))
            return path
        except Exception:
            return None

    def _report_slow_hid(self):
        """v0.9.69: log RA-Board (HID) calls that held the whole program up."""
        try:
            import ptt as _ptt
            ev = _ptt.take_slow_hid()
            for note in _ptt.take_ptt_notes():       # v0.9.102
                self._log(note)
        except Exception:
            return
        if not ev:
            return
        worst = max(ev, key=lambda e: e[2])
        self._log(f"WARNING: the RA-Board answered slowly -- {worst[1]} took {worst[2]:.1f} s"
                  + (f" ({len(ev)} slow calls)" if len(ev) > 1 else "")
                  + ". The whole program waits for Windows meanwhile: the window freezes ('Not "
                  "Responding'), audio is lost and transmissions go out late. Usually another "
                  "program using the same RA-Board (VARA FM, BPQ32), a USB hub or a second RA-Board "
                  "that is misbehaving: unplug RA-Boards you don't use, and plug the one you use "
                  "straight into the PC.")

    def _audio_health(self):
        """v0.9.1: say so in the log when this PC can't keep up with the
        sound card -- lost input audio damages frames (long BPSK frames
        most), and a late decoder hears the channel late. See
        audio_io._rx_worker."""
        now = time.time()
        App._report_slow_hid(self)                                    # v0.9.69
        try:
            self._call_cache = self.call_var.get().strip().upper()    # v0.9.67: for the freeze watch
        except Exception:
            pass
        # v0.9.43: longest pause of this window's own loop (100 ms when idle)
        last_tick = getattr(self, "_health_tick", None)
        if last_tick is not None:
            self._gui_stall_max = max(getattr(self, "_gui_stall_max", 0.0), now - last_tick)
        self._health_tick = now
        if now - getattr(self, "_audio_health_last", 0.0) < self.AUDIO_HEALTH_EVERY_S:
            return
        span = now - getattr(self, "_audio_health_last", now - self.AUDIO_HEALTH_EVERY_S)
        self._audio_health_last = now
        cpu_now = time.process_time()
        cpu_used = cpu_now - getattr(self, "_health_cpu", cpu_now)
        self._health_cpu = cpu_now
        try:
            busy = self.engine.take_decode_busy()
        except Exception:
            busy = None
        try:
            dcpu = self.engine.take_decode_cpu()           # v0.9.53
        except Exception:
            dcpu = None
        stall, self._gui_stall_max = getattr(self, "_gui_stall_max", 0.0), 0.0
        try:
            drop = self.engine.take_dropout_stats()        # v0.9.97
        except Exception:
            drop = None
        take = getattr(self.engine, "take_audio_health", None)
        if take is None:
            return
        try:
            overruns, backlog = take()
        except Exception:
            return
        out_take = getattr(self.engine, "take_output_underruns", None)
        try:
            underruns = out_take() if out_take else 0
        except Exception:
            underruns = 0
        try:
            dropped = self.engine.take_backlog_dropped()
        except Exception:
            dropped = 0.0
        try:                                     # v0.9.98: SARA FM's own count
            dry_n, dry_max = self.engine.take_tx_dry()
        except Exception:
            dry_n, dry_max = 0, 0.0
        try:                                     # v0.9.103
            reopens = self.engine.take_tx_reopens()
        except Exception:
            reopens = 0
        if (overruns or underruns or dropped or dry_n or reopens
                or backlog >= self.AUDIO_BACKLOG_WARN_S):
            parts = []
            if reopens:
                parts.append(f"the sound card's output died and was opened again {reopens} time(s), "
                             f"cutting short what was being sent")
            if dry_n:
                parts.append(f"transmit audio paused {dry_n} time(s) in mid-transmission (longest "
                             f"{dry_max * 1000:.0f} ms) -- holes in what was sent")
            if dropped:
                parts.append(f"decoding fell over {audio_io.RX_BACKLOG_DROP_S:.0f}s behind, "
                             f"so {dropped:.1f}s of received audio was skipped to catch up")
            if overruns:
                parts.append(f"sound card input lost {overruns} time(s)")
            if underruns:
                parts.append(f"transmit audio ran dry {underruns} time(s) -- gaps in what was sent")
            if backlog >= self.AUDIO_BACKLOG_WARN_S and not dropped:
                parts.append(f"decoding fell {backlog:.1f}s behind")
            # v0.9.43: say WHERE the time went, so the cause is visible in a report
            diag = []
            if busy is not None and span > 0:
                diag.append(f"decoder working {100 * busy / span:.0f}% of the time"
                            + (f" (its own CPU work {100 * dcpu / span:.0f}%)" if dcpu is not None else ""))
            if span > 0:
                diag.append(f"SARA FM used {100 * cpu_used / span:.0f}% of one CPU core")
            if stall:
                diag.append(f"longest window freeze {stall:.1f}s")
            if drop:
                diag.append(App._dropout_text(drop))
            hint = App._health_hint(busy, cpu_used, stall, span, dcpu)
            got = getattr(getattr(self, "engine", None), "rx_buffer_frames", None)
            if not isinstance(got, int):
                got = None
            # A stand-in "self" in a test has no _rx_buffer_frames, and this
            # runs on a timer with nobody at the window: an exception here ends
            # in a message box waiting for a click that never comes.
            try:
                asked = self._rx_buffer_frames()
            except Exception:
                asked = audio_io.RX_BUFFER_FRAMES
            hint += App._buffer_hint(
                overruns=overruns,
                have_engine=getattr(self, "engine", None) is not None,
                asked=asked,
                got=got,
                no_coded=bool(getattr(self, "no_coded_var", None) is not None
                              and self.no_coded_var.get()))
            self._log("WARNING: this PC is not keeping up with the audio (" + ", ".join(parts)
                      + " in the last 10 s). Frames can be lost. [" + "; ".join(diag) + "] " + hint)

    @staticmethod
    def _dropout_text(d: dict) -> str:
        """v0.9.97: the figures that tell WHERE a dropout came from."""
        per = d.get("callback_period", 0.0)
        gap, cbt, th, dec = (d.get("callback_gap", 0.0), d.get("callback_time", 0.0),
                             d.get("thread_stall", 0.0), d.get("decode_time", 0.0))
        txt = (f"sound card deliveries: longest gap {gap:.2f}s (normal {per:.2f}s), slowest hand-over "
               f"{cbt * 1000:.0f} ms; SARA FM's threads held up at most {th * 1000:.0f} ms; "
               f"longest single decode {dec:.2f}s")
        lag = d.get("level_lag", 0.0)
        if lag > 0.25:
            txt += f"; carrier sense ran up to {lag:.2f}s behind the audio"
        if cbt > 0.5 * per:
            txt += " -> taking the audio from the sound card was slow inside SARA FM"
        elif th > 0.5 * per:
            txt += " -> SARA FM's own threads were stalled"
        elif gap > 1.5 * per:
            txt += " -> Windows or the sound driver delivered late (SARA FM was ready)"
        return txt

    def _on_clock_fix(self, total_ppm: float):
        """Decode thread: the receiver is now undoing a sound-card clock offset."""
        def gui():
            last = getattr(self, "_clock_logged", 0.0)
            self._clock_ppm = total_ppm
            if abs(total_ppm - last) < 300:
                return
            self._clock_logged = total_ppm
            if abs(total_ppm) < 300:
                self._log("Sound-card clock: correction dropped -- frames kept failing with it "
                          "(v0.9.59 watchdog)." if abs(last) >= 300 else
                          "Sound-card clock: no correction needed for this station.")
                return
            self._log(f"Sound-card clock: the station on the air runs {abs(total_ppm) / 10000:.2f}% "
                      f"{'slow' if total_ppm > 0 else 'fast'} relative to this PC ({total_ppm:+.0f} ppm) "
                      f"-- corrected. (Cheap USB sound dongles do this; VARA FM copes too. Beyond "
                      f"about 0.6-0.8% a better USB interface is the fix.)")
        try:
            self.after(0, gui)
        except Exception:
            pass

    RX_RECORD_S = 60.0
    # v0.9.179: long enough for a whole Winlink session by another modem.
    # Field (DW1IRF, 2026-11-30): a VARA FM connection carrying 15 kB runs
    # 92-100 seconds door to door, so 60 s cannot capture one, and the point
    # of recording is to see a complete connection -- its ladder climb, its
    # transmission lengths and its turnarounds -- not a fragment.
    RX_RECORD_LONG_S = 240.0

    def _start_rx_recording_long(self):
        self._start_rx_recording(self.RX_RECORD_LONG_S)

    def _start_rx_recording(self, seconds=None):
        """v0.9.47: save a WAV of what the sound card receives, so a link that
        works in VARA FM but not here can be analysed exactly (clock, level,
        distortion, filtering) instead of guessed at."""
        if self.engine is None or not hasattr(self.engine, "start_recording"):
            messagebox.showinfo("Record received audio", "Press Start first.")
            return
        secs = float(seconds or self.RX_RECORD_S)
        self.engine.start_recording(secs)
        self._log(f"Recording {secs:.0f} s of received audio ({secs * 2 * ofdm.SAMPLE_RATE / 1e6:.0f} MB) "
                  f"-- start the connection now. Raw sound-card audio, before RX gain. "
                  f"The file goes to the log folder.")

    def _check_rx_recording(self):
        e = self.engine
        if e is None or not hasattr(e, "take_recording"):
            return
        data = e.take_recording()
        if data is None:
            return
        import wave
        import numpy as np
        call = self.call_var.get().strip().upper() or "NOCALL"
        d = getattr(self.session_log, "dir", None) or app_dir()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"SARA-FM_rx_{log_bundle.safe_call(call)}_{time.strftime('%Y-%m-%d_%H%M%S')}.wav")
        try:
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(ofdm.SAMPLE_RATE)
                w.writeframes((np.clip(data, -1, 1) * 32767).astype(np.int16).tobytes())
            self._log(f"Received audio saved: {path}  ({len(data) / ofdm.SAMPLE_RATE:.0f} s) -- send it to the sysop.")
            # v0.9.127: tell the web page where it is, so a headless station
            # can hand the file over without anyone reaching the Pi's disk.
            web = getattr(self, "web", None)
            if web is not None:
                try:
                    web._recording_path = path
                except Exception:
                    pass
        except OSError as ex:
            self._log(f"Could not save the recording: {ex}")

    CPU_EVERY_S = 1.0
    CPU_CORES = max(1, os.cpu_count() or 1)

    def _update_cpu(self, now: float | None = None):
        """v0.9.44: SARA FM's share of this PC (all cores, like VARA FM's CPU
        gauge) and the decoder's load (it runs on one core: near 100% means
        it is about to fall behind). Smoothed over a few seconds; the peak of
        the last minute goes into reports."""
        now = time.time() if now is None else now
        last = getattr(self, "_cpu_last", None)
        cpu = time.process_time()
        dec = getattr(self.engine, "decode_busy_total_s", None) if self.engine is not None else None
        dcpu = getattr(self.engine, "decode_cpu_total_s", None) if self.engine is not None else None
        gui = time.thread_time()          # v0.9.53: this (window) thread's own CPU
        if last is None or len(last) < 5:
            self._cpu_last = (now, cpu, dec, dcpu, gui)
            return
        t0, c0, d0, dc0, g0 = last
        span = now - t0
        if span < self.CPU_EVERY_S:
            return
        self._cpu_last = (now, cpu, dec, dcpu, gui)
        brk = getattr(self, "_cpu_brk", None)
        if brk is None:
            brk = self._cpu_brk = collections.deque(maxlen=60)
        brk.append((span, cpu - c0,
                    (dec - d0) if (dec is not None and d0 is not None) else 0.0,
                    (dcpu - dc0) if (dcpu is not None and dc0 is not None) else 0.0,
                    gui - g0))
        pct = max(0.0, 100.0 * (cpu - c0) / span / self.CPU_CORES)
        dpct = (max(0.0, 100.0 * (dec - d0) / span) if (dec is not None and d0 is not None) else None)
        ema = getattr(self, "_cpu_pct", None)
        self._cpu_pct = pct if ema is None else 0.5 * pct + 0.5 * ema
        if dpct is not None:
            de = getattr(self, "_dec_pct", None)
            self._dec_pct = dpct if de is None else 0.5 * dpct + 0.5 * de
        else:
            self._dec_pct = None
        hist = getattr(self, "_cpu_hist", None)
        if hist is None:
            hist = self._cpu_hist = collections.deque(maxlen=60)
        hist.append((pct, dpct or 0.0))
        bar = getattr(self, "cpu_bar", None)
        if bar is not None:
            try:
                bar.set(self._cpu_pct, self._dec_pct)
            except tk.TclError:
                pass

    def _cpu_summary(self) -> str:
        hist = getattr(self, "_cpu_hist", None)
        if not hist:
            return "not measured yet"
        cur = getattr(self, "_cpu_pct", 0.0) or 0.0
        dec = getattr(self, "_dec_pct", None)
        out = (f"SARA FM {cur:.0f}% of this PC now (peak {max(h[0] for h in hist):.0f}% in the last "
               f"minute, {self.CPU_CORES} cores)"
               + (f"; decoder {dec:.0f}% of one core (peak {max(h[1] for h in hist):.0f}%)"
                  if dec is not None else ""))
        b = App.cpu_breakdown(getattr(self, "_cpu_brk", None))
        return out + ("\n              " + b if b else "")

    @staticmethod
    def cpu_breakdown(brk) -> str:
        """v0.9.53: where SARA FM's CPU went over the last minute, in % of one core."""
        if not brk:
            return ""
        span = sum(b[0] for b in brk)
        if span <= 0:
            return ""
        proc, dbusy, dcpu, gui = (sum(b[i] for b in brk) for i in (1, 2, 3, 4))
        if dcpu <= 0 and dbusy > 0:
            return ""
        other = max(0.0, proc - dcpu - gui)
        wait = max(0.0, dbusy - dcpu)
        pc = lambda v: 100 * v / span
        return (f"last minute, % of one core: decoder work {pc(dcpu):.0f}%, window {pc(gui):.0f}%, "
                f"audio/bridge/other {pc(other):.0f}%; decoder waited for a free core {pc(wait):.0f}%")

    def _on_slow_pc_change(self):
        on = self.slow_pc_var.get()
        self._apply_lite(on)
        self._save_settings()
        self._log(f"Slow PC mode {'ON' if on else 'off'}: audio buffer "
                  f"{audio_io.RX_BUFFER_FRAMES_LARGE if on else audio_io.RX_BUFFER_FRAMES} samples"
                  + (", meters 4x a second without needle swing, shorter on-screen log" if on else "")
                  + (" -- the buffer changes when you close this window (SARA FM restarts)." if self.engine is not None else "."))

    # v0.9.83: what Slow PC mode lightens in the window. Field (DV1OTT,
    # 0.9.79): its window used 13-23% of a core -- more than decoding -- and
    # froze for up to 0.6 s, while sound-card input was being lost.
    LITE_POLL_EVERY = 3          # meters, DCD text, status: every 3rd 100 ms poll
    LITE_LOG_MAX, LITE_LOG_KEEP = 500, 300

    def _apply_caps(self):
        """v0.9.85: 'No C modes' asks other stations not to send the coded
        modes here (the most work to decode); they use QPSK Wide / 16QAM
        Wide instead. Only for PCs that still lose sound-card input."""
        ls = getattr(self, "link_stats", None)
        nc = getattr(self, "no_coded_var", None)
        if ls is not None:
            off = nc is not None and nc.get()
            ls.my_caps = link_adapt.MY_CAPS & ~(link_adapt.CAP_CODED if off else 0)

    def _on_no_coded_change(self):
        self._apply_caps()
        self._save_settings()
        self._log("Other stations are now asked NOT to send the coded (C) modes here -- their next "
                  "link report from this station tells them." if self.no_coded_var.get() else
                  "Other stations may send the coded (C) modes here again.")

    def _apply_lite(self, on: bool):
        gauges.AnalogMeter.LITE = bool(on)
        self._lite = bool(on)
        self._apply_caps()
        # Python hands the interpreter between threads every 5 ms by default;
        # 1 ms lets the sound-card callback in sooner while the decoder or the
        # window is busy (the callback itself needs well under 1 ms).
        try:
            sys.setswitchinterval(0.001 if on else 0.005)
        except Exception:
            pass
        if on:
            try:
                n = int(self.log_box.index("end-1c").split(".")[0])
                if n > self.LITE_LOG_KEEP:
                    self.log_box.configure(state="normal")
                    self.log_box.delete("1.0", f"{n - self.LITE_LOG_KEEP}.0")
                    self.log_box.configure(state="disabled")
            except Exception:
                pass

    def _rx_buffer_frames(self) -> int:
        return (audio_io.RX_BUFFER_FRAMES_LARGE if getattr(self, "slow_pc_var", None) is not None
                and self.slow_pc_var.get() else audio_io.RX_BUFFER_FRAMES)

    @staticmethod
    def _buffer_hint(overruns, have_engine, asked, got, no_coded) -> str:
        """What to advise when sound-card input is being lost.

        0.9.184, field (DW1IRF's Pi, 2026-12-02): the operator was told
        "TIP: tick Slow PC mode" in every one of eight warnings -- while
        slow_pc_buffer was already true in the settings file, the box was
        ticked, and the station had just been restarted. The advice was
        unfollowable, and the log had said why at startup:

            Audio buffer: 2048 samples (43 ms). A longer one loses audio on a
            USB sound interface here, so Slow PC mode does not enlarge it.

        SARA FM asked PortAudio for 16384 frames and the CM108 gave 2048. The
        old test was "did the engine end up with a large buffer?", which is
        false both when the operator has not switched Slow PC mode on and when
        they have and the interface refused it. Those need opposite advice: in
        the first case there is slack to be had, in the second there is none
        and saying so stops an operator chasing a setting that cannot help.

        Judged by what was ASKED for, not by what the interface granted.
        """
        if not (overruns and have_engine):
            return ""
        if asked < audio_io.RX_BUFFER_FRAMES_LARGE:
            return (" TIP: tick Settings > SARA Setup > 'Slow PC mode' and close the window -- "
                    "4x more slack for the sound card and a lighter window.")
        if got is not None and got < audio_io.RX_BUFFER_FRAMES_LARGE:
            # Asked for and refused: do not point at the checkbox again.
            out = (" Slow PC mode is on, but this sound interface would not take a larger "
                   "buffer -- it gave " + str(got) + " samples (" + str(round(got / 48)) +
                   " ms), which is all it will hand over, so there is no more slack to add "
                   "here. The audio is arriving late from the interface itself: a different "
                   "USB sound interface, or the interface straight into the machine rather "
                   "than through a hub, is what would change it.")
            if not no_coded:
                out += (" If frames are actually being lost, 'No C modes' "
                        "(Settings > SARA Setup > Link) asks others for the easier modes.")
            return out
        if not no_coded:
            return (" Slow PC mode is already on: if this keeps happening while 'C' mode frames "
                    "arrive, also tick 'No C modes' (Settings > SARA Setup > Link).")
        return ""

    @staticmethod
    def _health_hint(busy, cpu_used, stall, span, dcpu=None) -> str:
        """v0.9.43: the likely cause, from where the time went.
        v0.9.53: `dcpu` = the decoder thread's own CPU time. When the decoder
        was "busy" far longer than it actually computed, it was waiting for a
        free core -- the PC is shared out, not SARA FM being slow."""
        if span <= 0:
            return ""
        if stall is not None and stall >= 1.0:
            return ("The SARA FM window itself froze -- something in it was slow; please send "
                    "this report to the sysop.")
        if (busy is not None and dcpu is not None and busy / span >= 0.25
                and dcpu < 0.6 * busy):
            return (f"Most of the decoder's time was spent WAITING for a free CPU core "
                    f"({100 * (busy - dcpu) / span:.0f}% waiting, {100 * dcpu / span:.0f}% working): other "
                    f"programs (VARA FM, BPQ32, Windows) were using the cores. Fewer programs on this PC, "
                    f"or a faster PC, fixes it; SARA FM settings won't.")
        if busy is not None and busy / span >= 0.6:
            return ("The decoder itself is busy. If frames were arriving in 16QAM/64QAM 'C' modes, "
                    "untick 'Auto may use 64QAM' or use QPSK Wide; if nothing was on the air, "
                    "please send this report to the sysop.")
        # v0.9.102: a Raspberry Pi has no antivirus, no VARA and no Windows
        # power plan -- the first Pi in the field was told to close all three.
        if not sys.platform.startswith("win"):
            if cpu_used / span < 0.5:
                return ("SARA FM wasn't busy -- the sound card's audio arrived late. On a "
                        "Raspberry Pi this is usually the USB audio interface needing more "
                        "slack: tick 'Slow PC mode' (Setup). A powered hub, or the interface "
                        "straight into the Pi rather than through a hub, also helps.")
            return ("Close other busy programs. On a Raspberry Pi, tick 'Slow PC mode' (Setup) "
                    "and keep the sound interface off a shared USB hub.")
        if cpu_used / span < 0.5:
            return ("SARA FM wasn't busy -- other programs or Windows held the PC up (antivirus "
                    "scan, updates, browser, VARA/BPQ32). Close what you can; on a laptop, plug in "
                    "the charger and use a High performance power plan.")
        return ("Close other busy programs; on a laptop, plug in the charger and use a High "
                "performance power plan.")

    def _test_ptt(self):
        v = getattr(self, "vara", None)
        if v is not None and v.running:                         # v0.9.194
            self._log("Not testing PTT: VerityRF has the radio in VARA mode. Stop, or switch the "
                      "Modem to SARA (Settings > Devices), then test.")
            return
        """Key PTT for 2 seconds so the radio or its LED can be watched.

        v0.9.189, field (DU2UXH, Windows, 0.9.183): "sinubukan ko lahat ung
        option under PTT" -- every PTT option tried, none keyed, while the
        same radio keyed fine under UZ7HO and VARA.

        The cause was this button, not his setup. It used to open its OWN PTT
        controller, "independent of Start/engine". But the engine opens the
        PTT controller when it starts and holds it until it stops, and a COM
        port on Windows is EXCLUSIVE -- so while SARA FM was running with RTS
        or DTR, this test asked Windows for a port SARA FM itself already
        held, and was refused. Every serial option failed the same way, which
        is exactly what it looks like when nothing works at all.

        On Linux a second open of the same tty usually succeeds, since
        nothing sets TIOCEXCL, which is why a year of Raspberry Pi testing
        never showed it.

        So when the engine is running, the test now keys the engine's own
        controller instead of competing with it.
        """
        method = self.ptt_var.get()
        eng = getattr(self, "engine", None)
        eng_ptt = getattr(eng, "ptt", None) if eng is not None else None
        if eng_ptt is not None and getattr(eng_ptt, "method", None) == method:
            if self._session_busy():
                self._log("Not testing PTT: a Winlink session is moving data.")
                return
            self._log(f"Testing PTT via {method} (the running modem's own) "
                      f"for 2s -- watch the radio/LED...")

            def worker_live():
                try:
                    eng_ptt.ptt_on()
                    time.sleep(2.0)
                finally:
                    try:
                        eng_ptt.ptt_off()
                    except Exception as e:
                        self._log(f"PTT release FAILED: {e}")
                        return
                    self._log("PTT test done (keyed and released).")

            threading.Thread(target=worker_live, daemon=True).start()
            return

        kwargs = {}
        if method == PTT_CM108:
            if not self._ra_boards:
                self._refresh_ra_boards()
            if not self._ra_boards:
                messagebox.showerror("RA-Board not found", "No CM108/RA-Board detected.")
                return
            sel = self.ra_board_combo.current()
            sel = sel if sel >= 0 else 0
            _, path, _ = self._ra_boards[sel]
            # v0.9.193: the list above is from the last Detect. After an
            # interface is swapped or Windows renumbers it, that path is gone,
            # and the test would open nothing -- or, before follow_renumbered,
            # fail to release. Follow the board if it can be told apart;
            # otherwise re-detect and ask, rather than guess which radio.
            try:
                now = [p for _, p, _ in enumerate_ra_boards()]
            except Exception:
                now = []
            moved = follow_renumbered(path, [p for _, p, _ in self._ra_boards], now)
            if moved is None:
                self._refresh_ra_boards()
                self._log("Not testing PTT: the RA-Board chosen in Settings is no longer where it "
                          "was on USB. Pick the RA-Board again (Settings > Devices) and test again.")
                return
            if moved != path:
                self._ra_boards[sel] = (self._ra_boards[sel][0], moved, self._ra_boards[sel][2])
                self._log(f"{self._ra_boards[sel][0]} came back on USB under a new name; testing it there.")
                path = moved
            pin_label = self.gpio_pin_var.get()
            kwargs["ra_board_path"] = path
            kwargs["gpio_pin"] = int(pin_label.split("(")[1].rstrip(")"), 16)
            self._log(f"Testing PTT: {pin_label} on {self._ra_boards[sel][0]} — "
                       f"watch the radio/LED for 2s...")
        else:
            extra = self._serial_ptt_kwargs(method)
            if extra is None:
                return
            kwargs.update(extra)
            if "civ_address" in extra:
                where = f"{extra['port']} CI-V addr {extra['civ_address']:02X}"
            elif "hamlib_host" in extra:
                where = f"rigctld at {extra['hamlib_host']}:{extra['hamlib_port']}"
            else:
                where = extra.get("port") or (f"GPIO {extra['pi_gpio_pin']}"
                                              if "pi_gpio_pin" in extra else "")
            self._log(f"Testing PTT via {method}{' on ' + where if where else ''} for 2s...")

        if getattr(self, "radio_lock_name", ""):                    # v0.9.216
            kwargs.update(radio_lock=self.radio_lock_name, log=self._log_from_thread)

        def worker():
            ptt = PTTController(method=method, **kwargs)
            try:
                ptt.open()
                ptt.ptt_on()
                time.sleep(2.0)
                ptt.ptt_off()
                self.after(0, lambda: (self._log("PTT test done."), self._report_slow_hid()))
            except Exception as e:
                self._report_error("PTT test failed", e)
            finally:
                try:
                    ptt.close()
                except Exception:
                    pass
                # v0.9.193: this controller used to be dropped here even when
                # its release had failed -- the radio left keyed, with nothing
                # retrying and nothing in the log to say so.
                if ptt.release_failed:
                    self.after(0, lambda: self._adopt_stuck_ptt(ptt, "the PTT test"))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_tx_delay(self) -> int:
        """Validate the TX delay field and, if the engine is running, apply it
        live (no reconnect needed). Returns the value to use either way."""
        raw = self.tx_delay_var.get().strip()
        try:
            ms = int(raw)
            if ms < 0:
                raise ValueError
        except ValueError:
            self._log(f"TX delay '{raw}' is not valid; keeping "
                       f"{self.engine.tx_lead_ms if self.engine else audio_io.DEFAULT_TX_LEAD_MS} ms")
            ms = self.engine.tx_lead_ms if self.engine else audio_io.DEFAULT_TX_LEAD_MS
            self.tx_delay_var.set(str(ms))
            return ms
        if self.engine:
            self.engine.tx_lead_ms = ms
            self._log(f"TX delay set to {ms} ms")
        return ms

    # ── connect / disconnect ─────────────────────────────────────────
    # ── audio levels (v0.6.5) ────────────────────────────────────────
    def _levels(self) -> tuple[float, float]:
        """(rx_gain_linear, tx_level) from the GUI fields, clamped; falls
        back to safe values on a half-typed or invalid entry."""
        try:
            db = max(-20.0, min(40.0, float(self.rx_gain_db_var.get())))
        except (ValueError, tk.TclError):
            db = 0.0
        try:
            pct = max(5.0, min(100.0, float(self.tx_level_var.get())))
        except (ValueError, tk.TclError):
            pct = audio_io.DEFAULT_TX_LEVEL * 100
        return 10 ** (db / 20.0), pct / 100.0

    def _apply_levels(self):
        if self.engine:
            self.engine.rx_gain, self.engine.tx_level = self._levels()

    # ── saved settings (v0.6.5) ──────────────────────────────────────
    # Without these, every start (and every gateway reboot) meant
    # re-selecting devices, PTT, GPIO, TX delay, mode and levels by hand.
    # Stored next to the program (see app_dir()). Audio devices are
    # matched by NAME, not list position: Windows often renumbers them
    # after a reboot or USB replug.
    _SETTINGS_FILE = "sara_pp_settings.json"

    def _settings_path(self) -> str:
        return os.path.join(app_dir(), self._SETTINGS_FILE)

    @staticmethod
    def _dev_name(entry: str) -> str:
        """'2: Microphone (USB PnP Sound Devic' -> 'Microphone (USB PnP Sound Devic'"""
        return entry.split(":", 1)[1].strip() if ":" in entry else entry.strip()

    def _settings_dict(self) -> dict:
        return {
            "callsign": self.call_var.get().strip(),
            "target": self.target_var.get().strip(),
            "modulation": self.modulation_var.get(),
            "mode": self.mode_var.get(),
            "kiss_port": self.kiss_port_var.get().strip(),
            "remote_kiss": bool(self.remote_kiss_var.get()),
            "dcd_mode": self._dcd_mode_code(),
            "kiss_allow": self.kiss_allow_var.get().strip(),
            "input_device": self._dev_name(self.in_dev_var.get()),
            "output_device": self._dev_name(self.out_dev_var.get()),
            "ptt": self.ptt_var.get(),
            "ra_board": self.ra_board_var.get(),
            "gpio_pin": self.gpio_pin_var.get(),
            "serial_port": self.serial_port_var.get().strip() if hasattr(self, "serial_port_var") else "",
            "pi_gpio_pin": self.pi_gpio_var.get().strip() if hasattr(self, "pi_gpio_var") else "",
            "civ_address": (self.civ_addr_var.get().strip()
                            if hasattr(self, "civ_addr_var") else ""),
            "civ_baud": (self.civ_baud_var.get().strip()
                         if hasattr(self, "civ_baud_var") else ""),
            "hamlib_host": (self.hamlib_host_var.get().strip()
                            if hasattr(self, "hamlib_host_var") else ""),
            "hamlib_port": (self.hamlib_port_var.get().strip()
                            if hasattr(self, "hamlib_port_var") else ""),
            "tx_delay_ms": self.tx_delay_var.get().strip(),
            "rx_gain_db": self.rx_gain_db_var.get().strip(),
            "tx_level_pct": self.tx_level_var.get().strip(),
            "allow_qam64": bool(self.allow64_var.get()) if hasattr(self, "allow64_var") else True,
            "slow_pc_buffer": bool(self.slow_pc_var.get()) if hasattr(self, "slow_pc_var") else False,
            "no_coded_modes": bool(self.no_coded_var.get()) if hasattr(self, "no_coded_var") else False,
            "scatter_bit_order": bool(self.scatter_var.get()) if hasattr(self, "scatter_var") else False,
            "targets": [list(t) for t in getattr(self, "targets", [])],
            "view": getattr(self, "_view", "full"),
            "gauge_title": self.gauge_title_var.get().strip() if hasattr(self, "gauge_title_var") else "",
            "gauge_style": getattr(self, "_gauge_style", "flex"),                    # v0.9.202
            "auto_once_done": bool(getattr(self, "_auto_once_done", False)),          # v0.9.203
            "digipeater": bool(self.digi_var.get()) if hasattr(self, "digi_var") else False,
            "digi_alias": self.digi_alias_var.get().strip() if hasattr(self, "digi_alias_var") else "",
            "ping_also": self.ping_also_var.get().strip() if hasattr(self, "ping_also_var") else "",   # v0.9.218
            "show_advanced": bool(self.advanced_var.get()) if hasattr(self, "advanced_var") else False,  # v0.9.221
            "gateway_direct": bool(self.gw_direct_var.get()) if hasattr(self, "gw_direct_var") else True,
            "update_check": bool(self.update_check_var.get()) if hasattr(self, "update_check_var") else True,
            "auto_level": bool(self.auto_level_var.get()) if hasattr(self, "auto_level_var") else True,   # v0.9.239
            "level_offsets": App._ll(self).to_dict() if App._ll(self) is not None else {},
            "level_floors": App._ll(self).floors() if App._ll(self) is not None else {},      # v0.9.242
            "gateway": bool(self.gateway_var.get()) if hasattr(self, "gateway_var") else False,
            "chat_serve": bool(self.chat_serve_var.get()) if hasattr(self, "chat_serve_var") else False,
            "chat_port": self.chat_port_var.get().strip() if hasattr(self, "chat_port_var") else "",
            "chat_use_remote": bool(self.chat_use_remote_var.get()) if hasattr(self, "chat_use_remote_var") else False,
            "chat_remote_host": self.chat_remote_host_var.get().strip() if hasattr(self, "chat_remote_host_var") else "",
            "chat_remote_port": self.chat_remote_port_var.get().strip() if hasattr(self, "chat_remote_port_var") else "",
            "modem_mode": App._modem_mode(self),                                       # v0.9.194
            "verityrf_path": self.verityrf_path_var.get().strip() if hasattr(self, "verityrf_path_var") else "",
            "vara_port": self.vara_port_var.get().strip() if hasattr(self, "vara_port_var") else "",   # v0.9.195
            "vara_use_sara": bool(self.vara_use_sara_var.get()) if hasattr(self, "vara_use_sara_var") else True,
            "vara_remote": bool(self.vara_remote_var.get()) if hasattr(self, "vara_remote_var") else False,
            "vara_on_call": App._vara_on_call(self),                                  # v0.9.225
            "vara_drive": self.vara_drive_var.get().strip() if hasattr(self, "vara_drive_var") else "",   # v0.9.208
            "vara_drives": dict(getattr(self, "vara_drives", {}) or {}),     # v0.9.218: per station
            # v0.9.216: volunteer station or PAREDN gateway (gateway_role)
            "station_role": getattr(self, "station_role", None) or gateway_role.ROLE_VOLUNTEER,
            "own_vrf_bw": getattr(self, "own_vrf_bw", "narrow"),                      # v0.9.243
            "radio_lock": getattr(self, "radio_lock_name", "") or "",
            "watch_verityrf": bool(getattr(self, "watch_verityrf", False)),
            "radio_number": int(getattr(self, "radio_number", 1) or 1),             # v0.9.235
        }

    def _save_settings(self):
        App._cache_vara_drive(self)          # v0.9.218: the VARA port's thread reads it
        path = self._settings_path()
        try:
            tmp = path + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(self._settings_dict(), fh, indent=2)
            os.replace(tmp, path)
        except OSError as e:
            self._log(f"Could not save settings to {path}: {e}")

    def _select_device(self, combo, var, saved_name: str, label: str):
        if not saved_name:
            return
        values = list(combo["values"])
        for v in values:
            if self._dev_name(v) == saved_name:
                var.set(v)
                return
        # v0.9.32: saved from another audio API's list -- still offer it
        want_in = label == "input"
        for i, name, ic, oc, rate in getattr(self, "_all_devices", []):
            if name.strip() == saved_name and (ic > 0 if want_in else oc > 0):
                v = f"{i}: {name}"
                combo["values"] = values + [v]
                var.set(v)
                return
        self._log(f"Saved {label} device '{saved_name}' not found -- "
                   f"check the USB audio interface, then pick it manually.")

    def _load_settings(self):
        path = self._settings_path()
        try:
            with open(path) as fh:
                st = json.load(fh)
        except FileNotFoundError:
            if hasattr(self, "modem_mode_var"):
                App._apply_radio(self, {})         # v0.9.235: the station's first or second radio
                App._apply_role(self, {})          # v0.9.216: a first install's role
            return
        except (OSError, ValueError) as e:
            self._log(f"Settings file unreadable ({e}); using defaults.")
            return
        simple = [("callsign", self.call_var), ("target", self.target_var),
                  ("modulation", self.modulation_var), ("kiss_port", self.kiss_port_var),
                  ("tx_delay_ms", self.tx_delay_var), ("rx_gain_db", self.rx_gain_db_var),
                  ("tx_level_pct", self.tx_level_var), ("gpio_pin", self.gpio_pin_var)]
        simple += [(k, getattr(self, a)) for k, a in (("serial_port", "serial_port_var"),   # v0.9.81
                                                      ("pi_gpio_pin", "pi_gpio_var"),
                                                      ("civ_address", "civ_addr_var"),      # v0.9.190
                                                      ("civ_baud", "civ_baud_var"),
                                                      ("hamlib_host", "hamlib_host_var"),   # v0.9.189
                                                      ("hamlib_port", "hamlib_port_var"))
                   if hasattr(self, a)]
        for key, var in simple:
            if st.get(key) not in (None, ""):
                var.set(str(st[key]))
        if st.get("dcd_mode") in self.DCD_LABELS:
            self.dcd_mode_var.set(self.DCD_LABELS[st["dcd_mode"]])
        if isinstance(st.get("remote_kiss"), bool):
            self.remote_kiss_var.set(st["remote_kiss"])
        if isinstance(st.get("allow_qam64"), bool) and hasattr(self, "allow64_var"):
            self.allow64_var.set(st["allow_qam64"])
        if isinstance(st.get("slow_pc_buffer"), bool) and hasattr(self, "slow_pc_var"):
            self.slow_pc_var.set(st["slow_pc_buffer"])
            self._apply_lite(st["slow_pc_buffer"])
        if isinstance(st.get("no_coded_modes"), bool) and hasattr(self, "no_coded_var"):
            self.no_coded_var.set(st["no_coded_modes"])
        if isinstance(st.get("scatter_bit_order"), bool) and hasattr(self, "scatter_var"):
            self.scatter_var.set(st["scatter_bit_order"])
            self._on_scatter_change()
            self._apply_caps()
            self._apply_allow64()
        if st.get("kiss_allow"):
            self.kiss_allow_var.set(st["kiss_allow"])
        if st.get("view") in ("full", "gauges") and hasattr(self, "gauge_row"):
            self.after(200, lambda v=st["view"]: self._apply_view(v))
        tl = st.get("targets")
        if isinstance(tl, list) and hasattr(self, "target_combo"):
            self.targets = [[str(t[0]).upper(), str(t[1]) if len(t) > 1 else "",
                             t[2] if len(t) > 2 and isinstance(t[2], dict) else None]
                            for t in tl if isinstance(t, (list, tuple)) and t]
            self._refresh_target_list()
            self._show_target_location()
        self.mode_var.set("bpq")          # v0.9.36: an old "pingpong" setting is ignored
        if isinstance(st.get("gauge_title"), str) and hasattr(self, "gauge_title_var"):
            self.gauge_title_var.set(st["gauge_title"])
        if st.get("gauge_style") in gauges.GAUGE_STYLES and st["gauge_style"] != getattr(self, "_gauge_style", None) \
                and hasattr(self, "gauge_row"):                                    # v0.9.202
            App._make_gauges(self, st["gauge_style"])
            if hasattr(self, "gauge_style_var"):
                self.gauge_style_var.set(st["gauge_style"])
        if hasattr(self, "digi_var"):
            self.digi_var.set(bool(st.get("digipeater", False)))
            self.digi_alias_var.set(str(st.get("digi_alias", "") or ""))
        if hasattr(self, "ping_also_var"):                                      # v0.9.218
            self.ping_also_var.set(str(st.get("ping_also", "") or ""))
        if hasattr(self, "advanced_var"):                                       # v0.9.221
            self.advanced_var.set(bool(st.get("show_advanced", False)))
            App._apply_advanced(self)
        if hasattr(self, "gw_direct_var"):
            self.gw_direct_var.set(bool(st.get("gateway_direct", True)))
            if hasattr(self, "update_check_var"):
                self.update_check_var.set(bool(st.get("update_check", True)))
            if hasattr(self, "auto_level_var"):                                   # v0.9.239
                self.auto_level_var.set(bool(st.get("auto_level", True)))
            if App._ll(self) is not None:
                self.level_loop.load(st.get("level_offsets") or {})
                self.level_loop.load_floors(st.get("level_floors") or {})          # v0.9.242
                App._apply_auto_level(self)
        if hasattr(self, "gateway_var"):
            self.gateway_var.set(bool(st.get("gateway", False)))
        if hasattr(self, "chat_serve_var"):
            self.chat_serve_var.set(bool(st.get("chat_serve", False)))
            self.chat_port_var.set(str(st.get("chat_port") or chat_remote.DEFAULT_PORT))
            self.chat_remote_host_var.set(str(st.get("chat_remote_host", "") or ""))
            self.chat_remote_port_var.set(str(st.get("chat_remote_port") or chat_remote.DEFAULT_PORT))
            self.chat_use_remote_var.set(bool(st.get("chat_use_remote", False)))
            if self.chat_use_remote_var.get():
                self.after(500, self._apply_remote_chat)
        if hasattr(self, "modem_mode_var"):                                    # v0.9.194
            if st.get("modem_mode") in vara_mode.MODES:
                self.modem_mode_var.set(st["modem_mode"])
            self.verityrf_path_var.set(str(st.get("verityrf_path", "") or ""))
            if hasattr(self, "vara_port_var"):                                 # v0.9.195
                self.vara_port_var.set(str(st.get("vara_port") or vara_mode.DEFAULT_VARA_PORT))
                self.vara_use_sara_var.set(bool(st.get("vara_use_sara", True)))
                self.vara_remote_var.set(bool(st.get("vara_remote", False)))
                if "vara_on_call" in st and hasattr(self, "vara_on_call_var"):        # v0.9.225
                    self.vara_on_call_var.set(bool(st["vara_on_call"]))
                if hasattr(self, "vara_drive_var"):                            # v0.9.208
                    self.vara_drive_var.set(str(st.get("vara_drive") or vara_mode.DEFAULT_VARA_DRIVE))
                App._load_vara_drives(self, st.get("vara_drives"))            # v0.9.218
            self.own_vrf_bw = "wide" if st.get("own_vrf_bw") == "wide" else "narrow"   # v0.9.243
            App._apply_radio(self, st)                                            # v0.9.235
            App._apply_role(self, st)                                             # v0.9.216
            App._auto_once(self, st)                                              # v0.9.203
        self._select_device(self.in_dev_combo, self.in_dev_var, st.get("input_device", ""), "input")
        self._select_device(self.out_dev_combo, self.out_dev_var, st.get("output_device", ""), "output")
        if st.get("ptt") in (PTT_VOX, PTT_CM108, PTT_RTS, PTT_DTR, PTT_PIGPIO,
                             PTT_CIV, PTT_HAMLIB):
            self.ptt_var.set(st["ptt"])
            self._on_ptt_method_change()          # runs RA-Board detection for CM108
            saved_board = st.get("ra_board", "")
            if saved_board and saved_board in list(self.ra_board_combo["values"]):
                self.ra_board_var.set(saved_board)
        self._log(f"Settings restored from {path}")

    def _running(self) -> bool:
        """v0.9.194: a modem is on the air -- SARA FM's own, or VerityRF."""
        v = getattr(self, "vara", None)
        return (getattr(self, "engine", None) is not None or bool(v is not None and v.running)
                or getattr(self, "door", None) is not None)

    def _toggle_connect(self):
        if not App._running(self):
            self._connect()
        else:
            self._disconnect()

    def _connect(self):
        if vara_mode.is_vara(App._modem_mode(self)):
            self._connect_vara()
            return
        if not self.call_var.get().strip():
            messagebox.showwarning("Callsign needed", "Enter your callsign first.")
            return
        in_idx = self._device_index(self.in_dev_var.get(), want_input=True)
        out_idx = self._device_index(self.out_dev_var.get(), want_input=False)
        if in_idx is None or out_idx is None:
            messagebox.showwarning(
                "Devices", "Pick an input and output device.\n\n"
                "If the lists are empty, press 'Find devices' first "
                "(Settings > Devices, or the Setup tab on the web page).")
            return
        ptt_kwargs = {}
        if self.ptt_var.get() == PTT_CM108:
            if not self._ra_boards:
                self._refresh_ra_boards()
            if not self._ra_boards:
                messagebox.showerror("RA-Board not found",
                                      "No CM108/RA-Board detected. Check the USB "
                                      "connection and click Detect, or pick a "
                                      "different PTT method.")
                return
            sel = self.ra_board_combo.current()
            sel = sel if sel >= 0 else 0
            _, path, _ = self._ra_boards[sel]
            ptt_kwargs["ra_board_path"] = path
            if len(self._ra_boards) > 1:
                # v0.9.42: field (DU3FS, two interfaces): with two boards it's easy
                # to send audio to one radio and key the other -- nothing goes out
                self._log(f"NOTE: {len(self._ra_boards)} RA-Boards connected; PTT uses "
                          f"{self.ra_board_var.get() or 'RA-Board-' + str(sel + 1)} and audio goes to "
                          f"'{self._dev_name(self.out_dev_var.get())}'. They must be the SAME interface: "
                          f"Settings > Devices > Test PTT (2s) and check that the right radio keys, and "
                          f"Test tone (10 s) there to check its audio reaches the other station.")
            # "GPIO4 (0x08)" -> 0x08
            pin_label = self.gpio_pin_var.get()
            ptt_kwargs["gpio_pin"] = int(pin_label.split("(")[1].rstrip(")"), 16)
        else:
            extra = self._serial_ptt_kwargs(self.ptt_var.get())
            if extra is None:
                return
            ptt_kwargs.update(extra)
        if getattr(self, "radio_lock_name", ""):                    # v0.9.216: a gateway's shared radio
            ptt_kwargs.update(radio_lock=self.radio_lock_name, log=self._log_from_thread)
        tx_lead_ms = self._apply_tx_delay()
        try:
            t_start = time.time()
            self.engine = AudioEngine(in_idx, out_idx, ptt_method=self.ptt_var.get(),
                                       ptt_kwargs=ptt_kwargs, tx_lead_ms=tx_lead_ms,
                                       rx_buffer_frames=self._rx_buffer_frames())
            # v0.9.105: what the engine really got (an int; a stand-in engine
            # in a test may have anything there, and this must not throw --
            # an exception here ends in a message box, which in a window with
            # nobody at it waits for a click that never comes)
            got = getattr(self.engine, "rx_buffer_frames", None)
            if not isinstance(got, int):
                got = self._rx_buffer_frames()
            if got != self._rx_buffer_frames():
                self._log(f"Audio buffer: {got} samples ({got / 48:.0f} ms). A longer one loses "
                          f"audio on a USB sound interface here, so Slow PC mode does not enlarge "
                          f"it -- the slack it is for is in SARA FM's own queues.")
            elif got != audio_io.RX_BUFFER_FRAMES:
                self._log(f"Audio buffer: large ({got} samples, {got / 48:.0f} ms) -- Slow PC setting.")
            t_ptt = time.time()
            self.engine.start()
            t_audio = time.time()
            if t_audio - t_start >= 3.0:          # v0.9.69: why Start "hangs"
                self._log(f"NOTE: Start took {t_audio - t_start:.0f} s -- PTT / RA-Board "
                          f"{t_ptt - t_start:.1f} s, sound card {t_audio - t_ptt:.1f} s. The window "
                          f"can't respond meanwhile (Windows may say 'Not Responding').")
            self._report_slow_hid()
        except Exception as e:
            # v0.9.101: AudioEngine.start() says which step failed and with
            # which device. Field (v0.9.100, first Pi): "Audio error: open
            # failed" was hidapi refusing the CM108 for want of permission,
            # with the sound card in perfect health -- an hour spent on the
            # wrong half of the problem.
            messagebox.showerror("Could not start SARA FM", str(e))
            self.engine = None
            return
        self._on_verbose_rx_change()  # apply current checkbox state to the new receiver
        try:
            self.engine.receiver.on_clock_fix = self._on_clock_fix     # v0.9.46
        except Exception:
            pass
        self._apply_levels()
        self._apply_dcd_mode()
        self._save_settings()          # a working configuration is worth keeping
        self.engine.on_carrier_wait = self._on_carrier_wait
        # v0.9.175: only scatter towards a station that has told us it
        # understands the ordering (link_adapt.CAP_SCATTER). Auto mode only --
        # a forced modulation stays exactly as the operator set it.
        self.engine.scatter_ok_for = (
            lambda dest: bool(self._auto()) and link_adapt.SCATTER_ENABLED
            and self.speed.peer_scatters(dest))
        # Fired at the real broadcast moment (see AudioEngine.transmit),
        # not when _bridge_transmit was merely called -- a transmission
        # that queued up behind others at _tx_lock needs its self-echo
        # recorded against when it actually went out, not when it was
        # first requested. Safe to wire unconditionally: in Ping/Pong
        # mode self_echo_filter is simply never consulted.
        self.engine.on_tx_start = self.self_echo_filter.record_sent
        self.engine.tx_filter = self._tx_filter                 # v0.9.61
        self.engine.min_clear_s = self._min_clear_s             # v0.9.66
        self.engine.relay_pending = lambda: self.relay_watch.pending(     # v0.9.61 / v0.9.70
            seen=getattr(self.engine, "_last_sara_evidence", None))
        self.engine.relay_give_up = self.relay_watch.give_up
        self.status_var.set(f"Running — {ofdm.SAMPLE_RATE} Hz")
        App._aprs_attach(self)                                  # v0.9.248
        self.connect_btn.configure(text="Stop")
        self._update_mode_controls()
        if not self.bridge:
            self._toggle_bridge()        # v0.9.36: the KISS bridge is always on while running
        self._run_sig = self._engine_sig()       # v0.9.89: what this start used
        self._run_started_s = time.monotonic()
        self._log(f"Started. {ofdm.NUM_CARRIERS} subcarriers, "
                   f"{ofdm.GROSS_BPS if hasattr(ofdm, 'GROSS_BPS') else ''}"
                   f" version {ofdm.VERSION}")
        if sys.platform.startswith("linux"):
            # v0.9.247 (DW3IRF, 23 Dec): a Stop/Start from the page ran on at
            # the RA-Board's factory levels -- only the program's own start
            # put the kept levels back. Each start of the modem does it now.
            try:
                App._mixer_tick(self, True, again=False)
            except Exception:
                pass
        if vara_mode.is_auto(App._modem_mode(self)):            # v0.9.199
            App._door_open(self)

    def _disconnect(self):
        d, self.door = getattr(self, "door", None), None        # v0.9.199: Auto's VARA port
        self._vara_inner = None
        self._auto_pending = False
        if d is not None:
            d.stop()
        if getattr(self, "vara", None) is not None:
            self._stop_vara()
        if self.autotune:
            self._log("Auto-Tune cancelled: audio stopped.")
            self.autotune = None
        if self.bridge:
            self._stop_bridge()
        if self.engine:
            p = getattr(self.engine, "ptt", None)
            self.engine.stop()
            self.engine = None
            if p is not None:                                   # v0.9.193
                self._adopt_stuck_ptt(p, "the stopped modem's PTT")
        self.status_var.set("Stopped")
        self.connect_btn.configure(text="Start")
        self._update_mode_controls()
        self._log("Stopped.")

    # ── VARA mode: VARA FM through the VerityRF engine (v0.9.194) ─────
    VARA_RESTART_DELAY_MS = 5000

    def _modem_mode(self) -> str:
        v = getattr(self, "modem_mode_var", None)
        try:
            m = v.get() if v is not None else vara_mode.MODE_SARA
        except Exception:
            m = vara_mode.MODE_SARA
        return m if m in vara_mode.MODES else vara_mode.MODE_SARA

    def _verityrf_explicit(self) -> str:
        v = getattr(self, "verityrf_path_var", None)
        try:
            return v.get().strip() if v is not None else ""
        except Exception:
            return ""

    def _verityrf_exe(self):
        return vara_mode.find_engine(self._verityrf_explicit(), app_dir())

    def _vara_use_sara(self) -> bool:
        v = getattr(self, "vara_use_sara_var", None)
        try:
            return bool(v.get()) if v is not None else True
        except Exception:
            return True

    def _vara_remote(self) -> bool:
        v = getattr(self, "vara_remote_var", None)
        try:
            return bool(v.get()) if v is not None else False
        except Exception:
            return False

    def _vara_port(self) -> int:
        v = getattr(self, "vara_port_var", None)
        try:
            return int(str(v.get()).strip())
        except Exception:
            return vara_mode.DEFAULT_VARA_PORT

    def _vara_sara_settings(self) -> dict:
        """v0.9.195: what VerityRF is told, from SARA FM's own settings."""
        def g(name, default=""):
            v = getattr(self, name, None)
            try:
                return v.get() if v is not None else default
            except Exception:
                return default
        path = None
        if str(g("ptt_var")).upper() == "CM108":
            boards = getattr(self, "_ra_boards", None) or []
            if boards:
                try:
                    sel = self.ra_board_combo.current()
                except Exception:
                    sel = 0
                path = boards[sel if sel >= 0 else 0][1]
        return {"input_device": App._dev_name(str(g("in_dev_var"))),
                "output_device": App._dev_name(str(g("out_dev_var"))),
                "ptt": g("ptt_var"), "ra_board_path": path, "gpio_label": g("gpio_pin_var"),
                "serial_port": str(g("serial_port_var")).strip(),
                "hamlib_host": str(g("hamlib_host_var")).strip(), "hamlib_port": str(g("hamlib_port_var")).strip(),
                "vara_port": str(g("vara_port_var", vara_mode.DEFAULT_VARA_PORT)), "vara_remote": App._vara_remote(self),
                "vara_drive": str(g("vara_drive_var", vara_mode.DEFAULT_VARA_DRIVE)),             # v0.9.208
                "tx_delay_ms": str(g("tx_delay_var", "")),                                        # v0.9.214
                "rx_gain_db": str(g("rx_gain_db_var", "")),                                       # v0.9.230
                # v0.9.235: a second radio's VerityRF reports on its own status port (8420)
                **({"status_port": gateway_role.status_port(App._vara_port(self))}
                   if gateway_role.status_port(App._vara_port(self)) != vara_mode.DEFAULT_STATUS_PORT else {}),
                **({"vara_port": str(getattr(self, "_vara_inner", None)), "vara_remote": False}
                   if getattr(self, "_vara_inner", None) else {}),     # v0.9.199: behind Auto's door
                # v0.9.197: VerityRF's logs next to SARA FM's, where a station report finds them
                "log_dir": os.path.join(app_dir(), log_bundle.LOG_DIR_NAME, "verityrf"),
                # v0.9.226: on Linux SARA FM keys the radio for VerityRF (ptt_server.py)
                "ptt_via": App._ptt_via_addr(self) if App._vara_ptt_via_sara(self) else None}

    def _vara_ptt_via_sara(self) -> bool:
        """v0.9.226: SARA FM keys VerityRF's transmissions (Linux: the RA-Board is
        SARA FM's through libusb, and Pi GPIO / CI-V have no VerityRF keying)."""
        try:
            method = str(self.ptt_var.get()).upper()
        except Exception:
            return False
        return sys.platform.startswith("linux") and method not in ("VOX", "")

    def _ptt_via_addr(self) -> str:
        import ptt_server
        return f"127.0.0.1:{App._vara_port(self) + ptt_server.PORT_OFFSET}"

    def _start_ptt_server(self) -> bool:
        """v0.9.226: SARA FM's own PTT, answering VerityRF's rigctld-style keying."""
        import ptt_server
        App._stop_ptt_server(self)
        method = self.ptt_var.get()
        kwargs = {}
        if method == PTT_CM108:
            if not self._ra_boards:
                self._refresh_ra_boards()
            if not self._ra_boards:
                self._log("VARA mode: no RA-Board found for SARA FM to key VerityRF's transmissions.")
                return False
            sel = self.ra_board_combo.current()
            kwargs["ra_board_path"] = self._ra_boards[sel if sel >= 0 else 0][1]
            kwargs["gpio_pin"] = int(self.gpio_pin_var.get().split("(")[1].rstrip(")"), 16)
        else:
            extra = self._serial_ptt_kwargs(method)
            if extra is None:
                return False
            kwargs.update(extra)
        try:
            ptt = PTTController(method=method, **kwargs)
            ptt.open()      # v0.9.228 (DW3IRF): without it the CM108 was never opened, so "T 1" keyed nothing
            port = int(App._ptt_via_addr(self).rsplit(":", 1)[1])
            srv = ptt_server.PttServer(ptt, port, log=self._log_from_thread).start()
        except Exception as e:
            self._log(f"VARA mode: SARA FM could not take the PTT for VerityRF ({e}).")
            return False
        self._vara_ptt_srv = (srv, ptt)
        self._log(f"VARA mode: SARA FM keys the radio for VerityRF ({method}, through {srv.address}).")
        return True

    def _stop_ptt_server(self):
        srv = getattr(self, "_vara_ptt_srv", None)
        self._vara_ptt_srv = None
        if srv is None:
            return
        try:
            srv[0].stop()
        except Exception:
            pass
        try:
            srv[1].close()
        except Exception:
            pass

    def _vara_sara_args(self, exe, devices_text=None):
        """(options, environment, problems) to start VerityRF with SARA FM's
        sound card, PTT and VARA port."""
        s = App._vara_sara_settings(self)
        if devices_text is None:
            devices_text = vara_mode.list_devices(exe)
        boards = []
        if str(s["ptt"]).upper() == "CM108":
            try:
                boards = ptt_mod.cm108_usb_ids()
            except Exception:
                boards = []
            if s["ra_board_path"] is None and len(boards) == 1:
                s["ra_board_path"] = boards[0][0]
        return vara_mode.sara_args(s, devices_text, boards)

    def _on_modem_mode_change(self):
        """Switching modem is a restart: one stops, the other starts (via
        _settings_closed, which also waits for a Winlink session to end)."""
        self._save_settings()
        mode = App._modem_mode(self)
        if vara_mode.is_vara(mode):
            self._log(f"Modem: {mode}. SARA FM's own modem, Chat, Terminal and Ping are off in this mode.")
        elif vara_mode.is_auto(mode):
            self._log(f"Modem: {mode}. SARA runs; a Winlink VARA FM session (or Pat, or BPQ32) connecting to "
                      f"VARA port {App._vara_port(self)} switches to VerityRF until it leaves. Point both the "
                      f"Packet and the VARA FM session's auto-launch at this SARA FM.")
        else:
            self._log("Modem: SARA.")

    def _vara_error(self, title, text):
        """In Auto nobody may be at the window: a box would wait for a click
        while the Winlink session waits for its modem."""
        if getattr(self, "_vara_inner", None):
            self._log(f"Auto: {title}. " + " ".join(str(text).split()))
        else:
            messagebox.showerror(title, text)

    def _connect_vara(self):
        exe = self._verityrf_exe()
        auto = bool(getattr(self, "_vara_inner", None))
        if exe is None:
            where = "\n".join(vara_mode.candidates(self._verityrf_explicit(), app_dir())[:6])
            App._vara_error(
                self, "VerityRF not found",
                "VARA mode runs VerityRF's engine (verityrf), which is not part of SARA FM.\n\n"
                "Download 'the modem without the app' from verityrf.com and put it in a folder called "
                "'verityrf' next to SARA FM, or set its location in Settings > Devices > Modem.\n\n"
                "Looked in:\n" + where)
            return False
        extra, env = [], {}
        if App._vara_use_sara(self):
            extra, env, problems = App._vara_sara_args(self, exe)
            if problems:
                App._vara_error(
                    self, "VARA mode: SARA FM's settings can't be handed to VerityRF",
                    "\n\n".join(problems)
                    + ("\n\nNothing was started. Fix the setting above in Setup and save. (Leave \"Use SARA "
                       "FM's sound card and PTT\" ticked: on Linux VerityRF has no sound card of its own.)"
                       if sys.platform.startswith("linux") else
                       "\n\nNothing was started. (Or untick \"Use SARA FM's sound card and PTT\" in "
                       "Settings > Devices > Modem, and VerityRF uses its own settings.)"))
                return False
        elif auto:                             # its own settings, but on the inner port, KISS off
            extra = ["--port", str(self._vara_inner), "--bind", "127.0.0.1", "--kiss", "0"]
        if self.engine is not None:            # never two modems on one radio
            self._disconnect()
        if "rigctld" in extra and App._vara_use_sara(self) and App._vara_ptt_via_sara(self):
            if not App._start_ptt_server(self):     # v0.9.226: after SARA FM's modem let the PTT go
                return False
        mode = App._modem_mode(self)
        v = vara_mode.VerityEngine(exe, mode, extra_args=extra, env=env)
        self._vara_rate = vara_mode.LineRate()
        if getattr(self, "_vara_restarts", None) is None:
            self._vara_restarts = vara_mode.Restarts()
        try:
            v.start()
        except Exception as e:
            App._stop_ptt_server(self)
            App._vara_error(self, "Could not start VerityRF", f"{exe}\n\n{e}")
            return False
        if getattr(v, "job_problem", None):
            self._log(f"NOTE: VerityRF is not tied to SARA FM ({v.job_problem}); if SARA FM is ended from "
                      f"Task Manager, VerityRF may keep running until SARA FM starts again.")
        self.vara = v
        self._vara_status_shown = None
        self._vara_live_note = None
        try:                                    # v0.9.198: live S/N, speed, level and lamps
            v.watch_status(gateway_role.status_port(App._vara_port(self)))    # v0.9.235: this radio's
        except Exception as e:
            self._log(f"VARA mode: VerityRF's live readings unavailable ({e}).")
        self.status_var.set(f"Running — {mode}")
        self.connect_btn.configure(text="Stop")
        self._update_mode_controls()
        self._run_sig = self._engine_sig()
        self._run_started_s = time.monotonic()
        where = (f"to {'this PC' if not App._vara_remote(self) else 'this PC or the network'} on VARA port "
                 f"{App._vara_port(self)} (data {App._vara_port(self) + 1})" if extra
                 else "to VerityRF's VARA port, as set in VerityRF's own settings")
        if not auto:
            self._log(f"VARA mode: VerityRF started: {vara_mode.command_text(v.cmd)}"
                  + (f"  [{', '.join(f'{k}={x}' for k, x in env.items())}]" if env else ""))
        if auto:
            self._log(f"Auto: VerityRF started behind VARA port {App._vara_port(self)}: "
                      f"{vara_mode.command_text(v.cmd)}")
            return True
        self._log(f"VARA mode: Winlink Express, Pat or BPQ32 connect {where}. SARA FM's own modem, Chat, "
                  f"Terminal and Ping are off until the Modem is switched back to SARA.")
        return True

    # ── Auto: the modem follows the Winlink session (v0.9.199) ───────
    DOOR_RETRY_S = 5.0
    VARA_GRACE_MS = 3000       # a program reconnecting at once keeps VerityRF

    # ── v0.9.218: each station's own VARA drive level (saved by VARA Tune) ──
    def _load_vara_drives(self, saved):
        out = {}
        for k, v in (saved or {}).items() if isinstance(saved, dict) else ():
            try:
                d = int(v.get("drive") if isinstance(v, dict) else v)
            except (TypeError, ValueError):
                continue
            if -30 <= d <= 0:
                out[str(k).strip().upper()] = {"drive": d, "saved": (v.get("saved", "") if isinstance(v, dict) else "")}
        self.vara_drives = out
        App._cache_vara_drive(self)

    def _save_vara_drive(self, call, drive):
        call = str(call or "").strip().upper()
        if not call or call == "*":
            return
        d = getattr(self, "vara_drives", None)
        if d is None:
            d = self.vara_drives = {}
        d[call] = {"drive": int(drive), "saved": time.strftime("%Y-%m-%d")}
        self._log(f"VARA drive level saved for {call}: {int(drive)} dB -- VARA Ping and VARA FM sessions to "
                  f"{call} use it; other stations keep the general one (Settings > Devices > Modem).")
        App._cache_vara_drive(self)
        try:
            self._save_settings()
        except Exception:
            pass

    def _vara_drive_for(self, call):
        """(drive dB, date saved) for this station: its callsign, else the one saved
        station with the same base callsign. None: the general level."""
        d = getattr(self, "vara_drives", None) or {}
        c = str(call or "").strip().upper()
        if c in d:
            return d[c]["drive"], d[c].get("saved", "")
        base = c.split("-")[0]
        same = [k for k in d if k.split("-")[0] == base]
        if base and len(same) == 1:
            return d[same[0]]["drive"], d[same[0]].get("saved", "")
        return None

    def _cache_vara_drive(self):
        """The general drive as a plain number, for the VARA port's thread."""
        try:
            self._vara_drive_general = int(float(self.vara_drive_var.get()))
        except (AttributeError, TypeError, ValueError):
            self._vara_drive_general = None

    def _vara_drive_connect(self, target):
        """Door thread, a program's CONNECT: this station's drive, else -- when
        some station has its own -- the general one, so the last station's
        level never carries over. None: leave VerityRF as it is."""
        own = App._vara_drive_for(self, target)
        if own is not None:
            return own[0]
        if getattr(self, "vara_drives", None):
            return getattr(self, "_vara_drive_general", None)
        return None

    def _vara_on_call(self) -> bool:
        """v0.9.225: VerityRF only for a CONNECT (a program that stays on the VARA
        port: LinBPQ on the Pi). Default on Linux, off on Windows."""
        v = getattr(self, "vara_on_call_var", None)
        if v is not None:
            return bool(v.get())
        return sys.platform.startswith("linux")

    def _oncall_back(self):
        """v0.9.225: on call, the link has been down a while: VerityRF stops and
        SARA FM's modem comes back; the program stays on the VARA port."""
        if getattr(self, "_vping", None) is not None:
            return
        if getattr(self, "vara", None) is not None:
            self._stop_vara()
            self._log("Auto: the VARA call is over; back to SARA (the VARA program stays connected).")
        self._vara_inner = None
        if getattr(self, "door", None) is not None and self.engine is None:
            self._connect()

    def _door_open(self):
        """Listen on the VARA port next to SARA FM's KISS port."""
        if getattr(self, "door", None) is not None:
            return True
        self._door_tried = time.monotonic()
        port = App._vara_port(self)
        bind = "0.0.0.0" if App._vara_remote(self) else "127.0.0.1"
        early = App._take_early_door(self)
        try:
            if (early is not None and early.port == port and early.bind == bind
                    and early.on_call == App._vara_on_call(self)):
                d = early                                       # v0.9.204: opened at start
            else:
                if early is not None:
                    early.stop()
                d = vara_door.VaraDoor(port, bind=bind)
                d.on_call = App._vara_on_call(self)              # v0.9.225
                d.start()
        except OSError as e:
            if App._is_always_on(self):
                note = (f"Always on: VARA port {port} is SARA FM's own VerityRF's -- Winlink Express's VARA FM "
                        f"session connects to it there.")
            elif App._is_paredn_gateway(self) if hasattr(App, "_is_paredn_gateway") else False:
                # v0.9.238 (DV1UK-10): on a gateway the VARA port is BPQ32's VerityRF's, as it should be
                note = (f"Gateway: VARA port {port} is BPQ32's VerityRF's, as it should be on a gateway -- "
                        f"VARA FM callers reach BPQ32 there; SARA FM's own VARA port stays off.")
            else:
                note = (f"Auto: VARA port {port} is taken ({e}) -- by an old VerityRF, VARA FM, or a second "
                        f"SARA FM? VARA sessions can't reach SARA FM until it is free; trying every "
                        f"{self.DOOR_RETRY_S:.0f} s.")
            if note != getattr(self, "_door_note", None):
                self._door_note = note
                self._log(note)
            return False
        self.door = d
        d.before_connect = lambda tgt: App._vara_drive_connect(self, tgt)      # v0.9.218
        self._door_note = None
        self._log(f"Auto: SARA on KISS port {self.kiss_port_var.get()}; a VARA program (Winlink Express VARA "
                  f"FM session, Pat, BPQ32) connecting to VARA port {port} switches to VerityRF until it "
                  f"leaves.")
        return True

    def _take_early_door(self):
        """v0.9.204: the VARA port opened before the window (EARLY_DOOR) --
        handed over once; None if there is none."""
        g = globals()
        d, g["EARLY_DOOR"] = g.get("EARLY_DOOR"), None
        return d

    def _poll_door(self):
        mode = App._modem_mode(self)
        d = getattr(self, "door", None)
        if d is None:
            if (vara_mode.is_auto(mode) and self.engine is not None
                    and time.monotonic() - getattr(self, "_door_tried", 0) >= self.DOOR_RETRY_S):
                App._door_open(self)
            return
        while True:
            try:
                ev = d.events.get_nowait()
            except queue.Empty:
                break
            kind = ev[0]
            if kind == "client":
                App._auto_to_vara(self, ev[1])
            elif kind == "call":                                  # v0.9.225: on call
                App._auto_to_vara(self, f"a call to {ev[1]}", on_call=True)
            elif kind == "idle":
                App._oncall_back(self)
            elif kind == "failed" and getattr(d, "on_call", False):
                self._log(f"Auto: {ev[1]}.")
            elif kind in ("gone", "failed"):
                if kind == "failed":
                    self._log(f"Auto: {ev[1]}.")
                if getattr(self, "vara", None) is not None and not getattr(self, "_vara_leaving", False):
                    self._vara_leaving = True
                    self._log("Auto: the VARA program left; back to SARA in "
                              f"{self.VARA_GRACE_MS // 1000} s unless it comes back.")
                    self.after(self.VARA_GRACE_MS, lambda: App._auto_back_to_sara(self))
            elif kind == "note":
                self._log("Auto: " + ev[1])

    def _auto_to_vara(self, peer, on_call: bool = False):
        d = getattr(self, "door", None)
        if d is None:
            return
        if getattr(self, "vara", None) is not None:         # still up (the grace period): keep it
            self._vara_leaving = False
            self._log(f"Auto: the VARA program is back ({peer}); VerityRF carries on.")
            return
        if on_call and getattr(self, "_kiss_connected", False) and not self._session_busy():
            # v0.9.225 (the Pi): LinBPQ is on both ports; its KISS side is idle, so it steps aside
            self._log("Auto: the program on SARA FM's KISS port is idle -- it is disconnected for the VARA "
                      "call and connects again after.")
        elif getattr(self, "_kiss_connected", False):
            if on_call:
                self._log(f"Auto: {peer} refused -- a Packet session is moving data on SARA FM's KISS port.")
                d.refuse_call()
                return
            self._log(f"Auto: a VARA program connected ({peer}) while a program is on SARA FM's KISS port "
                      f"-- one modem per radio, so it was turned away. Close the Packet session (or "
                      f"BPQ32's KISS port) first.")
            d.drop(quiet=True)
            return
        self._log(f"Auto: {peer} on the VARA port: SARA FM's modem stops, VerityRF starts."
                  if on_call else
                  f"Auto: a VARA program connected ({peer}): SARA FM's modem stops, VerityRF starts.")
        if self.autotune:
            self.autotune = None
        if self.bridge:
            self._stop_bridge()
        if self.engine:
            ptt = getattr(self.engine, "ptt", None)
            self.engine.stop()
            self.engine = None
            if ptt is not None:
                self._adopt_stuck_ptt(ptt, "SARA FM's PTT")
        self._vara_inner = vara_door.inner_port(App._vara_port(self))
        self._vara_leaving = False
        if not App._connect_vara(self):
            self._vara_inner = None
            if on_call:
                d.refuse_call()
            else:
                d.drop(quiet=True)
            self._log("Auto: VerityRF could not start; back to SARA.")
            self._connect()
            return
        d.set_target(self._vara_inner)

    def _auto_back_to_sara(self):
        if not getattr(self, "_vara_leaving", False):         # it came back meanwhile
            return
        if getattr(self, "_vping", None) is not None:          # a VARA Ping still needs VerityRF
            self._vara_leaving = False
            return
        self._vara_leaving = False
        d = getattr(self, "door", None)
        if d is not None:
            if d.active:                                       # a program on the door again
                return
            d.clear_target()
            d.drop(quiet=True)
        if getattr(self, "vara", None) is not None:
            self._stop_vara()
        self._vara_inner = None
        if d is None:                                          # Stop pressed meanwhile
            return
        self._side_ping = None                                  # v0.9.219: its modem simply stays
        if self.engine:
            self._log("Auto: back to SARA (its modem is already running).")
            return
        self._log("Auto: back to SARA.")
        self._connect()

    # ── VARA Ping (v0.9.203) ─────────────────────────────────────────
    VPING_POLL_MS = 250

    def _vara_tune(self):
        """v0.9.212: Ping window > VARA Auto-Tune (vara_ping.VaraTune)."""
        App._vara_ping(self, tune=True)

    def _vara_ping(self, tune: bool = False):
        """Ping window > VARA Ping: connect to the station on VARA FM through
        VerityRF, read S/N and level, disconnect (vara_ping). Same radio and
        sound card -- SARA FM's own modem steps aside for it, as for a
        Winlink VARA session, and comes back after."""
        target = self.target_var.get().strip().upper()
        call = self.call_var.get().strip().upper()
        if not target or not call:
            self._log("VARA Ping: pick the station to ping (and set your callsign in SARA Setup).")
            return
        if getattr(self, "_vping", None) is not None:
            self._log("VARA Ping: one is already running.")
            return
        mode = App._modem_mode(self)
        d = getattr(self, "door", None)
        temp = False
        link = None
        if getattr(self, "vara", None) is not None:
            live = getattr(self.vara, "live", None)
            st = live.fresh() if live is not None else None
            if App._door_holds_vara(d):
                # v0.9.205 (K6IRF): through the Winlink session's own connection, while it is idle
                if st and st.get("state") == "linked":
                    self._log("VARA Ping: the Winlink session is connected over the air -- ping when it "
                              "is done.")
                    return
                link = vara_ping.DoorLink(d)
                port = 0
            if vara_mode.is_vara(mode) and st and st.get("cmd_client"):
                self._log("VARA Ping: a program (Winlink Express, BPQ32) is connected to VerityRF -- "
                          "ping when it is done.")
                return
            port = getattr(self, "_vara_inner", None) or App._vara_port(self)
        elif App._is_paredn_gateway(self):
            # v0.9.217 (K6IRF): on a gateway BPQ32 is always on the KISS port -- a VerityRF of
            # SARA FM's own, beside SARA FM's modem, taking turns through the radio lock
            port = App._gw_ping_start(self, target)
            if port is None:
                return
            temp = "gateway"
        else:
            if getattr(self, "_kiss_connected", False):
                # v0.9.224 (the Pi): LinBPQ stays on the KISS port all the time, so only a session
                # moving data refuses; an idle KISS program is dropped for the ping and reconnects
                if self._session_busy():
                    self._log("VARA Ping: a Packet session is moving data on SARA FM's KISS port -- "
                              "ping when it is done.")
                    return
                self._log("VARA Ping: the program on SARA FM's KISS port (LinBPQ, BPQ32) is idle -- "
                          "it is disconnected for the ping and connects again after.")
            self._log(f"VARA Ping: SARA FM's modem steps aside; VerityRF starts for the ping to {target}.")
            if self.autotune:
                self.autotune = None
            if self.bridge:
                self._stop_bridge()
            if self.engine:
                ptt = getattr(self.engine, "ptt", None)
                self.engine.stop()
                self.engine = None
                if ptt is not None:
                    self._adopt_stuck_ptt(ptt, "SARA FM's PTT")
            self._vara_inner = vara_door.inner_port(App._vara_port(self))
            if not App._connect_vara(self):
                self._vara_inner = None
                self._log("VARA Ping: VerityRF could not start; back to SARA.")
                self._connect()
                return
            if d is not None:
                d.set_target(self._vara_inner)      # a Winlink session arriving meanwhile is served too
            port, temp = self._vara_inner, True
        if tune:
            tunes = getattr(self, "_vtune_stats", None)
            if tunes is None:
                tunes = self._vtune_stats = {}
            vp = vara_ping.VaraTune(port if link is None else 0, call, target, link=link,
                                    prior=tunes.get(target))            # v0.9.213: adds up per station
        else:
            own = App._vara_drive_for(self, target)                     # v0.9.218
            vp = vara_ping.VaraPing(port if link is None else 0, call, target, link=link,
                                    drive=own[0] if own and link is None else None)
            if own and link is None:
                self._log(f"VARA Ping: {target}'s own VARA drive level {own[0]} dB (VARA Tune {own[1]}).")
        if link is not None:
            self._log("VARA Ping: through the open Winlink VARA session (it waits until the ping is done).")
        box = {}
        th = threading.Thread(target=lambda: box.setdefault("r", vp.run()), name="vara-ping", daemon=True)
        self._vping = (vp, th, box, temp)
        if tune:
            runs = len(next(iter(vp.stats.by_drive.values()), []))
            self._log(f"VARA Tune with {target}: {len(vp.coarse) * vp.per_level} pings, at drive levels "
                      f"{', '.join(str(d) for d in vp.coarse)} dB (lower too, if the quietest wins) -- {target} reports how it hears each one"
                      + (f"; added to {runs} earlier run(s) with {target}" if runs else "") + ".")
        else:
            bw = vara_mode.bandwidth(mode)
            if temp == "gateway" and App._is_always_on(self):
                bw = getattr(self, "own_vrf_bw", "narrow")
            elif temp == "gateway":                    # v0.9.238: a gateway's ping uses BPQ32's VerityRF's bandwidth
                try:
                    import verityrf_setup
                    bw = gateway_role.gateway_bandwidth(verityrf_setup.config_path(
                        radio=getattr(self, "radio_number", 1)))
                except Exception:
                    pass
            self._log(f"VARA Ping: calling {target} on VARA FM ({bw})...")
        try:
            self.status_var.set(f"VARA Ping: calling {target}...")
        except Exception:
            pass
        th.start()
        w = self._ping_window(open_it=False) if hasattr(self, "_ping_window") else None
        if w is not None and hasattr(w, "set_vara_pinging"):                   # v0.9.206
            w.set_vara_pinging(call, target)
        self.after(self.VPING_POLL_MS, lambda: App._vara_ping_check(self))

    def _vara_ping_check(self):
        vp, th, box, temp = self._vping
        tune = isinstance(vp, vara_ping.VaraTune)
        if th.is_alive():
            if tune and vp.progress:
                w = self._ping_window(open_it=False) if hasattr(self, "_ping_window") else None
                if w is not None:
                    try:
                        w.status_var.set(f"VARA Auto-Tune: {vp.progress}...")
                    except Exception:
                        pass
            self.after(self.VPING_POLL_MS, lambda: App._vara_ping_check(self))
            return
        self._vping = None
        if tune:
            App._vara_tune_done(self, vp, box.get("r") or {"ok": False, "error": "no result"}, temp)
            return
        r = box.get("r") or {"ok": False, "target": vp.target, "error": "no result"}
        # v0.9.211: the drive level VerityRF actually used, read back from it (its status
        # port's "drive"), and the pings averaged per drive level
        v0 = getattr(self, "vara", None)
        lv0 = getattr(v0, "live", None) if v0 is not None else None
        drive = (getattr(lv0, "latest", None) or {}).get("drive") if lv0 is not None else None
        if drive is None and getattr(vp, "drive", None) is not None:      # v0.9.218
            drive = vp.drive
        if drive is None and App._vara_use_sara(self) and hasattr(self, "vara_drive_var"):
            try:
                drive = int(float(self.vara_drive_var.get()))
            except (TypeError, ValueError):
                drive = None
        if r.get("fallback"):                                   # v0.9.212
            self._log("VARA Ping: this VerityRF has no VARA FM ping (it is not PAREDN's build), so it was a short "
                      "link test instead -- the far station's figures can't be shown. Put PAREDN's verityrf.exe "
                      "in SARA FM's 'verityrf' folder.")
        self._log(vara_ping.result_text(r) + (f"  [VerityRF drive level {drive} dB]" if drive is not None else ""))
        if not r.get("ok") and time.time() - float(getattr(self, "_vrf_no_audio", 0) or 0) < 120:
            # v0.9.245 (DW3IRF): it said "busy" when VerityRF had started with no sound card
            self._log("VARA Ping: VerityRF had no sound card, so it could neither transmit nor hear (that is why "
                      "it answered 'busy'). " + ("Tick \"Use SARA FM's sound card and PTT\" in Setup and save."
                      if not App._vara_use_sara(self) else "Check the sound card in Setup > Devices."))
        if not r.get("ok") and "did not answer" in str(r.get("error") or ""):
            self._log(App._vara_no_answer_hint(self, vp.target))                    # v0.9.238
        stats = getattr(self, "_vping_stats", None)
        if stats is None:
            stats = self._vping_stats = vara_ping.DriveStats()
        if stats.add(drive, r):
            for ln in stats.summary():
                self._log("VARA Ping " + ln)
        w = self._ping_window(open_it=False) if hasattr(self, "_ping_window") else None
        if w is not None and hasattr(w, "set_vara_result"):                    # v0.9.206: in the window
            v = getattr(self, "vara", None)
            live = getattr(v, "live", None) if v is not None else None
            st = getattr(live, "latest", None) if live is not None else None
            try:
                w.set_vara_result(r, None)     # VerityRF gives no level for that one answer
            except Exception:
                pass
        try:
            self.status_var.set(vara_ping.result_text(r))
        except Exception:
            pass
        try:
            self._vara_last_result = vara_ping.result_text(r)       # v0.9.224: the phone shows it
        except Exception:
            pass
        App._vara_ping_picture(self, r)                             # v0.9.231
        if temp == "gateway":                      # v0.9.217
            App._gw_ping_stop(self, "VARA Ping")
            return
        if not temp:
            return
        d = getattr(self, "door", None)
        if App._door_holds_vara(d):                   # a Winlink VARA session came in: it keeps VerityRF
            return
        if d is not None:
            d.clear_target()
        if getattr(self, "vara", None) is not None:
            self._stop_vara(quiet=True)
        self._vara_inner = None
        self._log("VARA Ping: done; back to SARA.")
        self._connect()

    def _vara_tune_done(self, vp, r, temp):
        self._log(vara_ping.tune_text(r))
        for ln in r.get("summary") or []:
            self._log("VARA Auto-Tune " + ln)
        if r.get("hint"):                                        # v0.9.246
            self._log(r["hint"])
        w = self._ping_window(open_it=False) if hasattr(self, "_ping_window") else None
        if r.get("ok") or vp.stats.by_drive:
            tunes = getattr(self, "_vtune_stats", None)
            if tunes is None:
                tunes = self._vtune_stats = {}
            tunes[vp.target] = vp.stats                     # v0.9.213: the next run adds to these
        if r.get("ok"):
            if hasattr(self, "vara_drive_var"):
                self.vara_drive_var.set(str(r["best"]))
                try:
                    self._run_sig = self._engine_sig()          # no restart for this: it is already in use
                except Exception:
                    pass
                try:
                    self._save_settings()
                except Exception:
                    pass
        if w is not None:
            try:
                if r.get("last"):
                    w.set_vara_result(r["last"])
                w.status_var.set(vara_ping.tune_text(r))
                if r.get("ok"):
                    w.set_advice(r.get("summary") or [])
            except Exception:
                pass
        try:
            self._vara_last_result = vara_ping.tune_text(r)         # v0.9.224: the phone shows it
        except Exception:
            pass
        try:
            App._vara_tune_picture(self, vp, r)                     # v0.9.232: the phone's ping picture
        except Exception:
            pass
        if r.get("best") is not None and r.get("target"):               # v0.9.218: this station's own
            App._save_vara_drive(self, r["target"], r["best"])
        if temp == "gateway" and App._is_always_on(self):          # v0.9.243
            if r.get("best") is not None and hasattr(self, "vara_drive_var"):
                self.vara_drive_var.set(str(r["best"]))
                App._cache_vara_drive(self)
                k = getattr(self, "_own_vrf", None)
                if k is not None:
                    k.restart_wanted = True
                self._log(f"VARA Tune: VARA drive level set to {r['best']} dB for this station's VerityRF (it "
                          f"restarts with it when the radio is idle). Winlink Express's VARA FM sessions use this "
                          f"one level for every station.")
                try:
                    self._save_settings()
                except Exception:
                    pass
            App._gw_ping_stop(self, "VARA Auto-Tune")
            return
        if temp == "gateway":                      # v0.9.217: BPQ32's VerityRF has its own drive
            if r.get("best") is not None:
                self._log(f"VARA Tune (gateway): for BPQ32's VerityRF, set VARA drive level {r['best']} dB in "
                          f"Set up VARA FM (it writes fm_drive = {r['best']} in "
                          f"{__import__('verityrf_setup').config_path(radio=getattr(self, 'radio_number', 1))}), "
                          f"then restart BPQ32.")
            App._gw_ping_stop(self, "VARA Auto-Tune")
            return
        if not temp:
            return
        d = getattr(self, "door", None)
        if App._door_holds_vara(d):
            return
        if d is not None:
            d.clear_target()
        if getattr(self, "vara", None) is not None:
            self._stop_vara(quiet=True)
        self._vara_inner = None
        self._log("VARA Auto-Tune: done; back to SARA.")
        self._connect()

    # ── v0.9.217: VARA Ping on a gateway ─────────────────────────────
    def _is_paredn_gateway(self) -> bool:
        """A VerityRF runs beside SARA FM's modem on this radio (v0.9.243: a gateway's,
        or an always-on station's own) -- VARA Ping uses one more, taking turns."""
        return (gateway_role.shares_radio(getattr(self, "station_role", None))
                and bool(getattr(self, "radio_lock_name", "")))

    def _gw_ping_start(self, target):
        """Start a VerityRF for one VARA Ping / Tune beside SARA FM's modem and
        BPQ32's VerityRF: same radio and sound card, the radio lock, its own
        port, no status port (8320 is BPQ32's). -> its port, or None (said why)."""
        who = gateway_role.vrf_name(getattr(self, "station_role", None))
        why = gateway_role.ping_busy(
            sara_keyed=bool(getattr(self.engine, "_ptt_keyed", False)) if self.engine is not None else False,
            verityrf_status=(self._gw_watch.live.fresh() if getattr(self, "_gw_watch", None) else None), who=who)
        if why:
            self._log(f"VARA Ping: the radio is busy ({why}) -- try again in a moment.")
            return None
        exe = self._verityrf_exe()
        if exe is None:
            self._log("VARA Ping: VerityRF's engine not found (Settings > Devices > Modem).")
            return None
        ok_lock = getattr(self, "_gw_lock_ok", {})
        if exe not in ok_lock:
            import verityrf_setup
            ok_lock[exe] = verityrf_setup.knows_radio_lock(verityrf_setup.print_config(exe))
            self._gw_lock_ok = ok_lock
        if not ok_lock[exe]:
            self._log(f"VARA Ping: {exe} has no radio lock (PAREDN's 0.1.28-paredn.2 or later has it), so on a "
                      f"gateway it could transmit over SARA FM or BPQ32's VerityRF. Not started.")
            return None
        extra, env, problems = App._vara_sara_args(self, exe)
        if problems:
            self._log("VARA Ping: SARA FM's settings can't be handed to VerityRF: " + " ".join(problems))
            return None
        port = vara_door.inner_port(App._vara_port(self))
        extra = gateway_role.ping_args(extra, port)
        env = dict(env, VERITYRF_PTT_RADIO_LOCK=self.radio_lock_name)
        import verityrf_setup
        bw = (getattr(self, "own_vrf_bw", "narrow") if App._is_always_on(self)        # v0.9.243
              else gateway_role.gateway_bandwidth(verityrf_setup.config_path(radio=getattr(self, "radio_number", 1))))
        mode = vara_mode.MODE_VARA_NARROW if bw == "narrow" else vara_mode.MODE_VARA_WIDE
        v = vara_mode.VerityEngine(exe, mode, extra_args=extra, env=env)
        try:
            v.start()
        except Exception as e:
            self._log(f"VARA Ping: VerityRF could not start: {e}")
            return None
        self._gw_ping_engine = v
        self._log(f"VARA Ping: a second VerityRF on port {port}, VARA FM {bw}, beside SARA FM and {who} -- the "
                  f"three take turns keying the radio ({self.radio_lock_name}).")
        return port

    def _gw_ping_stop(self, what):
        v, self._gw_ping_engine = getattr(self, "_gw_ping_engine", None), None
        if v is None:
            return
        try:
            self._drain_vara(v)
        except Exception:
            pass
        try:
            v.stop()
        except Exception:
            pass
        self._log(f"{what}: done; SARA FM's own VerityRF for it stopped.")

    @staticmethod
    def _door_holds_vara(d) -> bool:
        """A VARA program on the door needs VerityRF kept up. v0.9.244 (DW3IRF): on
        call, LinBPQ sits on the door all the time, so only a call under way counts --
        "active" alone kept VerityRF running after a VARA Ping, holding the RA-Board."""
        if d is None or not d.active:
            return False
        return (not getattr(d, "on_call", False)) or bool(getattr(d, "calling", False))

    # ── v0.9.219: a SARA FM ping while Auto has VerityRF up (a Winlink VARA FM session) ──
    def _side_ping_start(self) -> bool:
        """Start SARA FM's modem beside VerityRF for one ping, if VerityRF is
        idle: opening the RA-Board releases PTT, which would cut a VARA
        transmission. False (said why) when it can't."""
        if getattr(self, "_side_ping", None) is not None:
            self._log("Ping: the last one is still under way.")
            return False
        v = getattr(self, "vara", None)
        live = getattr(v, "live", None)
        st = live.fresh() if live is not None else None
        why = gateway_role.ping_busy(False, st)
        if why:
            why = why.replace("BPQ32's VerityRF", "VerityRF")
            self._log(f"Ping: {why} -- a SARA FM ping waits until the VARA FM link is over.")
            return False
        if getattr(self, "_vping", None) is not None:
            self._log("Ping: a VARA Ping is under way -- try again when it's done.")
            return False
        self._log("Ping: VerityRF is idle (the Winlink VARA FM session stays open) -- SARA FM's modem starts "
                  "beside it for this ping, then stops again.")
        # v0.9.244 (DW3IRF): where SARA FM keys the radio for VerityRF (the Pi), that PTT holds the
        # RA-Board, and Linux lets one opener have it -- "PTT (CM108): open failed". VerityRF is
        # idle, so its PTT is let go for the ping and taken back after.
        self._side_ping_srv = getattr(self, "_vara_ptt_srv", None) is not None
        if self._side_ping_srv:
            App._stop_ptt_server(self)
        self._connect()
        if not self.engine:
            if self._side_ping_srv:
                self._side_ping_srv = False
                App._start_ptt_server(self)
            return False
        self._side_ping = True
        return True

    def _side_ping_end(self):
        """The ping answered or timed out: SARA FM's modem stops; VerityRF
        carries the Winlink VARA FM session on."""
        if getattr(self, "_side_ping", None) is None:
            return
        self._side_ping = None
        if getattr(self, "vara", None) is None:                # VerityRF left meanwhile: SARA stays
            self._side_ping_srv = False
            return
        if self.bridge:
            self._stop_bridge()
        if self.engine:
            ptt = getattr(self.engine, "ptt", None)
            self.engine.stop()
            self.engine = None
            if ptt is not None:
                self._adopt_stuck_ptt(ptt, "SARA FM's PTT")
        if getattr(self, "_side_ping_srv", False):              # v0.9.244: VerityRF's PTT back
            self._side_ping_srv = False
            App._start_ptt_server(self)
        self._log("Ping done: SARA FM's modem stopped again; VerityRF has the radio for the VARA FM session.")

    def _vara_ping_picture(self, r):
        """v0.9.231 (DW3IRF): the phone's ping picture -- the S/N boxes -- drew
        only SARA FM pings, so a VARA Ping's answer showed as nothing there
        (it was only in the log and a line under the status). Now it fills the
        same boxes: you hear them, they hear you; VARA's VU as advice."""
        if not r:
            return
        try:
            App._vara_ping_picture_fill(self, r)
        except Exception:
            pass                        # the picture is a nicety; never break a ping over it

    def _vara_ping_picture_fill(self, r):
        rec = lambda **kw: App._ping_rec(self, **kw)
        call = self.call_var.get().strip().upper()
        target = str(r.get("target") or self.target_var.get().strip().upper())
        if r.get("ok") and r.get("snr") is not None:
            adv = ["VARA FM ping"]
            if r.get("vu") is not None or r.get("their_vu") is not None:
                adv.append(f"VU here {r.get('vu', '--')} dB, at {target} {r.get('their_vu', '--')} dB")
            rec(state="ok", seq="vara", local=call, remote=target,
                           you=[r.get("snr"), None],
                           they=[r.get("their_snr"), None] if r.get("their_snr") is not None else None,
                           carriers=[None, None], rtt=None, advice=adv)
        else:
            rec(state="timeout", seq="vara", local=call, remote=target, you=None, they=None,
                           carriers=[None, None], rtt=None,
                           advice=["VARA FM ping: " + str(r.get("error") or "no answer")])

    def _vara_tune_picture(self, vp, r):
        """v0.9.232 (DW3IRF: "VARA Tune ... no result even at the end"): 0.9.231
        put only the summary text in the phone's ping picture and left the
        boxes empty -- a Tune result carries no single ping. The boxes now
        show the best drive level's averages: their S/N of you, and yours of
        them; under them, each level tried."""
        call = self.call_var.get().strip().upper()
        target = str(getattr(vp, "target", "") or r.get("target") or "").upper()
        best = r.get("best")
        rows = (getattr(getattr(vp, "stats", None), "by_drive", None) or {}).get(best) if best is not None else None
        if r.get("ok") and rows:
            avg = vara_ping.DriveStats._avg
            they, you = avg([x[0] for x in rows]), avg([x[2] for x in rows])
            adv = [f"VARA Tune: best drive {best} dB ({r.get('replies', 0)} of {r.get('pings', 0)} answered)"]
            adv += [str(x) for x in (r.get("summary") or [])]
            App._ping_rec(self, state="ok", seq="vara", local=call, remote=target,
                          you=[you, None] if you is not None else None,
                          they=[they, None] if they is not None else None,
                          carriers=[None, None], rtt=None, advice=adv[:6])
        else:
            App._ping_rec(self, state="timeout", seq="vara", local=call, remote=target, you=None, they=None,
                          carriers=[None, None], rtt=None, advice=[vara_ping.tune_text(r)])

    def _vara_no_answer_hint(self, target) -> str:
        """v0.9.238 (DV1UK-10 pinging DW1IRF-10 on VARA FM: no answer twice).
        On VARA FM only a VerityRF / VARA FM that is running and listening
        answers, and only to the callsign its VARA program registered."""
        t = str(target or "").upper()
        base = t.split("-")[0]
        return ("  Why a VARA FM ping goes unanswered: (1) the station answers only while its VARA program is "
                "open and listening -- a gateway's BPQ32 / RMS Packet VARA port, or a volunteer's Winlink "
                "Express VARA FM session; a volunteer's SARA FM alone doesn't answer VARA FM. (2) It answers "
                "only to the callsign that program registered" + (f": {t} is not {base} -- try {base} too"
                                                                   if t != base else "")
                + ". (3) Wide and narrow don't hear each other: both ends must use the same VARA FM bandwidth.")

    def _sweep_orphans(self):
        """At start: a VerityRF a SARA FM started and then left behind (ended
        from Task Manager, a crash) still holds the sound card and can key
        the radio. Find it and stop it."""
        def work():
            try:
                done = vara_mode.stop_orphans()
            except Exception as e:
                done = [(None, "", str(e))]
            self.after(0, lambda: App._orphans_done(self, done))
        threading.Thread(target=work, daemon=True).start()

    def _orphans_done(self, done):
        for pid, cmd, err in done:
            if pid is None:
                continue
            if err:
                self._log(f"WARNING: a VerityRF left running by an earlier SARA FM (process {pid}) could not "
                          f"be stopped ({err}). End verityrf.exe in Task Manager: it holds the sound card "
                          f"and can key the radio.")
            else:
                self._log(f"Stopped a VerityRF left running by an earlier SARA FM (process {pid}): {cmd}")
        if any(pid and not err for pid, _, err in done):
            e = self.engine
            if e is None or not getattr(e, "_ptt_keyed", False):
                self._vara_backstop(quiet=True)                # it may have left the PTT latched

    def _stop_vara(self, quiet: bool = False):
        v, self.vara = getattr(self, "vara", None), None
        if v is None:
            return
        how = v.stop()
        App._stop_ptt_server(self)                              # v0.9.226: after VerityRF let go
        self._drain_vara(v)
        App._speed_reset(self)                                  # v0.9.200: back to SARA's scale
        if not quiet:
            self._log(f"VARA mode: VerityRF stopped ({how}).")
        self._vara_backstop(quiet=quiet)

    def _poll_vara(self):
        self._drain_vara(self.vara)
        App._vara_live(self, self.vara)

    def _vara_live(self, v):
        """v0.9.198: VerityRF's status port (~4 a second) on SARA FM's gauges
        and lamps while a link is up; between links the last session's
        figures stay held (_vara_gauges)."""
        live = getattr(v, "live", None) if v is not None else None
        if live is None:
            return
        early = (not getattr(live, "ever_connected", True)
                 and live.clock() - getattr(live, "_t0", 0) < getattr(live, "FIRST_FOR_S", 0))
        if live.error and not early and getattr(self, "_vara_live_note", None) != live.error:
            self._vara_live_note = live.error
            self._log(f"VARA mode: no live readings from VerityRF's status port ({live.error}); "
                      f"the gauges show each session when it ends.")
        st = live.fresh()
        if st is None:
            return
        view = vara_mode.live_view(st)
        if view.get("peer"):
            self._vara_last_peer = view["peer"]                 # v0.9.208: for the session line
        try:
            if getattr(self, "tx_lamp", None) is not None:
                self.tx_lamp.set(view["ptt"])
                self.rx_lamp.set(view["rx"])
            g = getattr(self, "gauge", None)
            if g is not None and view["level_db"] is not None and not view["ptt"]:
                g.set_level(view["level_db"])
            if view["linked"]:
                sp = getattr(self, "speed_gauge", None)
                if sp is not None:
                    # v0.9.201: delivered, like SARA's SPEED; VARA's level rate in the caption
                    rate = App._vara_delivered(self).update(st)
                    App._speed_fit(self, rate or 0)
                    sp.set_value(rate or 0, vara_mode.speed_caption(rate, view))
                sn = getattr(self, "snr_gauge", None)
                if sn is not None and view["snr"] is not None:
                    verdict = tuning.snr_verdict(view["snr"]).split()[0]
                    color = {"excellent": sn.GREEN_LIT, "good": sn.GREEN_LIT,
                             "marginal": sn.AMBER_LIT}.get(verdict, sn.RED_LIT)
                    sn.set_value(view["snr"], f"S/N {view['snr']:+.0f} dB  VARA", color)
        except Exception:
            pass
        web = getattr(self, "web", None)
        if web is not None:
            try:
                if view["ptt"]:
                    web.note_lamp("tx")
                elif view["rx"]:
                    web.note_lamp("rx")
            except Exception:
                pass

    def _drain_vara(self, v):
        if v is None:
            return
        rate = getattr(self, "_vara_rate", None) or vara_mode.LineRate()
        self._vara_rate = rate
        while True:
            try:
                item = v.events.get_nowait()
            except queue.Empty:
                break
            if item[0] == "line":
                _, line, ev = item
                show, note = rate.admit(ev is not None)
                if note:
                    self._log("VerityRF: " + note)
                if show:
                    self._log("VerityRF: " + line)
                if "Audio backend failed" in line or "DEGRADED" in line:     # v0.9.245
                    self._vrf_no_audio = time.time()
                if ev and ev.get("kind") == "session":
                    # v0.9.208: when we call, VerityRF's activity log names OUR call ("DW1IRF
                    # connected"); the station is the one its status port shows as the peer
                    mine = self.call_var.get().strip().upper().split("-")[0] if hasattr(self, "call_var") else ""
                    if mine and str(ev.get("peer") or "").upper().split("-")[0] == mine:
                        lv = getattr(v, "live", None)
                        far = ((getattr(lv, "latest", None) or {}).get("peer")
                               or getattr(self, "_vara_last_peer", None))
                        if far:
                            ev = dict(ev, peer=far)
                    self._log("VARA mode: " + vara_mode.session_text(ev))
                if ev:
                    App._vara_gauges(self, ev, v)
            elif item[0] == "exit":
                _, rc, expected = item
                if not expected and v is getattr(self, "vara", None):
                    self._on_vara_exit(v, rc)
        if v is getattr(self, "vara", None):
            txt = f"Running — {App._modem_mode(self)}: {v.status_text()}"
            if txt != getattr(self, "_vara_status_shown", None):
                self._vara_status_shown = txt
                self.status_var.set(txt)

    def _vara_delivered(self):
        d = getattr(self, "_vara_rate_meter", None)
        if d is None:
            d = self._vara_rate_meter = vara_mode.Delivered()
        return d

    def _speed_fit(self, bps):
        """v0.9.200: SPEED's scale grows to VerityRF's speed (see vara_mode.speed_scale)."""
        sp = getattr(self, "speed_gauge", None)
        if sp is None or not hasattr(sp, "set_scale"):
            return
        hi, majors = vara_mode.speed_scale(bps, getattr(sp, "hi", 3000))
        sp.set_scale(0, hi, majors)

    def _speed_reset(self):
        sp = getattr(self, "speed_gauge", None)
        if sp is not None and hasattr(sp, "set_scale"):
            hi, majors = vara_mode.SPEED_SCALES[0]
            sp.set_scale(0, hi, majors)
            sp.set_value(None, "idle")

    def _vara_gauges(self, ev, v):
        """v0.9.197: VerityRF's sessions on SARA FM's S/N and SPEED gauges --
        held values after each session, the way SARA FM's own show the last
        frame. Live readings wait on VerityRF's status port (8320)."""
        k = ev.get("kind")
        sp = getattr(self, "speed_gauge", None)
        sn = getattr(self, "snr_gauge", None)
        try:
            if k == "connected" and sp is not None:
                sp.set_value(None, f"VARA link: {ev.get('call')}")
            elif k == "session":
                if sp is not None:
                    App._speed_fit(self, ev.get("bps") or 0)
                    sp.set_value(ev.get("bps") or 0, f"{ev.get('bps') or 0} bps  VARA (last session)")
                snr = ev.get("snr")
                if sn is not None and snr is not None:
                    verdict = tuning.snr_verdict(snr).split()[0]
                    color = {"excellent": sn.GREEN_LIT, "good": sn.GREEN_LIT,
                             "marginal": sn.AMBER_LIT}.get(verdict, sn.RED_LIT)
                    sn.set_value(snr, f"S/N {snr:+.0f} dB  VARA", color)
        except Exception:
            pass

    def _on_vara_exit(self, v, rc):
        """VerityRF quit by itself: release the radio, then start it again --
        a few times (see vara_mode.Restarts), never in a loop."""
        if getattr(self, "door", None) is not None:             # v0.9.199: Auto
            self._log(f"WARNING: VerityRF stopped by itself (exit code {rc}) -- its last lines above say why. "
                      f"Auto: back to SARA.")
            self._vara_backstop()
            self.vara = None
            App._speed_reset(self)
            self.door.clear_target()
            self.door.drop(quiet=True)
            self._vara_inner = None
            self._vara_leaving = False
            self._connect()
            return
        self._log(f"WARNING: VerityRF stopped by itself (exit code {rc}) -- its last lines above say why.")
        self._vara_backstop()
        restarts = getattr(self, "_vara_restarts", None) or vara_mode.Restarts()
        self._vara_restarts = restarts
        if restarts.allow():
            self._log(f"VARA mode: starting VerityRF again in {self.VARA_RESTART_DELAY_MS // 1000} s.")
            self.after(self.VARA_RESTART_DELAY_MS, lambda: self._restart_vara(v))
            return
        self._log("VARA mode: VerityRF stopped by itself 3 times in 10 minutes, so it is left stopped. "
                  "Settings > Devices > Check VerityRF shows what it reports about itself.")
        self.vara = None
        self.status_var.set("Stopped — VerityRF kept stopping")
        self.connect_btn.configure(text="Start")
        self._update_mode_controls()

    def _restart_vara(self, old):
        if getattr(self, "vara", None) is not old:      # stopped or switched meanwhile
            return
        self.vara = None
        self._connect_vara()

    def _ptt_release_args(self):
        """(method, kwargs) to release SARA FM's PTT line, without asking
        anything -- kwargs None if there is no line, or it can't be told
        which one (two RA-Boards and no choice made)."""
        m = self.ptt_var.get()
        try:
            if m == PTT_CM108:
                boards = getattr(self, "_ra_boards", None) or []
                if boards:
                    sel = self.ra_board_combo.current()
                    path = boards[sel if sel >= 0 else 0][1]
                else:
                    now = enumerate_ra_boards()
                    if len(now) != 1:
                        return m, None
                    path = now[0][1]
                pin = int(self.gpio_pin_var.get().split("(")[1].rstrip(")"), 16)
                return m, {"ra_board_path": path, "gpio_pin": pin}
            if m in (PTT_RTS, PTT_DTR):
                port = self.serial_port_var.get().strip()
                return m, ({"port": port} if port else None)
            if m == PTT_CIV:
                port = self.serial_port_var.get().strip()
                addr = ptt_mod.civ_address_from(self.civ_addr_var.get())
                baud = int((self.civ_baud_var.get() or "19200").strip())
                return m, ({"port": port, "baudrate": baud, "civ_address": addr} if port and addr else None)
            if m == PTT_PIGPIO:
                return m, {"pi_gpio_pin": int(self.pi_gpio_var.get().strip())}
        except Exception:
            return m, None
        return m, None

    def _vara_backstop(self, quiet: bool = False):
        """After VerityRF has exited: release the radio's PTT line ourselves.
        On Windows it is usually terminated, so it can't; a CM108 latches the
        line. Run here and now -- before anything can key the radio again."""
        m, kw = self._ptt_release_args()
        if kw is None:
            if not quiet and m not in (PTT_VOX, PTT_HAMLIB):
                self._log(f"VARA mode: could not tell which {m} line to release after VerityRF -- "
                          f"if the radio is still transmitting, unplug its interface.")
            return
        try:
            ok, what = ptt_mod.release_line(m, **kw)
        except Exception as e:
            ok, what = False, str(e)
        if not ok:
            self._log(f"WARNING: after VerityRF stopped, SARA FM could not release the PTT ({what}) -- "
                      f"check the radio is not still transmitting.")
        elif not quiet:
            self._log(f"VARA mode: {what} after VerityRF (a backstop -- VerityRF may not have).")

    def _check_verityrf(self):
        exe = self._verityrf_exe()
        if exe is None:
            self._log("Check VerityRF: its engine (verityrf) was not found. Looked in: "
                      + "; ".join(vara_mode.candidates(self._verityrf_explicit(), app_dir())[:6]))
            return
        sara = {"input_device": self._dev_name(self.in_dev_var.get()),
                "output_device": self._dev_name(self.out_dev_var.get()),
                "ptt": self.ptt_var.get(), "kiss_port": self.kiss_port_var.get().strip()}
        self._log(f"Checking VerityRF ({exe}) -- this takes a few seconds...")

        use_sara = App._vara_use_sara(self)

        def worker():
            outputs = {}
            try:
                lines = vara_mode.check(exe, sara, outputs=outputs)
            except Exception as e:
                lines = [f"Check VerityRF failed: {e}"]
            if use_sara:                                      # v0.9.195
                try:
                    extra, env, problems = App._vara_sara_args(self, exe, outputs.get("--list-devices", ""))
                    if problems:
                        lines += ["VARA mode would NOT start with SARA FM's settings:"] + ["  - " + p for p in problems]
                    else:
                        lines.append("VARA mode will start VerityRF with SARA FM's settings: "
                                     + vara_mode.command_text(vara_mode.build_command(exe, App._modem_mode(self)
                                                                                      if (vara_mode.is_vara(App._modem_mode(self)) or vara_mode.is_auto(App._modem_mode(self)))
                                                                                      else vara_mode.MODE_VARA_WIDE,
                                                                                      "", extra))
                                     + (f"  [{', '.join(f'{k}={x}' for k, x in env.items())}]" if env else ""))
                except Exception as e:
                    lines.append(f"VARA mode: could not work out VerityRF's options: {e}")
            self.after(0, lambda: self._vara_check_done(lines))
        threading.Thread(target=worker, daemon=True).start()

    def _verityrf_setup(self):
        import verityrf_setup_window
        w = getattr(self, "_vrf_setup_win", None)
        try:
            if w is not None and w.winfo_exists():
                w.lift()
                return
        except tk.TclError:
            pass
        exe = self._verityrf_exe() or ""
        self._vrf_setup_win = verityrf_setup_window.VerityRFSetup(
            self, exe=exe, log=self._log, boards_fn=ptt_mod.cm108_usb_ids,
            radio_lock=getattr(self, "radio_lock_name", "") or gateway_role.lock_name(getattr(self, "radio_number", 1)),
            radio=getattr(self, "radio_number", 1),
            drive=(self.vara_drive_var.get().strip() if hasattr(self, "vara_drive_var") else None),   # v0.9.236
            sara_board=App._sara_board_path(self),
            sara_devices=App._sara_device_names(self),
            sara_digi=(self.digi_alias_var.get().replace(",", " ").split() or [""])[0]
            if getattr(self, "digi_var", None) is not None and self.digi_var.get() else "")

    def _sara_device_names(self):
        """v0.9.219: SARA FM's own input and output sound card, by name."""
        try:
            return (self._dev_name(self.in_dev_var.get()), self._dev_name(self.out_dev_var.get()))
        except Exception:
            return ("", "")

    def _sara_board_path(self):
        """v0.9.217: the RA-Board chosen in Settings > Devices (its USB path), or None."""
        try:
            boards = getattr(self, "_ra_boards", None) or []
            sel = self.ra_board_combo.current()
            return boards[sel if sel >= 0 else 0][1] if boards else None
        except Exception:
            return None

    def _vara_check_done(self, lines):
        self._vara_check_lines = list(lines)
        for ln in lines:
            self._log(ln)
        # v0.9.211 (K6IRF: "nothing happened"): the result in front of the Devices window
        # too, not only in the log behind it
        if getattr(self, "_autorun", False) or getattr(self, "_show_check_box", False):
            try:
                parent = getattr(self, "devices_win", None)
                parent = parent if parent is not None and parent.winfo_viewable() else self
                messagebox.showinfo("Check VerityRF", "\n".join(lines[:30]) or "No result.", parent=parent)
            except Exception:
                pass

    def _vara_report_line(self) -> str:
        mode = App._modem_mode(self)
        if App._is_always_on(self):                              # v0.9.243
            k = getattr(self, "_own_vrf", None)
            e = getattr(k, "engine", None)
            now = (f"VerityRF on VARA port {App._vara_port(self)} (VARA FM {getattr(self, 'own_vrf_bw', 'narrow')}): "
                   f"{e.status_text()}" if e is not None and e.running
                   else ("VerityRF left stopped after repeated exits" if getattr(k, "gave_up", False)
                         else "VerityRF not running"))
            return f"Always on -- SARA on the KISS port and {now}"
        if vara_mode.is_auto(mode):                              # v0.9.199
            v = getattr(self, "vara", None)
            d = getattr(self, "door", None)
            now = (f"VerityRF for a VARA program -- {vara_mode.command_text(v.cmd)}: {v.status_text()}"
                   if v is not None else "SARA")
            return (f"{mode} -- now {now}; VARA port {App._vara_port(self)} "
                    f"{'listening' if d is not None else 'NOT listening'}")
        if not vara_mode.is_vara(mode):
            return "SARA (SARA FM's own modem)"
        v = getattr(self, "vara", None)
        if v is None:
            return f"{mode} -- VerityRF not running"
        out = f"{mode} -- {vara_mode.command_text(v.cmd)}: {v.status_text()}"
        if v.sessions:
            out += f"; {v.last_session_text()}"
        return out

    # ── mode switching (Ping/Pong Test vs BPQ32/KISS Bridge) ──────────
    def _on_mode_change(self):
        self._update_mode_controls()

    def _update_mode_controls(self):
        connected = self.engine is not None
        # v0.7.3: PING and Auto-Tune also work while bridged (not mid-session)
        self.ping_btn.configure(state="normal" if connected else "disabled")
        self.autotune_btn.configure(state="normal" if connected else "disabled")
        self.tune_btn.configure(state="normal" if connected else "disabled")
        self.txtune_btn.configure(state="normal" if connected and not getattr(self, "txtune", None)
                                  else "disabled")
        self.remote_kiss_chk.configure(state="normal")      # v0.9.89: changes restart it
        self.kiss_allow_entry.configure(state="normal")


    # ── BPQ32/KISS bridge ──────────────────────────────────────────────
    def _toggle_bridge(self):
        """Start the KISS bridge (stop it if running). v0.9.36: called by _connect."""
        if self.bridge:
            self._stop_bridge()
            return
        if not self.engine:
            return
        try:
            port = int(self.kiss_port_var.get().strip())
        except ValueError:
            messagebox.showwarning("KISS port", "Enter a valid TCP port number.")
            return

        def on_status(msg):
            self.after(0, lambda: self._on_bridge_status(msg))

        def on_air_frame(payload: bytes):
            # Queued to the engine's burst transmitter (v0.6.1), not a
            # thread per frame: frames that BPQ32 hands over together (a
            # MAXFRAME window) now go out under ONE key-up with tone-filled
            # gaps, so the channel never goes quiet mid-burst for the other
            # station to key up into. Non-blocking, so the bridge's
            # socket-reading loop is never held for the TX duration.
            self.stale.on_queued(bpq_bridge.unpack_batch(payload))      # v0.9.61
            self.engine.queue_transmit(payload, modulation=self._bridge_modulation(payload),
                                       on_sent=self._bridge_on_sent,
                                       on_error=self._bridge_on_error)

        host, allow = "127.0.0.1", None
        if self.remote_kiss_var.get():
            allow, err = bpq_bridge.parse_allowlist(self.kiss_allow_var.get())
            if err:
                messagebox.showwarning("Allow from", err)
                return
            host = "0.0.0.0"

        # v0.8.5: merge queued acknowledgments into one frame per burst
        self.engine.merge_payloads = bpq_bridge.merge_batches
        # v0.9.0: link report for the destination rides on each burst
        self.engine.finalize_payload = self._finalize_payload
        self.bridge = BpqBridge(on_air_frame=on_air_frame, on_status=on_status)
        self.bridge.on_client_frame = self._on_client_frame
        self.bridge.rewrite_from_client = self._rewrite_from_client      # v0.9.71
        try:
            self.bridge.start(port=port, host=host, allow=allow)
        except OSError as e:
            # v0.9.108: and try again in a moment. A station whose KISS port
            # never came up is off the air for BPQ32 and Winlink Express,
            # and on a headless one nobody is there to press Start again.
            messagebox.showerror("Bridge error", f"Could not start KISS server on port {port}: {e}")
            self.bridge = None
            if self.engine is not None and not getattr(self, "_bridge_retry", False):
                self._bridge_retry = True
                self._log("Trying the KISS port again in 5 s.")
                self.after(5000, self._retry_bridge)
            return
        self._bridge_retry = False
        if self._modulation() == ofdm.MOD_BPSK:
            # v0.8.4: field (v0.8.3) -- a BBS bridged in BPSK stalled two
            # downloads: a 7 x 256-byte BPSK window is ~21 s on the air, longer
            # than BPQ32's FRACK (20 s) and Winlink Express's (15 s max), so
            # every window timed out, was resent, and the resends crowded out
            # the acknowledgments (one download ran 17 minutes).
            f = len(ofdm.frame_encode(bytes(252), modulation=ofdm.MOD_BPSK)) / ofdm.SAMPLE_RATE
            self._log(f"WARNING: BPSK bridge -- a full 7-frame window takes ~{0.75 + 7 * f + 6 * audio_io.BURST_GAP_S:.0f} s "
                      f"on the air, longer than FRACK (BPQ32 20 s, Winlink Express 15 s): expect timeouts "
                      f"and stalls. Use QPSK unless the link is too weak for it; for BPSK set MAXFRAME 3.")
        if allow is not None:
            self._log(f"Network KISS access ON (port {port}). Connect from another PC with "
                      f"KISS-over-TCP host {', '.join(self._local_ipv4()) or 'this PC'} port {port}.")
            self._log(f"  Allowed from: this PC (always) + {', '.join(str(n) for n in allow)}")
            self._log("  KISS has no password: anyone allowed to connect can transmit on this "
                      "radio. If Windows Firewall asks, allow Private networks only.")
        self._update_mode_controls()
        self._start_chat_server()
        self._save_settings()

    @staticmethod
    def _local_ipv4() -> list:
        """This PC's IPv4 addresses (incl. Tailscale/AREDN), to tell the remote
        tester what to connect to. Best effort."""
        import socket as _s
        ips = set()
        try:
            for ip in _s.gethostbyname_ex(_s.gethostname())[2]:
                if not ip.startswith("127."):
                    ips.add(ip)
        except OSError:
            pass
        return sorted(ips)

    def _retry_bridge(self):
        """v0.9.108: one more go at the KISS port, if the modem is still on
        and nothing else has started the bridge meanwhile."""
        self._bridge_retry = False
        if self.engine is not None and self.bridge is None:
            try:
                self._start_bridge()
            except Exception as e:
                self._log(f"KISS port still not available: {e}")

    def _stop_bridge(self):
        self._stop_chat_server()
        if self.bridge:
            self.bridge.stop()
            self.bridge = None
        self.bridge_status_var.set("Bridge starts with Start.")
        self._update_mode_controls()

    def _on_bridge_status(self, msg: str):
        """GUI thread. Speed meters reset when a KISS client connects (a new
        Winlink/BPQ32 session) and log a one-line summary when it leaves."""
        if msg.startswith("KISS client connected"):
            self._kiss_connected = True
            self.rx_meter.reset()
            self.tx_meter.reset()
            self.retry_stats.reset()
        elif msg.startswith("KISS client disconnected") or msg.startswith("Stopped"):
            self._kiss_connected = False
            self._restore_gateway_levels(why="call finished")     # v0.9.87
        if msg.startswith("KISS client disconnected") and (
                self.rx_meter.total_bytes or self.tx_meter.total_bytes):
            self._log(self._speed_summary())
            self._save_speed_memory()      # v0.9.19: survives a crash or power cut too
        # A refusal (v0.7.5) goes in the log only: the status line keeps
        # showing who is actually connected.
        if not msg.startswith("Refused"):
            self.bridge_status_var.set(msg)
        self._log(f"Bridge: {msg}")

    def _speed_summary(self) -> str:
        e = throughput.fmt_elapsed(self.rx_meter.elapsed())
        return (f"Session summary ({e}):  RX {throughput.fmt_bytes(self.rx_meter.total_bytes)} "
                f"= {self.rx_meter.session_bps():.0f} bps   "
                f"TX {throughput.fmt_bytes(self.tx_meter.total_bytes)} "
                f"= {self.tx_meter.session_bps():.0f} bps"
                + (self.retry_stats.summary() if getattr(self, "retry_stats", None) else ""))

    def _update_speed_display(self):
        r, t = self.rx_meter, self.tx_meter
        if not (r.total_bytes or t.total_bytes):
            return
        self.speed_var.set(
            f"Speed  RX {r.rate_bps():.0f} bps (last {r.window_s:.0f}s)  ·  "
            f"session {r.session_bps():.0f} bps, {throughput.fmt_bytes(r.total_bytes)} "
            f"in {throughput.fmt_elapsed(r.elapsed())}     "
            f"TX {t.rate_bps():.0f} bps  ·  {throughput.fmt_bytes(t.total_bytes)}"
            + self._air_note() + self._auto_note())

    def _air_note(self) -> str:
        """'  ·  air 5400 bps (16QAM Wide)' -- the ceiling, beside the
        delivered rate (v0.9.167).

        Field (DW1IRF, 2026-11-27): "Did we indeed get to as fast as 5,167
        bps? Our speed gauge only tops 3k and I am not sure I even saw it go
        up to the 3k limit." The gauge was right and the figure was right:
        the gauge shows what is DELIVERED, and 5,167 was the air rate. He
        also asks whether VARA FM's 566/1188/2390/3188/4252/5668 are
        delivered or level rates -- they are a fixed ladder, so they are the
        equivalent of THIS number, which is why its display looks so much
        bigger than ours for a message that takes the same time.

        Showing both, side by side, makes that comparison honest without
        anyone having to do the arithmetic. The gap between them is the
        overhead, which is where the remaining speed actually is.
        """
        try:
            peer = getattr(self, "_last_tx_peer", None)
            mod = self.speed.mode_for(peer) if (self._auto() and peer) \
                else self._modulation()
            if mod is None:
                return ""
            return (f"  ·  air {ofdm.air_bps(mod):.0f} bps "
                    f"({link_adapt.NAMES.get(mod, self._mod_name(mod))})")
        except Exception:
            return ""

    def _auto_note(self) -> str:
        """'   ·  Auto: QPSK Wide to K6IRF-10' while Auto is on (v0.9.0)."""
        peer = getattr(self, "_last_tx_peer", None)
        if not self._auto() or not peer:
            return ""
        return f"     Auto: {link_adapt.NAMES.get(self.speed.mode_for(peer), '?')} to {peer}"

    def _bridge_on_sent(self, payload: bytes, modulation: int):
        """Called from the engine's burst transmitter after each frame is
        written (self-echo recording still happens via engine.on_tx_start
        at the real broadcast moment)."""
        mod_name = self._mod_name(modulation)
        n_frames = len(bpq_bridge.unpack_batch(payload))
        frames_note = f" ({n_frames} frames)" if n_frames != 1 else ""
        if link_adapt.session_frames(bpq_bridge.unpack_batch(payload)):
            self._last_session_activity = time.time()      # v0.9.48: not for UI beacons
        br = self.bridge
        if br is not None:
            br.frames_sent(payload)          # v0.9.0 KISS ACKMODE
        ax_frames = bpq_bridge.unpack_batch(payload)
        own = [f for f in ax_frames if not self._is_relayed_tx(f)]     # v0.9.37
        try:
            self._note_we_sent(own)                         # v0.9.63
            self.stale.on_aired(own)                        # v0.9.61
            self.relay_watch.expect(own)
        except Exception:
            pass
        ax25_bytes = sum(len(f) for f in own)
        try:
            retry_note = self.retry_stats.on_traffic("tx", own) if own else None
        except Exception:
            retry_note = None
        n_relay = len(ax_frames) - len(own)
        path = link_adapt.path_str(ax_frames[0]) if ax_frames else ""
        relay_note = ""
        if n_relay:
            relay_note = (f"  [digipeated{'' if n_relay == len(ax_frames) else f' {n_relay} of them'}"
                          f"  {link_adapt.path_str(next(f for f in ax_frames if self._is_relayed_tx(f)))}]")
        elif path:
            relay_note = f"  {path}"

        def on_gui_thread():
            if retry_note:
                self._log(retry_note)
            # Tk variables (callsign) are read here, on the GUI thread -- this
            # method itself runs on the transmit worker thread.
            self.tx_meter.add(ax25_bytes)
            src = "DIGI" if n_relay == len(ax_frames) and n_relay else \
                ("TERM" if self._term_frames(ax_frames) else "BPQ32")
            try:
                self.monitor.add("TX", ax_frames, None, mod_name)       # v0.9.261
            except Exception:
                pass
            self._log(f"TX ({src}->air)  {len(payload)} bytes{frames_note}  [{mod_name}]{relay_note}"
                      f"  {{{link_adapt.batch_trace(ax_frames)}}}")
            log_csv_row(my_call=self.call_var.get().strip().upper(), event="BPQ_TX",
                        note=f"{len(payload)} bytes {mod_name} ({n_frames}f)")
        self.after(0, on_gui_thread)

    def _bridge_on_error(self, e: Exception):
        self._report_error("TX (BPQ32->air) error", e)
        self.stale.clear_queued()
        br = self.bridge
        if br is not None:
            br.ack_all_pending()             # let BPQ32's own timers retry

    def _bridge_transmit(self, payload: bytes, modulation: int):
        try:
            # record_sent() happens via engine.on_tx_start (wired in
            # _connect), fired from inside transmit() at the actual
            # broadcast moment -- not here, before transmit() is even
            # called, which can be well before this specific
            # transmission's real turn if others are queued ahead of it.
            self.engine.transmit(payload, modulation=modulation)
            mod_name = self._mod_name(modulation)
            n_frames = len(bpq_bridge.unpack_batch(payload))
            frames_note = f" ({n_frames} frames)" if n_frames != 1 else ""
            self.after(0, lambda: self._log(f"TX (BPQ32->air)  {len(payload)} bytes{frames_note}  [{mod_name}]"))
            log_csv_row(my_call=self.call_var.get().strip().upper(), event="BPQ_TX",
                        note=f"{len(payload)} bytes {mod_name} ({n_frames}f)")
        except Exception as e:
            self._report_error("TX (BPQ32->air) error", e)

    # ── RX diagnostics ──────────────────────────────────────────────
    def _on_verbose_rx_change(self):
        if not self.engine:
            return
        # v0.9.0: rejects always feed the link reports; logged only when verbose
        self._verbose_rx = bool(self.verbose_rx_var.get())
        self.engine.receiver.on_reject = self._rx_reject_dispatch
        if self._verbose_rx:
            self._log("Verbose RX diagnostics ON — every rejected candidate will be logged.")

    def _on_carrier_wait(self, seconds: float):
        # v0.9.180: record who the wait was for before anything else. The
        # engine's own reading of the channel is in last_wait_info; the time
        # of the last frame decoded from the station being worked tells us
        # whether that reading was them or somebody else entirely.
        try:
            info = getattr(self.engine, "last_wait_info", None) if self.engine else None
            self.channel_share.note_hold(
                seconds,
                last_peer_rx_s=self.__dict__.get("_last_peer_rx_s"),
                level_dbfs=(info[0] if info else None))
        except Exception:
            pass
        # Called from a transmit thread, not the GUI thread -- hop over.
        # Always on (not gated behind Verbose RX): a station waiting out
        # a meaningful chunk of the carrier-sense timeout before every
        # transmission is directly actionable (e.g. a persistently high
        # local noise floor) and easy to miss if it only shows up buried
        # in a verbose log.
        msg = f"  [waited {seconds:.1f}s for clear channel before transmitting]"
        info = getattr(self.engine, "last_wait_info", None) if self.engine else None
        if info and seconds >= 3.0:
            # v0.7.2: say what the channel read during a long wait, so a log
            # shows whether it was real traffic (level well above the
            # threshold) or background noise sitting near it.
            lvl, thr, floor = info
            msg += f"  (channel read {lvl:.0f} dBFS vs busy above {thr:.0f}"
            msg += f", noise floor {floor:.0f}" if floor is not None else ""
            by = getattr(self.engine, "last_wait_by", None)
            # v0.7.6: open-squelch radios are detected by spectrum (carrier
            # quieting the hiss), not loudness -- say so, so the log reads right.
            # v0.9.100: in SARA-PP-only mode neither detector is consulted.
            msg += ("; held by another SARA FM station's carrier)" if by == "sara" else
                    "; carrier detected by spectrum)" if by in ("spectrum", "both") else ")")
        direct = getattr(self.engine, "last_wait_direct", 0.0) if self.engine else 0.0
        if direct >= 0.5:
            # v0.9.100: most of a long wait is usually the other station still
            # sending the rest of its window, which is nothing to fix.
            msg += f"  ({direct:.1f}s of it while another station was still sending)"
        if self.engine is not None and getattr(self.engine, "last_relay_yield", 0.0) >= 0.5:
            msg += f"  (and {self.engine.last_relay_yield:.1f}s leaving the channel to the digipeater's relay first)"
        if self.engine is not None and getattr(self.engine, "last_wait_gave_up", False):
            msg += ("  -- busy but no SARA-PP signal: local noise or interference? "
                    "Transmitted anyway (v0.9.12)")
        self.after(0, lambda: self._log(msg))

    def _rx_reject_dispatch(self, reason: str, info: dict):
        """Audio thread. A real frame lost to FEC/CRC counts against the peer
        we're hearing (its link report will say so); verbose logs everything."""
        # v0.9.42: always counted (the report shows them even without Verbose RX)
        rc = getattr(self, "_reject_counts", None)
        if rc is None:
            rc = self._reject_counts = collections.Counter()
        rc[reason] += 1
        if reason in link_adapt.LOST_REASONS:
            lock = getattr(self.engine, "_tx_lock", None) if self.engine else None
            if lock is None or not lock.locked():         # not our own transmission
                self.link_stats.on_lost(info.get("snr_db"))
        App._note_garbled(self, reason, info)
        if reason not in ofdm.OFDMReceiver.QUIET_REJECTS:
            lock = getattr(self.engine, "_tx_lock", None) if self.engine else None
            if lock is None or not lock.locked():
                self._last_lost_rx_t = time.time()        # v0.9.55: see _txtune_on_timeout
        if self._verbose_rx or reason not in ofdm.OFDMReceiver.QUIET_REJECTS:
            # v0.9.47: a frame lost after its preamble was recognised is always
            # logged (rare, and the clue when two stations can't hear each other)
            self._on_rx_reject(reason, info)

    # v0.9.50: a STRONG, clean preamble whose header/data still won't decode
    # is the mark of an overdriven transmitter (the radio's mic limiter /
    # ALC clips the OFDM peaks) -- a weak signal would show a weak preamble.
    # Field (DX1BBC -> DW1IRF, 0.9.49): at TX 40-85% every ping arrived with
    # preamble S/N 20-25 dB, -5.5 dBFS, and failed FEC/header (even BPSK);
    # at 20% the same pings arrived 1.5 dB quieter and decoded at once.
    GARBLED_MIN_PRE_SNR_DB = 18.0
    GARBLED_REASONS = ("fec_uncorrectable", "crc_fail", "low_header_confidence")
    GARBLED_HINT_EVERY_S = 120.0
    GARBLED_AFTER_OWN_TX_S = 4.0      # v0.9.88: longest frame (BPSK, ~3.4 s) + margin

    def _note_garbled(self, reason: str, info: dict):
        """Audio thread. Count strong-but-undecodable frames; hint once in a while."""
        pre = info.get("pre_snr_db")
        if reason not in App.GARBLED_REASONS or pre is None or pre < App.GARBLED_MIN_PRE_SNR_DB:
            return
        lock = getattr(self.engine, "_tx_lock", None) if self.engine else None
        if lock is not None and lock.locked():
            return                                        # our own transmission
        now = time.time()
        # v0.9.88: a frame that was already arriving while this station was
        # still transmitting lost its start to our own signal -- a collision,
        # not an overdriven sender. Field (0.9.87, DX1FLR -> DW1IRF-10): every
        # "won't decode" frame followed one of DW1IRF's own acknowledgments.
        if now - getattr(self.engine, "_last_tx_end", -1e9) < App.GARBLED_AFTER_OWN_TX_S:
            return
        hist = getattr(self, "_garbled_t", None)
        if hist is None:
            hist = self._garbled_t = collections.deque(maxlen=8)
        hist.append(now)
        self._garbled_last_t = now                        # v0.9.50: see _check_timeout
        self._garbled_total = getattr(self, "_garbled_total", 0) + 1
        recent = [t for t in hist if now - t <= 60.0]
        if len(recent) >= 2 and now - getattr(self, "_garbled_hint_t", 0.0) >= App.GARBLED_HINT_EVERY_S:
            self._garbled_hint_t = now
            msg = (f"NOTE: SARA FM signals arrive here strong (preamble S/N {pre:.0f} dB) but won't "
                   f"decode -- {len(recent)} in the last minute. That is what an OVERDRIVEN transmitter "
                   f"looks like: the sending station's radio clips the signal. Ask them to LOWER their "
                   f"TX level (e.g. 20%) and ping again, then run Tune TX.")
            self.after(0, lambda m=msg: self._log(m))

    def _on_rx_reject(self, reason: str, info: dict):
        # called from the audio callback thread -- hop to the GUI thread
        parts = ", ".join(f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}"
                           for k, v in info.items())
        self.after(0, lambda: self._log(f"  [rejected: {reason}  {parts}]"))

    # ── ping / pong ───────────────────────────────────────────────────
    # Also used to LABEL a received frame's modulation (_mod_name). v0.9.4:
    # header code 2 is 16QAM Wide (it was the retired narrow 8PSK).
    _MOD_NAME_TO_CODE = {"BPSK": ofdm.MOD_BPSK, "QPSK": ofdm.MOD_QPSK, "16QAM Wide": ofdm.MOD_QAM16_WIDE,
                         "QPSK Wide": ofdm.MOD_QPSK_WIDE,   # v0.8.0
                         "64QAM Wide": ofdm.MOD_QAM64_WIDE,   # v0.9.18 (experimental)
                         "16QAM Wide C": ofdm.MOD_QAM16_WIDE_C,   # v0.9.24 coded
                         "64QAM Wide C": ofdm.MOD_QAM64_WIDE_C}
    _MOD_CODE_TO_NAME = {v: k for k, v in _MOD_NAME_TO_CODE.items()}

    def _modulation(self) -> int:
        """The fixed modulation chosen, or for "Auto" (v0.9.0) the start
        mode -- pings, pongs, TUNE and Auto-Tune use QPSK; bridge traffic
        goes through _bridge_modulation()."""
        choice = getattr(self, "_mod_choice", None) or self.modulation_var.get()
        if choice == "Auto":
            return ofdm.MOD_QPSK
        return self._MOD_NAME_TO_CODE.get(choice, ofdm.MOD_BPSK)

    def _apply_allow64(self):
        top = ofdm.MOD_QAM64_WIDE if self.allow64_var.get() else ofdm.MOD_QAM16_WIDE
        self.speed.max_idx = link_adapt.LADDER.index(top)

    def _auto(self) -> bool:
        return getattr(self, "_mod_choice", "") == "Auto"

    def _bridge_modulation(self, payload: bytes) -> int:
        """Bridge thread: the mode for a batch from BPQ32 -- per destination
        station when Auto (v0.9.0)."""
        if not self._auto():
            return self._modulation()
        # v0.9.37: per radio hop (the next digipeater, else the destination);
        # a batch for several hops goes at the slowest of their speeds
        hops = []
        for f in bpq_bridge.unpack_batch(payload):
            h = link_adapt.ax25_hops(f)[0]
            if h and h not in hops:
                hops.append(h)
        if not hops:
            return self.speed.mode_for(None)
        self._last_tx_peer = hops[0]
        modes = [self.speed.mode_for(h) for h in hops]
        mode = min(modes, key=link_adapt.LADDER.index)
        # v0.9.56: a connect request (SABM) is tiny and losing it costs a whole
        # retry timer -- send it no faster than QPSK Wide (not narrow QPSK: Auto
        # skips that for stations whose low carriers are weak, v0.9.13). Field (DW1IRF via DV1UK,
        # 0.9.55): a new connection warm-started at 16QAM Wide, the SABM failed
        # at DV1UK (S/N 29 dB, FEC failed) and the connect waited 15 s for nothing.
        if any(App._is_sabm_frame(f) for f in bpq_bridge.unpack_batch(payload)):
            if link_adapt.LADDER.index(mode) > link_adapt.LADDER.index(ofdm.MOD_QPSK_WIDE):
                mode = ofdm.MOD_QPSK_WIDE
        return mode

    @staticmethod
    def _is_sabm_frame(f: bytes) -> bool:
        a = link_adapt.ax25_addresses(f)
        if a is None:
            return False
        n = 7 * len(a[0])
        return len(f) > n and link_adapt.is_sabm(f[n])

    @classmethod
    def _mod_name(cls, modulation: int) -> str:
        return cls._MOD_CODE_TO_NAME.get(modulation, "BPSK")

    @staticmethod
    def _fec_note(frame) -> str:
        """Visible only when FEC actually repaired something: each such
        frame is one that would have been DROPPED before v0.6.0 (CRC fail
        -> a BPQ32 retry, a full round trip). Silent otherwise, so normal
        clean traffic doesn't get noisier."""
        n = getattr(frame, "fec_corrected", 0)
        return f"  [FEC repaired {n} byte{'s' if n != 1 else ''}]" if n else ""

    # ── graphical ping window (v0.7.3) ───────────────────────────────
    def _ping_window(self, open_it: bool):
        """The VARA-style ping window: returns it (creating/raising it when
        open_it), or None if it isn't open and shouldn't be opened."""
        w = self.ping_win
        if w is not None:
            try:
                if not w.winfo_exists():
                    w = None
            except tk.TclError:
                w = None
        if w is None and open_it:
            w = ping_window.PingWindow(self, on_ping=self._send_ping, on_autotune=self._start_autotune,
                                       target_var=self.target_var,
                                       on_target=self._ping_target_changed,
                                       rx_var=self.rx_gain_db_var, tx_var=self.tx_level_var,
                                       loc_var=self.target_loc_var, prof_var=self.target_prof_var,
                                       on_save=self._save_target, on_remove=self._remove_target,
                                       on_vara_ping=lambda: App._vara_ping(self),
                                       on_vara_tune=lambda: App._vara_tune(self))
            try:  # open beside the main window, kept on screen
                self.update_idletasks()
                x = min(self.winfo_rootx() + self.winfo_width() + 10,
                        max(0, self.winfo_screenwidth() - ping_window.PingWindow.W - 40))
                w.geometry(f"+{x}+{max(0, self.winfo_rooty())}")
            except tk.TclError:
                pass
        self.ping_win = w
        if w is not None:
            try:
                w.set_targets(list(self.target_combo["values"]))
            except Exception:
                pass
            w.set_peers(self.call_var.get().strip().upper(),
                        self.target_var.get().strip().upper() or proto.BROADCAST)
            if open_it:
                w.lift()
        return w

    # ── v0.9.96: new-version notice, like VARA FM ────────────────────
    def _check_update(self, manual: bool = False):
        """Ask GitHub (in the background) for the latest release. Automatic
        checks are quiet when nothing is found or there is no internet."""
        if not manual and not self.update_check_var.get():
            return
        def work():
            res = update_check.latest(timeout=8)
            self.after(0, lambda: self._update_result(res, manual))
        threading.Thread(target=work, daemon=True, name="update-check").start()
        if manual:
            self._log("Checking for a new SARA FM version ...")

    def _update_result(self, res, manual: bool):
        if res is None:
            if manual:
                self._log("Could not check for a new version (no internet, or the download page "
                          "can't be reached from here).")
                messagebox.showinfo("SARA FM", "Could not check for a new version right now.\n\n"
                                    f"Downloads: {update_check.RELEASES_PAGE}")
            return
        ver, url = res
        self._update_url = url or update_check.RELEASES_PAGE
        if update_check.is_newer(ver, ofdm.VERSION):
            v = update_check.short(ver)
            self.update_var.set(f"New SARA FM {v} available -- click to download")
            if not self.update_lbl.winfo_manager():
                self.update_lbl.pack(side="right", padx=8)
            self._log(f"A new SARA FM version is available: {v} (this is {update_check.short(ofdm.VERSION)}). "
                      f"Download: {self._update_url}")
            notes = getattr(res, "notes", "") or ""
            if notes:
                self._log(f"  What's new in {v}: {notes}")
            if manual:
                direct = self._update_url.lower().split("?")[0].endswith((".exe", ".zip", ".msi"))
                if messagebox.askyesno("SARA FM", f"SARA FM {v} is available (this is "
                                       f"{update_check.short(ofdm.VERSION)})."
                                       + (f"\n\n{notes}" if notes else "")
                                       + ("\n\nDownload it now? Your browser saves the installer; run it "
                                          "to update (your settings are kept)." if direct
                                          else "\n\nOpen the download page?")):
                    self._open_update_page()
        elif manual:
            self._log(f"SARA FM is up to date ({update_check.short(ofdm.VERSION)}).")
            messagebox.showinfo("SARA FM", f"SARA FM {update_check.short(ofdm.VERSION)} is the latest version.")

    def _open_update_page(self):
        import webbrowser
        try:
            webbrowser.open(getattr(self, "_update_url", None) or update_check.RELEASES_PAGE)
        except Exception as e:
            self._log(f"Could not open the browser: {e}")

    # ── v0.9.93: menus laid out like VARA FM ─────────────────────────
    def _open_ping_window(self):
        """Ping on the menu bar: the Ping window, where the station is picked,
        Ping and Auto-Tune are pressed and the levels can be slid by hand.
        v0.9.94: opening it is choosing that station -- its saved levels are
        on the sliders straight away (on a gateway too)."""
        if self._ping_window(open_it=True) is not None and self.target_var.get().strip():
            self._ping_target_changed()

    def _ping_target_changed(self):
        """A station picked in the Ping window: its saved levels come back (the
        sliders show them) and the window starts fresh.
        v0.9.94: also on a gateway. Field (DW1IRF, 0.9.93): with "This
        station is a gateway" ticked, picking a station kept the gateway's
        levels, so the sliders didn't match that station's saved levels.
        Pinging and tuning from the Ping window is this station calling out,
        like a gateway calling a station (v0.9.87); the gateway's own levels
        come back for the next caller."""
        self._on_target_selected()
        if self._is_gateway():
            call = self.target_var.get().strip()
            t = self._find_target(call)
            if t and t[2]:
                if getattr(self, "_gw_levels", None) is None:
                    self._gw_levels = self._current_profile()
                    self._log("Gateway: using the saved levels of the station you ping; the gateway's "
                              "own levels come back for the next caller.")
                self._apply_profile(call, t[2], why="picked in the Ping window")
        try:
            self._show_target_location()
        except Exception:
            pass
        w = self.ping_win
        if w is not None:
            w.reset_result()
            w.set_peers(self.call_var.get().strip().upper(),
                        self.target_var.get().strip().upper() or proto.BROADCAST)

    def _show_tune_view(self):
        """Settings > Tune: the full window, with Target, Location, Save,
        Modulation and PING."""
        self.view_var.set("full")
        self._apply_view("full")
        try:
            self.deiconify()
            self.lift()
            self.target_combo.focus_set()
        except Exception:
            pass

    def _note_peer_version(self, call: str, ver) -> None:
        """Remember what a station answered, so the Stations list can show it
        without probing again. Memory only -- a version is a fact about the
        software running right now, and writing it to the settings file would
        leave a stale number behind after that station updates."""
        try:
            d = getattr(self, "_peer_versions", None)
            if d is None:
                d = self._peer_versions = {}
            d[(call or "").upper()] = tuple(ver)
            if getattr(self, "_version_probe", None):
                self._version_probe = None
        except Exception:
            pass

    # ── the version probe (v0.9.188) ────────────────────────────────
    # Its own action, not part of every ping, and the reason is in
    # protocol.PING_FLAG_VERSION: a station older than 0.9.188 running in
    # bridge mode -- which is how every gateway runs -- refuses a ping whose
    # flag byte carries a bit it does not know. It does not ignore the bit;
    # it stops seeing the frame as a ping. On an ordinary ping that would
    # turn a working gateway into one that looks dead.
    #
    # Confined to a probe the operator chose, silence becomes an answer
    # rather than a mystery: an ordinary ping to the same station still
    # works, so no reply here means "older than 0.9.188".
    def _send_version_probe(self):
        target = self.target_var.get().strip().upper() or "*"
        self._log(f"Version probe to {target}...")
        self._log("  (No reply to this, when an ordinary Ping works, means "
                  "that station runs a version older than 0.9.188.)")
        self._version_probe = {"target": target, "at": time.time()}
        self._send_ping(want_version=True)

    def _send_ping(self, modulation: int | None = None, want_carrier: bool = False,
                   want_version: bool = False):
        if not self.engine:
            v = getattr(self, "vara", None)
            if v is not None and v.running:                     # v0.9.194
                # v0.9.219 (K6IRF): in Auto, with a Winlink VARA FM session open, SARA FM's modem
                # comes back beside VerityRF for this one ping
                if not (vara_mode.is_auto(App._modem_mode(self)) and App._side_ping_start(self)):
                    if not vara_mode.is_auto(App._modem_mode(self)):
                        self._log("Ping is SARA FM's own: switch the Modem to SARA or Auto (Settings > Devices) "
                                  "to ping.")
                    return
            else:
                return
        if not self._ping_allowed():
            return
        my_call = self.call_var.get().strip().upper()
        target = self.target_var.get().strip().upper() or "*"
        App._remember_target(self, target)   # v0.9.114
        self.seq_counter = (self.seq_counter + 1) % 256
        seq = self.seq_counter
        if modulation is None and self._auto():
            # v0.9.41: with Auto, PING and Auto-Tune use BPSK -- the most
            # sensitive mode (decodes ~4 dB below QPSK), like VARA FM's ping.
            # The pong comes back in the same mode.
            modulation = ofdm.MOD_BPSK
        mod = self._modulation() if modulation is None else modulation
        quieter = App._wants_quieter(self, target)
        if quieter:
            # v0.9.62: ask once per clipped reply seen, not on every ping for a minute
            getattr(self, "_quieter_ask", {}).pop(target.upper(), None)
        # v0.9.52: every ping asks for the data-carrier S/N (v0.9.14+ answer it):
        # the Ping window shows it -- it's what Tune TX goes by
        payload = proto.make_ping(my_call, target, seq, want_carrier=True,
                                  ask_quieter=quieter, want_version=want_version)
        self.outstanding[seq] = time.time()
        self._ping_sent_t = getattr(self, "_ping_sent_t", {})
        self._ping_sent_t[seq] = time.time()
        self._sent_seqs.append((seq, time.time()))   # duplicate-callsign check (v0.8.2)
        mod_label = self.modulation_var.get() if modulation is None else self._mod_name(mod)
        if self._auto() and not want_carrier and mod == ofdm.MOD_BPSK:
            mod_label = "Auto: BPSK"
        if want_carrier:
            pct = int(round(getattr(self.engine, "tx_level", 0) * 100))
            mod_label += f", TX level {pct}%"
        if quieter:
            mod_label += ", asks for a quieter reply"
        self._log(f"TX PING  seq={seq}  {my_call} -> {target}  [{mod_label}]")
        if getattr(self, "_side_ping", None) is True:            # v0.9.219: which ping it was
            self._side_ping = seq
        log_csv_row(my_call=my_call, peer_call=target, seq=seq, event="TX_PING",
                    note=self.modulation_var.get())
        threading.Thread(target=self._transmit_thread, args=(payload, mod), daemon=True).start()
        self.after(int(PING_TIMEOUT_S * 1000), lambda: self._check_timeout(seq, my_call, target))
        w = self._ping_window(open_it=not self.batch_running)
        if w is not None:
            self._ping_win_seq = seq
            w.set_pinging(seq)
        self._ping_rec(state="pinging", seq=seq, local=my_call, remote=target,
                       you=None, they=None, carriers=[None, None], rtt=None, advice=[])

    def _transmit_thread(self, payload: bytes, modulation: int):
        try:
            self.engine.transmit(payload, modulation=modulation, ignore_dcd=True)  # pings ignore DCD, as in VARA (v0.7.7)
        except Exception as e:
            self._report_error("TX error", e)

    # v0.9.50: the far station's REPLY can be what's overdriven. Field
    # (0.9.50, fresh install at DX1BBC, TX 40%): DX1BBC heard every one of
    # DW1IRF's Auto-Tune pings and answered; each pong reached DW1IRF strong
    # (preamble 25 dB) but clipped -- and Auto-Tune, seeing "no reply",
    # changed DW1IRF's OWN level, which couldn't help. Now a strong clipped
    # frame arriving while a ping waits for its pong means "they answered":
    # our TX level stays, and the next ping asks them to answer quieter
    # (PING_FLAG_QUIETER); the responder halves its reply level for us.
    QUIETER_ASK_S = 60.0
    QUIETER_MIN_LEVEL = 0.05

    # v0.9.247: no sound at all from the radio while a reply was due
    SILENT_AFTER = 2            # timeouts in a row before saying so
    SILENT_REPEAT_S = 300.0

    def _check_silent_radio(self, target: str, now: float = None):
        e = getattr(self, "engine", None)
        if e is None or not hasattr(e, "raw_peak_between"):
            return
        now = time.time() if now is None else now
        t0 = getattr(e, "_last_tx_end", 0.0) + 0.3
        if now - t0 < 1.0:
            return
        peak = e.raw_peak_between(t0, now)
        silent = peak is None or peak < e.SILENT_RAW_DBFS
        self._silent_count = (getattr(self, "_silent_count", 0) + 1) if silent else 0
        if not silent:
            self._radio_silent = None
            return
        if self._silent_count < self.SILENT_AFTER:
            return
        level = "no audio at all" if peak is None else f"loudest {peak:.0f} dBFS before RX gain"
        self._radio_silent = {"t": now, "target": target, "peak": peak}
        if now - getattr(self, "_silent_said", 0.0) >= self.SILENT_REPEAT_S:
            self._silent_said = now
            self._log(f"NO SOUND FROM THE RADIO while waiting for {target}'s reply ({level}, "
                      f"{self._silent_count} pings in a row) -- not even a squelch burst. If you hear "
                      f"{target} answer on another radio, its audio is not reaching SARA FM: check this "
                      f"radio's volume knob, the RX audio cable at the radio and at the interface, and "
                      f"the interface's RX pot.")

    def _check_clipped_reply(self, seq: int, target: str):
        sent = getattr(self, "_ping_sent_t", {}).pop(seq, None)
        last = getattr(self, "_garbled_last_t", 0.0)
        if sent is None or last < sent + 0.3 or target in ("", "*"):
            return False
        asks = getattr(self, "_quieter_ask", None)
        if asks is None:
            asks = self._quieter_ask = {}
        asks[target.upper()] = time.time()
        self._log(f"  ...but a strong, CLIPPED reply came back: {target} hears you and answered, its "
                  f"radio is overdriven. The next ping asks {target} to answer quieter "
                  f"(and {target} should run Auto-Tune / Tune TX to you, or lower its TX level).")
        at = getattr(self, "autotune", None)
        if at is not None and seq == at.get("seq"):
            at["reply_clipped"] = True
        return True

    def _wants_quieter(self, target: str) -> bool:
        t = getattr(self, "_quieter_ask", {}).get((target or "").upper())
        return t is not None and time.time() - t <= App.QUIETER_ASK_S

    def _pong_level_for(self, call: str, current: float) -> float:
        lv = getattr(self, "_pong_level", {}).get((call or "").upper())
        return current if lv is None else min(lv, current)

    # v0.9.62: at most -12 dB below our own level. Field (0.9.61, DX1FLR ->
    # DW1IRF): DX1FLR asked on every ping for a minute; DW1IRF went 14% -> 7%
    # -> 5% and DX1FLR still said "clipped" -- so it wasn't DW1IRF's level --
    # but at 5% DW1IRF's SignaLink VOX barely keyed and DX1FLR then read it as
    # too quiet (-47 dBFS). Still "clipped" at the floor: not our level, so
    # we answer normally again and ignore that station's asks for a while.
    QUIETER_MAX_CUT = 0.25
    QUIETER_IGNORE_S = 600.0

    def _on_quieter_request(self, call: str, current: float) -> float:
        """Responder: the pinging station says our replies arrive clipped.
        Returns the level to answer at; `current` means "back to normal"."""
        pl = getattr(self, "_pong_level", None)
        if pl is None:
            pl = self._pong_level = {}
        ign = getattr(self, "_quieter_ignore", None)
        if ign is None:
            ign = self._quieter_ignore = {}
        key = call.upper()
        if time.time() - ign.get(key, -1e9) < App.QUIETER_IGNORE_S:
            return App._pong_level_for(self, call, current)
        floor = max(App.QUIETER_MIN_LEVEL, round(current * App.QUIETER_MAX_CUT, 2))
        cur = App._pong_level_for(self, call, current)
        if cur <= floor + 1e-6:
            pl.pop(key, None)
            ign[key] = time.time()
            return current
        new = max(floor, round(cur * 0.5, 2))
        pl[key] = new
        return new

    def _ping_rec(self, **kw):
        """v0.9.111: record what the Ping window would be showing. The window
        may not exist -- on the Pi there is often no screen at all -- so this
        is kept whether or not one is open, and the web page draws from it."""
        try:
            st = getattr(self, "ping_state", None)
            if not isinstance(st, dict):
                st = self.ping_state = {}
            st.update(kw)
            st["t"] = time.time()
        except Exception:
            pass

    def _check_timeout(self, seq, my_call, target):
        if getattr(self, "_side_ping", None) == seq:            # v0.9.219
            self.after(300, lambda: App._side_ping_end(self))
        if seq in self.outstanding:
            del self.outstanding[seq]
            self._log(f"TIMEOUT  seq={seq} — no pong from {target}")
            App._check_clipped_reply(self, seq, target)
            App._check_silent_radio(self, target)               # v0.9.247
            w = self._ping_window(open_it=False)
            if w is not None and seq == self._ping_win_seq:
                w.set_timeout()
            if seq == (getattr(self, "ping_state", None) or {}).get("seq"):
                self._ping_rec(state="timeout")
            at = getattr(self, "autotune", None)
            if at and seq == at.get("seq"):
                self._autotune_on_timeout()
            tt = getattr(self, "txtune", None)
            if tt and seq == tt.get("seq"):
                self._txtune_on_timeout()
            log_csv_row(my_call=my_call, peer_call=target, seq=seq, event="TIMEOUT")

    QUALITY_CLIP_HINT = 1.0
    # Quality is the ratio of received signal level to the reference waveform's
    # own level. Near 1.0 is a strong, clean signal. Above 1.0 means the
    # received audio is louder than the digital reference itself -- which
    # physically means analog gain somewhere (RX input level, most likely) has
    # been pushed past unity, toward clipping. It is common to see occasional
    # frame failures start exactly when quality climbs past this line, even
    # though most frames still limp through -- that pattern means back off
    # gain, not push it further.

    def _quality_str(self, quality: float) -> str:
        s = f"quality={quality:.2f}"
        if quality > self.QUALITY_CLIP_HINT:
            s += "  (>1.0 — likely overdriven; try lowering RX/TX gain)"
        return s

    # ── DCD (v0.7.7) ────────────────────────────────────────────────
    RADIO_LABELS = {1: "Radio 1 (the first, e.g. VHF)", 2: "Radio 2 (the second, e.g. UHF)"}   # v0.9.235
    ROLE_LABELS = {gateway_role.ROLE_VOLUNTEER: "Volunteer station",            # v0.9.216
                   gateway_role.ROLE_ALWAYS_ON: "Volunteer, always on",       # v0.9.243
                   gateway_role.ROLE_GATEWAY: "PAREDN gateway"}
    DCD_LABELS = {"auto": "Auto", "sara": "SARA-PP signals only", "off": "Off (never wait)"}
    DCD_STUCK_LOG_S = 15.0

    def _dcd_mode_code(self) -> str:
        label = self.dcd_mode_var.get()
        for code, lab in self.DCD_LABELS.items():
            if lab == label:
                return code
        return "auto"

    def _apply_dcd_mode(self):
        if self.engine:
            self.engine.dcd_mode = self._dcd_mode_code()

    def _dcd_override(self):
        if self.engine:
            self.engine.override_dcd(3.0)
            self._log("DCD override: transmitting anyway.")

    def _update_status_gauges(self):
        """v0.9.34: speed gauge, TCP lamp and the status bar's mode field."""
        r, t = self.rx_meter, self.tx_meter
        bps = max(r.rate_bps(), t.rate_bps()) if (r.total_bytes or t.total_bytes) else 0.0
        peer = getattr(self, "_last_tx_peer", None)
        mode = link_adapt.NAMES.get(self.speed.mode_for(peer), "") if (self._auto() and peer) else \
            ("" if self._auto() else self.modulation_var.get())
        sg = getattr(self, "speed_gauge", None)
        if sg is not None:
            sg.set_value(bps, (f"{bps:.0f} bps" + (f"  {mode}" if mode else "")) if bps else
                         ("idle" + (f"  {mode}" if mode else "")))
        connected = bool(getattr(self, "_kiss_connected", False))
        if getattr(self, "tcp_lamp", None) is not None:
            self.tcp_lamp.set(connected)
        if getattr(self, "sb_mode_var", None) is not None:
            m = "BPQ32 bridge" + ("  ·  DIGI on" if getattr(self, "digi_var", None) is not None
                                  and self.digi_var.get() else "")
            self.sb_mode_var.set(f"{m}  ·  {'Auto' if self._auto() else self.modulation_var.get()}"
                                 + (f" ({mode})" if self._auto() and mode else ""))

    def _update_lamps(self):
        """v0.9.33: TX / RX lamps (keyed; a SARA frame arriving)."""
        e = self.engine
        tx = bool(e is not None and getattr(e, "_ptt_keyed", False))
        # v0.9.193: lit while a release has failed too. A failed release used
        # to put the lamp OUT (the key-down clears it either way) -- dark in
        # exactly the case where the radio may be on the air.
        tx = tx or App._ptt_stuck_anywhere(self)
        rx = False
        try:
            rx = bool(e is not None and e.receiver.receiving_frame())
        except Exception:
            pass
        if getattr(self, "tx_lamp", None) is not None:
            self.tx_lamp.set(tx)
            self.rx_lamp.set(rx and not tx)
        web = getattr(self, "web", None)          # v0.9.110: see WebUI._lamp_since
        if web is not None:
            if tx:
                web.note_lamp("tx")
            elif rx:
                web.note_lamp("rx")

    def _update_dcd(self):
        self._update_lamps()
        e = self.engine
        if e is None:
            return
        try:
            busy, why = e.dcd_state()
        except Exception:
            return
        color = "#f2c94c" if busy else ("#888" if why == "off" else "#3c3")
        self.dcd_lamp.itemconfigure(self._dcd_dot, fill=color)
        self.dcd_text_var.set(f"busy -- {why}" if busy else
                              {"off": "off -- never waits", "override": "override (transmitting anyway)",
                               "tone ignored": "clear (ignoring a steady ~1 kHz tone)"}.get(why, "clear"))
        # v0.9.25: say once when a steady tone at the input gets ignored
        n = getattr(self.engine, "steady_tone_count", 0)
        if n != getattr(self, "_steady_tone_logged", 0):
            self._steady_tone_logged = n
            self._log(f"DCD: a steady tone near 1 kHz has been at the input for "
                      f"{audio_io.FILL_STEADY_S:.0f}s with no SARA-PP frame -- not a SARA-PP station, "
                      f"so DCD now ignores it. (It looks like SARA-PP's fill tone; likely hum or whine "
                      f"from the sound card or cabling, or a carrier on the frequency.)")
        self.dcd_override_btn.configure(state="normal" if busy else "disabled")
        # Stuck-busy diagnostic: what each detector read, so a field log shows
        # why DCD held (and whether "SARA-PP signals only" would help).
        now = time.time()
        if busy:
            if self._dcd_busy_since is None:
                self._dcd_busy_since, self._dcd_frames_at_start = now, self._frames_seen
                self._dcd_logged = False
            elif (not self._dcd_logged and now - self._dcd_busy_since >= self.DCD_STUCK_LOG_S
                  and self._frames_seen == self._dcd_frames_at_start):
                self._dcd_logged = True
                self._log(self._dcd_diagnostic(why))
        else:
            self._dcd_busy_since = None

    def _dcd_diagnostic(self, why: str) -> str:
        e = self.engine
        db = tuning.dbfs
        parts = [f"DCD busy {self.DCD_STUCK_LOG_S:.0f}s with no SARA-PP frames heard -- {why}."]
        try:
            parts.append(f"level {db(e._rx_rms_ema):.0f} dBFS vs busy above {db(e.busy_threshold_rms()):.0f}"
                         + (f" (noise floor {db(e.noise_floor_rms):.0f})" if e.noise_floor_rms else ""))
            if getattr(e, "_spec_ema", None) is not None and getattr(e, "spec_baseline_db", None) is not None:
                parts.append(f"spectrum ratio {e._spec_ema:+.0f} dB vs idle baseline {e.spec_baseline_db:+.0f} "
                             f"(busy at +{audio_io.SPECTRAL_MARGIN_DB:.0f})")
            if getattr(e, "_fill_ema", None) is not None:
                parts.append(f"fill tone {e._fill_ema:+.0f} dB (busy at +{audio_io.FILL_DETECT_DB:.0f})")
        except Exception:
            pass
        if getattr(e, "dcd_mode", "auto") == "sara":           # v0.9.240: it already is
            parts.append("If nobody is transmitting, something at the input is whistling near 1 kHz "
                         "(hum, a sound-card or USB whine, or a carrier) -- check the cabling and the "
                         "interface's ground, and please send this log.")
        else:
            parts.append("If nobody is transmitting, set DCD Mode to 'SARA-PP signals only' "
                         "and please send this log.")
        return "  ".join(parts)

    # ── signal display (v0.7.0) ─────────────────────────────────────
    METER_W = 300

    def _meter_x(self, db: float) -> int:
        return int(max(0.0, min(1.0, (db + 60.0) / 60.0)) * self.METER_W)

    # v0.9.126: how long the web page's peak hold looks back. The page polls
    # every 350 ms at best and reads whatever the needle happens to show; a
    # pong is a burst of well under a second, so it usually falls between two
    # polls and the browser's meter never moves -- while open-squelch hiss,
    # being continuous, always registers. Field (DW1IRF-5): "with actual
    # sound from a Pong the rx level doesn't move at all, only when a loud
    # noise". The desktop window is unaffected: its needle runs at 15 fps.
    RX_PEAK_HOLD_S = 3.0

    def _update_meter(self, rms: float):
        db = tuning.dbfs(rms)
        g = getattr(self, "gauge", None)
        if g is not None:
            g.set_level(db)
        # Remember the recent levels so a reader sampling slowly still sees
        # the loudest moment rather than whatever instant it caught.
        recent = getattr(self, "_rx_recent", None)
        if recent is None:
            recent = self._rx_recent = collections.deque(maxlen=256)
        now = time.time()
        recent.append((now, db))
        cut = now - self.RX_PEAK_HOLD_S
        while recent and recent[0][0] < cut:
            recent.popleft()
        color = "red" if db > -3 else ("#3c3" if tuning.in_target(db) else "#cc3")
        self.meter.coords(self.meter_bar, 0, 4, self._meter_x(db), 12)
        self.meter.itemconfigure(self.meter_bar, fill=color)
        e = self.engine
        floor = getattr(e, "noise_floor_rms", None) if e else None
        txt = f"{db:5.0f} dBFS"
        if floor:
            txt += f"   noise {tuning.dbfs(floor):.0f}   busy above {tuning.dbfs(e.busy_threshold_rms()):.0f}"
        self.rx_meter_var.set(txt)
        clipping = e is not None and getattr(e, "raw_peak", 0.0) >= tuning.CLIP_RAW_PEAK
        if clipping:
            # v0.9.14: our own transmit audio leaking into the input (common
            # with RA-Board setups) isn't receive clipping -- the receiver
            # ignores its input while transmitting. Field: DX1BBC showed red
            # on every TX.
            lock = getattr(e, "_tx_lock", None)
            if (lock is not None and lock.locked()) or time.time() - getattr(e, "_last_tx_end", 0.0) < 1.0:
                clipping = False
        self.clip_var.set("CLIP: lower radio volume / Windows level" if clipping else "")

    def _gain_db(self) -> float:
        return 20 * __import__("math").log10(self._levels()[0])

    def _signal_str(self, frame) -> str:
        snr, lvl = getattr(frame, "snr_db", None), getattr(frame, "level_dbfs", None)
        if snr is None or lvl is None:
            return self._quality_str(frame.quality)
        s = f"S/N {snr:+.0f} dB  level {lvl:.0f} dBFS"
        if lvl > -3:
            s += "  (hot -- lower RX gain)"
        return s

    def _note_frame(self, frame):
        snr, lvl = getattr(frame, "snr_db", None), getattr(frame, "level_dbfs", None)
        if snr is None or lvl is None:
            return
        self.signal_var.set(f"Last frame: S/N {snr:+.0f} dB ({tuning.snr_verdict(snr)}),  "
                            f"level {lvl:.0f} dBFS ({tuning.level_verdict(lvl)})")
        g = getattr(self, "gauge", None)
        if g is not None:
            g.set_frame_level(lvl)
        sg = getattr(self, "snr_gauge", None)
        if sg is not None:
            v = tuning.snr_verdict(snr).split()[0]
            color = {"excellent": sg.GREEN_LIT, "good": sg.GREEN_LIT, "marginal": sg.AMBER_LIT}.get(v, sg.RED_LIT)
            sg.set_value(snr, f"S/N {snr:+.0f} dB  {v}", color)

    # ── automatic speed (v0.9.0) ────────────────────────────────────
    def _finalize_payload(self, payload: bytes, modulation: int) -> bytes:
        """TX worker thread: add the link report for this batch's destination
        (bridge traffic only; pings aren't batches and pass unchanged)."""
        if self.bridge is None or chat.is_chat(payload):
            return payload
        hop, _ = link_adapt.first_frame_hops(payload)      # v0.9.37: the radio hop
        if not hop:
            return payload
        payload = link_adapt.attach_report(payload, self.link_stats.take_report(hop))
        lv = App._ll(self).next_frame(hop) if App._ll(self) is not None else None
        if lv is None:
            return payload
        return link_adapt.attach_level_tag(payload, lv[0]), lv[1]           # v0.9.239

    def _note_link(self, frame):
        """GUI thread, bridge frames from the other station: record how we
        hear them, and act on the report they sent about how they hear us."""
        hop, src = link_adapt.first_frame_hops(frame.payload)   # v0.9.37: src = who transmitted it
        if not src:
            return
        for f in bpq_bridge.unpack_batch(frame.payload):
            self._check_new_connection(f, incoming=True)
        try:
            self._chat_heard(src, link_adapt.link_snr_db(frame), self._mod_name(frame.modulation), "packet")
        except Exception:
            pass
        self.link_stats.on_frame(src, frame.modulation, link_adapt.link_snr_db(frame), frame.fec_corrected,
                                 len(frame.payload), carrier_snr_db=link_adapt.carrier_snr_db(frame),
                                 louder=link_adapt.split_level_tag(frame.payload))       # v0.9.239
        rep = link_adapt.split_report(frame.payload)
        if rep is not None and not self._report_for_me(frame.payload, hop):
            rep = None             # v0.9.37: a report on another hop (digipeated traffic)
        if rep is not None:
            if self._verbose_rx:
                self._log(f"  [link report from {src}: our {link_adapt.NAMES.get(rep.mode, rep.mode)} frames "
                          f"arrive at S/N {rep.snr_db} dB"
                          + (f" (carriers {rep.carrier_snr_db} dB)" if rep.carrier_snr_db is not None else "")
                          + f", FEC up to {rep.fec_max_pct}%, {rep.n_ok} ok / {rep.n_bad} lost]")
            if self._auto():
                self.speed.on_report(src, rep)
            App._level_report(self, src, rep)                                  # v0.9.239

    # ── v0.9.239: the far station sets our level (link_adapt.LevelLoop) ──
    def _ll(self):
        """self.level_loop, or None -- safe on test stand-ins (no Tk init)."""
        try:
            return vars(self).get("level_loop")
        except TypeError:
            return None

    def _level_report(self, src, rep):
        ll = App._ll(self)
        if ll is None:
            return
        msg = ll.on_report(src, rep)
        if self._verbose_rx and rep.level_delta_q is not None:
            self._log(f"  [level: {src} decodes our louder frames {rep.level_delta_q / 4:+.2f} dB vs quieter "
                      f"({rep.level_n[1]} / {rep.level_n[0]} frames); our offset {ll.offset(src):+.1f} dB]")
        if msg:
            self._log(msg)
            try:
                self._save_settings()
            except Exception:
                pass

    def _apply_auto_level(self):
        ll = App._ll(self)
        v = getattr(self, "auto_level_var", None)
        if ll is not None and v is not None:
            ll.enabled = bool(v.get())

    def _on_auto_level_change(self):
        App._apply_auto_level(self)
        self._save_settings()
        self._log("Automatic TX level ON: in every session the other station measures our level and we "
                  "follow it (for each station on its own); the TX level setting is where it starts."
                  if self.auto_level_var.get() else
                  "Automatic TX level off: the TX level setting is used as it is.")

    def _level_summary(self) -> str:
        ll = App._ll(self)
        if ll is None:
            return "n/a"
        d = ll.to_dict()
        fl = ll.floors()
        on = "on" if ll.enabled else "off"
        return on + ("   per station: " + ", ".join(
            f"{k} {v:+.1f} dB" + (f" (not below {fl[k]:+.1f})" if k in fl else "") for k, v in sorted(d.items()))
                     if d else "   (no station moved from the TX level setting yet)")

    # ── v0.9.221: simple / advanced settings ─────────────────────────
    def _apply_advanced(self):
        """Show the whole of SARA Setup and Devices, or just what a VARA FM
        user expects (K6IRF's list): callsign, gauge title, ping callsigns, KISS
        port; sound card and PTT."""
        show = bool(self.advanced_var.get()) if hasattr(self, "advanced_var") else True
        for box, items in getattr(self, "_simple_layout", ()):
            for w, _info, _keep in items:
                w.pack_forget()
            for w, info, keep in items:
                if show or keep:
                    w.pack(**info)

    def _on_advanced_change(self):
        App._apply_advanced(self)
        self._save_settings()

    def _ping_calls(self) -> set:
        """v0.9.218: the callsigns this station answers SARA FM pings to: its own,
        and Setup's "Also answer pings to" (a gateway's DV1UK-10)."""
        out = {self.call_var.get().strip().upper()}
        v = getattr(self, "ping_also_var", None)
        if v is not None:
            out |= {c.strip().upper() for c in v.get().replace(";", ",").replace(" ", ",").split(",")}
        return {c for c in out if c}

    def _ping_answer_as(self, msg):
        """The callsign to answer this PING as, or None if it isn't for us. A
        ping to the gateway callsign is answered by that callsign, so the
        caller sees the station it called."""
        my_call = self.call_var.get().strip().upper()
        if not my_call:
            return None
        to = (msg.to_call or "").strip().upper()
        if to == proto.BROADCAST:
            return my_call
        return to if to in App._ping_calls(self) else None

    def _my_calls(self) -> set:
        """This station's callsign and digipeater alias, normalized."""
        out = {link_adapt.norm_call(self.call_var.get())}
        alias = getattr(self, "digi_alias_var", None)
        if alias is not None:
            out |= {link_adapt.norm_call(a) for a in alias.get().replace(",", " ").split()}
        return {c for c in out if c}

    def _report_for_me(self, payload: bytes, hop) -> bool:
        """v0.9.37: a batch's link report is about the hop it was sent to.
        Direct (no digipeater) traffic keeps the old rule -- the report is
        ours -- so two-station links behave exactly as before; digipeated
        traffic counts only when this station is the hop."""
        try:
            frames = bpq_bridge.unpack_batch(payload)
            if not frames or not link_adapt.ax25_hops(frames[0])[2]:
                return True
        except Exception:
            return True
        mine = self._my_calls()
        if not mine or not hop:
            return True
        n = link_adapt.norm_call(hop)
        # v0.9.72: or the KISS client's own callsign -- field (0.9.71): DW1IRF
        # relays to DX1PRD-2 (Winlink Express at DX1FLR) carried reports for
        # DX1FLR's hop, and DX1FLR ignored them all: stuck at QPSK at 21 dB
        return n in mine or n in getattr(self, "_client_calls", ()) \
            or link_adapt.base_call(n) in {link_adapt.base_call(c) for c in mine}

    def _gw_direct(self) -> bool:
        v = getattr(self, "gw_direct_var", None)
        try:
            return True if v is None else bool(v.get())
        except Exception:
            return True

    def _rewrite_from_client(self, frame: bytes) -> bytes:
        """Bridge thread (v0.9.71): the digipeater path put back on BPQ32's
        replies to a caller it was shown as direct."""
        if not self._gw_direct():
            return frame
        return self.via_map.from_client(frame)

    def _b2_notes(self, notes, given: bool):
        """v0.9.71: B2 message checks (b2check) to the log."""
        for n in notes or ():
            ok = n.endswith("intact")
            where = ("as handed to BPQ32 / Winlink Express on this PC" if given
                     else "as BPQ32 / Winlink Express on this PC sent it")
            msg = f"{n} ({where})"
            if given and ok:
                msg += (". If the CMS still reports a checksum failure, the data was changed after "
                        "SARA FM handed it over")
            self.after(0, lambda m=msg: self._log(m))

    def _on_client_frame(self, frame: bytes):
        """Bridge thread: a frame from BPQ32 / Winlink Express. A repeated
        I-frame means the other station missed it."""
        if not link_adapt.is_relayed(frame):
            try:
                self._b2_notes(self.b2watch.feed(frame), given=False)
            except Exception:
                pass
        if link_adapt.is_relayed(frame):
            # v0.9.37: BPQ32 digipeating someone else's frame. If SARA FM's
            # digipeater already repeated this one, both are on: say so once.
            if frame in getattr(self, "_relayed", {}) and not getattr(self, "_warned_double_digi", False):
                self._warned_double_digi = True
                self.after(0, lambda: self._log(
                    "WARNING: BPQ32 is digipeating too (DIGIFLAG=1) -- every frame goes out twice. "
                    "Turn off one of them: SARA Setup > Digipeater, or DIGIFLAG=0 in bpq32.cfg."))
            return
        p = link_adapt.ax25_parse(frame)
        if p is not None and p[1]:
            try:
                self._client_calls.add(link_adapt.norm_call(p[1]))  # v0.9.72
            except AttributeError:
                pass
        self._check_new_connection(frame, incoming=False)
        dest = self.retx.check(frame)
        if dest and self._auto():
            # v0.9.61: a resend of a frame still waiting to go out, already
            # acknowledged, or sent since they last had a chance to answer
            # says the client's timer ran out -- not that they missed it
            turn = self.engine.turn_time() if self.engine else 0.0
            if self.stale.is_queued(frame) or self.stale.why_stale(frame, turn):
                return
            hop = link_adapt.ax25_hops(frame)[0]
            t = getattr(self, "_own_relay_heard", {}).get(link_adapt.relay_key(frame))
            if hop and t is not None and time.time() - t < 120:
                # v0.9.72: we heard the digipeater repeat this very frame, so
                # the first hop delivered it -- it was lost beyond the
                # digipeater. Field (0.9.71, DX1FLR): this dropped the hop to
                # DW1IRF to BPSK for the last 2:20 of a 14 kB message.
                if not getattr(self, "_noted_far_loss", False):
                    self._noted_far_loss = True
                    self.after(0, lambda h=hop: self._log(
                        f"  [a resend of a frame {h} DID repeat: lost after the digipeater, so the "
                        f"speed to {h} stays]"))
                return
            self.speed.on_retransmit(hop or dest)

    def _min_clear_s(self, payload: bytes) -> float:
        """v0.9.66: a relay (frames we repeat as digipeater) waits for the
        sender's whole burst to end -- see AudioEngine._hold_clear.
        v0.9.88: so does any AX.25 transmission while another station is in
        the middle of sending a window (see _peer_mid_window)."""
        if not payload or payload[0] != bpq_bridge.BATCH_MARKER:
            return 0.0
        frames = bpq_bridge.unpack_batch(payload)
        if frames == [payload] or not frames:
            return 0.0
        if any(f in getattr(self, "_relayed", {}) for f in frames):
            return audio_io.DIGI_MIN_CLEAR_S
        return audio_io.DIGI_MIN_CLEAR_S if App._peer_mid_window(self) else 0.0

    # v0.9.88: field (0.9.87, Winlink Express on DX1FLR -> DW1IRF-10, BPSK):
    # DX1FLR sent 7-frame windows, 3.3 s a frame with 0.2-0.4 s gaps. BPQ32 on
    # DW1IRF acknowledged each frame as it arrived; SARA FM's carrier sense
    # read the channel clear in a gap and sent the acknowledgment -- on top of
    # DX1FLR's next frame, which was lost. Every window needed a REJ and a
    # resend, Auto dropped DX1FLR to BPSK (longer windows, more gaps), and
    # both sessions ended before the message got through. The last frame of
    # a window polls (P bit) or the window ends in silence: until then the
    # sender isn't done, and a 0.2 s gap isn't the end of its turn.
    MID_WINDOW_HOLD_S = 6.0          # longest frame (BPSK ~3.4 s) + gap + margin

    # v0.9.97: the 1.2 s wait is only needed for a station that UNKEYS between
    # the frames of a window (Winlink Express hands over one frame at a time).
    # BPQ32's windows go out as one keyed burst: when that carrier drops, the
    # window is over, and waiting another 1.2 s only slowed every turnaround
    # (measured, 0.9.88 logs: ack keyed 1.45 s after the burst ended, against
    # 0.2 s before -- about 11% of a large transfer). So SARA FM now watches
    # how each station keys: two frames of a window with the carrier held
    # between them, twice in a row, and its windows are taken to end with the
    # carrier; one unkeyed gap inside a window and the wait is back for 10 min.
    PEER_KEYING_TTL_S = 600.0
    PEER_BURST_PAIRS = 2

    def _note_peer_burst(self, ax_frames, rx_time: float | None = None):
        """Air frame heard from another station: is its window still going?
        (an I frame and no poll/final bit on anything in it)"""
        more, src = False, None
        for f in ax_frames:
            p = link_adapt.ax25_parse(f)
            if p is None:
                continue
            if src is None:
                src = p[1]
            ctrl = p[2]
            if ctrl & 0x10:
                more = False
                break
            if ctrl & 0x01 == 0:
                more = True
        now = time.time()
        _pt, prev_more = getattr(self, "_peer_burst", (0.0, False))
        prev_src, prev_rx = getattr(self, "_peer_burst_src", None), getattr(self, "_peer_burst_rx", None)
        eng = getattr(self, "engine", None)
        # v0.9.99: ...and only if this station did not transmit in between.
        # Field (v0.9.98, DX1PAR <- DW1IRF): BPQ32 ends a window without a
        # poll bit, DX1PAR acknowledges within 6 s, the next window starts --
        # and its first frame was paired with the LAST frame of the window
        # before. The "gap" found between them was DX1PAR's own transmission
        # (channel "fell to -14 dBFS": its own radio's noise). All four
        # "unkeyed between two frames" lines in that report came straight
        # after DX1PAR's own acknowledgment, and each one brought the 1.2 s
        # wait back for ten minutes.
        own_tx = getattr(eng, "_last_tx_end", 0.0) or 0.0
        if (src and rx_time and prev_rx and prev_src == src and prev_more
                and 0 < rx_time - prev_rx < App.MID_WINDOW_HOLD_S
                and not own_tx > prev_rx
                and hasattr(eng, "clear_edges_between")):
            keying = getattr(self, "_peer_keying", None)
            if keying is None:
                keying = self._peer_keying = {}
            k = keying.setdefault(src, {"held": 0, "unkeyed_t": 0.0})
            if eng.clear_edges_between(prev_rx - 0.05, rx_time - 0.15):
                if k["held"] >= App.PEER_BURST_PAIRS:
                    self._log(f"{src} unkeyed between two frames of a window -- waiting for a real "
                              f"end of its windows again before answering.")
                App._log_burst_gap(self, src, eng, prev_rx - 0.05, rx_time - 0.15)
                k["held"], k["unkeyed_t"] = 0, now
            else:
                k["held"] += 1
        self._peer_burst = (now, more)
        self._peer_burst_src, self._peer_burst_rx = src, rx_time

    def _log_burst_gap(self, src, eng, t0: float, t1: float):
        """v0.9.98: what the channel read in a gap inside another station's
        window -- one line per session and station, for the station report."""
        try:
            import numpy as np
            lv = eng.clear_edge_levels(t0, t1)
            if not lv:
                return
            seen = getattr(self, "_gap_logged", None)
            if seen is None:
                seen = self._gap_logged = {}
            seen[src] = seen.get(src, 0) + 1
            if seen[src] > 3:
                return
            floor = getattr(eng, "noise_floor_rms", None)
            sig = getattr(eng, "_last_sara_level_db", None)
            fl = 20 * np.log10(max(floor, 1e-9)) if floor else None
            low = min(lv)
            msg = f"Gap inside {src}'s window: the channel fell to {low:.0f} dBFS"
            if sig is not None:
                msg += f" (its frames {sig:.0f}"
                msg += f", this radio's idle noise {fl:.0f})" if fl is not None else ")"
            # v0.9.99: the figures only. The verdict v0.9.98 added here
            # ("its PC paused the transmit audio") leaned on the idle-noise
            # figure, which at DX1PAR read -35 dBFS for a while on a radio
            # whose squelch is closed (true idle: -70).
            self._log(msg)
        except Exception:
            pass

    def _peer_keys_whole_window(self, src) -> bool:
        k = (getattr(self, "_peer_keying", None) or {}).get(src)
        return bool(k) and k["held"] >= App.PEER_BURST_PAIRS \
            and time.time() - k["unkeyed_t"] > App.PEER_KEYING_TTL_S

    def _peer_mid_window(self) -> bool:
        t, more = getattr(self, "_peer_burst", (0.0, False))
        if not (more and time.time() - t <= App.MID_WINDOW_HOLD_S):
            return False
        return not App._peer_keys_whole_window(self, getattr(self, "_peer_burst_src", None))

    def _tx_filter(self, payload: bytes):
        """Transmit thread, as each queued item is taken to go on the air
        (v0.9.61): skip I frames the client resent that can't help -- see
        link_adapt.StaleFrames. Returns the payload, a smaller batch, or None."""
        if (not payload or payload[0] != bpq_bridge.BATCH_MARKER or chat.is_chat(payload)
                or proto.is_pingpong(payload)):
            return payload
        frames = bpq_bridge.unpack_batch(payload)
        if frames == [payload]:
            return payload
        # v0.9.91: the SARA Terminal's own frames are never "a session that's
        # over" or "a pointless resend" -- those rules are about the KISS
        # client. Field (0.9.90, DW1IRF-7 -> DV1UK-12 Chat Server): with no
        # KISS client connected, every acknowledgment and every typed line
        # was dropped here; only the connect (SABM) and DISC got out.
        term = [f for f in frames if App._is_term_frame(self, f)]
        if term:
            rest = [f for f in frames if f not in term]
            if not rest:
                return payload
            filtered = App._tx_filter(self, bpq_bridge.pack_batch(rest))
            kept = bpq_bridge.unpack_batch(filtered) if filtered else []
            return bpq_bridge.pack_batch(kept + term)
        br_ = self.bridge
        if br_ is not None and getattr(br_, "_client_sock", True) is None:
            # v0.9.70: the KISS client (Winlink Express / BPQ32) has gone --
            # field (DX1FLR): two queued BPSK data frames (7 s of air) still
            # went out after the session ended. Its data and acknowledgments
            # are for a session that no longer exists; DISC/DM/UA still go.
            gone = [f for f in frames if not (link_adapt.is_relayed(f) or self._is_relayed_tx(f))
                    and (link_adapt.ax25_parse(f) or (0, 0, 0x03))[2] & 0x03 != 0x03]
            if gone:
                frames = [f for f in frames if f not in gone]
                self.after(0, lambda n=len(gone): self._log(
                    f"  [dropped {n} queued frame{'s' if n > 1 else ''}: the KISS client disconnected "
                    f"-- that session is over]"))
                if not frames:
                    return None
                payload = bpq_bridge.pack_batch(frames)
        turn = self.engine.turn_time() if self.engine else 0.0
        keep, drop, whys = [], [], set()
        for f in frames:
            why = None
            if not (link_adapt.is_relayed(f) or self._is_relayed_tx(f)):
                why = self.stale.why_stale(f, turn)
            if why:
                drop.append(f)
                whys.add(why)
            else:
                keep.append(f)
        if not drop:
            return payload
        self.stale.on_dropped(drop)
        self.stale.skipped += len(drop)
        br = self.bridge
        if br is not None:
            br.frames_sent(bpq_bridge.pack_batch(drop))     # KISS ACKMODE: done with them
        to = link_adapt.ax25_hops(drop[0])[0] or ""
        why_s = ("already acknowledged by " + to if whys == {"acked"} else
                 f"sent moments ago -- {to} hasn't had a chance to answer yet" if whys == {"unanswered"} else
                 f"already acknowledged or just sent -- {to} hasn't answered yet")
        msg = (f"  [skipped {len(drop)} resent frame{'s' if len(drop) > 1 else ''} "
               f"{{{link_adapt.batch_trace(drop)}}}: {why_s}. The client's retry timer ran out "
               f"while they were still waiting to go out.]")
        self.after(0, lambda: self._log(msg))
        if not keep:
            return None
        return bpq_bridge.pack_batch(keep)

    def _check_new_connection(self, frame: bytes, incoming: bool):
        """v0.9.1: an AX.25 connect request (SABM) either way starts Auto
        fresh for that station -- like reconnecting in VARA FM to get a new
        reading instead of staying stuck at a low speed."""
        p = link_adapt.ax25_parse(frame)
        if p is None:
            return
        # v0.9.181: a DISC either way ends the session's adaptation, so a
        # straggling report during teardown cannot drag the rung down and
        # poison what the next connection resumes from. See
        # link_adapt.SpeedController.session_closing.
        if (p[2] & 0xEF) == 0x43:
            try:
                nxt_, heard_, _d = link_adapt.ax25_hops(frame)
                who = (heard_ if incoming else nxt_) or (p[1] if incoming else p[0])
                if who:
                    self.speed.session_closing(who)
            except Exception:
                pass
            return
        if not link_adapt.is_sabm(p[2]):
            return
        # v0.9.37: a connect still on its way through a digipeater isn't a
        # connection here; speed and levels are for the radio hop
        if incoming and link_adapt.in_transit(frame):
            return
        nxt, heard, digis = link_adapt.ax25_hops(frame)
        peer = (heard if incoming else nxt) or (p[1] if incoming else p[0])
        end = p[1] if incoming else p[0]
        via = f" (via {peer})" if digis and link_adapt.norm_call(end) != link_adapt.norm_call(peer) else ""
        key = (peer, incoming)
        now = time.time()
        last = getattr(self, "_last_sabm", {})
        self._last_sabm = last
        if now - last.get(key, 0.0) < 30.0:
            return                       # SABM retries of the same connect
        last[key] = now
        self.link_stats.reset_peer(peer)
        try:
            self.after(0, lambda p=peer, i=incoming: self._apply_profile_for_peer(p, i))   # v0.9.35/0.9.87
        except Exception:
            pass
        if not self._auto():
            return
        mode = self.speed.new_connection(peer)
        msg = (f"New connection with {end}{via}: Auto starts at {link_adapt.NAMES.get(mode, mode)}"
               + (f" for the hop to {peer}" if via else ""))
        try:
            self.after(0, lambda m=msg: self._log(m))
        except Exception:
            pass

    def _on_speed_change(self, peer: str, old: int, new: int, reason: str):
        msg = (f"Speed to {peer}: {link_adapt.NAMES.get(old, old)} -> {link_adapt.NAMES.get(new, new)}"
               f"  ({reason})")
        if new == ofdm.MOD_BPSK:
            msg += ("  -- BPSK windows are long: KISS ACKMODE on BPQ32 keeps FRACK from expiring "
                    "(see QUICKSTART 14)")
        try:
            self.after(0, lambda m=msg: self._log(m))
        except Exception:
            pass

    # ── duplicate callsign (v0.8.2) ─────────────────────────────────
    def _sent_it(self, seq: int, window_s: float = 20.0) -> bool:
        now = time.time()
        return any(s == seq and now - t <= window_s for s, t in self._sent_seqs)

    def _warn_duplicate_callsign(self, my_call: str):
        msg = (f"Another station is transmitting with YOUR callsign ({my_call}). Pings between "
               f"two stations with the same callsign are never answered. Check 'My callsign' on "
               f"both stations (a SARA-PP folder copied from another PC brings its settings, "
               f"including the callsign).")
        self._log("WARNING: " + msg)
        if not self._dup_call_warned:
            self._dup_call_warned = True
            try:
                messagebox.showwarning("Duplicate callsign", msg)
            except Exception:
                pass

    # ── per-carrier check (v0.8.1) ──────────────────────────────────
    CARRIER_REPORT_EVERY = 20
    DISTORTION_GAP_DB = 18.0     # healthy links: 8-15 dB gap (preamble vs carriers); DV1UK ~20

    def _note_caller_level(self, frame, ax_frames):
        """v0.9.171: how loud this station arrives, before our RX gain.
        Wrapped whole: a diagnostic must never cost a frame."""
        try:
            call = link_adapt.base_call(link_adapt.ax25_hops(ax_frames[0])[1] or "") \
                if ax_frames else ""
            self.caller_levels.note(call, getattr(frame, "level_dbfs", None),
                                    self._current_profile()["rx_gain_db"])
        except Exception:
            pass

    def _note_clock(self, frame, ax_frames):
        """v0.9.163: file this frame's clock estimate under the station that
        sent it. Wrapped whole: a diagnostic must never cost a frame.

        v0.9.165, field (DW1IRF, 2026-11-26): 0.9.164 filed these under
        ax25_hops()[0], which is the NEXT HOP -- the address the frame is
        going TO, not the station it came from. So his first report bucketed
        everything we received under "DW1IRF" (us, the addressee) plus the
        beacon destinations "ID" and "WIDE1", mixing four gateways' sound
        cards into one figure: spread 70 ppm, range -131 to +95. Exactly what
        averaging several different clocks together looks like.

        ax25_hops returns (next_hop, heard_from, digis). It is [1] that says
        who transmitted, and through a digipeater it is the digipeater, which
        is right -- the clock we measure is the clock of whoever keyed up.
        """
        try:
            call = link_adapt.base_call(link_adapt.ax25_hops(ax_frames[0])[1] or "") \
                if ax_frames else ""
            self.clock_stats.note(call, getattr(frame, "clock_ppm_est", None))
            # v0.9.180: and when it arrived, so a carrier-sense hold can be
            # told apart from one caused by a station we are not working.
            if call:
                self._last_peer_rx_s = time.monotonic()
        except Exception:
            pass

    def _note_carriers(self, frame):
        """Accumulate the per-carrier diagnostic (ofdm_core._carrier_stats)
        for frames from OTHER stations, and every CARRIER_REPORT_EVERY frames
        of a modulation log which carriers this radio path is losing. Field
        (v0.8.0): QPSK Wide from K6IRF reached DW1IRF needing FEC on every
        large frame (median 15 bytes, up to the 24-byte limit) at +29 dB,
        while the other direction was clean -- this shows where in the band."""
        cs = getattr(frame, "carrier_stats", None)
        if cs is None:
            return
        freqs, errs, bits, evm, evm_n = cs
        acc = self._carrier_acc.setdefault(frame.modulation, {"n": 0, "freqs": freqs,
                                                              "errs": 0, "bits": 0, "evm": 0, "evm_n": 0})
        if len(acc["freqs"]) != len(freqs):
            return
        acc["n"] += 1
        if getattr(frame, "snr_db", None) is not None:
            acc.setdefault("pre", []).append(frame.snr_db)
        # v0.9.165: the same figures, kept for the WHOLE run rather than
        # reset every CARRIER_REPORT_EVERY frames.
        #
        # Field (DW1IRF, 2026-11-26): his station sends at a weighted 3446
        # bps and is sent to at 1755 -- 90% of what reaches him is plain
        # QPSK, 8% BPSK, almost nothing Wide, while all four gateways
        # announce they decode 64QAM. They are not refusing; they are
        # believing what his receiver reports, and his receiver is right:
        # the one Wide check in that report shows 2062 Hz at 8.2% bit errors
        # and S/N 5 dB, 2344 Hz at 6.7%/3 dB, 2531 Hz at 7.1%/3 dB. The top
        # of his band is dead, so the far ends correctly stay narrow and
        # everything he RECEIVES runs at half rate.
        #
        # That cost him two weeks because it was visible only in one check
        # out of twenty-four, buried mid-log. It belongs in the report.
        # Defensively: this is a diagnostic, and it is called from the RX
        # path. Anything missing means no band report, never a lost frame.
        store = getattr(self, "_carrier_total", None)
        tot = store.setdefault(frame.modulation,
                               {"n": 0, "freqs": freqs, "errs": 0, "bits": 0}) \
            if store is not None else None
        if tot is not None and len(tot["freqs"]) == len(freqs):
            tot["n"] += 1
            tot["errs"] = tot["errs"] + errs
            tot["bits"] = tot["bits"] + bits
        acc["errs"] = acc["errs"] + errs
        acc["bits"] = acc["bits"] + bits
        acc["evm"] = acc["evm"] + evm
        acc["evm_n"] = acc["evm_n"] + evm_n
        if acc["n"] >= self.CARRIER_REPORT_EVERY:
            self._log_carriers(frame.modulation, acc)
            del self._carrier_acc[frame.modulation]

    def _log_carriers(self, modulation, acc):
        import numpy as _np
        with _np.errstate(divide="ignore", invalid="ignore"):
            err_pct = 100 * acc["errs"] / _np.maximum(acc["bits"], 1)
            snr = 10 * _np.log10(acc["evm_n"] / _np.maximum(acc["evm"], 1e-12))
        cells = "  ".join(f"{f:.0f}:{e:.1f}%/{q:.0f}" for f, e, q in zip(acc["freqs"], err_pct, snr))
        self._log(f"Carrier check ({self._mod_name(modulation)}, last {acc['n']} frames) "
                  f"-- Hz: bit errors / S/N dB:")
        self._log("  " + cells)
        worst = _np.argsort(-err_pct)[:3]
        bad = [f"{acc['freqs'][i]:.0f} Hz ({err_pct[i]:.1f}%, S/N {snr[i]:.0f} dB)" for i in worst if err_pct[i] >= 1.0]
        self._log("  -> weakest: " + (", ".join(bad) if bad else "none -- every carrier clean"))
        pre = sorted(acc.get("pre") or [])
        med_c = float(_np.median(snr[_np.isfinite(snr)])) if _np.isfinite(snr).any() else None
        if pre and med_c is not None:
            med_p = pre[len(pre) // 2]
            if med_p - med_c >= getattr(self, "DISTORTION_GAP_DB", 18.0):
                # v0.9.6, field (DV1UK -> DU3FS): preamble 27-31 dB, carriers 1-11 dB
                self._log(f"  -> WARNING: these frames read S/N {med_p:+.0f} dB on the preamble but only "
                          f"{med_c:.0f} dB on the data carriers. The signal is DISTORTED, not weak: most "
                          f"often the sending station's transmit audio is too loud (clipping in the radio) "
                          f"or a steady tone/interference sits in the band. Ask that station to lower its "
                          f"TX level (and Windows playback level) and run Auto-Tune.")

    # ── TUNE (v0.7.0) ───────────────────────────────────────────────
    def _test_tone(self):
        if self.engine is None:
            self._log("Test tone: SARA FM isn't running yet -- check the sound card and PTT here.")
            return
        self._start_tune()

    def _start_tune(self):
        if not self.engine:
            return
        self.tune_btn.configure(state="disabled")
        pct = int(round(self._levels()[1] * 100))
        self._log(f"TUNE: sending a 10 s test tone at TX level {pct}% -- the other station "
                  f"can set its RX gain while watching its RX meter (target "
                  f"{tuning.TARGET_LEVEL_DBFS:.0f} dBFS).")

        def run():
            try:
                self.engine.transmit_tone(10.0)
                self.after(0, lambda: self._log("TUNE: done."))
            except Exception as e:
                self._report_error("TUNE error", e)
            finally:
                self.after(0, lambda: self.tune_btn.configure(
                    state="normal" if self.engine else "disabled"))
        threading.Thread(target=run, daemon=True).start()

    # ── Auto-Tune (v0.7.0) ──────────────────────────────────────────
    AUTOTUNE_MAX_PINGS = 6
    AUTOTUNE_MAX_MISSES = 3

    def _start_autotune(self):
        if not self.engine or self.batch_running or getattr(self, "autotune", None):
            return
        if not self._ping_allowed():
            return
        target = self.target_var.get().strip().upper()
        if not target or target == proto.BROADCAST:
            messagebox.showwarning("Auto-Tune", "Enter the other station's callsign as Target "
                                                "first (it must be running SARA-PP v0.7.0+, in Ping/Pong mode or, "
                                                "from v0.7.3, bridged to BPQ32 while idle).")
            return
        self.autotune = {"target": target, "remaining": self.AUTOTUNE_MAX_PINGS, "seq": None,
                         "good": 0, "misses": 0, "report": None, "frame": None,
                         "contact": False, "start_tx": self._levels()[1], "raised": []}
        self.ping_btn.configure(state="disabled")
        self.autotune_btn.configure(state="disabled")
        w = self._ping_window(open_it=True)
        if w is not None:
            w.set_advice([f"Auto-Tune running: pinging {target} and setting your RX gain..."])
        self._autotune_chain = True
        self._set_tune_status("running", f"AUTO-TUNE RUNNING  (1 of 2: RX gain)  --  pinging {target}...")
        self._log(f"Auto-Tune: pinging {target} to set RX gain (target "
                  f"{tuning.TARGET_LEVEL_DBFS:.0f} dBFS) and collect the two-way report...")
        self._autotune_step()

    def _autotune_step(self):
        at = getattr(self, "autotune", None)
        if not at:
            return
        if not self.engine:
            self._finish_autotune("audio engine stopped")
            return
        if at["remaining"] <= 0:
            self._finish_autotune()
            return
        at["remaining"] -= 1
        n = self.AUTOTUNE_MAX_PINGS - at["remaining"]
        self._set_tune_status("running", f"AUTO-TUNE RUNNING  (1 of 2: RX gain)  --  ping {n} "
                                         f"to {at['target']}, RX gain {self._gain_db():+.0f} dB...")
        self._send_ping()
        at["seq"] = self.seq_counter

    def _autotune_on_pong(self, msg, frame):
        at = self.autotune
        if not at.get("contact") and at.get("raised"):
            self._log(f"Auto-Tune: {at['target']} answers at TX level {self._levels()[1] * 100:.0f}% "
                      f"(no reply at {at['start_tx'] * 100:.0f}%) -- keeping it; Tune TX fine-tunes it next.")
        at["contact"] = True
        at["frame"] = frame
        if msg.report_snr_db is not None:
            at["report"] = (msg.report_snr_db, msg.report_level_dbfs)
        if frame.level_dbfs is not None:
            cur = self._gain_db()
            new, note = tuning.recommend_rx_gain(frame.level_dbfs, cur)
            if tuning.in_target(frame.level_dbfs):
                at["good"] += 1
            else:
                at["good"] = 0
                if round(new) != round(cur):
                    self._log(f"Auto-Tune: frames at {frame.level_dbfs:.0f} dBFS -> RX gain "
                              f"{cur:+.0f} dB -> {new:+.0f} dB")
                    self.rx_gain_db_var.set(str(int(new)))
            if note:
                at["note"] = note
        if at["good"] >= 2:
            self._finish_autotune()
        else:
            self.after(1500, self._autotune_step)

    # v0.9.41: before the first reply, a miss may mean they hear us too
    # weakly (FM: too little deviation), so TX level steps up between tries
    AUTOTUNE_CONTACT_TX = (0.55, 0.70, 0.85)
    # v0.9.50: ...but just as often the miss means TOO MUCH audio: the radio
    # clips the signal and the other station hears it strong yet garbled
    # (DX1BBC, 0.9.49: 40/55/70/85% all failed at DW1IRF, 20% worked; both
    # earlier tuned pairs settled at 14%). So the first retry goes DOWN
    # to about half the starting level, then the climb as before.
    AUTOTUNE_MAX_CLIPPED = 3      # v0.9.50: quieter-reply requests before going on as usual
    AUTOTUNE_LOWER_FACTOR = 0.5
    AUTOTUNE_LOWER_MIN = 0.15

    @classmethod
    def autotune_contact_plan(cls, start: float) -> list:
        """TX levels Auto-Tune tries, in order, after a miss at `start`."""
        plan = []
        low = max(cls.AUTOTUNE_LOWER_MIN, round(start * cls.AUTOTUNE_LOWER_FACTOR, 2))
        if low < start - 0.04:
            plan.append(low)
        plan += [lv for lv in cls.AUTOTUNE_CONTACT_TX if lv > start + 0.04]
        return plan

    def _autotune_on_timeout(self):
        at = self.autotune
        at["misses"] += 1
        if not at.get("contact") and at.pop("reply_clipped", False):
            # v0.9.50: they answered -- it's THEIR level that's too high; ours stays
            at["clipped"] = at.get("clipped", 0) + 1
            if at["clipped"] <= self.AUTOTUNE_MAX_CLIPPED:
                at["remaining"] = max(at["remaining"], 2)
                at["misses"] -= 1
                self._log(f"Auto-Tune: {at['target']} answered, but clipped -- keeping your TX level "
                          f"and asking {at['target']} to answer quieter...")
                self._set_tune_status("running", f"AUTO-TUNE RUNNING  --  {at['target']} answers too "
                                                 f"loud, asking it to answer quieter...")
                self.after(500, self._autotune_step)
                return
        if not at.get("contact"):
            cur = self._levels()[1]
            plan = at.get("plan")
            if plan is None:
                plan = at["plan"] = self.autotune_contact_plan(at.get("start_tx", cur))
            nxt = plan[len(at["raised"])] if len(at["raised"]) < len(plan) else None
            if nxt is not None:
                at["raised"].append(nxt)
                at["remaining"] = max(at["remaining"], 2)
                self._set_tx_level_pct(int(round(nxt * 100)))
                why = ("an overdriven radio clips the signal -- they hear it strong but garbled"
                       if nxt < cur else
                       "on FM, more audio = more deviation = better S/N at their end")
                self._log(f"Auto-Tune: no reply from {at['target']} at TX level {int(round(cur * 100))}% "
                          f"-- trying {int(round(nxt * 100))}% ({why})")
                self._set_tune_status("running", f"AUTO-TUNE RUNNING  --  no reply yet, trying TX level "
                                                 f"{int(round(nxt * 100))}%...")
                self.after(500, self._autotune_step)
                return
        if at["misses"] >= self.AUTOTUNE_MAX_MISSES + len(at.get("raised", [])):
            self._finish_autotune("no reply")
        else:
            self.after(500, self._autotune_step)

    def _set_tx_level_pct(self, pct: int):
        self.tx_level_var.set(str(pct))
        try:
            self._apply_levels()
        except Exception:
            if self.engine is not None:
                self.engine.tx_level = pct / 100.0

    def _finish_autotune(self, problem: str = ""):
        at, self.autotune = self.autotune, None
        if self.engine:
            self.ping_btn.configure(state="normal")
            self.autotune_btn.configure(state="normal")
        lines = [f"Auto-Tune result ({at['target']}):"]
        f = at.get("frame")
        if (problem == "no reply" or f is None) and at.get("clipped"):
            lines.append(f"  {at['target']} HEARS you and answers, but its replies arrive here strong and "
                         f"CLIPPED -- its radio is overdriven, even after asking it to answer quieter "
                         f"(it may run a version older than 0.9.50). At {at['target']}: lower the TX level "
                         f"to about 20% (or less), then run Auto-Tune to you. Your levels are fine.")
            if at.get("raised") and self.engine is not None:
                self._set_tx_level_pct(int(round(at["start_tx"] * 100)))
        elif problem == "no reply" or f is None:
            tried = ", ".join(f"{int(round(x * 100))}%" for x in [at.get("start_tx", 0)] + at.get("raised", []))
            lines.append(f"  No reply from {at['target']} (tried TX level {tried}, BPSK). Check: same "
                         f"frequency, {at['target']} has SARA FM started and idle, and your radio keys "
                         f"(TX lamp, radio's TX light). Ask them to watch their RX meter while you press "
                         f"Settings > Devices > Test tone (10 s): no movement = they don't hear you at all.")
            if at.get("raised") and self.engine is not None:
                self._set_tx_level_pct(int(round(at["start_tx"] * 100)))
                lines.append(f"  (TX level put back to {int(round(at['start_tx'] * 100))}%.)")
        else:
            gain = self._gain_db()
            lines.append(f"  You hear {at['target']}: S/N {f.snr_db:+.0f} dB "
                         f"({tuning.snr_verdict(f.snr_db)}), level {f.level_dbfs:.0f} dBFS "
                         f"({tuning.level_verdict(f.level_dbfs)}) with RX gain {gain:+.0f} dB")
            if at.get("clipped"):
                lines.append(f"  -> {at['target']}'s replies first arrived CLIPPED (overdriven) and only "
                             f"got through once it was asked to answer quieter. At {at['target']}: run "
                             f"Auto-Tune to you (or lower its TX level to about 20%).")
            if at.get("report"):
                snr, raw = at["report"]
                lines.append(f"  {at['target']} hears you: S/N {snr:+d} dB ({tuning.snr_verdict(snr)}), "
                             f"input {raw:d} dBFS before their RX gain")
                for adv in tuning.report_advice(snr, raw, at["target"]):
                    lines.append("  -> " + adv)
            else:
                lines.append(f"  ({at['target']} runs an older SARA-PP without the two-way report.)")
            if at.get("note"):
                lines.append("  -> " + at["note"])
            if self.engine and getattr(self.engine, "raw_peak", 0.0) >= tuning.CLIP_RAW_PEAK:
                lines.append("  -> Your sound card input is CLIPPING: lower the radio's volume "
                             "(or the Windows recording level). RX gain can't undo clipping.")
            cs = tuning.carrier_sense_advice(tuning.carrier_sense_margin_db(
                f.level_dbfs, getattr(self.engine, "noise_floor_rms", None) if self.engine else None))
            if cs:
                lines.append("  -> " + cs)
            if not any(l.startswith("  ->") for l in lines):
                lines.append("  -> Levels look good. RX gain saved.")
            self._save_settings()
        for l in lines:
            self._log(l)
        w = self._ping_window(open_it=False)
        if w is not None:
            w.set_advice([l.strip() for l in lines[1:]])
        # v0.9.24: one button for both -- after the RX gain, tune the TX level
        # too (the other station needs v0.9.14+ to answer; an older one just
        # leaves the TX level as it was, with a note in the log).
        # v0.9.78: what the final verdict needs from this half
        rep_ = at.get("report")
        self._tune_ctx = {
            "target": at["target"], "reply": f is not None and problem != "no reply",
            "their_snr": rep_[0] if rep_ else None, "their_raw": rep_[1] if rep_ else None,
            "clipped": bool(at.get("clipped")) and (f is None or problem == "no reply"),
            "my_clip": isinstance(getattr(self.engine, "raw_peak", None), (int, float))
                       and self.engine.raw_peak >= tuning.CLIP_RAW_PEAK,
            "rx_note": at.get("note") or "",
            # v0.9.187: the level the RX half actually settled at. Without it
            # the baseline would hold a gain figure with nothing to say what
            # that gain achieved, and a gain alone cannot be compared.
            "my_level_dbfs": (f.level_dbfs if f is not None else None),
        }
        if not problem and f is not None and self.engine:
            self._log("Auto-Tune: now tuning the TX level (Tune TX)...")
            self._autotune_rx_note = f"RX gain {self._gain_db():+.0f} dB"
            self._set_tune_status("running", f"AUTO-TUNE RUNNING  (2 of 2: TX level)  --  "
                                             f"{self._autotune_rx_note} set, now testing TX levels...")
            self.after(1500, self._chain_txtune)
        else:
            self._autotune_chain = False
            ctx = self._tune_ctx
            if problem not in ("", "no reply") and f is not None:
                self._show_tune_verdict(("failed", "TUNE STOPPED", problem))
            else:
                self._show_tune_verdict(tuning.tune_verdict(
                    at["target"], reply=False if not ctx["clipped"] else True,
                    their_replies_clipped=ctx["clipped"], my_clip=ctx["my_clip"]))

    def _verdict_from(self, ctx: dict, data_db=None, data_flat: bool = False):
        try:
            tx = int(round(float(self.tx_level_var.get())))
        except ValueError:
            tx = None
        return tuning.tune_verdict(
            ctx.get("target") or self.target_var.get().strip().upper(),
            reply=ctx.get("reply", True), their_snr=ctx.get("their_snr"), their_raw=ctx.get("their_raw"),
            data_db=data_db, data_flat=data_flat, tx_pct=tx, rx_gain_db=self._gain_db(),
            my_clip=ctx.get("my_clip", False), their_replies_clipped=ctx.get("clipped", False),
            rx_note=ctx.get("rx_note", ""), gateway_self=self._is_gateway())

    # ── the station baseline (v0.9.187) ─────────────────────────────
    # A gateway's audio is only as good as the last time somebody AT that
    # gateway tuned it. A user tuning TO it changes nothing there, which is
    # correct -- the gateway is the fixed reference -- but it also meant
    # nothing ever recorded what the reference was. A reference that drifts
    # takes every station tuned against it with it, and stays
    # self-consistent while being wrong.
    #
    # So the numbers that already pass through the end of a tune get written
    # down. No extra transmissions, nothing changed, and a second tune
    # against the same station can be compared with the first.
    BASELINE_FILE = "paredn_baseline.txt"
    BASELINE_MAX_RECORDS = 60

    def _record_baseline(self, ctx: dict, data_db=None, data_flat: bool = False,
                         status: str = "ok"):
        try:
            import baseline
            try:
                tx = int(round(float(self.tx_level_var.get())))
            except (ValueError, AttributeError):
                tx = None
            level = ctx.get("my_level_dbfs")
            rec = baseline.make_record(
                when=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                callsign=(self.call_var.get().strip().upper()
                          if hasattr(self, "call_var") else ""),
                version=ofdm.VERSION,
                gateway=self._is_gateway(),
                peer=(ctx.get("target") or "").upper(),
                status=status,
                rx_level_dbfs=level,
                rx_gain_db=self._gain_db(),
                rx_in_target=(tuning.in_target(level) if level is not None else None),
                tx_pct=tx,
                data_carrier_db=data_db,
                data_flat=data_flat,
                their_snr_db=ctx.get("their_snr"),
                their_raw_dbfs=ctx.get("their_raw"),
                my_input_clipping=ctx.get("my_clip", False),
            )
            path = os.path.join(app_dir(), App.BASELINE_FILE)
            notes = baseline.append_record(path, rec, App.BASELINE_MAX_RECORDS)
            self._log(baseline.summary_line(rec))
            for n in notes:
                # Drift is the whole point of keeping the file, so it is said
                # out loud in the log rather than left for someone to find.
                self._log("  -> " + n)
        except Exception as e:
            # Never let bookkeeping break a tune. A station that would not
            # finish tuning because a log file was read-only would be a far
            # worse bargain than a missing record.
            try:
                self._log(f"(baseline not recorded: {type(e).__name__}: {e})")
            except Exception:
                pass

    def _show_tune_verdict(self, verdict, target: str | None = None):
        """v0.9.78: the one answer, in the big banner, the Ping window and the log."""
        state, head, action = verdict
        self._set_tune_status(state, f"TUNE: {head}  --  {action}")
        self._log(f"TUNE RESULT: {head} -- {action}")
        # v0.9.79: the ping sent right after Tune shows this answer too, instead
        # of the old Tune TX note + generic advice (field: volunteers only ever
        # saw "Tune TX: TX level 10% -- ... S/N reads lower here ...")
        tgt = (target or self.target_var.get()).strip().upper()
        self._tune_note = (tgt, time.time(), [f"{head}: {action}"])
        w = self._ping_window(open_it=False)
        if w is not None:
            try:
                w.set_advice([f"{head}: {action}", "(The numbers behind it are in the log.)"])
            except Exception:
                pass

    def _chain_txtune(self):
        self._start_txtune()
        if not getattr(self, "txtune", None):       # couldn't start (busy, stopped...)
            self._autotune_chain = False
            ctx = getattr(self, "_tune_ctx", {}) or {}
            self._show_tune_verdict(self._verdict_from(ctx, data_db=None))
            self._record_baseline(ctx, data_db=None, status="stopped")
            tgt = self.target_var.get().strip().upper()
            self.after(50, lambda c=tgt: self._store_profile(c, why="Auto-Tune"))

    # ── Tune TX (v0.9.14) ──────────────────────────────────────────
    # Field (v0.9.12-13): DV1UK read DW1IRF's frames at 30-38 dB on the
    # preamble but only 9-13 dB on the data carriers (the DISTORTED warning)
    # -- 16QAM Wide sat at the edge and 32/64QAM was out of reach. The data
    # carriers suffer when the transmit audio overdrives the radio (or the
    # interface). Tune TX pings the other station in QPSK Wide at several TX
    # levels -- the current one, one step up when there's room, then down in
    # 3 dB steps -- and the PONG reports the carrier S/N at each (both
    # stations need v0.9.14). The loudest level within TXTUNE_CLEAN_MARGIN_DB
    # of the best carrier S/N is kept.
    TXTUNE_STEPS_DB = (0.0, 3.0, -3.0, -6.0, -9.0, -12.0)
    TXTUNE_PINGS_PER_STEP = 2
    TXTUNE_CLEAN_MARGIN_DB = 1.0
    TXTUNE_MIN_GAIN_DB = 2.0      # less than this better than now: keep the current level
    TXTUNE_MAX_MISSES = 3
    TXTUNE_MAX_PAUSES = 2         # v0.9.61: times the other station may go quiet mid-sweep
    TXTUNE_PAUSE_MS = 8000

    def _start_txtune(self):
        if (not self.engine or self.batch_running or getattr(self, "autotune", None)
                or getattr(self, "txtune", None)):
            return
        if not self._ping_allowed():
            return
        target = self.target_var.get().strip().upper()
        if not target or target == proto.BROADCAST:
            messagebox.showwarning("Tune TX", "Enter the other station's callsign as Target first "
                                              "(it must be running SARA-PP v0.9.14 or newer).")
            return
        start = self._levels()[1]
        levels = []
        for d in self.TXTUNE_STEPS_DB:
            lv = round(start * 10 ** (d / 20.0), 2)
            if 0.05 <= lv <= 1.0 and lv not in levels:
                levels.append(lv)
        self.txtune = {"target": target, "start": start, "levels": levels, "i": 0, "n": 0,
                       "seq": None, "results": {lv: [] for lv in levels}, "pre": {lv: [] for lv in levels},
                       "misses": 0, "any_reply": False, "missed": {lv: 0 for lv in levels},
                       "stopped_low": None,
                       # v0.9.41: QPSK Wide only when they hear us well; a weak
                       # link is tuned in BPSK so the pings get through at all
                       "mod": App.txtune_mode(
                           getattr(self, "_far_snr", {}).get(target, getattr(self, "_far_snr", {}).get(
                               target.split("-")[0])),
                           getattr(self, "_near_q", {}).get(target, getattr(self, "_near_q", {}).get(
                               target.split("-")[0]))),
                       "back_lost": 0}
        for b in (self.ping_btn, self.autotune_btn, self.txtune_btn):
            b.configure(state="disabled")
        if not getattr(self, "_autotune_chain", False):
            self._set_tune_status("running", f"TUNE TX RUNNING  --  testing TX levels with {target}...")
        self._log(f"Tune TX: pinging {target} in {self._mod_name(self.txtune['mod'])} at TX levels "
                  f"{', '.join(f'{int(round(lv * 100))}%' for lv in levels)} "
                  f"(now {int(round(start * 100))}%) -- {target} reports how clean each one arrives.")
        self._txtune_step()

    # v0.9.55: the test pings AND their replies travel in the test mode, so
    # QPSK Wide needs BOTH directions strong. Field (DU3FS -> DW3TDJ, 0.9.54):
    # DW3TDJ heard DU3FS at 28 dB, so the sweep ran in QPSK Wide -- but DU3FS
    # hears DW3TDJ at 16 dB with data carriers ~7 dB, the replies failed to
    # decode (fec_uncorrectable), and Tune TX reported "57%: overdriven?,
    # 28%: too quiet" and kept a distorted 40%.
    TXTUNE_WIDE_MIN_SNR_DB = 16
    TXTUNE_WIDE_MIN_CARRIER_DB = 10
    TXTUNE_BACK_LOST_SWITCH = 2

    @classmethod
    def txtune_mode(cls, far_snr, near) -> int:
        """Test mode: QPSK Wide only when they hear us AND we hear them well."""
        if far_snr is None or far_snr < cls.TXTUNE_WIDE_MIN_SNR_DB:
            return ofdm.MOD_BPSK
        if near is not None:
            n_snr, n_car = near
            if n_snr is not None and n_snr < cls.TXTUNE_WIDE_MIN_SNR_DB:
                return ofdm.MOD_BPSK
            if n_car is not None and n_car < cls.TXTUNE_WIDE_MIN_CARRIER_DB:
                return ofdm.MOD_BPSK
        return ofdm.MOD_QPSK_WIDE

    def _txtune_step(self):
        tt = getattr(self, "txtune", None)
        if not tt:
            return
        tt["sent_t"] = time.time()
        if not self.engine:
            self._finish_txtune("audio engine stopped")
            return
        if tt["i"] >= len(tt["levels"]):
            self._finish_txtune()
            return
        self.engine.tx_level = tt["levels"][tt["i"]]
        head = ("AUTO-TUNE RUNNING  (2 of 2: TX level)" if getattr(self, "_autotune_chain", False)
                else "TUNE TX RUNNING")
        self._set_tune_status("running", f"{head}  --  TX {int(round(tt['levels'][tt['i']] * 100))}%  "
                                         f"(level {tt['i'] + 1} of {len(tt['levels'])}) to {tt['target']}...")
        self._send_ping(modulation=tt.get("mod", ofdm.MOD_QPSK_WIDE), want_carrier=True)
        tt["seq"] = self.seq_counter

    def _txtune_next(self):
        tt = self.txtune
        tt["n"] += 1
        if tt["n"] >= self.TXTUNE_PINGS_PER_STEP:
            tt["i"], tt["n"] = tt["i"] + 1, 0
        self.after(1200, self._txtune_step)

    def _txtune_on_pong(self, msg, frame):
        tt = self.txtune
        tt["any_reply"] = True
        tt["misses"] = 0
        lv = tt["levels"][tt["i"]]
        ctl = tt.pop("control", None)
        if msg.report_carrier_snr_db is not None:
            tt["results"][lv].append(msg.report_carrier_snr_db)
            if msg.report_snr_db is not None:
                tt["pre"][lv].append(msg.report_snr_db)
        elif msg.report_snr_db is not None and len(frame.payload) == 22:
            self._finish_txtune("old version")   # answered without the carrier byte
            return
        if ctl is not None:
            # v0.9.61: they answer at a level that worked before, so the
            # quieter one really got no reply -- the sweep ends there
            tt["stopped_low"] = ctl["dead"]
            self._finish_txtune()
            return
        self._txtune_next()

    def _txtune_on_timeout(self):
        tt = self.txtune
        ctl = tt.pop("control", None)
        if ctl is not None and tt.get("sent_t") and getattr(self, "_last_lost_rx_t", 0.0) > tt["sent_t"] + 0.3:
            tt["stopped_low"] = ctl["dead"]          # a reply came, it just didn't decode
            self._finish_txtune()
            return
        if ctl is not None:
            # v0.9.61: no reply at a level that DID work a moment ago either --
            # the other station stopped answering (busy, its PC falling
            # behind), not our level. Field (0.9.60, DW1IRF -> DV1UK): DV1UK's
            # PC fell 3 s behind its audio during the sweep; 57% and 28% got
            # no reply and Tune TX kept a distorted 40% ("as clean as it gets"
            # at data carriers 6 dB). Forget those misses and test them again.
            tt["pauses"] = tt.get("pauses", 0) + 1
            for l in tt["levels"]:
                if not tt["results"][l]:
                    tt["missed"][l] = 0
            if tt["pauses"] > self.TXTUNE_MAX_PAUSES:
                self._finish_txtune()
                return
            redo = [k for k, l in enumerate(tt["levels"]) if not tt["results"][l]]
            tt["i"], tt["n"], tt["misses"] = (redo[0] if redo else ctl["dead_i"]), 0, 0
            self._log(f"Tune TX: {tt['target']} stopped answering even at "
                      f"{int(round(ctl['level'] * 100))}%, which worked before -- busy, or its PC "
                      f"fell behind. Waiting {self.TXTUNE_PAUSE_MS // 1000} s, then testing the "
                      f"levels that got no reply again.")
            self.after(self.TXTUNE_PAUSE_MS, self._txtune_step)
            return
        # v0.9.55: a reply arrived but didn't decode -- the way BACK can't carry
        # the test mode. Restart the sweep in BPSK instead of blaming the level.
        if (tt.get("mod") != ofdm.MOD_BPSK and tt.get("sent_t")
                and getattr(self, "_last_lost_rx_t", 0.0) > tt["sent_t"] + 0.3):
            tt["back_lost"] = tt.get("back_lost", 0) + 1
            if tt["back_lost"] >= self.TXTUNE_BACK_LOST_SWITCH:
                self._log(f"Tune TX: {tt['target']}'s replies arrive but don't decode in "
                          f"{self._mod_name(tt['mod'])} -- the way back is weaker. Starting again in BPSK.")
                tt["mod"] = ofdm.MOD_BPSK
                tt.update(i=0, n=0, misses=0, any_reply=False, stopped_low=None, back_lost=0,
                          results={lv: [] for lv in tt["levels"]}, pre={lv: [] for lv in tt["levels"]},
                          missed={lv: 0 for lv in tt["levels"]})
                if self.engine:
                    self.engine.tx_level = tt["start"]
                self.after(1200, self._txtune_step)
                return
            self._txtune_next()                  # resend at this level; not the level's fault
            return
        tt["misses"] += 1
        lv = tt["levels"][tt["i"]]
        tt["missed"][lv] += 1
        if not tt["any_reply"]:
            if tt["misses"] >= self.TXTUNE_MAX_MISSES:
                self._finish_txtune("no reply")
                return
        elif (tt["missed"][lv] >= self.TXTUNE_PINGS_PER_STEP and lv < tt["start"]
              and not tt["results"][lv]):
            # v0.9.15: field (DW1IRF, SignaLink VOX): at 9% the VOX never keyed,
            # three misses ended Tune TX and threw away the good measurements.
            # A quieter level with no reply at all ends the sweep instead --
            # quieter still won't key either -- and the results so far count.
            # v0.9.61: ...once one ping at a level that answered before shows
            # they're still listening (see the control check above).
            good = [l for l in tt["levels"] if tt["results"][l]]
            if good and tt.get("pauses", 0) <= self.TXTUNE_MAX_PAUSES:
                ref = min(good, key=lambda l: abs(l - lv))
                tt["control"] = {"dead": lv, "dead_i": tt["i"], "level": ref}
                tt["i"], tt["n"] = tt["levels"].index(ref), self.TXTUNE_PINGS_PER_STEP - 1
                self.after(1200, self._txtune_step)
                return
            tt["stopped_low"] = lv
            self._finish_txtune()
            return
        self._txtune_next()

    @staticmethod
    def txtune_choose(results: dict, start: float, margin_db: float = 1.0,
                      min_gain_db: float = 2.0, dead=()):
        """(chosen level, {level: mean carrier S/N}) from the measurements;
        chosen is None when nothing was measured. The loudest level within
        margin_db of the best wins -- but the current level stays unless that
        is at least min_gain_db cleaner than it (measurement noise).

        v0.9.50: `dead` = quieter levels that got no reply at all (VOX didn't
        key). The level just above one of those is on the edge: field
        (DW1IRF VOX, 0.9.49): 10% never keyed, 14% was kept, and DX1BBC then
        missed most of DW1IRF's pongs. If the next level up is about as
        clean, it is taken instead."""
        means = {lv: sum(v) / len(v) for lv, v in results.items() if v}
        if not means:
            return None, means
        best = max(means.values())
        chosen = max(lv for lv, m in means.items() if m >= best - margin_db)
        if start in means and means[chosen] - means[start] < min_gain_db:
            chosen = start
        below = [lv for lv in means if lv < chosen]
        if any(d < chosen for d in dead) and not below:
            up = sorted(lv for lv in means if lv > chosen)
            if up and means[up[0]] >= means[chosen] - margin_db:
                chosen = up[0]
        return chosen, means

    @staticmethod
    def tune_window_note(tt: dict, chosen: float, means: dict, target: str) -> list:
        """v0.9.52: what the Ping window says after Tune TX. Field (DX1BBC /
        DW1IRF): mid-tune pings showed S/N +25 dB, all green; the final one at
        the level chosen showed +16..20, partly light green -- it looked like
        Auto-Tune had picked something worse. Overall S/N comes from the
        repeated preamble, which a clipped signal still repeats perfectly, so
        it rises with TX level; the data carriers show the clipping."""
        pct = int(round(chosen * 100))
        out = [f"Tune TX: TX level {pct}% -- data carriers {means[chosen]:.0f} dB at {target} "
               f"({tuning.carrier_verdict(means[chosen])})."]
        pre = {lv: sum(v) / len(v) for lv, v in tt.get("pre", {}).items() if v}
        if chosen in pre and pre:
            loud = max(pre, key=lambda lv: pre[lv])
            if loud > chosen and pre[loud] - pre[chosen] >= 2 and means.get(loud) is not None:
                out.append(f"S/N reads lower here than at {int(round(loud * 100))}% "
                           f"({pre[loud]:.0f} -> {pre[chosen]:.0f} dB): less FM deviation. S/N can't see "
                           f"clipping -- the data carriers can ({means[loud]:.0f} dB at "
                           f"{int(round(loud * 100))}%, {means[chosen]:.0f} dB at {pct}%), and speed "
                           f"follows the carriers.")
        return out

    def _finish_txtune(self, problem: str = ""):
        tt, self.txtune = self.txtune, None
        if self.engine:
            for b in (self.ping_btn, self.autotune_btn, self.txtune_btn):
                b.configure(state="normal")
        target, start = tt["target"], tt["start"]
        lines = [f"Tune TX result ({target}):"]
        dead = [l for l, n in tt["missed"].items() if n and not tt["results"].get(l)]
        chosen, means = self.txtune_choose(tt["results"], start, self.TXTUNE_CLEAN_MARGIN_DB,
                                           self.TXTUNE_MIN_GAIN_DB, dead=dead)
        plain, _ = self.txtune_choose(tt["results"], start, self.TXTUNE_CLEAN_MARGIN_DB,
                                      self.TXTUNE_MIN_GAIN_DB)
        vox_edge = chosen is not None and plain is not None and chosen != plain
        if problem == "old version":
            lines.append(f"  {target} answers, but runs an older SARA-PP that doesn't report the "
                         f"carrier S/N -- Tune TX needs v0.9.14 or newer at both stations.")
        elif problem or chosen is None:
            lines.append(f"  No usable replies from {target} ({problem or 'no carrier reports'}). "
                         f"Check that it runs v0.9.14 or newer (older versions don't answer a "
                         f"Tune TX ping) and is idle, then try again.")
        else:
            row = []
            for lv in sorted(set(means) | {l for l, n in tt["missed"].items() if n}, reverse=True):
                if lv not in means:
                    row.append(f"  TX {int(round(lv * 100)):3d}%: no reply"
                               + ("  (too quiet to key VOX, or to be heard)" if lv < start else
                                  "  (overdriven?)"))
                    continue
                pre = tt["pre"].get(lv) or []
                pre_s = f", overall {sum(pre) / len(pre):.0f}" if pre else ""
                mark = "  <- now" if lv == start else ""
                row.append(f"  TX {int(round(lv * 100)):3d}%: data carriers {means[lv]:.0f} dB{pre_s}{mark}")
            lines += row
            best = max(means.values())
            if chosen == start and len(means) == 1:
                # v0.9.61: one level measured is no comparison
                lines.append(f"  -> only {int(round(start * 100))}% could be measured, so nothing to compare "
                             f"it with -- TX level unchanged. Run Tune TX again while {target} is idle"
                             + (f"; data carriers {means[start]:.0f} dB are low, so try a lower TX level "
                                f"(e.g. 20%) if it keeps failing." if means[start] < tuning.CARRIER_LIGHT_GREEN_DB
                                else "."))
            elif chosen == start:
                if means.get(start, best) >= best - self.TXTUNE_MIN_GAIN_DB:
                    lines.append(f"  -> TX level {int(round(start * 100))}% is already as clean as it gets"
                                 + (" -- the carriers stay about the same at every level, so TX level isn't "
                                    "what limits them (look at the audio path: mic input vs data port, "
                                    "the other station's receive side)." if best - min(means.values()) < 3
                                    else "."))
            else:
                lines.append(f"  -> TX level {int(round(start * 100))}% -> {int(round(chosen * 100))}%: "
                             + (f"data carriers {means[start]:.0f} -> {means[chosen]:.0f} dB. Saved."
                                if start in means else
                                f"data carriers {means[chosen]:.0f} dB ({int(round(start * 100))}% got no "
                                f"reply). Saved.")
                             + (f" ({int(round(plain * 100))}% is right above the level that got no reply "
                                f"at all -- VOX may key late there, so the next level up, just as clean, "
                                f"is safer.)" if vox_edge else ""))
                self.tx_level_var.set(str(int(round(chosen * 100))))
        # v0.9.32: status banner
        chain = getattr(self, "_autotune_chain", False)
        self._autotune_chain = False
        head = "AUTO-TUNE" if chain else "TUNE TX"
        rx = (getattr(self, "_autotune_rx_note", "") + "  ·  ") if chain else ""
        # v0.9.78: one verdict
        ctx = dict(getattr(self, "_tune_ctx", None) or {}) if chain else {"target": target}
        if not chain:
            ctx["reply"] = bool(tt.get("any_reply"))
        if chosen is not None and not problem:
            pre = tt["pre"].get(chosen) or []
            if pre:
                ctx["their_snr"] = sum(pre) / len(pre)
            flat = len(means) > 1 and max(means.values()) - min(means.values()) < 3
            verdict = self._verdict_from(ctx, data_db=means[chosen], data_flat=flat)
            self._record_baseline(ctx, data_db=means[chosen], data_flat=flat, status="ok")
        elif chain:
            verdict = self._verdict_from(ctx, data_db=None)
            self._record_baseline(ctx, data_db=None,
                                  status="no_reply" if not ctx.get("reply", True) else "stopped")
        else:
            verdict = (tuning.tune_verdict(target, reply=False)
                                    if not tt.get("any_reply") else
                                    ("failed", "TUNE TX STOPPED", f"No usable replies from {target}: "
                                     f"it needs SARA FM 0.9.14 or newer and must be idle. Try again."))
        if chain or (not problem and chosen is not None):
            self.after(50, lambda c=target, h=head: self._store_profile(c, why=h.title()))
        # restore / apply the GUI level to the engine
        self._apply_levels()
        if chosen is not None and not problem:
            self._save_settings()
        for l in lines:
            self._log(l)
        self._show_tune_verdict(verdict, target)  # v0.9.78: after the details, so it's the last word
        self._update_mode_controls()
        if chosen is not None and not problem:
            for l in App.tune_window_note(tt, chosen, means, target):
                self._log("  " + l)                   # v0.9.79: the details stay in the log
        if self.engine and chosen is not None and not problem:
            # v0.9.16 sent ONE ordinary ping here, because the window was
            # still showing the last test ping (a deliberately quiet 13% one:
            # "input -48 dBFS", yellow) rather than the level kept.
            #
            # v0.9.170, field (DW1IRF, 2026-11-27): "during the tuning
            # process there are times we see a good result but at the end of
            # the auto tune process, it will leave it with a result where
            # some maybe yellow or even red status, then saves it at the
            # end... for those stations that should have a good result but
            # due to our existing tuning process gets a bad result then it
            # would be bad for that station."
            #
            # The CHOICE was never the problem -- txtune_choose takes the
            # best mean of several pings per level. The last word was. One
            # confirming ping is a single sample of something that varies by
            # several dB, so it can land yellow or red while the level kept
            # is genuinely the best; and with Auto selected that ping goes
            # out as BPSK while the sweep measured QPSK Wide, so the figure
            # on screen was not even in the same units as the decision.
            #
            # The confirmation is now as good as the decision: the same mode
            # the sweep used, several pings, averaged -- and if it disagrees
            # with the sweep, it says so instead of leaving a red box as the
            # last thing the operator sees.
            self._tune_confirm = {"target": target, "mod": tt.get("mod"),
                                  "want": self.TUNE_CONFIRM_PINGS, "got": [],
                                  "expect": means[chosen], "pct": int(round(chosen * 100))}
            self.after(1500, self._tune_confirm_step)

    TUNE_CONFIRM_PINGS = 3
    # Below this, the confirmation is calling the sweep wrong rather than
    # just reading a little differently.
    TUNE_CONFIRM_DISAGREE_DB = 4.0

    def _tune_confirm_step(self):
        c = self.__dict__.get("_tune_confirm")
        if not c or not self.engine:
            return
        if len(c["got"]) >= c["want"]:
            return self._tune_confirm_done()
        self._send_ping(modulation=c.get("mod"), want_carrier=True)
        c["seq"] = self.seq_counter
        # If a pong goes missing, do not wait for ever: take what we have.
        self.after(6000, lambda n=len(c["got"]): self._tune_confirm_nudge(n))

    def _tune_confirm_nudge(self, had):
        c = self.__dict__.get("_tune_confirm")
        if c and len(c["got"]) == had:
            self._tune_confirm_done()

    def _tune_confirm_on_pong(self, msg):
        """A pong arrived while confirming the level just kept (v0.9.170)."""
        c = self.__dict__.get("_tune_confirm")
        if not c or msg.seq != c.get("seq"):
            return False
        if msg.report_carrier_snr_db is not None:
            c["got"].append(float(msg.report_carrier_snr_db))
        self.after(1200, self._tune_confirm_step)
        return True

    def _tune_confirm_done(self):
        c = self.__dict__.pop("_tune_confirm", None)
        if not c:
            return
        for line in App.tune_confirm_lines(c):
            self._log("  " + line)

    @staticmethod
    def tune_confirm_lines(c) -> list:
        """What the confirmation says, given what came back (v0.9.170)."""
        tgt, pct, expect, got = c["target"], c["pct"], c["expect"], c["got"]
        if not got:
            return [f"Confirming TX {pct}% to {tgt}: no reply to the check pings. "
                    f"The level was kept -- run Tune TX again while {tgt} is idle "
                    f"if you want it verified."]
        mean = sum(got) / len(got)
        head = (f"Confirmed TX {pct}% to {tgt}: data carriers {mean:.0f} dB "
                f"({tuning.carrier_verdict(mean)}) over {len(got)} check ping"
                f"{'s' if len(got) != 1 else ''}")
        if abs(mean - expect) < App.TUNE_CONFIRM_DISAGREE_DB:
            return [f"{head} -- matches the {expect:.0f} dB measured while tuning."]
        if mean < expect:
            return [f"{head}, against {expect:.0f} dB while tuning.",
                    f"The level kept is still the best of those tried; the band has got "
                    f"worse since the sweep, or {tgt} is busy. Worth running again later."]
        return [f"{head}, better than the {expect:.0f} dB measured while tuning -- "
                f"conditions improved during the run."]

    def _handle_frame(self, frame: ofdm.DecodedFrame):
        my_call = self.call_var.get().strip().upper()
        try:
            msg = proto.PingPongMessage.unpack(frame.payload)
        except Exception:
            self._log(f"RX: undecodable payload ({len(frame.payload)} bytes), "
                       f"{self._signal_str(frame)}")
            return

        mod_name = self._mod_name(frame.modulation)
        self._note_frame(frame)
        if not (my_call and msg.from_call.upper() == my_call):
            self._note_carriers(frame)     # only the OTHER station's frames, never our echo
            try:
                self._chat_heard(msg.from_call, frame.snr_db, mod_name, "ping")   # v0.9.38
            except Exception:
                pass

        if msg.msg_type == proto.MSG_PING:
            self_heard = bool(my_call) and msg.from_call.upper() == my_call
            tag = "  [own TX heard locally — not your real link quality]" if self_heard else ""
            if self_heard and not self._sent_it(msg.seq):
                # v0.8.2: a PING "from us" with a sequence number we never sent
                # can't be our own echo -- another station is using our
                # callsign (field: a copied settings file gave both test
                # stations "K6IRF"; neither answered, each taking the other's
                # pings for its own echo).
                tag = "  [ANOTHER station is using YOUR callsign]"
                self._warn_duplicate_callsign(my_call)
            self._log(f"RX PING  seq={msg.seq}  {msg.from_call} -> {msg.to_call}  "
                       f"{self._signal_str(frame)}  [{mod_name}]{tag}{self._fec_note(frame)}")
            log_csv_row(my_call=my_call, peer_call=msg.from_call, seq=msg.seq,
                        event="RX_PING", quality=f"{frame.quality:.2f}",
                        note="own_tx_heard_locally" if self_heard else mod_name)
            answer_as = App._ping_answer_as(self, msg)                # v0.9.218: or a gateway call
            if answer_as and msg.from_call.upper() not in App._ping_calls(self):
                raw = (frame.level_dbfs - self._gain_db()) if frame.level_dbfs is not None else None
                car = link_adapt.carrier_snr_db(frame) if msg.want_carrier else None
                cur = getattr(self.engine, "tx_level", None) if self.engine else None
                lvl = None
                if cur is not None:
                    if getattr(msg, "ask_quieter", False):
                        before = App._pong_level_for(self, msg.from_call, cur)
                        lvl = App._on_quieter_request(self, msg.from_call, cur)
                        if abs(lvl - cur) < 1e-6 and before < cur - 1e-6:
                            self._log(f"  {msg.from_call} still says our replies arrive CLIPPED, even at "
                                      f"{before * 100:.0f}% -- so it isn't our TX level (look at "
                                      f"{msg.from_call}'s RX side). Answering at our normal "
                                      f"{cur * 100:.0f}% again.")
                            lvl = None
                        elif abs(lvl - before) < 1e-6:
                            lvl = None if abs(lvl - cur) < 1e-6 else lvl
                        else:
                            self._log(f"  {msg.from_call} says our replies reach it strong but CLIPPED "
                                      f"(overdriven): answering {msg.from_call} at TX level "
                                      f"{lvl * 100:.0f}% (was {before * 100:.0f}%). To fix it for good, "
                                      f"run Auto-Tune to {msg.from_call}.")
                    else:
                        lvl = App._pong_level_for(self, msg.from_call, cur)
                        if abs(lvl - cur) < 1e-6:
                            lvl = None
                # v0.9.188: answer the version probe. Only when asked, so
                # an ordinary PONG stays exactly the length older stations
                # accept.
                ver = (proto.version_tuple(ofdm.VERSION)
                       if getattr(msg, "want_version", False) else None)
                threading.Thread(target=self._reply_pong,
                                  args=(msg.from_call, msg.seq, frame.modulation,
                                        frame.snr_db, raw, answer_as, msg.want_carrier, car, lvl,
                                        ver),
                                  daemon=True).start()

        elif msg.msg_type == proto.MSG_PONG:
            self_heard = bool(my_call) and msg.from_call.upper() == my_call
            tag = "  [own TX heard locally]" if self_heard else ""
            if not self_heard:
                self._silent_count, self._radio_silent = 0, None      # v0.9.247
            self._log(f"RX PONG  seq={msg.seq}  {msg.from_call} -> {msg.to_call}  "
                       f"{self._signal_str(frame)}  [{mod_name}]{tag}{self._fec_note(frame)}")
            if msg.seq in self.outstanding:
                getattr(self, "_quieter_ask", {}).pop(msg.from_call.upper(), None)   # v0.9.50
                getattr(self, "_ping_sent_t", {}).pop(msg.seq, None)
                rtt_ms = (time.time() - self.outstanding.pop(msg.seq)) * 1000
                self._log(f"  -> round trip {rtt_ms:.0f} ms  (PASS)")
                if getattr(self, "_side_ping", None) == msg.seq:      # v0.9.219
                    self.after(300, lambda: App._side_ping_end(self))
                # v0.9.188: a version, when the probe asked for one and the
                # far station was new enough to answer it.
                ver = getattr(msg, "report_version", None)
                if ver:
                    self._log(f"  -> {msg.from_call} runs SARA FM {proto.version_str(ver)}")
                    self._note_peer_version(msg.from_call, ver)
                elif (getattr(self, "_version_probe", None)
                      and self._version_probe.get("target") in
                          (msg.from_call.upper(), "*")):
                    # It answered the probe but sent no version: that is a
                    # station too old to know the flag, yet new enough that
                    # the unknown bit did not stop it answering -- which is
                    # what happens outside bridge mode.
                    self._log(f"  -> {msg.from_call} answered without a version, "
                              f"so it runs something older than 0.9.188")
                    self._version_probe = None
                nq = getattr(self, "_near_q", None)            # v0.9.55: how WE hear them
                if nq is None:
                    nq = self._near_q = {}
                for k in (msg.from_call.upper(), msg.from_call.upper().split("-")[0]):
                    nq[k] = (frame.snr_db, link_adapt.carrier_snr_db(frame))
                if msg.report_snr_db is not None:
                    self._far_snr = getattr(self, "_far_snr", {})
                    self._far_snr[msg.from_call.upper()] = msg.report_snr_db      # v0.9.41
                    self._far_snr[msg.from_call.upper().split("-")[0]] = msg.report_snr_db
                    self._log(f"     {msg.from_call} hears you: S/N {msg.report_snr_db:+d} dB "
                              f"({tuning.snr_verdict(msg.report_snr_db)}), input "
                              f"{msg.report_level_dbfs:d} dBFS before their RX gain")
                # v0.9.111: worked out whether or not a window is open, so the
                # web page gets the same figures on a phone.
                report = ((msg.report_snr_db, msg.report_level_dbfs)
                          if msg.report_snr_db is not None else None)
                carriers = (link_adapt.carrier_snr_db(frame), msg.report_carrier_snr_db)
                adv = (["-> " + a for a in tuning.report_advice(
                    *(report or (None, None)), msg.from_call,
                    carrier_db=msg.report_carrier_snr_db)] or ["Link looks good."])
                self._tune_confirm_on_pong(msg)                # v0.9.170
                tn = getattr(self, "_tune_note", None)          # v0.9.52: keep Tune's answer
                if tn and tn[0] == msg.from_call.upper() and time.time() - tn[1] < 30:
                    adv = tn[2]                                 # v0.9.79: only the answer
                w = self._ping_window(open_it=False)
                if w is not None and msg.seq == self._ping_win_seq:
                    w.set_result((frame.snr_db, frame.level_dbfs), report, rtt_ms / 1000.0,
                                 carriers=carriers)
                    w.set_advice(adv)
                if msg.seq == (getattr(self, "ping_state", None) or {}).get("seq"):
                    self._ping_rec(state="ok", remote=msg.from_call.upper(),
                                   you=[frame.snr_db, frame.level_dbfs],
                                   they=list(report) if report else None,
                                   carriers=list(carriers), rtt=rtt_ms / 1000.0, advice=adv)
                at = getattr(self, "autotune", None)
                if at and msg.seq == at.get("seq"):
                    self._autotune_on_pong(msg, frame)
                tt = getattr(self, "txtune", None)
                if tt and msg.seq == tt.get("seq"):
                    self._txtune_on_pong(msg, frame)
                log_csv_row(my_call=my_call, peer_call=msg.from_call, seq=msg.seq,
                            event="RX_PONG_MATCHED", rtt_ms=f"{rtt_ms:.0f}",
                            quality=f"{frame.quality:.2f}")
            else:
                log_csv_row(my_call=my_call, peer_call=msg.from_call, seq=msg.seq,
                            event="RX_PONG_UNMATCHED", quality=f"{frame.quality:.2f}")

    def _reply_pong(self, to_call: str, seq: int, modulation: int = None,
                    snr_db: float | None = None, raw_level_dbfs: float | None = None,
                    my_call: str | None = None, want_carrier: bool = False,
                    carrier_snr_db: float | None = None, tx_gain: float | None = None,
                    version=None):
        # Echo back in the SAME modulation the ping arrived in, not whatever
        # this station's own dropdown happens to be set to -- that way one
        # station can be set to QPSK and tested in both directions without
        # needing the other station's dropdown touched at all.
        if modulation is None:
            modulation = self._modulation()
        time.sleep(PONG_REPLY_DELAY_S)
        # v0.7.3: callsign read on the GUI thread by the caller and passed in;
        # reading Tk variables from this worker thread is fragile.
        if my_call is None:
            my_call = self.call_var.get().strip().upper()
        mod_name = self._mod_name(modulation)
        # v0.7.0: the PONG carries how we heard their PING (two-way report)
        payload = proto.make_pong(my_call, to_call, seq, snr_db, raw_level_dbfs,
                                  carrier_snr_db, want_carrier,   # v0.9.14: Tune TX
                                  version=version)                # v0.9.188
        try:
            if tx_gain is None:
                self.engine.transmit(payload, modulation=modulation, ignore_dcd=True)  # as in VARA (v0.7.7)
            else:                     # v0.9.50: a quieter reply was asked for
                self.engine.transmit(payload, tx_gain=tx_gain, modulation=modulation, ignore_dcd=True)
            lv = f", TX level {tx_gain * 100:.0f}%" if tx_gain is not None else ""
            self.after(0, lambda: self._log(f"TX PONG  seq={seq}  {my_call} -> {to_call}  [{mod_name}{lv}]"))
            log_csv_row(my_call=my_call, peer_call=to_call, seq=seq, event="TX_PONG", note=mod_name)
        except Exception as e:
            self._report_error("TX PONG error", e)

    def _handle_air_frame_for_bridge(self, frame: ofdm.DecodedFrame):
        """BPQ32 mode: a decoded frame off the air is a raw AX.25 frame, not
        a ping/pong message -- hand it straight to the bridge to KISS-wrap
        and forward to BPQ32, no protocol.py parsing involved."""
        mod_name = self._mod_name(frame.modulation)
        n_frames = len(bpq_bridge.unpack_batch(frame.payload))
        frames_note = f" ({n_frames} frames)" if n_frames != 1 else ""

        if self.self_echo_filter.is_echo(frame.payload):
            # Local audio bleed-back of our own just-sent transmission --
            # not real incoming data. Forwarding this to BPQ32 would mean
            # it sees its own frame echoed back as if the other station
            # had sent it, which is exactly the kind of thing that
            # thoroughly confuses AX.25 session state. Log it distinctly
            # so it's not mistaken for a successful remote exchange.
            self._log(f"RX (air->BPQ32)  {len(frame.payload)} bytes{frames_note}  "
                       f"{self._signal_str(frame)}  [{mod_name}]  "
                       f"[own TX heard locally -- not forwarded to BPQ32]")
            return

        if chat.is_chat(frame.payload):
            self._on_chat_frame(frame)        # v0.9.38: never forwarded to BPQ32
            return

        if proto.is_pingpong(frame.payload):
            # v0.7.3: answer pings while connected to BPQ32, like VARA FM.
            # Never forwarded to BPQ32 -- see proto.is_pingpong for why this
            # can't catch real AX.25 traffic.
            self._handle_bridge_pingpong(frame)
            return
        ax_frames = bpq_bridge.unpack_batch(frame.payload)
        try:                                                 # v0.9.261: the terminal's Monitor
            self.monitor.add("RX", ax_frames, getattr(frame, "snr_db", None), mod_name)
        except Exception:
            pass
        if link_adapt.session_frames(ax_frames):
            self._last_session_activity = time.time()      # v0.9.48: not for UI beacons
        try:
            self._note_peer_burst(ax_frames, getattr(frame, "rx_time", None))   # v0.9.88 / v0.9.97
        except Exception:
            pass
        # v0.9.37: frames still on their way through a digipeater, and our own
        # frames repeated back by one, aren't this station's session traffic
        mine = self._my_calls()
        own_bases = {link_adapt.base_call(c) for c in mine}
        # v0.9.63: "our own frame repeated back" means a frame THIS station
        # transmitted, not any frame whose source shares our callsign. Field
        # (0.9.62, DX1FLR -> DV1UK-10 via DW1IRF): DX1FLR's connect went out
        # with source DV1UK; DV1UK took the relayed SABM for its own echo and
        # never passed it to its BPQ32 -- DV1UK-10 never answered.
        own_copy = [f for f in ax_frames if link_adapt.is_relayed(f) and self._we_sent(f)]
        if not own_copy:
            # v0.9.64: exact callsign incl. SSID -- DV1UK, DV1UK-4 (BBS) and
            # DV1UK-10 (gateway) are different stations
            foreign = [f for f in ax_frames if link_adapt.is_relayed(f)
                       and link_adapt.norm_call((link_adapt.ax25_parse(f) or ("", ""))[1]) in mine]
            if foreign and not getattr(self, "_warned_own_call", False):
                self._warned_own_call = True
                self._log(f"NOTE: a frame from {(link_adapt.ax25_parse(foreign[0]) or ('', '?'))[1]} "
                          f"-- exactly this station's callsign -- came through a digipeater, but this "
                          f"station didn't send it ({link_adapt.path_str(foreign[0])}). It is passed on "
                          f"to BPQ32. If that isn't meant, another station (or its BPQ32 / Winlink "
                          f"Express) is set to YOUR callsign.")
        session = [f for f in ax_frames if not link_adapt.in_transit(f) and f not in own_copy]
        try:
            # v0.9.61: acknowledgments (any copy) and the digipeater's turn
            self.stale.on_heard(ax_frames)
            self.relay_watch.heard(ax_frames)
            self.relay_watch.expect([f for f in ax_frames if link_adapt.in_transit(f)
                                     and link_adapt.base_call(link_adapt.ax25_hops(f)[0] or "")
                                     not in own_bases])
        except Exception:
            pass
        try:
            retry_note = self.retry_stats.on_traffic("rx", session) if session else None
        except Exception:
            retry_note = None
        if retry_note:
            self._log(retry_note)
        self._note_frame(frame)
        self._note_carriers(frame)
        self._note_link(frame)
        self._note_clock(frame, ax_frames)
        self._note_caller_level(frame, ax_frames)
        path = link_adapt.path_str(ax_frames[0]) if ax_frames else ""
        path_note = f"  {path}" if path else ""
        if own_copy and len(own_copy) == len(ax_frames):
            path_note += f"  [our frame{'s' if len(own_copy) > 1 else ''}, repeated by " \
                         f"{link_adapt.ax25_hops(own_copy[0])[1]}]"
        to_client = App.client_frames(ax_frames, own_bases, own_copy, self._digi_on())
        held = len(ax_frames) - len(to_client)
        if held and not own_copy:
            path_note += "  [heard direct -- not passed on, the relayed copy is]"
        self._log(f"RX (air->BPQ32)  {len(frame.payload)} bytes{frames_note}  "
                   f"{self._signal_str(frame)}  [{mod_name}]  drift={frame.drift_deg:.0f}°"
                   f"{self._fec_note(frame)}{path_note}  {{{link_adapt.batch_trace(ax_frames)}}}")
        self._maybe_digipeat(ax_frames)
        log_csv_row(my_call=self.call_var.get().strip().upper(), event="BPQ_RX",
                    quality=f"{frame.quality:.2f}",
                    note=f"{len(frame.payload)} bytes {mod_name} drift={frame.drift_deg:.0f}deg "
                         f"fec={frame.fec_corrected} snr={frame.snr_db:.0f}dB lvl={frame.level_dbfs:.0f}dBFS")
        self.rx_meter.add(sum(len(f) for f in bpq_bridge.unpack_batch(frame.payload)))
        # v0.9.72: our own frames heard repeated (the first hop is fine), and
        # direct copies held for a relay that may not decode (DirectFallback)
        now_t = time.time()
        for f in own_copy:
            self._own_relay_heard[link_adapt.relay_key(f)] = now_t
        if len(self._own_relay_heard) > 400:
            self._own_relay_heard = {k: t for k, t in self._own_relay_heard.items() if now_t - t < 120}
        if self.bridge:
            for f in ax_frames:
                if f not in to_client and f not in own_copy and link_adapt.in_transit(f) \
                        and self._for_my_client(f):
                    self.direct_fb.hold(f)
                    self.after(int(link_adapt.DirectFallback.FALLBACK_S * 1000) + 100, self._release_fallback)
            out = []
            for f in to_client:
                if link_adapt.is_relayed(f) and not link_adapt.in_transit(f):
                    first, keep = self.direct_fb.relayed(f)
                    if first:
                        self._log(f"  [relay brought later frames: passing on the direct copy of "
                                  f"{link_adapt.batch_trace(first)} it didn't carry]")
                    out += first
                    if not keep:
                        continue
                out.append(f)
            if out != to_client:
                held = True
            to_client = out
        n_before = len(to_client)
        to_client = self._term_take(to_client)              # v0.9.90: SARA Terminal
        if len(to_client) != n_before:
            held = True
        if self.bridge and to_client:
            self._deliver_to_client(to_client, None if held else frame.payload)

    def _for_my_client(self, f: bytes) -> bool:
        """v0.9.72: is this frame addressed to our KISS client (BPQ32 /
        Winlink Express) -- its own callsigns, or this station's?"""
        p = link_adapt.ax25_parse(f)
        if p is None:
            return False
        dest = link_adapt.norm_call(p[0])
        mine = self._my_calls()
        return dest in self._client_calls or dest in mine \
            or link_adapt.base_call(dest) in {link_adapt.base_call(c) for c in mine}

    def _release_fallback(self):
        """GUI thread (v0.9.72): pass on held direct copies whose relay
        never came."""
        frames = self.direct_fb.due()
        if not frames or not self.bridge:
            return
        self._log(f"  [relayed copy not decoded: passing on the direct copy of "
                  f"{link_adapt.batch_trace(frames)} heard {link_adapt.DirectFallback.FALLBACK_S:.0f} s ago]")
        self._deliver_to_client(frames, None)

    def _deliver_to_client(self, to_client: list, raw_payload=None):
        """Frames to BPQ32 / Winlink Express: gateway path translation
        (v0.9.71), B2 checks, then the KISS client."""
        changed = False
        if self._gw_direct():
            out = []
            for f in to_client:
                g, note = self.via_map.to_client(f)
                if note:
                    self._log(f"Gateway: {note}.")
                changed |= g is not f
                out.append(g)
            to_client = out
        try:
            for f in to_client:
                # v0.9.74: only sessions with our client -- field (0.9.73): DX1FLR
                # overheard DW1IRF's direct session with DV1UK-10 in part and
                # logged a "broken" B2 message that wasn't its own
                if self._for_my_client(f):
                    self._b2_notes(self.b2watch.feed(f), given=True)
        except Exception:
            pass
        if self.bridge:
            self.bridge.deliver_from_air(raw_payload if raw_payload is not None and not changed
                                         else bpq_bridge.pack_batch(to_client))

    OWN_SENT_KEEP_S = 180.0

    def _note_we_sent(self, frames):
        """v0.9.63: remember our own transmitted frames (H bits cleared) to
        recognise them when a digipeater repeats them back."""
        now = time.time()
        d = getattr(self, "_own_sent", None)
        if d is None:
            d = self._own_sent = {}
        for k in [k for k, t in d.items() if now - t > self.OWN_SENT_KEEP_S]:
            del d[k]
        for f in frames:
            d[link_adapt.relay_key(f)] = now

    def _we_sent(self, frame: bytes) -> bool:
        d = getattr(self, "_own_sent", None) or {}
        t = d.get(link_adapt.relay_key(frame))
        return t is not None and time.time() - t <= self.OWN_SENT_KEEP_S

    def _digi_on(self) -> bool:
        v = getattr(self, "digi_var", None)
        try:
            return bool(v is not None and v.get())
        except Exception:
            return False

    @staticmethod
    def client_frames(ax_frames: list, own_bases: set, own_copy: list, digi_on: bool) -> list:
        """v0.9.57: the frames BPQ32 / Winlink Express should see. Field
        (DW1IRF -> DX1FLR-10 via DV1UK, 0.9.55-56): a 5 kB message failed the
        CMS B2 checksum twice, while every frame was relayed intact. Each end
        also heard the OTHER end directly (S/N 8-11 dB) and passed those copies
        on -- before the digipeater had repeated them -- so every frame reached
        the client twice, plus our own frames echoed back. A client that acts
        on a duplicated REJ resends a window twice, and with AX.25's modulo-8
        numbering a stale copy can be taken as new data. So:
        - a frame still waiting for a digipeater is held back, unless this
          station is that digipeater and BPQ32 does the repeating (SARA FM's
          own digipeater off: BPQ32 DIGIFLAG);
        - our own frames repeated back to us are held back."""
        out = []
        for f in ax_frames:
            if f in own_copy:
                continue
            if link_adapt.in_transit(f):
                nxt = link_adapt.ax25_hops(f)[0]
                if digi_on or link_adapt.base_call(nxt or "") not in own_bases:
                    continue
            out.append(f)
        return out

    # ── SARA Chat (v0.9.38) ──────────────────────────────────────────
    @staticmethod
    def _chat_dir() -> str:
        """Next to the program (SARA_CHAT_DIR overrides it -- the test suite)."""
        return os.environ.get("SARA_CHAT_DIR") or app_dir()

    def _chat_files_dir(self) -> str:
        d = os.path.join(self._chat_dir(), "chat_files")
        os.makedirs(d, exist_ok=True)
        return d

    # ── the same terminal, for the phone (v0.9.192) ──────────────────
    # Field (DW1IRF): "I had the chance to test our Terminal that is
    # built-in on our SARA FM. We need to add this also in the PI version."
    # A Pi gateway has no screen, and term_window.py subclasses tk.Toplevel,
    # so a headless Raspberry Pi OS Lite install cannot even import it.
    # term_core.HeadlessTerminal is the same session with its text in a list.
    @property
    def web_term(self):
        t = getattr(self, "_web_term", None)
        if t is None:
            t = self._web_term = term_core.HeadlessTerminal(self, app_dir())
        return t

    # ── SARA Terminal (v0.9.90) ──────────────────────────────────────
    def open_terminal(self):
        w = getattr(self, "_term_win", None)
        if w is None:
            w = self._term_win = term_window.TerminalWindow(self, app_dir())
        w.deiconify()
        w.lift()

    # ── the terminal's Mailbox (v0.9.261) ─────────────────────────────
    def _mailbox_setup(self):
        """The Mailbox answers its callsign whenever SARA FM runs -- the
        terminal window needn't be open, as EasyTerm's MBX needn't be."""
        st = term_core.load_settings(app_dir())
        store = term_mailbox.Mailbox(app_dir())
        call = st.get("mbx_call", "") if st.get("mbx_on") else ""
        self.mailbox_srv = term_mailbox.MailboxServer(
            store, call, self._term_send,
            log=lambda m: self.after(0, lambda: self._log(m)),
            on_change=lambda: self.after(0, lambda: App._mailbox_changed(self)))
        if not isinstance(getattr(self, "term", None), ax25_term.TermMux):
            self.term = ax25_term.TermMux()
        self.term.mailbox = self.mailbox_srv
        if call:
            self.after(800, lambda: self._log(f"Mailbox: answering {self.mailbox_srv.call}."))

    def _mailbox_changed(self):
        w = getattr(self, "_term_win", None)
        if w is not None:
            try:
                w.mailbox_changed()
            except Exception:
                pass

    def _term_send(self, frames):
        """Frames from the terminal's own AX.25 connection: out through the
        same burst transmitter, Auto speed and link reports as BPQ32's."""
        if self.engine is None:
            self._log("Terminal: SARA FM isn't running -- frame not sent.")
            return
        payload = bpq_bridge.pack_batch(frames)
        for f in frames:
            try:
                self._on_client_frame(f)          # new connection, Auto speed, resends
            except Exception:
                pass
        try:
            self.stale.on_queued(frames)
        except Exception:
            pass
        self.engine.queue_transmit(payload, modulation=self._bridge_modulation(payload),
                                   on_sent=self._bridge_on_sent,
                                   on_error=lambda e: self._report_error("Terminal TX error", e))

    def _term_take(self, frames: list) -> list:
        """Received frames for the terminal's callsign go to the terminal (and
        never to BPQ32 / Winlink Express); the rest are returned."""
        term = getattr(self, "term", None)
        if term is None or not frames:
            return frames
        mine = [f for f in frames if term.wants(f)]
        for f in mine:
            try:
                term.receive(f)
            except Exception as e:
                self._log(f"Terminal error: {e}")
        return [f for f in frames if f not in mine]

    def _is_term_frame(self, f: bytes) -> bool:
        term = getattr(self, "term", None)
        if term is None:
            return False
        p = ax25_term.parse(f)
        mine = term.is_mine if hasattr(term, "is_mine") else (lambda c: c == term.my_call)
        return bool(p) and mine(p["src"])

    def _term_frames(self, frames) -> bool:
        term = getattr(self, "term", None)
        if term is None or not frames:
            return False
        mine = term.is_mine if hasattr(term, "is_mine") else (lambda c: c == term.my_call)
        for f in frames:
            p = ax25_term.parse(f)
            if not p or not mine(p["src"]):
                return False
        return True

    def open_chat(self):
        if self.chat_win is None or not self.chat_win.winfo_exists():
            self.chat_win = chat_window.ChatWindow(self, self.chat)
        self.chat_win.deiconify()
        self.chat_win.lift()
        self.chat_win.show_conversation(self.chat_win.current)
        self._update_chat_button()

    def open_packet(self):                                      # v0.9.255
        if self.packet_win is None or not self.packet_win.winfo_exists():
            self.packet_win = packet_window.PacketWindow(self)
        self.packet_win.deiconify()
        self.packet_win.lift()

    def open_aprs(self):                                        # v0.9.248
        if self.aprs_win is None or not self.aprs_win.winfo_exists():
            self.aprs_win = aprs_window.AprsWindow(self)
        self.aprs_win.deiconify()
        self.aprs_win.lift()

    def _chat_net(self, kind: str):
        self.open_chat()
        self.chat_win._net(kind)

    def _chat_can_send(self) -> bool:
        if self._chat_remote_on:
            return self.chat_client.ready()
        return self._radio_can_chat()

    def _radio_can_chat(self) -> bool:
        return self.engine is not None and not self._session_busy()

    def _chat_mode(self, peer, attempt: int) -> int:
        """v0.9.39: chat to a station uses Auto speed exactly like Winlink
        traffic: every receipt carries a link report (how they hear us), so
        the speed climbs as the S/N allows and steps down on losses and
        resends. NET (no receipts) always goes QPSK, or the fixed modulation."""
        if not self._auto():
            return self._modulation()
        if not peer:
            return ofdm.MOD_QPSK
        return self.speed.mode_for(peer)

    CHAT_FAST_FRAMES = 6      # v0.9.40: frames per burst at 16QAM/64QAM (each ~1 s)

    def _chat_burst_plan(self, peer: str):
        """(largest frame in bytes, frames per burst) at the speed chat will
        use to this station: two file pieces per frame and 6 frames per burst
        at 16QAM / 64QAM Wide, one piece and 4 frames otherwise."""
        if self._chat_remote_on:
            return chat.FRAME_CAP_NARROW, chat.WINDOW          # v0.9.75: the station picks the speed
        base = ofdm.base_mod(self._chat_mode(peer, 1))
        if base in (ofdm.MOD_QAM16_WIDE, ofdm.MOD_QAM64_WIDE):
            return chat.FRAME_CAP_FAST, self.CHAT_FAST_FRAMES
        return chat.FRAME_CAP_NARROW, chat.WINDOW

    def _chat_report(self, peer: str):
        if self._chat_remote_on:
            return None
        r = self.link_stats.take_report(peer)
        return r.pack() if r is not None else None

    def _chat_on_report(self, peer: str, extra: bytes):
        if self._chat_remote_on:
            self.chat_client.report(peer, extra)            # v0.9.75: about the station's radio
            return
        rep = link_adapt.parse_report(extra)
        if rep is None:
            return
        if self._verbose_rx:
            self._log(f"  [chat link report from {peer}: our {link_adapt.NAMES.get(rep.mode, rep.mode)} frames "
                      f"arrive at S/N {rep.snr_db} dB, {rep.n_ok} ok / {rep.n_bad} lost]")
        if self._auto():
            self.speed.on_report(peer, rep)

    @staticmethod
    def _chat_data_bytes(payload: bytes) -> int:
        """User data in a chat frame (message text or file piece), for the speed meters."""
        d = chat.unpack(payload)
        if d is None:
            return 0
        if d["type"] == chat.T_MSG:
            return len(d["text"].encode("utf-8"))
        if d["type"] == chat.T_CHUNK:
            return len(d["data"])
        if d["type"] == chat.T_CHUNKS:
            return sum(len(x[3]) for x in d["pieces"])
        return 0

    # ── APRS (v0.9.248) ───────────────────────────────────────────────
    def _aprs_attach(self):
        """Each start of the modem: hand the radio audio to APRS, and start
        Direwolf if APRS is switched on and not running yet."""
        a = getattr(self, "aprs", None)
        if a is None:
            return
        if self.engine is None:
            if not a.needed() and a.running():
                a.stop()
            return
        # v0.9.255: Direwolf runs while APRS or packet needs it, with the
        # 2400 channel when packet 2400 is on
        if not a.needed():
            self.engine.on_rx_audio = None
            if a.running():
                a.stop()
            return
        self.engine.on_rx_audio = a.feed
        if a.needs_restart():
            a.stop()
        if not a.running():
            a.stop()
            err = a.start()
            if err:
                self._log(err)

    APRS_BEEPS = {"digi": [(1320, 110)], "ack": [(660, 110), (990, 110)],
                  "msg": [(880, 110), (880, 110), (880, 110)]}

    def _aprs_sound_tick(self):
        """v0.9.252: the APRS beeps on this PC (the phone page plays its own)."""
        try:
            a = getattr(self, "aprs", None)
            if a is not None:
                ev = dict(a.events)
                last = getattr(self, "_aprs_ev_seen", None)
                self._aprs_ev_seen = ev
                if last is not None and a.cfg.get("sounds", True) and sys.platform == "win32":
                    for kind in ("msg", "ack", "digi"):
                        if ev.get(kind, 0) > last.get(kind, 0):
                            tones = self.APRS_BEEPS[kind]
                            threading.Thread(target=App._play_beeps, args=(tones,), daemon=True).start()
                            break
        except Exception:
            pass
        try:
            self.after(700, lambda: App._aprs_sound_tick(self))
        except Exception:
            pass

    @staticmethod
    def _play_beeps(tones):
        try:
            import winsound
            for f, ms in tones:
                winsound.Beep(int(f), int(ms))
                time.sleep(0.05)
        except Exception:
            pass

    def _aprs_enable(self, on: bool):
        a = self.aprs
        a.set(enabled=bool(on))
        if on:
            if self.engine is None:
                self._log("APRS switched on -- it starts with the modem (press Start).")
            App._aprs_attach(self)
        else:
            pk = getattr(self, "packet", None)
            if pk is not None and pk.enabled():
                App._aprs_attach(self)          # Direwolf stays, for packet
            else:
                if self.engine is not None:
                    self.engine.on_rx_audio = None
                a.stop()
            self._log("APRS switched off.")

    # ── packet 1200 / 2400 (v0.9.255) ─────────────────────────────────
    def _packet_open_ports(self):
        # v0.9.259 (DX1PRD): a packet port on this copy's own SARA KISS port
        # (BPQ32's SARA FM port) would take it from the SARA bridge
        try:
            own = int(self.kiss_port_var.get().strip())
        except (AttributeError, ValueError):
            own = None
        c = self.packet.cfg
        used = [c["port_1200"]] + ([c["port_2400"]] if c.get("use_2400") else [])
        if own is not None and own in used:
            self._log(f"Packet: port {own} is this copy's SARA FM KISS port (BPQ32's SARA port) -- give packet "
                      f"other ports in the Packet window. Packet not opened.")
            return
        err = self.packet.start()
        if err:
            self._log(f"Packet: {err}")

    def _packet_enable(self, on: bool):
        pk = self.packet
        pk.set(enabled=bool(on))
        if on:
            App._packet_open_ports(self)
            if self.engine is None:
                self._log("Packet switched on -- receive starts with the modem (press Start).")
            App._aprs_attach(self)
        else:
            pk.stop()
            App._aprs_attach(self)
            self._log("Packet switched off.")

    def _packet_save(self, **kw) -> str:
        err = self.packet.set(**kw)
        if err:
            self._log(f"Packet settings not saved: {err}")
            return err
        self._log("Packet settings saved.")
        App._aprs_attach(self)                  # 2400 on/off or a new centre: Direwolf again
        return ""

    def _packet_transmit(self, make_audio) -> bool:
        """Like APRS: never inside a VARA session or a SARA session, never over
        a busy channel -- but a short holdoff, as packet expects quick replies."""
        e = self.engine
        pk = self.packet
        pk.why_not = ""
        # v0.9.257 (DW1IRF): say which -- "busy" alone left the operator guessing
        if e is None:
            pk.why_not = "SARA FM's modem is not started (press Start)"
            return False
        if getattr(self, "vara", None) is not None:
            pk.why_not = "VerityRF has the radio (VARA FM is running); packet waits until it lets go"
            return False
        if App._vara_linked(self):
            pk.why_not = "a VARA FM session is on this radio; packet waits for it to end"
            return False
        a = self.aprs
        session = lambda: time.time() - getattr(self, "_last_session_activity", -1e9) < 20.0
        seen = {"session": False, "busy": False}

        def busy():
            s_, b_ = session(), a.channel_busy() or e.is_channel_busy()
            seen["session"] |= s_
            seen["busy"] |= b_
            return s_ or a.channel_busy() or App._vara_linked(self)
        ok = bool(e.transmit_audio(make_audio, busy=busy, holdoff=(0.05, 0.4), max_wait_s=10.0))
        if not ok:
            pk.why_not = ("a SARA session was on the air in the last 20 s" if seen["session"] else
                          "the channel stayed busy for 10 s (another station, or the squelch open on noise)")
        return ok

    def _aprs_transmit(self, make_audio) -> bool:
        """APRS packets wait for the modem's own traffic: never inside a VARA
        session or a running SARA session, never over a busy channel."""
        e = self.engine
        if e is None or getattr(self, "vara", None) is not None:
            return False
        a = self.aprs
        # v0.9.250: only a real session holds APRS back (connected-mode frames,
        # sent or heard, in the last 20 s) -- not another station's SARA beacon
        session = lambda: time.time() - getattr(self, "_last_session_activity", -1e9) < 20.0
        return bool(e.transmit_audio(make_audio, busy=lambda: session() or a.channel_busy()
                                     or App._vara_linked(self)))

    # ── v0.9.258: packet and APRS on a gateway ─────────────────────────
    def _vara_linked(self) -> bool:
        """A VARA FM session is on this radio: BPQ32's VerityRF (gateway) or
        SARA FM's own always-on one is linked or transmitting. The radio lock
        only stops two transmitters keying at once; a packet sent in the gap
        between two VARA turns would still land on the far station's answer."""
        try:
            w = getattr(self, "_gw_watch", None)
            if w is not None and gateway_role.GatewayWatch.busy(w.live.fresh()):
                return True
            k = getattr(self, "_own_vrf", None)
            e = getattr(k, "engine", None) if k is not None else None
            live = getattr(e, "live", None) if e is not None else None
            if live is not None and gateway_role.GatewayWatch.busy(live.fresh()):
                return True
            if e is not None and getattr(e, "peer", None):
                return True
        except Exception:
            pass
        return False

    GATEWAY_PACKET_PORTS = {1: (8100, 8200), 2: (8500, 8600)}    # PAREDN's UZ7HO ports, VHF / UHF
    DIREWOLF_PORTS = {1: (8725, 8726), 2: (8735, 8736)}

    def _packet_role(self):
        """A gateway gets the packet ports its BPQ32 already has for UZ7HO, so
        only the PATH to soundmodem.exe comes out of bpq32.cfg. Radio 2's copy
        runs its own Direwolf on its own ports beside radio 1's."""
        n = getattr(self, "radio_number", 1) if getattr(self, "radio_number", 1) in (1, 2) else 1
        a, pk = getattr(self, "aprs", None), getattr(self, "packet", None)
        if a is not None and n == 2 and (int(a.cfg.get("udp_port", 0)), int(a.cfg.get("kiss_port", 0))) \
                == self.DIREWOLF_PORTS[1]:
            a.cfg["udp_port"], a.cfg["kiss_port"] = self.DIREWOLF_PORTS[2]
        if pk is not None and getattr(self, "station_role", None) == gateway_role.ROLE_GATEWAY:
            if pk.use_ports(*self.GATEWAY_PACKET_PORTS[n]):
                self.after(600, lambda: self._log(
                    f"Packet (gateway, radio {n}): KISS ports {pk.cfg['port_1200']} (1200) and "
                    f"{pk.cfg['port_2400']} (2400) -- BPQ32's UZ7HO ports. Switch packet on in the Packet "
                    f"window and take soundmodem.exe out of bpq32.cfg (its PATH)."))

    def _chat_transmit(self, payload: bytes, peer, attempt: int, on_sent) -> bool:
        if self._chat_remote_on:
            desc = self._chat_desc(payload)
            st = self.chat_client.station or "the station"

            def sent_remote():
                self.after(0, on_sent)
                self.after(0, lambda: self._log(f"CHAT TX  {desc}  [through {st}]"
                                                + (f"  (try {attempt})" if attempt > 1 else "")))
            return self.chat_client.transmit(payload, peer, attempt, sent_remote)
        if self.engine is None:
            return False
        # v0.9.75: the station's own operator and its remote operators see each
        # other's frames here; a frame for a remote operator isn't aired
        self._chat_local_deliver(payload, None)
        if self._chat_is_local(payload):
            self.after(0, on_sent)
            return True
        mod = self._chat_mode(peer, attempt)
        if len(payload) > chat.FRAME_CAP_NARROW and ofdm.base_mod(mod) not in (ofdm.MOD_QAM16_WIDE,
                                                                                ofdm.MOD_QAM64_WIDE):
            mod = ofdm.MOD_QAM16_WIDE_C      # a multi-piece frame needs a fast mode to decode
        desc = self._chat_desc(payload)
        n_data = self._chat_data_bytes(payload)
        if peer and n_data:
            self._last_tx_peer = peer          # the speed gauge shows the mode to this station

        def sent(_p, _m):
            self.after(0, on_sent)
            if n_data:
                self.after(0, lambda: self.tx_meter.add(n_data))
            self.after(0, lambda: self._log(f"CHAT TX  {desc}  [{self._mod_name(mod)}]"
                                            + (f"  (try {attempt})" if attempt > 1 else "")))
        self.engine.queue_transmit(payload, modulation=mod, on_sent=sent,
                                   on_error=lambda e: self._report_error("Chat TX error", e))
        return True

    @staticmethod
    def _chat_desc(payload: bytes) -> str:
        d = chat.unpack(payload)
        if d is None:
            return f"{len(payload)} bytes"
        to = "NET" if d["to"] == chat.NET else d["to"]
        t = d["type"]
        if t == chat.T_MSG:
            return f"message {d['frm']} -> {to}  ({len(d['text'])} chars)"
        if t == chat.T_ACK:
            return f"receipt {d['frm']} -> {to}  ({len(d['ids'])} received)"
        if t == chat.T_OFFER:
            return f"file {d['frm']} -> {to}  {d['name']} ({d['size']} bytes)"
        if t == chat.T_CHUNKS:
            idx = [x[2] + 1 for x in d["pieces"]]
            return f"file pieces {min(idx)}-{max(idx)} {d['frm']} -> {to}  ({len(idx)} in one frame)"
        return f"file piece {d['idx'] + 1} {d['frm']} -> {to}"

    def _on_chat_frame(self, frame):
        self._note_frame(frame)
        mod_name = self._mod_name(frame.modulation)
        me = chat.norm(self.call_var.get())
        pre = chat.unpack(frame.payload)
        srv = self.chat_server
        if srv is not None:
            srv.broadcast({"t": "rx", "p": chat_remote._b64(frame.payload),
                           "snr": link_adapt.link_snr_db(frame), "mode": mod_name})
        remote_calls = srv.calls() if srv is not None else set()
        if pre is not None and pre["frm"] != me and (pre["to"] in (me, chat.NET) or pre["to"] in remote_calls):
            # v0.9.39: how we hear them -- rides back on our receipts as a link report
            self.link_stats.on_frame(pre["frm"], frame.modulation, link_adapt.link_snr_db(frame),
                                     frame.fec_corrected, len(frame.payload),
                                     carrier_snr_db=link_adapt.carrier_snr_db(frame))
            self.rx_meter.add(self._chat_data_bytes(frame.payload))
        d = self.chat.on_frame(frame.payload, snr=link_adapt.link_snr_db(frame), mode=mod_name)
        if d is not None and d.get("frm") != me:
            self._note_carriers(frame)
        self._log(f"CHAT RX  {self._chat_desc(frame.payload)}  {self._signal_str(frame)}  [{mod_name}]")

    # ── SARA Chat over the network (v0.9.75) ─────────────────────────
    def _chat_heard(self, call, snr, mode, how):
        self.chat.on_heard(call, snr, mode, how)
        if self.chat_server is not None:
            self.chat_server.broadcast({"t": "heard", "call": call, "snr": snr, "mode": mode, "how": how})

    def _local_chat_calls(self) -> set:
        out = {chat.norm(self.call_var.get())}
        if self.chat_server is not None:
            out |= {chat.norm(c) for c in self.chat_server.calls()}
        return out

    def _chat_is_local(self, payload: bytes) -> bool:
        """A frame for someone on this station (its operator or a remote
        operator) needs no air time."""
        d = chat.unpack(payload)
        return d is not None and d["to"] != chat.NET and chat.norm(d["to"]) in self._local_chat_calls()

    def _chat_local_deliver(self, payload: bytes, from_conn):
        srv = self.chat_server
        if srv is not None:
            srv.broadcast({"t": "rx", "p": chat_remote._b64(payload), "snr": None, "mode": "this station"},
                          skip=from_conn)
        if from_conn is not None:
            self.chat.on_frame(payload, snr=None, mode="this station")

    def _start_chat_server(self):
        if not (getattr(self, "chat_serve_var", None) is not None and self.chat_serve_var.get()):
            return
        if self.chat_server is not None:
            return
        try:
            port = int(self.chat_port_var.get().strip() or chat_remote.DEFAULT_PORT)
        except ValueError:
            self._log("Remote chat: the port isn't a number -- not started.")
            return
        allow, err = bpq_bridge.parse_allowlist(self.kiss_allow_var.get())
        if err:
            self._log(f"Remote chat: {err} -- not started.")
            return
        srv = chat_remote.ChatServer(
            on_tx=lambda c, i, p, peer, att: self.after(0, lambda: self._remote_chat_tx(c, i, p, peer, att)),
            on_report=lambda peer, x: self.after(0, lambda: self._remote_chat_report(peer, x)),
            on_status=lambda m: self.after(0, lambda: self._log(m)),
            on_client=lambda c, joined: self.after(0, lambda: self._log(
                f"Remote chat: {c.call} {'connected from' if joined else 'left'} {c.addr[0]}")))
        srv.station = self.call_var.get().strip().upper()
        try:
            srv.start(port=port, allow=allow)
        except OSError as e:
            self._log(f"Remote chat: could not open port {port}: {e}")
            return
        self.chat_server = srv
        self._log(f"Remote chat ON (port {port}): operators connect with SARA FM > Setup > "
                  f"\"Chat through a remote SARA FM station\", host {', '.join(self._local_ipv4()) or 'this PC'}.")

    def _stop_chat_server(self):
        if self.chat_server is not None:
            self.chat_server.stop()
            self.chat_server = None

    def _remote_chat_tx(self, conn, mid, payload: bytes, peer, attempt: int):
        """GUI thread: a chat frame from a remote operator."""
        d = chat.unpack(payload)
        if d is None or self.chat_server is None:
            return
        self._chat_local_deliver(payload, conn)
        if self._chat_is_local(payload):
            conn.send({"t": "sent", "id": mid, "mode": "this station"})
            return
        if self.engine is None:
            return                                   # their engine resends later
        mod = self._chat_mode(peer, attempt)
        desc = self._chat_desc(payload)

        def sent(_p, _m):
            conn.send({"t": "sent", "id": mid, "mode": self._mod_name(mod)})
            self.after(0, lambda: self._log(f"CHAT TX  {desc}  [{self._mod_name(mod)}]  (for {conn.call}, "
                                            f"remote)" + (f"  (try {attempt})" if attempt > 1 else "")))
        self.engine.queue_transmit(payload, modulation=mod, on_sent=sent,
                                   on_error=lambda e: self._report_error("Chat TX error", e))

    def _remote_chat_report(self, peer: str, extra: bytes):
        rep = link_adapt.parse_report(extra)
        if rep is not None and self._auto() and peer:
            self.speed.on_report(peer, rep)

    def _apply_remote_chat(self):
        """Operator side: start or stop chatting through a remote station."""
        on = bool(self.chat_use_remote_var.get())
        self.chat_client.stop()
        self._chat_remote_on = False
        if on:
            host = self.chat_remote_host_var.get().strip()
            try:
                port = int(self.chat_remote_port_var.get().strip() or chat_remote.DEFAULT_PORT)
            except ValueError:
                port = 0
            if not host or not port:
                self._log("Remote chat: enter the station's address and port first.")
                self.chat_use_remote_var.set(False)
            else:
                self._chat_remote_on = True
                self.chat_client.start(host, port, call=self.call_var.get())
                self._log(f"Remote chat: connecting to {host}:{port} as {self.call_var.get().strip().upper()} ...")
        try:
            self._save_settings()
        except Exception:
            pass

    def _on_remote_chat_rx(self, payload: bytes, snr, mode: str):
        self.chat.on_frame(payload, snr=snr, mode=mode)
        self._log(f"CHAT RX  {self._chat_desc(payload)}  [{mode} via {self.chat_client.station or 'station'}]")

    def _on_remote_chat_status(self, msg: str):
        self._log(f"Remote chat: {msg}")
        try:
            if self.chat_win is not None:
                self.chat_win.status_var.set(f"Remote: {msg}")
        except Exception:
            pass

    def _on_chat_event(self, kind: str, data: dict):
        w = self.chat_win
        if w is not None:
            try:
                w.on_event(kind, data)
            except tk.TclError:
                pass
        e = data.get("entry") or {}
        if kind == "message" and e.get("dir") == "in":
            visible = w is not None and w.state() == "normal"
            if not visible:
                who = e.get("frm")
                where = " on the NET" if e.get("to") == chat.NET else ""
                self.status_var.set(f"New chat message from {who}{where} -- Chat menu or Chat button")
                try:
                    self.bell()
                except tk.TclError:
                    pass
        if kind in ("message", "status"):
            self._update_chat_button()

    def _update_chat_button(self):
        n = sum(self.chat.unread.values()) if hasattr(self, "chat") else 0
        try:
            self.chat_btn.configure(text=f"Chat ({n} new)" if n else "Chat")
        except (tk.TclError, AttributeError):
            pass
        # v0.9.96: the menu bar's Chat shows unread messages (the button is gone)
        mb, i = getattr(self, "_menubar", None), getattr(self, "_chat_menu_index", None)
        if mb is not None and i is not None:
            try:
                mb.entryconfigure(i, label=f"Chat ({n} new)" if n else "Chat")
            except tk.TclError:
                pass

    # ── SARA FM digipeater (v0.9.37) ─────────────────────────────────
    DIGI_DUPE_S = 3.0     # the same frame decoded twice in one burst; NOT longer:
                          # an AX.25 retry (after FRACK) must be repeated again

    def _maybe_digipeat(self, ax_frames: list):
        """GUI thread. Digipeater on: repeat every frame whose next
        digipeater is this station's callsign or alias, as one burst."""
        if not (getattr(self, "digi_var", None) is not None and self.digi_var.get()) or not self.engine:
            return
        my_call = link_adapt.norm_call(self.call_var.get())
        aliases = [a for a in self.digi_alias_var.get().replace(",", " ").split()]
        now = time.time()
        recent = getattr(self, "_digi_recent", {})
        self._digi_recent = {k: t for k, t in recent.items() if now - t < self.DIGI_DUPE_S}
        out = []
        for f in ax_frames:
            nf = link_adapt.digipeat(f, my_call, aliases)
            if nf is None or nf in self._digi_recent:
                continue
            self._digi_recent[nf] = now
            out.append(nf)
        if not out:
            return
        relayed = getattr(self, "_relayed", {})
        self._relayed = {k: t for k, t in relayed.items() if now - t < 120.0}
        for nf in out:
            self._relayed[nf] = now
        mod = self._bridge_modulation(bpq_bridge.pack_batch(out))
        self.digi_count = getattr(self, "digi_count", 0) + len(out)
        self._log(f"DIGI: repeating {len(out)} frame{'s' if len(out) > 1 else ''}  "
                  f"{link_adapt.path_str(out[0])}  [{self._mod_name(mod)}]")
        # v0.9.58: re-pack for OUR transmit mode (see bpq_bridge.pack_for_mode)
        for batch in bpq_bridge.pack_for_mode(out, mod):
            self.engine.queue_transmit(batch, modulation=mod, on_sent=self._bridge_on_sent,
                                       on_error=lambda e: self._report_error("DIGI TX error", e))

    def _on_digi_change(self):
        on = bool(self.digi_var.get())
        names = ", ".join(sorted(self._my_calls())) or "(set My callsign first)"
        self._log(f"Digipeater {'ON: repeating frames sent via ' + names if on else 'off'}.")
        self._save_settings()
        try:
            self._update_status_gauges()
        except Exception:
            pass

    def _is_relayed_tx(self, f: bytes) -> bool:
        """A frame we sent as a digipeater (SARA FM's or BPQ32's)."""
        return f in getattr(self, "_relayed", {}) or link_adapt.is_relayed(f)

    # ── pings while bridged (v0.7.3) ─────────────────────────────────
    BRIDGE_PING_IDLE_S = 20.0

    def _session_busy(self) -> bool:
        """True while a Winlink/BPQ32 session is moving data: a ping or pong
        transmitted then would cut into it (and every lost frame costs a
        whole FRACK). Same courtesy VARA FM shows."""
        return (self.mode_var.get() == "bpq"
                and time.time() - self._last_session_activity < self.BRIDGE_PING_IDLE_S)

    def _handle_bridge_pingpong(self, frame):
        try:
            msg = proto.PingPongMessage.unpack(frame.payload)
        except Exception:
            return
        if (msg.msg_type == proto.MSG_PING and App._ping_answer_as(self, msg)
                and self._session_busy()):
            self._log(f"RX PING  seq={msg.seq}  {msg.from_call} -> {msg.to_call}  "
                      f"{self._signal_str(frame)}  (Winlink session in progress -- not answering)")
            return
        self._handle_frame(frame)

    def _ping_allowed(self) -> bool:
        if self._session_busy():
            self._log("PING/Auto-Tune: a Winlink session is moving data -- try again when it's idle.")
            return False
        return True

    # ── polling loop (frame queue + level meter) ─────────────────────
    def _poll_engine(self):
        if self.engine:
            try:
                while True:
                    frame = self.engine.frame_queue.get_nowait()
                    self._frames_seen += 1
                    if self.mode_var.get() == "bpq":
                        self._handle_air_frame_for_bridge(frame)
                    else:
                        self._handle_frame(frame)
            except queue.Empty:
                pass
            level = None
            try:
                while True:
                    level = self.engine.level_queue.get_nowait()
            except queue.Empty:
                pass
            self._lite_n = getattr(self, "_lite_n", 0) + 1
            ui_now = not getattr(self, "_lite", False) or self._lite_n % self.LITE_POLL_EVERY == 0
            if level is not None and ui_now:
                self._update_meter(level)
            if ui_now:
                self._update_dcd()
            self._ptt_watchdog()
            self._audio_health()
            self._speed_tick += 1
            if self._speed_tick >= 10 and self.mode_var.get() == "bpq":
                self._speed_tick = 0
                self._update_speed_display()
            if self._speed_tick % 5 == 0:
                self._update_status_gauges()
        else:
            self._ptt_watchdog()                                # v0.9.193: stopped, still watched
            self._update_lamps()
            if getattr(self, "vara", None) is not None:         # v0.9.194
                self._poll_vara()
        if vara_mode.is_auto(App._modem_mode(self)) or getattr(self, "door", None) is not None:
            App._poll_door(self)                                # v0.9.199
        App._poll_gateway(self)                                 # v0.9.216
        App._drain_thread_log(self)
        try:                                                    # v0.9.193: a board followed to its
            for note in ptt_mod.take_ptt_notes():               # new USB name says so when it happens,
                self._log(note)                                 # not at the next PTT test
        except Exception:
            pass
        self._update_cpu()                                      # v0.9.44
        self._check_rx_recording()                              # v0.9.47
        if self.chat_server is not None:                        # v0.9.75
            self.chat_server.station = self.call_var.get().strip().upper()
            self.chat_server.set_can_send(self._radio_can_chat())
        try:
            self.chat.tick()                                    # v0.9.38
            self._chat_ticks = getattr(self, "_chat_ticks", 0) + 1
            if self._chat_ticks % 20 == 0 and self.chat_win is not None and self.chat_win.state() == "normal":
                self.chat_win.refresh_lists()
        except Exception as e:
            self._log(f"Chat error: {e}")
        # v0.9.192: the phone's terminal needs its clock. The Tk window ticks
        # its own session every 250 ms; this one has no window to do it, and
        # an unticked session never retries, never times out and never gives
        # up on a dead peer.
        t = getattr(self, "_web_term", None)
        if t is not None:
            t.tick()
        mb = getattr(self, "mailbox_srv", None)                 # v0.9.261
        if mb is not None:
            mb.mailbox.owner = self.call_var.get().strip().upper()
            mb.tick()
        self.after(100, self._poll_engine)

    # ── Save Logs (v0.8.8) ──────────────────────────────────────────
    @staticmethod
    def _system_summary() -> str:
        """v0.9.112: one build runs on Windows and on a Raspberry Pi, so the
        report has to say which it came from -- reading a station report with
        no idea of the machine behind it wastes the first question every
        time."""
        import platform as _pl
        try:
            if sys.platform.startswith("win"):
                where = f"Windows {_pl.release()}"
            elif sys.platform == "darwin":
                where = f"macOS {_pl.mac_ver()[0] or ''}".strip()
            else:
                where = _pl.system() or "Linux"
                try:                                   # a Pi names itself here
                    with open("/proc/device-tree/model", "rb") as fh:
                        model = fh.read().decode("utf-8", "replace").strip("\x00 \n")
                    if model:
                        where = model
                except OSError:
                    pass
            return f"{where} ({_pl.machine()}), Python {_pl.python_version()}"
        except Exception:
            return sys.platform

    def _station_info(self) -> str:
        def v(name):
            try:
                return getattr(self, name).get()
            except Exception:
                return "?"
        e = self.engine
        lines = [
            f"SARA FM station report -- {ofdm.VERSION}",
            f"System:       {App._system_summary()}",
            f"Saved:        {time.strftime('%Y-%m-%d %H:%M:%S')}  (UTC{time.strftime('%z')})",
            f"Callsign:     {v('call_var')}",
            f"Target:       {v('target_var')}",
            f"Mode:         {v('mode_var')}",
            f"Modem:        {App._vara_report_line(self)}",
            f"Modulation:   {v('modulation_var')}",
            f"DCD mode:     {v('dcd_mode_var')}",
            f"Audio buffer: {App._buffer_summary(self)}"
            + ("   No C modes: on" if getattr(self, 'no_coded_var', None) is not None and self.no_coded_var.get() else ""),
            f"CPU:          {App._cpu_summary(self) if hasattr(self, '_cpu_hist') else 'not measured yet'}",
            f"Receiver:     {getattr(self, '_frames_seen', 0)} frames decoded this run; candidates turned away: "
            + (", ".join(f"{k} {n}" for k, n in getattr(self, "_reject_counts", collections.Counter()).most_common())
               or "none")
            + (f"; strong but undecodable (overdriven sender?) {getattr(self, '_garbled_total', 0)}"
               if getattr(self, "_garbled_total", 0) else "")
            + (f"; sound-card clock correction {getattr(self, '_clock_ppm', 0.0):+.0f} ppm"
               if abs(getattr(self, "_clock_ppm", 0.0)) >= 300 else ""),
            f"Bit ordering: {App._scatter_summary(self)}",
            f"Gateway:      {'on (one set of levels for callers)' if App._is_gateway(self) else 'off'}"
            + f"   saved levels for: {', '.join(t[0] for t in getattr(self, 'targets', []) if len(t) > 2 and t[2]) or 'no stations yet'}",
            f"Auto level:   {App._level_summary(self)}",
            f"Digipeater:   {'on' if v('digi_var') in (True, 'True', 1, '1') else 'off'}"
            + (f"   alias: {v('digi_alias_var')}" if v('digi_alias_var') not in ('', None, '?') else ""),
            f"Input device:  {v('in_dev_var')}",
            f"Output device: {v('out_dev_var')}",
            f"PTT:          {v('ptt_var')}   RA-Board: {v('ra_board_var')}   GPIO: {v('gpio_pin_var')}",
            f"TX delay ms:  {v('tx_delay_var')}",
            f"RX gain dB:   {v('rx_gain_db_var')}",
            f"TX level %:   {v('tx_level_var')}",
            f"KISS port:    {v('kiss_port_var')}   network access: {v('remote_kiss_var')}",
            f"Audio running: {e is not None}   Bridge running: {self.bridge is not None}",
        ]
        try:                                                    # v0.9.259: APRS / packet's Direwolf
            a, pk = getattr(self, "aprs", None), getattr(self, "packet", None)
            if a is not None:
                lines.append(f"Direwolf:     {'running' if a.running() else 'not running'} ({a.status}), "
                             f"ports {a.cfg.get('udp_port')}/{a.cfg.get('kiss_port')}, "
                             f"radio {getattr(self, 'radio_number', 1)}, APRS {'on' if a.cfg.get('enabled') else 'off'}")
            if pk is not None:
                sn = pk.snapshot()
                lines.append("Packet:       " + ("off" if not sn["cfg"]["enabled"] else ", ".join(
                    f"{b} " + (f"port {x['port']} {'open' if x['open'] else 'closed'}"
                               f"{' -- ' + x['err'] if x['err'] else ''}, {x['clients']} program(s), "
                               f"{x['rx']} heard, {x['tx']} sent")
                    for b, x in sn["ports"].items() if b == "1200" or sn["cfg"]["use_2400"])))
        except Exception:
            pass
        if e is not None:
            try:
                db = tuning.dbfs
                lines.append(f"Noise floor:  {db(e.noise_floor_rms):.0f} dBFS" if e.noise_floor_rms else "Noise floor:  (not yet measured)")
                lines.append(f"DCD now:      {e.dcd_state()}")
            except Exception:
                pass
        # v0.9.163: the sound-card offset per station, averaged over the
        # session. This is the figure that decides whether transmissions can
        # be lengthened -- 250 bytes is a DURATION cap forced by clock drift
        # (see bpq_bridge.MAX_BATCH_BYTES), and the live correction cannot act
        # on one frame's +-100 ppm estimate. Fifty frames can.
        try:
            cl = self.clock_stats.report_lines()
            if cl:
                lines.append("Clock offset per station (measured only -- nothing is corrected below "
                             "500 ppm yet):")
                lines.extend(cl)
        except Exception:
            pass
        # v0.9.180: who the carrier-sense waits were actually for. Field
        # (DW1IRF, 2026-11-30): 52 hold-offs totalling 228 seconds, none of
        # them within 8 s of the station being worked -- four minutes of a
        # twelve-minute test lost to a third station, and the only way to
        # see it was to cross-reference two stations' logs by hand.
        try:
            run_s = None
            started = self.__dict__.get("_run_started_s")
            if started:
                run_s = time.monotonic() - started
            cs = self.channel_share.report_lines(
                session_s=run_s, peer_name=(self.target_var.get().strip().upper() or None))
            if cs:
                lines.append("Channel sharing -- who the waits before transmitting were for:")
                lines.extend(cs)
        except Exception:
            pass
        # v0.9.163: what the other end says it can decode. Without this, a
        # station stuck at 16QAM cannot tell whether the faster rungs are
        # even reachable or its own link is the limit.
        # v0.9.166: this section printed NOTHING in DW1IRF's 0.9.165 report
        # even though that run logged 20 carrier checks, and a bare `except:
        # pass` meant the report could not say whether there was no data or a
        # fault. A diagnostic that fails silently is worse than no diagnostic:
        # it cost a whole test run. It now always prints, and prints the
        # reason when it has nothing.
        lines.append("Receive band, whole run (bit errors per carrier):")
        # v0.9.171: the gain that would suit everyone who calls here.
        try:
            nf = getattr(self.engine, "noise_floor_rms", None) if self.engine else None
            nf_db = (20 * __import__("math").log10(nf)) if nf else None
            rec, cl_lines = self.caller_levels.advice(
                self._current_profile()["rx_gain_db"], nf_db)
            lines.append("Callers heard, and the RX gain that would suit them"
                         + (" (a gateway uses one gain for every caller):"
                            if self._is_gateway() else ":"))
            lines.extend(cl_lines)
        except Exception as ex:
            lines.append(f"Callers heard: (could not be worked out: {type(ex).__name__}: {ex})")
        try:
            bl = self._band_lines()
            if bl:
                lines.extend(bl)
            else:
                store = getattr(self, "_carrier_total", None)
                if store is None:
                    lines.append("  (not collected -- no accumulator on this run)")
                elif not store:
                    lines.append("  (no per-carrier data: no frames carried carrier "
                                 "statistics this run)")
                else:
                    lines.append("  (per-carrier data present but unreportable: "
                                 + "; ".join(f"mode {k}: n={v.get('n')}, "
                                             f"freqs={0 if v.get('freqs') is None else len(v.get('freqs'))}, "
                                             f"errs={type(v.get('errs')).__name__}"
                                             for k, v in list(store.items())[:4]) + ")")
        except Exception as ex:
            lines.append(f"  (could not be worked out: {type(ex).__name__}: {ex})")
        try:
            pl = self._peer_caps_lines()
            if pl:
                lines.append("Far stations' decoders:")
                lines.extend(pl)
        except Exception:
            pass
        lines.append(f"Python:       {sys.version.split()[0]}   frozen build: {bool(getattr(sys, 'frozen', False))}")
        lines.append(f"Platform:     {sys.platform}")
        return "\n".join(lines) + "\n"

    def _band_lines(self):
        """v0.9.165: how the receive band actually performed, over the run.

        The top of the audio band is where a de-emphasised tap dies, and it
        is also where the Wide modes live -- so this one block says whether
        the faster rungs are reachable at all. Reported as bit errors per
        carrier, because that is what the far end's rate control acts on.
        """
        import math
        out = []
        for mod, t in sorted(self._carrier_total.items()):
            if not t["n"]:
                continue
            freqs = t["freqs"]
            try:
                errs = list(t["errs"]); bits = list(t["bits"])
            except TypeError:
                continue
            # v0.9.167: `not freqs` on a numpy array raises "The truth value
            # of an array with more than one element is ambiguous" -- which is
            # exactly what DW1IRF's 0.9.166 report printed, because carrier
            # statistics arrive as numpy arrays and the tests built them from
            # Python lists. Length, not truthiness.
            if len(freqs) != len(errs) or len(freqs) == 0:
                continue
            pct = [100.0 * e / b if b else 0.0 for e, b in zip(errs, bits)]
            name = link_adapt.NAMES.get(mod, str(mod))
            out.append(f"  {name} -- {t['n']} frames")
            out.append("    " + "  ".join(f"{int(f)}:{p:.1f}%" for f, p in zip(freqs, pct)))
            # The tilt, in one sentence: bottom third against top third.
            k = max(1, len(pct) // 3)
            lo = sum(pct[:k]) / k
            hi = sum(pct[-k:]) / k
            worst = max(range(len(pct)), key=lambda i: pct[i])
            if hi > 1.0 and hi > lo * 3:
                # v0.9.169, field (DW1IRF, 2026-11-27). 0.9.165-0.9.168 called
                # this a de-emphasised audio tap and I repeated that to him as
                # hardware advice three times. His next report had both Wide
                # modes in it, over the SAME carriers:
                #
                #   QPSK Wide    (20 frames)  2062:4.5%  2531:4.1%
                #   16QAM Wide C (35 frames)  2062:0.1%  2531:0.1%
                #
                # 16QAM needs MORE signal than QPSK, so a band that is rolled
                # off would fail there first. It was spotless. The band was
                # never tilted: QPSK Wide is the mode the rate control drops
                # TO when a link is struggling, so that bucket holds only
                # bad-moment frames, and in a marginal frame the top carriers
                # go first because they are always the weakest.
                #
                # So this measures WHEN a mode is used as much as how the band
                # behaves, and it must not pass itself off as the latter. A
                # cleaner mode over the same carriers settles it, and nothing
                # built from a handful of frames gets to accuse the hardware.
                # v0.9.172, field (2026-11-28). 4I1JKA's own report settled
                # this, because it carried BOTH Wide modes on one evening:
                #
                #   16QAM Wide (151 frames)  2062:0.1%  2531:0.1%   clean
                #   QPSK Wide   (60 frames)  2062:2.1%  2531:1.8%   "tilted"
                #
                # One receiver, one night. So a tilt in QPSK Wide is about
                # WHEN that mode is used, not about anybody's audio -- it is
                # the rung the rate control falls back to when a link is
                # already struggling, and the top carriers always go first in
                # a marginal frame.
                #
                # DW1IRF's report fired the hardware verdict again anyway,
                # on 53 QPSK Wide frames, purely because that run happened to
                # contain no faster Wide mode to compare against. The same
                # station, the same radio, had been cleared a day earlier.
                # A diagnosis that flips with which modes a run happened to
                # use is not a diagnosis.
                #
                # So the accusation now has to come from the FASTEST Wide
                # mode the station actually received. A fallback rung alone
                # proves nothing either way, and says so.
                cleaner = self._cleaner_mode_over(freqs, hi, mod)
                faster = self._faster_wide_seen(mod)
                if cleaner:
                    out.append(f"    -> the top carriers look poor HERE, but {cleaner} "
                               f"runs the same carriers clean, and it needs a better "
                               f"signal than this mode does. So the band is fine: these "
                               f"are the frames from moments when the link was already "
                               f"struggling, which is when this mode gets used.")
                elif faster:
                    out.append(f"    -> the top carriers look poor HERE, but this is the "
                               f"rung the speed drops TO when a link is struggling, and "
                               f"{faster} ran these same carriers this session. These are "
                               f"the bad moments, not the band.")
                elif t["n"] < 150:
                    out.append(f"    -> the top of the band looks worse than the bottom "
                               f"({lo:.1f}% against {hi:.1f}%), worst at {int(freqs[worst])} "
                               f"Hz -- but this is only {t['n']} frames, and this mode is "
                               f"used when a link is already struggling. Not evidence "
                               f"about the band on its own.")
                elif self._is_fallback_rung(mod):
                    out.append(f"    -> the top of the band looks worse than the bottom "
                               f"({lo:.1f}% against {hi:.1f}%) over {t['n']} frames -- but "
                               f"this is the slowest Wide rung, the one a link falls back "
                               f"to, so its frames are the struggling moments whether or "
                               f"not the band is tilted. Nothing faster was received here "
                               f"to compare with. Ask the far station for its own report: "
                               f"if it hears YOU clean at the top, the difference is on "
                               f"this side.")
                else:
                    out.append(f"    -> the top of the band is far worse than the bottom "
                               f"({lo:.1f}% against {hi:.1f}%), worst at {int(freqs[worst])} Hz, "
                               f"over {t['n']} frames of the fastest Wide mode this station "
                               f"received, with nothing sharing these carriers doing better. "
                               f"That points at the receive audio path -- a tap after FM "
                               f"de-emphasis rolls off the top at about 6 dB an octave.")
            elif max(pct) < 0.5:
                out.append("    -> the whole band is clean; nothing here is holding the speed down.")
            else:
                out.append(f"    -> worst carrier {int(freqs[worst])} Hz at {max(pct):.1f}%.")
        return out

    def _wide_rank(self, mod):
        try:
            return list(link_adapt.LADDER).index(mod)
        except (ValueError, AttributeError):
            return -1

    def _faster_wide_seen(self, this_mod):
        """A faster rung over the same carriers that this run also used
        (v0.9.172). Its existence means this mode's frames are the fallback
        moments, whatever they look like."""
        here = self._wide_rank(this_mod)
        best = None
        for mod, t in self._carrier_total.items():
            if mod == this_mod or not t.get("n") or self._wide_rank(mod) <= here:
                continue
            # `t.get("freqs") or []` would raise here: carrier data is numpy,
            # and `or` on an array asks for its truth value. Same trap as
            # v0.9.167, two lines of new code later.
            f2 = t.get("freqs")
            if f2 is None or len(f2) != len(self._carrier_total[this_mod]["freqs"]):
                continue
            if best is None or t["n"] > best[1]:
                best = (link_adapt.NAMES.get(mod, str(mod)), t["n"])
        return best[0] if best else None

    def _is_fallback_rung(self, this_mod):
        """The slowest Wide rung -- the one a struggling link drops to.

        v0.9.172: its frames are the bad moments by definition, so it may
        never accuse the hardware however many of them there are. Only a
        tilt in a rung the rate control chose while things were GOING WELL
        says anything about the band.
        """
        try:
            wide = [m for m in link_adapt.LADDER if ofdm.is_wide(m)]
            return bool(wide) and this_mod == wide[0]
        except Exception:
            return True      # unsure: do not accuse

    def _cleaner_mode_over(self, freqs, hi_pct, this_mod):
        """Another mode using these same carriers, with a clean top, that
        needs at least as good a signal as this one (v0.9.169).

        If one exists, the carriers are provably fine and this mode's figures
        are telling us about the moments it gets used, not about the band.
        """
        try:
            order = list(link_adapt.LADDER)
            here = order.index(this_mod) if this_mod in order else -1
        except Exception:
            return None
        best = None
        for mod, t in self._carrier_total.items():
            if mod == this_mod or not t.get("n"):
                continue
            f2 = t.get("freqs")
            if f2 is None or len(f2) != len(freqs) or list(f2) != list(freqs):
                continue
            try:
                idx = order.index(mod)
            except ValueError:
                continue
            if here >= 0 and idx < here:
                continue              # an easier mode proves nothing
            errs, bits = list(t["errs"]), list(t["bits"])
            pct = [100.0 * e / b if b else 0.0 for e, b in zip(errs, bits)]
            k = max(1, len(pct) // 3)
            if sum(pct[-k:]) / k < max(0.5, hi_pct / 4.0):
                name = link_adapt.NAMES.get(mod, str(mod))
                if best is None or t["n"] > best[1]:
                    best = (name, t["n"])
        return best[0] if best else None

    def _peer_caps_lines(self):
        """v0.9.163: what each station we have sent to says it can decode.

        Field (DW1IRF, 2026-11-25): "I am not sure how VARA FM can use a
        higher speed even though using the same setup we have now." Part of
        answering that is knowing whether the faster rungs are reachable at
        all -- the ladder skips any mode the far end has not announced, so a
        station that never advertises 64QAM pins us at 16QAM however good the
        link is, and nothing in the report used to say so.
        """
        out = []
        try:
            peers = dict(self.speed.peers)
        except Exception:
            return out
        for call, p in sorted(peers.items()):
            caps = getattr(p, "caps", 0) or 0
            have = []
            if caps & link_adapt.CAP_QAM16:
                have.append("16QAM")
            if caps & link_adapt.CAP_QAM64:
                have.append("64QAM")
            if caps & link_adapt.CAP_CODED:
                have.append("coded")
            mode = link_adapt.NAMES.get(link_adapt.LADDER[p.idx], "?") \
                if 0 <= getattr(p, "idx", -1) < len(link_adapt.LADDER) else "?"
            if not caps:
                note = "has not said -- no report from them yet, so only the " \
                       "modes every station decodes are offered"
            else:
                note = "decodes " + ", ".join(have)
                top = ("64QAM Wide" if caps & link_adapt.CAP_QAM64 and caps & link_adapt.CAP_CODED
                       else "16QAM Wide" if caps & link_adapt.CAP_QAM16 else "QPSK Wide")
                note += f"; fastest rung this allows: {top}"
            out.append(f"  {call:<12s} now {mode}, {note}")
        return out

    def _save_logs(self):
        out_dir = log_bundle.desktop_dir() or app_dir()
        files = [LOG_CSV, self._settings_path(),
                 os.path.join(app_dir(), "sara_pp_crash.log"),
                 os.path.join(app_dir(), "selftest_result.txt")]
        try:
            path = log_bundle.make_bundle(self.call_var.get(), self._station_info(),
                                          self.log_box.get("1.0", "end"), files,
                                          self.session_log.recent_files(), out_dir)
        except Exception as ex:
            messagebox.showerror("Save Logs", f"Could not save the logs: {ex}")
            return
        self._log(f"Logs saved: {path}")
        try:
            if sys.platform.startswith("win"):
                import subprocess
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except Exception:
            pass
        messagebox.showinfo("Save Logs",
                            f"Saved:\n{path}\n\nAttach this one file to your email or message "
                            f"to the sysop. It contains this station's log and settings.")

    def _buffer_summary(self) -> str:
        """v0.9.107: the setting AND what the sound card really got -- off
        Windows the period is capped (see audio_io.MAX_PERIOD_FRAMES_UNIX),
        so a report saying "large (Slow PC)" was telling the reader
        something that wasn't happening."""
        asked = getattr(self, "slow_pc_var", None) is not None and self.slow_pc_var.get()
        got = getattr(getattr(self, "engine", None), "rx_buffer_frames", None)
        name = "large (Slow PC)" if asked else "normal"
        if not isinstance(got, int):
            return name
        return f"{name}, in use {got} samples ({got / 48:.0f} ms)"

    def write_report(self, out_dir: str | None = None) -> str:
        """v0.9.106: write the station report and return its path. No dialogs,
        so the web page (a Raspberry Pi has no Desktop and no one at the
        screen) can ask for one too."""
        out_dir = out_dir or log_bundle.desktop_dir() or app_dir()
        logs = [p for p in getattr(self.session_log, "_opened", []) if os.path.isfile(p)]
        path = log_bundle.make_report(self.call_var.get(), self._station_info(), logs, out_dir)
        self._log(f"Report saved: {path} ({os.path.getsize(path) / 1024:.0f} kB)")
        return path

    def _save_report(self):
        """v0.9.21: this run's log as one small text file on the Desktop."""
        try:
            path = self.write_report()
        except Exception as ex:
            messagebox.showerror("Save Report", f"Could not save the report: {ex}")
            return
        kb = os.path.getsize(path) / 1024
        try:
            if sys.platform.startswith("win"):
                import subprocess
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except Exception:
            pass
        messagebox.showinfo("Save Report",
                            f"Saved ({kb:.0f} kB):\n{path}\n\nThis run's log as one text file, "
                            f"without the quiet-channel lines. Send this file for test reports; "
                            f"use Save Logs for a full set when something goes wrong.")

    # ── v0.9.19: Auto's memory of each station, kept across restarts ──
    _SPEED_FILE = "sara_pp_speed.json"

    def _save_speed_memory(self):
        try:
            path = os.path.join(app_dir(), self._SPEED_FILE)
            tmp = path + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(self.speed.export_state(), fh)
            os.replace(tmp, path)
        except Exception:
            pass

    def _load_speed_memory(self):
        try:
            with open(os.path.join(app_dir(), self._SPEED_FILE)) as fh:
                self.speed.import_state(json.load(fh))
        except Exception:
            pass

    def destroy(self):
        try:
            self.chat.save()
        except Exception:
            pass
        try:                                                    # v0.9.255
            self.packet.stop()
        except Exception:
            pass
        try:                                                    # v0.9.248
            self.aprs.stop()
        except Exception:
            pass
        self._save_speed_memory()
        self._save_settings()
        try:
            self.session_log.close()
        except Exception:
            pass
        if self.bridge:
            self.bridge.stop()
        if getattr(self, "vara", None) is not None:             # v0.9.194
            try:
                self._stop_vara(quiet=True)
            except Exception:
                pass
        try:                                                    # v0.9.243
            k = getattr(self, "_own_vrf", None)
            if k is not None:
                k.stop()
        except Exception:
            pass
        stuck = [c for c, _ in (getattr(self, "_stuck_ptts", None) or [])]
        if self.engine:
            stuck.append(getattr(self.engine, "ptt", None))
            self.engine.stop()
        # v0.9.193: one last try for any release that had failed -- nothing
        # is left to retry it once the program has gone.
        for c in stuck:
            if c is not None and getattr(c, "release_failed", False):
                try:
                    if not c.ensure_released():
                        print("WARNING: SARA FM is closing with a PTT release that failed -- "
                              "the radio may still be transmitting. Unplug the RA-Board.")
                except Exception:
                    pass
        super().destroy()


def selftest() -> bool:
    """`SARA-FM.exe --selftest` (or `python sara_pingpong.py --selftest`):
    verify an install WITHOUT a radio -- every bundled library loads, sound
    devices are visible, and a full encode -> decode loopback works in both
    modulations, including an FEC repair of deliberately damaged audio.
    Prints a report, saves it to selftest_result.txt next to the program,
    and returns True on success."""
    import numpy as np
    lines, ok = [f"SARA FM self-test  ({ofdm.VERSION})"], True

    def step(name, fn):
        nonlocal ok
        try:
            detail = fn()
            lines.append(f"  [PASS] {name}" + (f" -- {detail}" if detail else ""))
        except Exception as e:
            ok = False
            lines.append(f"  [FAIL] {name} -- {type(e).__name__}: {e}")

    def libs():
        import scipy, pyaudio, serial  # noqa: F401
        return f"numpy {np.__version__}, scipy {scipy.__version__}"

    def cm108_lib():
        import hid
        return f"{len(hid.enumerate())} HID device(s) visible"

    def sound():
        import pyaudio
        pa = pyaudio.PyAudio()
        try:
            n = pa.get_device_count()
            ins = sum(1 for i in range(n) if pa.get_device_info_by_index(i)["maxInputChannels"] > 0)
            outs = sum(1 for i in range(n) if pa.get_device_info_by_index(i)["maxOutputChannels"] > 0)
        finally:
            pa.terminate()
        if ins == 0 or outs == 0:
            raise RuntimeError(f"{ins} input / {outs} output device(s) -- "
                               "is the USB audio interface plugged in?")
        return f"{ins} input / {outs} output device(s)"

    def loopback():
        payload = bytes(range(200))
        for mod in (ofdm.MOD_BPSK, ofdm.MOD_QPSK, ofdm.MOD_QPSK_WIDE, ofdm.MOD_QAM16_WIDE, ofdm.MOD_QAM64_WIDE,
                    ofdm.MOD_QAM16_WIDE_C, ofdm.MOD_QAM64_WIDE_C):
            rx = ofdm.OFDMReceiver()
            rx.push(ofdm.frame_encode(payload, modulation=mod))
            f = rx.poll()
            if f is None or f.payload != payload:
                raise RuntimeError(f"clean loopback failed ({App._mod_name(mod)})")
        burst = ofdm.frame_encode(payload, modulation=ofdm.MOD_QPSK).copy()
        k = (ofdm.PREAMBLE_REPS + 1 + 10) * ofdm.N_SYM
        burst[k:k + ofdm.N_SYM] = np.random.RandomState(1).normal(0, 1.0, ofdm.N_SYM)
        rx = ofdm.OFDMReceiver()
        rx.push(burst)
        f = rx.poll()
        if f is None or f.payload != payload or f.fec_corrected == 0:
            raise RuntimeError("FEC failed to repair a damaged symbol")
        return f"BPSK + QPSK + QPSK Wide + 16QAM Wide clean, FEC repaired {f.fec_corrected} bytes"

    step("core libraries load", libs)
    step("CM108 PTT library (hidapi)", cm108_lib)
    step("sound devices", sound)
    step("modem loopback + FEC", loopback)
    lines.append("RESULT: " + ("ALL PASSED" if ok else "FAILED -- see above"))
    report = "\n".join(lines)
    print(report)
    try:
        with open(os.path.join(app_dir(), "selftest_result.txt"), "w") as fh:
            fh.write(report + "\n")
    except OSError:
        pass
    return ok


def _arg_value(name: str, default=None):
    """'--web' -> default, '--web=8081' / '--web 8081' -> '8081', absent -> None."""
    for i, a in enumerate(sys.argv):
        if a == name:
            nxt = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
            return nxt if nxt and not nxt.startswith("--") else default
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


# v0.9.89: one copy per folder. Winlink Express can launch SARA FM itself
# ("Packet sound modem" + "Automatically launch") every time a Packet session
# opens; a second copy would fight the first for the sound card and KISS port.
# The first copy holds a small localhost port (worked out from its folder, so
# a gateway folder and a client folder on one PC each get their own); a second
# copy from the same folder asks it to come to the front, and closes.
def _instance_port(folder: str | None = None) -> int:
    import zlib
    key = os.path.normcase(os.path.abspath(folder or app_dir())).encode("utf-8", "replace")
    return 49152 + zlib.crc32(key) % 10000


def single_instance(on_show, folder: str | None = None):
    """Returns the held socket for the first copy (keep it open), or None when
    a copy from this folder is already running (it has been asked to show)."""
    import socket
    port = _instance_port(folder)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        srv.bind(("127.0.0.1", port))
        srv.listen(2)
    except OSError:
        srv.close()
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as c:
                c.sendall(b"show\n")
        except OSError:
            pass
        return None

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            try:
                conn.settimeout(2)
                if conn.recv(16).startswith(b"show"):
                    on_show()
            except OSError:
                pass
            finally:
                conn.close()
    threading.Thread(target=serve, daemon=True, name="single-instance").start()
    return srv


def main():
    if "--selftest" in sys.argv:
        sys.exit(0 if selftest() else 1)
    _app_ref = []

    def _show_existing():
        if _app_ref:
            a = _app_ref[0]
            def up():
                try:
                    if "--headless" not in sys.argv:
                        a.deiconify()
                    a.lift()
                    a.focus_force()
                    a._log("SARA FM was opened again (e.g. by Winlink Express) -- this copy "
                           "is already running.")
                except Exception:
                    pass
            a.after(0, up)
    _lock = single_instance(_show_existing)
    if _lock is None:
        print("SARA FM is already running from this folder -- brought it to the front.")
        sys.exit(0)
    # v0.9.81: Raspberry Pi / headless. --headless runs with no screen (on a
    # virtual display) and implies --web; --web[=PORT] serves the phone page
    # (port 8090 by default since 0.9.82); --autostart presses Start once the
    # settings are loaded; --mail-port[=3000] adds a Mail button that opens
    # PAREDN Webmail on the same computer.
    headless = "--headless" in sys.argv
    if headless and sys.platform.startswith("linux") and not os.environ.get("DISPLAY") \
            and not os.environ.get("SARA_FM_XVFB"):
        import shutil
        if shutil.which("xvfb-run"):
            os.environ["SARA_FM_XVFB"] = "1"
            os.execvp("xvfb-run", ["xvfb-run", "-a", sys.executable] + sys.argv)
        print("--headless needs a display or xvfb-run (sudo apt install xvfb)")
        sys.exit(1)
    web_port = _arg_value("--web", str(web_ui.DEFAULT_PORT))
    if headless and web_port is None:
        web_port = str(web_ui.DEFAULT_PORT)
    minimize_own_console()                               # v0.9.202
    try:
        app = App()
        _app_ref.append(app)
        if web_port is not None:
            try:
                mail_port = _arg_value("--mail-port", "3000")      # v0.9.82: PAREDN Webmail
                app.web = web_ui.WebUI(app, port=int(web_port),
                                       allow=app.kiss_allow_var.get().strip() or "private",
                                       headless=headless,
                                       mail_port=int(mail_port) if mail_port and mail_port.isdigit() else None)
                app.web.start()
            except Exception as e:
                app._log(f"Web page could not start on port {web_port}: {e}")
        if headless:
            app.withdraw()
        # v0.9.89: starts by itself, like VARA FM (--autostart is no longer
        # needed; --no-autostart leaves it stopped, for testing)
        if "--no-autostart" not in sys.argv:
            app._autorun = True
            app.after(200, app._sweep_orphans)          # v0.9.199: an old VerityRF left running
            app.after(500, app._auto_start)
            app.after(20000, app._check_update)        # v0.9.96: quietly, once per start      # quick: Winlink Express connects right after launching it
        if "--setup-gateway" in sys.argv:              # v0.9.216: the installer's last page, for a gateway
            app.after(1500, app._verityrf_setup)
        if sys.platform.startswith("linux"):           # v0.9.246: the RA-Board's levels
            app.after(3000, lambda: App._mixer_tick(app, True))
        app.mainloop()
        # v0.9.245: Restart SARA FM from the Pi's web page -- systemd
        # (Restart=on-failure) starts it again on this exit code.
        code = int(getattr(app, "_exit_code", 0) or 0)
        if code:
            sys.exit(code)
    except Exception:
        # If it fails to start on a remote gateway, leave the error where a
        # volunteer can find it and send it in.
        import traceback
        path = os.path.join(app_dir(), "sara_pp_crash.log")
        try:
            with open(path, "a") as fh:
                fh.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}  {ofdm.VERSION}\n")
                traceback.print_exc(file=fh)
        except OSError:
            pass
        traceback.print_exc()
        print(f"\nSARA-PP failed to start. Details saved to: {path}")
        raise


if __name__ == "__main__":
    main()
