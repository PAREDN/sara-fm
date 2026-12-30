# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""
web_ui.py -- SARA FM on a phone browser (v0.9.81).

For a Raspberry Pi in a go-kit with no screen: SARA FM runs as usual (its
window on a virtual display), and this serves a small web page on the local
network -- the Pi's own Wi-Fi hotspot, a LAN, Tailscale -- with the meters,
lamps, Start / Ping / Tune, the target station, audio levels, the log and
SARA Chat. It works the same on a Windows gateway (``--web``).

Threads: the web server runs on its own threads and NEVER touches Tk. The Tk
main loop takes a snapshot every 0.5 s (``_tick``) and runs the actions the
page asked for from a queue, so every Tk call stays on the main thread (the
0.9.77 rule).

Access follows the KISS port's address rule: by default "private" -- this
computer, Tailscale, AREDN and LAN ranges. Like KISS, there is no password:
anyone allowed in can key the transmitter.
"""
import json
import os
import queue
import socket
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_PORT = 8090      # v0.9.82: 8080 is BPQ32 / LinBPQ's own web port
LOG_KEEP = 600
CHAT_KEEP = 60

# settings the page may change: key -> (app attribute, kind)
SETTINGS = {
    "callsign": ("call_var", "str"),
    "modulation": ("modulation_var", "choice"),
    "rx_gain_db": ("rx_gain_db_var", "int"),
    "tx_level_pct": ("tx_level_var", "int"),
    "tx_delay_ms": ("tx_delay_var", "int"),
    "input_device": ("in_dev_var", "choice"),
    "output_device": ("out_dev_var", "choice"),
    "ptt": ("ptt_var", "choice"),
    "ra_board": ("ra_board_var", "choice"),
    "serial_port": ("serial_port_var", "str"),
    "pi_gpio_pin": ("pi_gpio_var", "int"),
    "civ_address": ("civ_addr_var", "str"),           # v0.9.190
    "civ_baud": ("civ_baud_var", "int"),
    "hamlib_host": ("hamlib_host_var", "str"),      # v0.9.189
    "hamlib_port": ("hamlib_port_var", "int"),
    "dcd_mode": ("dcd_mode_var", "choice"),
    "gateway": ("gateway_var", "bool"),
    "digipeater": ("digi_var", "bool"),
    "digi_alias": ("digi_alias_var", "str"),
    "slow_pc_buffer": ("slow_pc_var", "bool"),
    "no_coded_modes": ("no_coded_var", "bool"),
    # v0.9.107: a headless station has no KISS client of its own until
    # LinBPQ is installed, so these three decide whether it can be used at
    # all from another machine. The desktop window has always had them.
    "kiss_port": ("kiss_port_var", "int"),
    "remote_kiss": ("remote_kiss_var", "bool"),
    "kiss_allow": ("kiss_allow_var", "str"),
    # v0.9.194: VARA FM through VerityRF, as a second mode
    "modem_mode": ("modem_mode_var", "choice"),
    "verityrf_path": ("verityrf_path_var", "str"),
    "vara_port": ("vara_port_var", "int"),               # v0.9.195
    "vara_use_sara": ("vara_use_sara_var", "bool"),
    "vara_remote": ("vara_remote_var", "bool"),
    "vara_drive": ("vara_drive_var", "int"),             # v0.9.224: the Pi's VARA drive level
    "vara_on_call": ("vara_on_call_var", "bool"),        # v0.9.225
}


def _modem_modes() -> list:
    try:
        import vara_mode
        return list(vara_mode.MODES)
    except Exception:
        return ["SARA"]


def _running(a) -> bool:
    """v0.9.194: SARA FM's own modem, or VerityRF in VARA mode."""
    fn = getattr(a, "_running", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            pass
    return getattr(a, "engine", None) is not None


def _meter(g):
    """(value, caption) of a gauges.AnalogMeter, or (None, '')."""
    if g is None:
        return None, ""
    try:
        v = getattr(g, "_target_db", None)
        cap = g.itemcget(g._readout, "text")
        return (None if v is None else round(float(v), 1)), cap
    except Exception:
        return None, ""


def _rec_left(app):
    """Seconds still being recorded, or 0."""
    e = getattr(app, "engine", None)
    try:
        return round(float(e.recording_left_s()), 1) if e is not None else 0.0
    except Exception:
        return 0.0


def _rx_peak(app):
    """Loudest level of the last few seconds, or None.

    v0.9.126: the page polls every 350 ms at best and sees only the instant
    it asked about. A received burst is shorter than that gap often enough
    that the browser's RX meter looked dead on a real signal while a steady
    open-squelch hiss moved it every time. The app keeps the recent levels;
    this hands the loudest of them over, so a slow reader still sees the
    signal. The live value is reported beside it, unchanged.
    """
    recent = getattr(app, "_rx_recent", None)
    if not recent:
        return None
    try:
        return round(max(db for _t, db in list(recent)), 1)
    except (TypeError, ValueError):
        return None


def _lamp(l):
    try:
        on = getattr(l, "_on", None)
        return bool(on) and on != getattr(l, "OFF", None)
    except Exception:
        return False


# v0.9.245 (DW1IRF): "Can we add a reboot or restart button on the sara fm pi
# so we don't have to go to the pi cmd prompt to do it".
#
# Restart SARA FM needs no privileges: under systemd (sara-fm.service,
# Restart=on-failure) the program closes cleanly and exits with
# EXIT_RESTART, and systemd starts it again 5 s later. Not under systemd
# (started by hand) there is nothing to bring it back, so the page restarts
# the sound card, PTT and KISS port in place instead.
#
# Reboot the Pi goes through the same narrow sudo rule as the webmail's
# Restart button: one script (paredn-powerdown), fixed arguments, `sudo -n`
# so a missing rule fails at once instead of waiting at a password prompt.
EXIT_RESTART = 75


def drive_ok(val) -> bool:
    """v0.9.245 (DW3IRF saved "10" for -10): VerityRF's drive is -30..0 dB."""
    try:
        return -30 <= float(val) <= 0
    except (TypeError, ValueError):
        return False


def mixer_view(app) -> dict:
    """v0.9.246: the RA-Board's levels for the page: a warning with buttons
    when they are not this station's own (pi_mixer.py)."""
    res = getattr(app, "_mixer_state", None) or {}
    st = res.get("state")
    if st not in ("changed", "unkept"):
        return {}
    return {"state": st, "text": res.get("text", ""), "put_back": st == "changed"}


def aprs_view(app):
    """v0.9.248: the APRS tab's state, or None where SARA FM has no APRS."""
    a = getattr(app, "aprs", None)
    if a is None:
        return None
    try:
        return a.snapshot()
    except Exception:
        return None


def packet_view(app):
    """v0.9.255: the Packet tab's state, or None where SARA FM has no packet."""
    p = getattr(app, "packet", None)
    if p is None:
        return None
    try:
        return p.snapshot()
    except Exception:
        return None


def pi_warnings(app, platform=None) -> list:
    """v0.9.245: the settings that silently break VARA on a Pi, shown on the
    page for as long as they stay that way (DW3IRF lost VARA to each one)."""
    import sys as _sys
    if not str(platform or _sys.platform).startswith("linux"):
        return []
    def get(name, default):
        v = getattr(app, name, None)
        try:
            return v.get() if v is not None else default
        except Exception:
            return default
    out = []
    ss = getattr(app, "_radio_silent", None)        # v0.9.247
    if isinstance(ss, dict) and time.time() - ss.get("t", 0) < 600:
        out.append(f"No sound from the radio while waiting for {ss.get('target', 'the other station')}'s replies "
                   "-- not even a squelch burst. If you can hear them answer on another radio, check this "
                   "radio's volume knob, the RX audio cable at both ends, and the interface's RX pot.")
    mode = str(get("modem_mode_var", ""))
    if mode.startswith("SARA") and "Auto" not in mode:
        return out
    if not get("vara_use_sara_var", True):
        out.append("\"Use SARA FM's sound card and PTT for VerityRF\" is off: on this Pi VerityRF then has no "
                   "sound card, and VARA Ping and VARA sessions cannot transmit. Tick it in Setup and save.")
    if mode.startswith("Auto") and not get("vara_on_call_var", True):
        out.append("\"Start VerityRF only when LinBPQ makes a VARA call\" is off: VerityRF then holds the "
                   "RA-Board whenever LinBPQ is connected, and SARA FM cannot key the radio. Tick it in Setup "
                   "and save.")
    if not drive_ok(get("vara_drive_var", "-18")):
        out.append(f"VARA drive level is {get('vara_drive_var', '')!s}: it must be -30 to 0 dB (e.g. -18), or "
                   "VerityRF is not started. Fix it in Setup and save.")
    return out
POWERDOWN = "/usr/local/sbin/paredn-powerdown"


def under_systemd() -> bool:
    return bool(os.environ.get("INVOCATION_ID"))


class PowerCheck:
    """Can this station reboot from the page? Asks sudo itself (sudo -n -l),
    off the web thread, and does not cache a NO for long: the rule may be
    installed while SARA FM is running."""
    RETRY_S = 60

    def __init__(self, run=None, clock=time.time):
        self._run = run or self._sudo_list
        self._clock = clock
        self._ok = None
        self._at = 0.0
        self._busy = False
        self._lock = threading.Lock()

    @staticmethod
    def _sudo_list() -> bool:
        import subprocess
        if not os.path.exists(POWERDOWN):
            return False
        try:
            r = subprocess.run(["sudo", "-n", "-l", POWERDOWN, "reboot"], capture_output=True, timeout=4)
            return r.returncode == 0
        except Exception:
            return False

    def allowed(self) -> bool:
        with self._lock:
            stale = self._ok is None or (not self._ok and self._clock() - self._at > self.RETRY_S)
            if stale and not self._busy:
                self._busy = True
                threading.Thread(target=self._check, daemon=True, name="power-check").start()
            return bool(self._ok)

    def _check(self):
        ok = bool(self._run())
        with self._lock:
            self._ok, self._at, self._busy = ok, self._clock(), False


def reboot_pi(popen=None) -> str:
    """Start the clean reboot, detached. Returns '' or why it could not start."""
    import subprocess
    popen = popen or subprocess.Popen
    try:
        popen(["sudo", "-n", POWERDOWN, "reboot"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, start_new_session=True)
        return ""
    except Exception as e:
        return str(e)


class WebUI:
    def __init__(self, app, port: int = DEFAULT_PORT, allow: str = "private", headless: bool = False,
                 mail_port: int | None = None):
        self.app = app
        self.mail_port = mail_port      # v0.9.82: PAREDN Webmail on this computer (Mail button)
        self.port = int(port)
        self.headless = headless
        import bpq_bridge
        self._nets, err = bpq_bridge.parse_allowlist(allow or "private")
        if err:
            self._nets, _ = bpq_bridge.parse_allowlist("private")
        self._ip_allowed = bpq_bridge.ip_allowed
        self._lock = threading.Lock()
        self._state = {}
        self._logs = deque(maxlen=LOG_KEEP)
        self._log_seq = 0
        self._notices = deque(maxlen=20)
        self._actions = queue.Queue()
        self._server = None
        self.url = ""
        self._power = PowerCheck() if __import__("sys").platform.startswith("linux") else None

    # ── wiring into the app (main thread) ────────────────────────────
    def start(self):
        orig = self.app._log

        def log_and_keep(msg, _orig=orig):
            _orig(msg)
            self._keep_log(str(msg))

        self.app._log = log_and_keep
        if self.headless:
            self._patch_dialogs()
        handler = self._handler_class()
        self._server = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, name="web-ui", daemon=True).start()
        ips = []
        try:
            ips = list(self.app._local_ipv4())
        except Exception:
            pass
        shown = [ip for ip in ips if not ip.startswith("127.")] or ["this-computer"]
        self.url = f"http://{shown[0]}:{self.port}/"
        self.app._log(f"Web page on: " + ", ".join(f"http://{ip}:{self.port}/" for ip in shown)
                      + "  (phone or PC on the same network; no password -- anyone allowed "
                        "in can transmit)")
        self._tick()

    def stop(self):
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None

    def _keep_log(self, msg: str):
        now = time.time()
        stamp = time.strftime('%H:%M:%S', time.localtime(now))
        with self._lock:
            self._log_seq += 1
            self._logs.append((self._log_seq, stamp, msg))

    def _patch_dialogs(self):
        """With no one at the screen, a dialog box would wait forever and
        stop the program: show it on the page and in the log instead."""
        def note(kind):
            def f(title="", message="", **kw):
                text = f"{title}: {message}" if title else str(message)
                with self._lock:
                    self._notices.append({"t": time.time(), "kind": kind, "text": text})
                try:
                    self.app._log(f"[{kind}] {text}")
                except Exception:
                    pass
                return "ok"
            return f

        import tkinter.messagebox as mb
        for name, kind in (("showinfo", "info"), ("showwarning", "warning"), ("showerror", "error")):
            setattr(mb, name, note(kind))
        mb.askyesno = lambda *a, **k: False
        mb.askokcancel = lambda *a, **k: False
        mb.askyesnocancel = lambda *a, **k: None

    def _tick(self):
        try:
            while True:
                try:
                    fn = self._actions.get_nowait()
                except queue.Empty:
                    break
                try:
                    fn()
                except Exception as e:
                    self.app._log(f"Web page action failed: {e}")
            snap = self.snapshot()
            with self._lock:
                self._state = snap
        except Exception as e:                       # never let the page stop the program
            try:
                self.app._log(f"Web page update failed: {e}")
            except Exception:
                pass
        try:
            self.app.after(500, self._tick)
        except Exception:
            pass

    # ── what the page shows (main thread) ────────────────────────────
    def _var(self, name, default=""):
        v = getattr(self.app, name, None)
        try:
            return v.get() if v is not None else default
        except Exception:
            return default

    def _values(self, combo_name):
        c = getattr(self.app, combo_name, None)
        try:
            return list(c["values"]) if c is not None else []
        except Exception:
            return []

    def snapshot(self) -> dict:
        a = self.app
        rx_v, rx_cap = _meter(getattr(a, "gauge", None))
        sn_v, sn_cap = _meter(getattr(a, "snr_gauge", None))
        sp_v, sp_cap = _meter(getattr(a, "speed_gauge", None))
        dcd_color = ""
        try:
            dcd_color = a.dcd_lamp.itemcget(a._dcd_dot, "fill")
        except Exception:
            pass
        import ofdm_core
        import tuning
        settings = {}
        for key, (attr, kind) in SETTINGS.items():
            if getattr(a, attr, None) is not None:
                settings[key] = self._var(attr)
        dcd_labels = getattr(a, "DCD_LABELS", {})
        try:
            import audio_io
            dcd_opts = [dcd_labels[m] for m in audio_io.DCD_MODES if m in dcd_labels]
        except Exception:
            dcd_opts = list(dcd_labels.values())
        targets = []
        for t in getattr(a, "targets", []) or []:
            try:
                targets.append({"call": t[0], "loc": t[1], "levels": t[2]})
            except Exception:
                pass
        with self._lock:
            notices = list(self._notices)
        return {
            "version": ofdm_core.VERSION,
            "call": self._var("call_var"),
            "running": _running(a),
            "modem": self._var("modem_mode_var") or "SARA",          # v0.9.194
            "vara_result": getattr(self.app, "_vara_last_result", "") or "",   # v0.9.224
            "status": self._var("status_var"),
            "mode_line": self._var("sb_mode_var"),
            "dcd_text": self._var("dcd_text_var"),
            "tune": self._var("tune_status_var"),
            "tune_short": self._var("sb_tune_var"),
            "snr_big": self._var("snr_big_var"),
            "lamps": {"tx": self._lamp_since("tx", _lamp(getattr(a, "tx_lamp", None))),
                      "rx": self._lamp_since("rx", _lamp(getattr(a, "rx_lamp", None))),
                      "tcp": _lamp(getattr(a, "tcp_lamp", None)),
                      "dcd": dcd_color},
            "meters": {"rx": {"v": rx_v, "cap": rx_cap, "lo": -60, "hi": 0,
                              "peak": _rx_peak(a),
                              "target": tuning.TARGET_LEVEL_DBFS, "window": tuning.TARGET_WINDOW_DB},
                       "snr": {"v": sn_v, "cap": sn_cap, "lo": 0, "hi": 40},
                       "speed": {"v": sp_v, "cap": sp_cap, "lo": 0, "hi": 3000}},
            "rec": {"left": _rec_left(a),
                    "ready": bool(getattr(self, "_recording_path", None))},
            "target": self._var("target_var"),
            "target_levels": self._var("target_prof_var"),
            "targets": targets,
            "ping": self._ping_snapshot(),
            "settings": settings,
            "options": {
                "modulation": ["Auto", "BPSK", "QPSK", "QPSK Wide", "16QAM Wide C", "16QAM Wide",
                               "64QAM Wide C", "64QAM Wide"],
                "input_device": self._values("in_dev_combo"),
                "output_device": self._values("out_dev_combo"),
                "ptt": ["VOX", "CM108", "RTS", "DTR", "Pi GPIO", "CI-V", "HAMLIB"],
                "ra_board": self._values("ra_board_combo"),
                "serial_port": self._values("serial_port_combo"),
                "dcd_mode": dcd_opts,
                "modem_mode": _modem_modes(),
            },
            "chat": self._chat_snapshot(),
            "term": self._term_snapshot(),
            "aprs": aprs_view(a),                       # v0.9.248
            "packet": packet_view(a),                   # v0.9.255
            "notices": notices,
            "headless": self.headless,
            "warnings": pi_warnings(a),
            "mixer": mixer_view(a),
            "report_seq": getattr(self, "_report_seq", 0),
            "report_error": getattr(self, "_report_error", ""),
            "power": {"restart": True, "service": under_systemd(),
                      "reboot": bool(self._power and self._power.allowed())},
            "window_shown": self._window_shown(),
            "platform": __import__("sys").platform,
            "mail_port": self.mail_port,
            "t": time.time(),
        }

    def _ping_snapshot(self) -> dict:
        """v0.9.111: what the desktop Ping window would be drawing, as data.
        Everything may be None -- before the first ping there is nothing to
        show -- and the page draws an idle picture then."""
        import tuning
        st = getattr(self.app, "ping_state", None)
        if not isinstance(st, dict):
            return {"state": "idle"}
        def _num(v):
            try:
                return None if v is None else round(float(v), 1)
            except (TypeError, ValueError):
                return None
        def _pair(p):
            if not p:
                return None
            try:
                return [_num(p[0]), _num(p[1])]
            except (TypeError, IndexError):
                return None
        car = st.get("carriers") or [None, None]
        you, they = _pair(st.get("you")), _pair(st.get("they"))
        yc = _num(car[0] if len(car) > 0 else None)
        tc = _num(car[1] if len(car) > 1 else None)

        def _box(label, value, colors):
            # the colours come from tuning.py, the same call the desktop Ping
            # window makes, so both pictures agree about what "good" means
            try:
                fill, fg = colors
            except (TypeError, ValueError):
                fill, fg = "#eeeeee", "#000000"
            return {"label": label, "value": value, "fill": fill, "fg": fg}

        def _snr(v):
            return "--" if v is None else f"{v:+.0f} dB"

        def _lvl(v, unit="dBFS"):
            return "--" if v is None else f"{v:.0f} {unit}"

        boxes = {
            "you": [_box("S/N", _snr(you[0] if you else None), tuning.snr_colors(you[0] if you else None)),
                    _box("Level", _lvl(you[1] if you else None), tuning.level_colors(you[1] if you else None)),
                    _box("Data", _snr(yc if you else None), tuning.carrier_colors(yc if you else None))],
            "they": [_box("S/N", _snr(they[0] if they else None), tuning.snr_colors(they[0] if they else None)),
                     _box("Input", _lvl(they[1] if they else None), tuning.raw_input_colors(they[1] if they else None)),
                     _box("Data", _snr(tc if they else None), tuning.carrier_colors(tc if they else None))],
        }
        return {
            "boxes": boxes,
            "no_report": bool(you is not None and they is None),
            "state": str(st.get("state", "idle")),
            "seq": st.get("seq"),
            "local": str(st.get("local", "") or ""),
            "remote": str(st.get("remote", "") or ""),
            "you": _pair(st.get("you")),
            "they": _pair(st.get("they")),
            "carriers": [_num(car[0] if len(car) > 0 else None),
                         _num(car[1] if len(car) > 1 else None)],
            "rtt": _num(st.get("rtt")),
            "advice": [str(x) for x in (st.get("advice") or [])][:6],
            "t": st.get("t", 0),
        }

    def _window_shown(self) -> bool:
        try:
            return self.app.state() != "withdrawn"
        except Exception:
            return False

    def _term_snapshot(self) -> dict:
        """v0.9.192: the SARA Terminal for the phone.

        The whole buffer goes every poll, capped, rather than only what is
        new. Sending "since line N" would need per-phone state on the
        server, and a gateway can have two phones and a laptop looking at it
        -- whichever polled last would have stolen the lines from the
        others. The cap keeps it small enough not to matter.
        """
        t = getattr(self.app, "web_term", None)
        if t is None:
            return {"available": False}
        return dict(t.poll(0), available=True)

    def _chat_snapshot(self) -> dict:
        ch = getattr(self.app, "chat", None)
        if ch is None:
            return {"convs": []}
        convs = []
        try:
            import chat as _chat
            for peer, lst in ch.convs.items():
                msgs = []
                for e in lst[-CHAT_KEEP:]:
                    msgs.append({"dir": e.get("dir"), "frm": e.get("frm", ""), "text": e.get("text", "")
                                 or (f"[file] {e.get('name', '')}" if e.get("kind") == "file" else ""),
                                 "ts": e.get("ts", 0), "status": e.get("status", ""), "note": e.get("note", "")})
                last = lst[-1].get("ts", 0) if lst else 0
                convs.append({"peer": peer, "net": peer == _chat.NET, "unread": ch.unread.get(peer, 0),
                              "last": last, "msgs": msgs})
            convs.sort(key=lambda c: (not c["net"], -c["last"]))
            heard = [{"call": c, **{k: v for k, v in h.items() if k in ("last", "snr", "mode", "how")}}
                     for c, h in sorted(ch.heard.items(), key=lambda kv: -kv[1].get("last", 0))][:20]
        except Exception:
            heard = []
        return {"convs": convs, "heard": heard}

    # ── actions (queued from the web threads, run on the main thread) ─
    def _lamp_since(self, which: str, on: bool) -> bool:
        """v0.9.110: on if the lamp is on now OR has been on at any moment
        since the page last asked. The page asks a few times a second; a
        transmission can be shorter than that, and watching a TX lamp that
        lights after the radio has stopped -- or not at all -- is worse than
        useless when you are tuning. Field (first Pi, DW1IRF-5): "the TX red
        indicator is slow and is late when it TX"."""
        seen = getattr(self, "_lamp_seen", None)
        if seen is None:
            seen = self._lamp_seen = {}
        was = seen.pop(which, False)
        return bool(on or was)

    def note_lamp(self, which: str):
        """Called by the app the moment a lamp goes on, between polls."""
        seen = getattr(self, "_lamp_seen", None)
        if seen is None:
            seen = self._lamp_seen = {}
        seen[which] = True

    def _do(self, name: str, args: dict):
        a = self.app
        if name == "start":
            if not _running(a):
                a._toggle_connect()
        elif name == "stop":
            if _running(a):
                a._toggle_connect()
        elif name == "check_verityrf":                # v0.9.194
            a._check_verityrf()
        elif name == "drop_link":
            # v0.9.148: break off a connect that is going nowhere, so the
            # operator can call a different gateway without waiting for a
            # timeout. BPQ32 has no cancel of its own, so the KISS link is
            # closed under it; BPQ32 fails the session and dials back in.
            # The modem keeps running -- the sound card, the levels and the
            # sync are all untouched.
            br = getattr(a, "bridge", None)
            if br is not None and hasattr(br, "drop_client"):
                if br.drop_client():
                    a._log("Link to BPQ32 dropped by the operator.")
                else:
                    a._log("Nothing to drop: BPQ32 is not connected.")
        elif name == "ping":
            a._send_ping()
        elif name == "vara_ping":                     # v0.9.224: from the phone (the Pi)
            a._vara_ping()
        elif name == "vara_tune":
            a._vara_tune()
        elif name == "version":
            # v0.9.188: a version probe, deliberately its own button rather
            # than part of every ping. The flag it sets makes a station older
            # than 0.9.188 ignore the ping entirely in bridge mode, so on an
            # ordinary ping it would make a working gateway look dead.
            a._send_version_probe()
        elif name == "tune":
            a._start_autotune()
        elif name == "tune_tx":
            a._start_txtune()
        elif name == "tune10":
            a._start_tune()
        elif name == "tx_anyway":
            a._dcd_override()
        elif name == "term_connect":
            # v0.9.192. The refusals come back as text for the phone to show:
            # a sysop on a hilltop with only a handset needs to be told that
            # the terminal wants its own SSID, not left guessing why nothing
            # happened.
            t = a.web_term
            why = t.connect(str(args.get("target", "")), str(args.get("mycall", "")) or None)
            if why:
                t._sys("*** " + why)
        elif name == "term_disconnect":
            a.web_term.disconnect()
        elif name == "term_send":
            why = a.web_term.send(str(args.get("line", "")))
            if why:
                a.web_term._sys("*** " + why)
        elif name == "target":
            call = str(args.get("call", "")).strip().upper()
            if call:
                a.target_var.set(call)
                a._on_target_selected()
                a._save_settings()
        elif name == "save_target":
            a._save_target()
        elif name == "levels":
            # v0.9.109: the TX and RX sliders on the Radio tab. Writing the
            # variables is enough -- both have traces that apply the levels
            # to the running modem at once (see App._apply_levels), with no
            # restart, exactly as the desktop Ping window does.
            for key, var, lo, hi in (("tx", "tx_level_var", 5, 100),
                                     ("rx", "rx_gain_db_var", -20, 40)):
                if key in args:
                    try:
                        v = int(round(float(args[key])))
                    except (TypeError, ValueError):
                        continue
                    getattr(a, var).set(str(max(lo, min(hi, v))))
            a._save_settings()
        elif name == "set":
            self._apply_settings(args.get("settings") or {})
        elif name == "refresh_devices":
            a._refresh_devices()
            a._refresh_ra_boards()
            if hasattr(a, "_refresh_serial_ports"):
                a._refresh_serial_ports()
        elif name == "test_ptt":
            a._test_ptt()
        elif name == "save_report":
            # v0.9.106: a station report from the phone. On a Raspberry Pi
            # there is no Desktop to write it to and no one at the screen to
            # answer a dialog, so it goes next to the logs and the page
            # fetches it from /report.
            try:
                import sara_pingpong
                self._report_path = a.write_report(os.path.join(sara_pingpong.app_dir(), "logs"))
                self._report_error = ""
            except Exception as ex:
                self._report_path = None
                self._report_error = str(ex)
                a._log(f"Could not save the report: {ex}")
            # v0.9.245: the page waits for this to move before it shows the link
            # (a fixed 1.2 s gave "report.htm - File wasn't available" on a busy Pi)
            self._report_seq = getattr(self, "_report_seq", 0) + 1
        elif name == "record":
            # v0.9.127: record the received audio from the phone page. The
            # desktop has had this on the Logs menu since v0.9.47, but a
            # headless Pi has no menu -- and a station that decodes nothing
            # is exactly the one that needs its audio looked at. Field
            # (DW1IRF-5): pongs audible on the radio, nothing decoded, and
            # no way to capture what the modem was actually hearing.
            if a.engine is None or not hasattr(a.engine, "start_recording"):
                a._log("Record received audio: press Start first.")
            else:
                try:
                    secs = float(args.get("seconds", a.RX_RECORD_S))
                except (TypeError, ValueError):
                    secs = a.RX_RECORD_S
                secs = max(5.0, min(120.0, secs))
                self._recording_path = None
                a.engine.start_recording(secs)
                a._log(f"Recording {secs:.0f} s of received audio -- have the other "
                       f"station transmit now. The page offers the file when it is done.")
        elif name == "chat_send":
            to, text = str(args.get("to", "")).strip(), str(args.get("text", ""))
            import chat as _chat
            if to.upper() == _chat.NET:
                a.chat.send_net(text)
            elif to and text.strip():
                a.chat.send_text(to, text)
        elif name in ("aprs_on", "aprs_off"):          # v0.9.248
            import sara_pingpong
            sara_pingpong.App._aprs_enable(a, name == "aprs_on")
        elif name in ("packet_on", "packet_off"):      # v0.9.255
            import sara_pingpong
            if name == "packet_on" and isinstance(args, dict) and args:
                keys = ("port_1200", "use_2400", "port_2400", "centre_2400", "tx_level_db", "remote")
                if sara_pingpong.App._packet_save(a, **{k: args[k] for k in keys if k in args}):
                    return
            sara_pingpong.App._packet_enable(a, name == "packet_on")
        elif name == "packet_save":
            import sara_pingpong
            keys = ("port_1200", "use_2400", "port_2400", "centre_2400", "tx_level_db", "remote")
            sara_pingpong.App._packet_save(a, **{k: args[k] for k in keys if k in args})
        elif name == "aprs_save":
            keys = ("callsign", "path", "beacon", "lat", "lon", "symbol", "comment", "interval_min", "tx_level_db",
                    "sounds", "map_icons")
            err = a.aprs.set(**{k: args[k] for k in keys if k in args})
            a._log(f"APRS settings not saved: {err}" if err else "APRS settings saved.")
        elif name == "aprs_send":
            err = a.aprs.send_message(str(args.get("to", "")), str(args.get("text", "")))
            if err:
                a._log(f"APRS message not sent: {err}")
            elif not a.aprs.running():
                a._log("APRS message queued -- it goes out once APRS is on and the modem is running.")
        elif name == "aprs_beacon":
            err = a.aprs.beacon_now(args.get("lat"), args.get("lon"))
            a._log(f"APRS position not sent: {err}" if err else
                   f"APRS position queued: {a.aprs.cfg['lat']:.4f}, {a.aprs.cfg['lon']:.4f}.")
        elif name == "aprs_read":
            a.aprs.mark_read()
        elif name == "chat_net":
            a.chat.send_net(str(args.get("text", "")), kind=str(args.get("kind", "msg")))
        elif name == "chat_read":
            a.chat.mark_read(str(args.get("peer", "")))
            if hasattr(a, "_update_chat_button"):
                a._update_chat_button()
        elif name == "show_window":            # v0.9.83: Windows, started with --headless
            a.deiconify(); a.lift()
        elif name == "hide_window":
            a.withdraw()
        elif name == "quit":
            a._log("SARA FM closed from the web page.")
            a.after(300, a.destroy)
        elif name in ("mixer_put_back", "mixer_keep"):   # v0.9.246
            import sara_pingpong
            (sara_pingpong.App._mixer_put_back if name == "mixer_put_back" else sara_pingpong.App._mixer_keep)(a)
        elif name == "restart_app":                # v0.9.245
            if under_systemd():
                a._log("Restart from the web page: SARA FM closes and the system starts it again "
                       "in a few seconds.")
                a._exit_code = EXIT_RESTART
                a.after(300, a.destroy)
            else:
                a._restart(why="Restart from the web page")
        elif name == "reboot_pi":                  # v0.9.245
            if not (self._power and self._power.allowed()):
                a._log("Reboot: this Pi is not set up to reboot from the page (the paredn-powerdown "
                       "sudo rule is missing). Run the installer again, or use the menu over SSH.")
            else:
                a._log("Reboot from the web page: LinBPQ stops first, then SARA FM and the webmail, "
                       "then the Pi restarts. The page comes back in about a minute.")
                why = reboot_pi()
                if why:
                    a._log(f"Reboot could not start: {why}")
        elif name == "dismiss":
            with self._lock:
                self._notices.clear()
        else:
            raise ValueError(f"unknown action {name!r}")

    def _apply_settings(self, new: dict):
        a = self.app
        changed = []
        for key, val in new.items():
            if key not in SETTINGS:
                continue
            attr, kind = SETTINGS[key]
            var = getattr(a, attr, None)
            if var is None:
                continue
            if kind == "bool":
                val = bool(val)
            elif kind == "int":
                try:
                    val = str(int(float(val)))
                except (TypeError, ValueError):
                    continue
            else:
                val = str(val)
                if kind == "choice":
                    opts = self.snapshot_options().get(key)
                    if opts and val not in opts:
                        continue
            if key == "callsign":
                val = val.strip().upper()
            if key == "vara_drive" and not drive_ok(val):          # v0.9.245
                a._log(f"VARA drive level {val!r} not saved: it must be -30 to 0 dB (e.g. -18). "
                       f"Kept {var.get()}.")
                continue
            var.set(val)
            changed.append(key)
        if "ptt" in changed and hasattr(a, "_on_ptt_method_change"):
            a._on_ptt_method_change()
        if "no_coded_modes" in changed and hasattr(a, "_apply_caps"):
            a._apply_caps()
        if "slow_pc_buffer" in changed and hasattr(a, "_apply_lite"):
            a._apply_lite(a.slow_pc_var.get())
        if "digipeater" in changed and hasattr(a, "_on_digi_change"):
            a._on_digi_change()
        if "tx_delay_ms" in changed:
            a._apply_tx_delay()
        if changed:
            a._save_settings()
            a._log("Settings changed from the web page: " + ", ".join(changed))
            if hasattr(a, "_settings_closed"):
                a._settings_closed()          # v0.9.89: restarts by itself when needed

    def snapshot_options(self) -> dict:
        with self._lock:
            return dict(self._state.get("options", {}))

    # ── HTTP ─────────────────────────────────────────────────────────
    def _handler_class(self):
        ui = self

        class H(BaseHTTPRequestHandler):
            server_version = "SARA-FM"

            def log_message(self, *a):          # keep the console quiet
                pass

            def _allowed(self) -> bool:
                ip = self.client_address[0]
                if ui._ip_allowed(ip, ui._nets):
                    return True
                self.send_error(403, "Not allowed from this address (SARA FM KISS 'Allow from' rule)")
                return False

            def _send(self, code, body: bytes, ctype: str):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, obj, code=200):
                self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

            def do_GET(self):
                if not self._allowed():
                    return
                path = self.path.split("?", 1)[0]
                if path in ("/", "/index.html"):
                    self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
                elif path.startswith("/aprs-sym/"):
                    # v0.9.253: the APRS symbol sprites, for the map
                    import aprs_engine
                    name = path.rsplit("/", 1)[-1]
                    f = os.path.join(aprs_engine.symbols_dir(), name)
                    if name not in aprs_engine.SYMBOL_FILES or not os.path.isfile(f):
                        self.send_error(404)
                        return
                    with open(f, "rb") as fh:
                        body = fh.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "max-age=86400")
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/api/state":
                    with ui._lock:
                        st = ui._state
                    self._json(st)
                elif path == "/recording":
                    # v0.9.127: the WAV written by the "record" action
                    p = getattr(ui, "_recording_path", None)
                    if not p or not os.path.isfile(p):
                        self.send_error(404, "No recording yet -- press Record received audio, "
                                             "and wait for it to finish")
                        return
                    with open(p, "rb") as fh:
                        body = fh.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/wav")
                    self.send_header("Content-Disposition",
                                     f'attachment; filename="{os.path.basename(p)}"')
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/report":
                    # v0.9.106: the file written by the "save_report" action
                    p = getattr(ui, "_report_path", None)
                    if not p or not os.path.isfile(p):
                        self.send_error(404, "No report yet -- press Save report first")
                        return
                    with open(p, "rb") as fh:
                        body = fh.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Disposition",
                                     f'attachment; filename="{os.path.basename(p)}"')
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/api/log":
                    since = 0
                    if "since=" in self.path:
                        try:
                            since = int(self.path.split("since=", 1)[1].split("&")[0])
                        except ValueError:
                            since = 0
                    with ui._lock:
                        lines = [l for l in ui._logs if l[0] > since]
                    self._json({"lines": lines[-300:]})
                else:
                    self.send_error(404)

            def do_POST(self):
                if not self._allowed():
                    return
                if self.path.split("?", 1)[0] != "/api/action":
                    self.send_error(404)
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    req = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
                    name = str(req.get("action", ""))
                    args = req.get("args") or {}
                except Exception:
                    self._json({"ok": False, "error": "bad request"}, 400)
                    return
                if name not in ACTIONS:
                    self._json({"ok": False, "error": "unknown action"}, 400)
                    return
                ui._actions.put(lambda: ui._do(name, args))
                self._json({"ok": True})

        return H


ACTIONS = {"start", "stop", "drop_link", "ping", "version", "tune", "tune_tx", "tune10", "tx_anyway", "target", "save_target",
           "term_connect", "term_disconnect", "term_send",
           "set", "levels", "refresh_devices", "test_ptt", "save_report", "record", "chat_send",
           "chat_net", "chat_read", "dismiss", "aprs_on", "aprs_off", "aprs_save", "aprs_send", "aprs_beacon", "aprs_read", "packet_on", "packet_off", "packet_save", "show_window", "hide_window", "quit",
           "check_verityrf", "vara_ping", "vara_tune", "restart_app", "reboot_pi", "mixer_put_back", "mixer_keep"}


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#1b2024">
<title>SARA FM</title>
<style>
:root{--bg:#f3f4f2;--panel:#fff;--ink:#1d2328;--muted:#5d6870;--rule:#d5dad8;--accent:#2563a6;
--ok:#2f8a4e;--warn:#c27a0a;--bad:#c0392b;--tx:#e03131;--rx:#2f9e44;--track:#e6e9e8;--btn:#e8ebea}
@media (prefers-color-scheme:dark){:root{--bg:#14181b;--panel:#1b2024;--ink:#e4e8e6;--muted:#9aa5ab;
--rule:#2c3338;--accent:#6aa6e8;--ok:#5cc07e;--warn:#f0a634;--bad:#e5806b;--track:#2a3136;--btn:#252b30}}
*{box-sizing:border-box}html,body{margin:0}
.lv{display:flex;align-items:center;gap:10px;margin-top:8px}
.lv label{min-width:72px;color:var(--muted)}
.lv input[type=range]{flex:1;accent-color:var(--accent)}
.lvv{min-width:56px;text-align:right;font-variant-numeric:tabular-nums}
body{background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;
padding:12px max(12px,env(safe-area-inset-left)) 80px}
.wrap{max-width:720px;margin:0 auto;display:flex;flex-direction:column;gap:12px}
header{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
h1{font-size:20px;margin:0}.sub{color:var(--muted);font-size:13px}
.card{background:var(--panel);border:1px solid var(--rule);border-radius:10px;padding:12px}
.lamps{display:flex;gap:14px;flex-wrap:wrap}.lamp{display:flex;align-items:center;gap:6px;font-weight:600;font-size:13px}
.dot{width:14px;height:14px;border-radius:50%;background:var(--track);border:1px solid var(--rule)}
.meter{margin:8px 0}.mrow{display:flex;justify-content:space-between;font-size:13px}
.mrow b{font-variant-numeric:tabular-nums}
.bar{position:relative;height:14px;background:var(--track);border-radius:7px;overflow:hidden;margin-top:4px}
.fill{position:absolute;left:0;top:0;bottom:0;background:var(--accent);border-radius:7px;transition:width .3s}
.band{position:absolute;top:0;bottom:0;background:var(--ok);opacity:.25}
.tune{font-size:17px;font-weight:600}
.btns{display:grid;grid-template-columns:repeat(auto-fit,minmax(96px,1fr));gap:8px}
button{font:inherit;font-weight:600;padding:12px 8px;border-radius:8px;border:1px solid var(--rule);
background:var(--btn);color:var(--ink);cursor:pointer;min-height:46px}
button.primary{background:var(--accent);color:#fff;border-color:transparent}
button.stop{background:var(--bad);color:#fff;border-color:transparent}
/* v0.9.114, field: "when we click on any of our button it seems to not work
   although it does". A 1px nudge is invisible on a phone, and these actions
   (Ping, Tune) take seconds to show any result, so the press needs to say
   so itself. */
button{touch-action:manipulation;-webkit-tap-highlight-color:transparent;
transition:transform .06s ease-out,filter .06s ease-out}
button:active{transform:scale(.96);filter:brightness(1.35)}
button.hit{animation:hit .55s ease-out}
@keyframes hit{0%{box-shadow:0 0 0 0 var(--accent);filter:brightness(1.4)}
100%{box-shadow:0 0 0 14px rgba(127,127,127,0);filter:none}}
button[disabled]{opacity:.55;cursor:default}
select,input[type=text],input[type=number]{font:inherit;width:100%;padding:10px;border-radius:8px;
border:1px solid var(--rule);background:var(--panel);color:var(--ink);min-height:44px}
label{display:block;font-size:13px;color:var(--muted);margin:8px 0 3px}
.tabs{display:flex;gap:6px;position:sticky;top:0;background:var(--bg);padding:6px 0;z-index:2}
.tabs button{flex:1;min-height:40px;padding:8px}
.tabs button[aria-selected=true]{background:var(--ink);color:var(--bg)}
.log{font:12px/1.4 ui-monospace,Consolas,monospace;white-space:pre-wrap;word-break:break-word;
max-height:60vh;overflow:auto}
.notice{border-left:4px solid var(--warn);padding:8px 10px;background:var(--panel);border-radius:6px}
.notice.error{border-color:var(--bad)}
.chatlist button{width:100%;text-align:left;margin-bottom:6px;display:flex;justify-content:space-between}
.msgs{display:flex;flex-direction:column;gap:6px;max-height:50vh;overflow:auto;margin:8px 0}
.msg{max-width:85%;padding:8px 10px;border-radius:10px;background:var(--btn)}
.msg.out{align-self:flex-end;background:var(--accent);color:#fff}
.msg.sys{align-self:center;background:transparent;color:var(--muted);font-size:12px}
.msg small{display:block;opacity:.75;font-size:11px}
.row{display:flex;gap:8px}.row>*{flex:1}
.badge{background:var(--bad);color:#fff;border-radius:10px;padding:0 7px;font-size:12px}
.hint{color:var(--muted);font-size:12px}
.maillink{margin-left:auto;font-weight:600;text-decoration:none;color:#fff;background:var(--ok);padding:8px 14px;border-radius:8px}
[hidden]{display:none!important}
</style></head><body><div class="wrap">
<header><h1 id="call">SARA FM</h1><span class="sub" id="ver"></span><span class="sub" id="conn"></span>
<a id="mail" class="maillink" target="paredn-webmail" hidden>Mail</a></header>
<div id="notices"></div>
<nav class="tabs" role="tablist">
 <button role="tab" data-tab="radio" aria-selected="true">Radio</button>
 <button role="tab" data-tab="chat">Chat <span id="unread" class="badge" hidden></span></button>
 <button role="tab" data-tab="term">Terminal</button>
 <button role="tab" data-tab="aprs">APRS <span id="aunread" class="badge" hidden></span></button>
 <button role="tab" data-tab="packet">Packet</button>
 <button role="tab" data-tab="log">Log</button>
 <button role="tab" data-tab="setup">Setup</button>
</nav>

<section id="tab-radio">
 <div class="card"><div class="lamps">
  <span class="lamp"><span class="dot" id="l-tx"></span>TX</span>
  <span class="lamp"><span class="dot" id="l-rx"></span>RX</span>
  <span class="lamp"><span class="dot" id="l-dcd"></span>DCD</span>
  <span class="lamp"><span class="dot" id="l-tcp"></span>TCP</span>
 </div><div class="hint" id="dcdtext"></div></div>
 <div class="card">
  <div class="meter"><div class="mrow"><span>RX level</span><b id="m-rx-c"></b></div>
   <div class="bar"><div class="band" id="m-rx-band"></div><div class="fill" id="m-rx"></div></div></div>
  <div class="meter"><div class="mrow"><span>S/N</span><b id="m-snr-c"></b></div>
   <div class="bar"><div class="fill" id="m-snr"></div></div></div>
  <div class="meter"><div class="mrow"><span>Speed</span><b id="m-speed-c"></b></div>
   <div class="bar"><div class="fill" id="m-speed"></div></div></div>
  <div class="hint" id="modeline"></div>
 </div>
 <div class="card"><div class="tune" id="tune">Tune: not run yet</div></div>
 <div class="card" id="pingcard">
  <svg id="pingsvg" viewBox="0 0 320 150" preserveAspectRatio="xMidYMid meet"
       style="width:100%;height:auto;display:block" aria-label="Ping picture"></svg>
  <div class="hint" id="pingadvice"></div>
 </div>
 <div class="card">
  <label for="target">Target station</label>
  <div class="row"><input type="text" id="target" placeholder="Callsign"
   autocapitalize="characters" autocomplete="off" spellcheck="false"></div>
  <div class="row"><select id="target-saved"></select></div>
  <div class="hint" id="tlevels"></div>
  <div class="lv"><label for="s-tx">TX level</label><input type="range" id="s-tx" min="5" max="100" step="1">
   <span id="v-tx" class="lvv"></span></div>
  <div class="lv"><label for="s-rx">RX gain</label><input type="range" id="s-rx" min="-20" max="40" step="1">
   <span id="v-rx" class="lvv"></span></div>
  <div class="row"><button data-act="save_target">Save these levels for this station</button></div>
 </div>
 <div class="btns">
  <button id="b-start" class="primary">Start</button>
  <button data-act="ping">Ping</button>
  <button data-act="version">Version</button>
  <button data-act="tune">Tune</button>
  <button data-act="tune10">Tune 10 s</button>
  <button data-act="tx_anyway">TX anyway</button>
  <button data-act="vara_ping">VARA Ping</button>
  <button data-act="vara_tune">VARA Tune</button>
 </div>
 <div class="card"><div class="hint" id="status"></div><div class="hint" id="vara-result"></div></div>
</section>

<section id="tab-chat" hidden>
 <div class="card" id="chat-list"><div class="chatlist" id="convs"></div>
  <label for="newpeer">New conversation</label>
  <div class="row"><input type="text" id="newpeer" placeholder="Callsign" autocapitalize="characters">
  <button id="b-newpeer" style="flex:0 0 90px">Open</button></div>
  <div class="row" style="margin-top:8px"><button id="b-cq">Call CQ</button><button id="b-checkin">Check in</button></div>
 </div>
 <div class="card" id="chat-conv" hidden>
  <div class="row"><button id="b-back" style="flex:0 0 80px">Back</button><h2 id="conv-title" style="margin:0;align-self:center;font-size:17px"></h2></div>
  <div class="msgs" id="msgs"></div>
  <div class="row"><input type="text" id="msgtext" placeholder="Message"><button id="b-send" class="primary" style="flex:0 0 80px">Send</button></div>
 </div>
</section>

<section id="tab-term" hidden>
 <div class="card">
  <div class="row"><label for="term-mycall" style="flex:0 0 90px;align-self:center">My call</label>
   <input type="text" id="term-mycall" placeholder="DW1IRF-7" autocapitalize="characters"></div>
  <div class="row" style="margin-top:6px"><label for="term-target" style="flex:0 0 90px;align-self:center">Connect to</label>
   <input type="text" id="term-target" list="term-targets" placeholder="DX1PRD-12" autocapitalize="characters">
   <datalist id="term-targets"></datalist></div>
  <div class="row" style="margin-top:8px">
   <button id="b-term-conn" class="primary">Connect</button>
   <button id="b-term-disc">Disconnect</button></div>
  <div id="term-state" style="margin-top:6px;color:#555;font-size:13px">not connected</div>
 </div>
 <div class="card">
  <div class="msgs" id="term-out" style="font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px;white-space:pre-wrap"></div>
  <div class="row" style="margin-top:8px"><input type="text" id="term-line" placeholder="Type a line, then Send">
   <button id="b-term-send" class="primary" style="flex:0 0 80px">Send</button></div>
 </div>
</section>

<section id="tab-aprs" hidden>
 <div class="card">
  <div class="row"><b id="aprs-state" style="align-self:center">APRS is off</b>
   <button id="b-aprs-onoff" class="primary" style="flex:0 0 130px">Switch on</button></div>
  <div class="hint">APRS on this radio and frequency: Direwolf decodes, SARA FM sends -- only when no Winlink session is on the air.</div>
 </div>
 <div class="card">
  <h2 style="margin:0 0 6px;font-size:17px">Messages</h2>
  <div class="msgs" id="aprs-msgs"></div>
  <div class="row" style="margin-top:8px"><input type="text" id="aprs-to" placeholder="To (e.g. DX1PRD-1)" autocapitalize="characters" style="flex:0 0 40%">
   <input type="text" id="aprs-text" placeholder="Message (67 characters)" maxlength="67">
   <span id="aprs-count" style="flex:0 0 52px;align-self:center;text-align:right;font-variant-numeric:tabular-nums" class="muted">67 left</span></div>
  <div class="row" style="margin-top:6px"><button id="b-aprs-send" class="primary">Send</button>
   <button id="b-aprs-bot">To DX1PRD-1 bot</button></div>
 </div>
 <div class="card">
  <h2 style="margin:0 0 6px;font-size:17px">Map</h2>
  <div id="aprs-map" style="height:340px;border-radius:8px;overflow:hidden;background:var(--track)"></div>
  <div class="hint" id="aprs-map-note"></div>
 </div>
 <div class="card">
  <h2 style="margin:0 0 6px;font-size:17px">Stations heard</h2>
  <div id="aprs-heard" style="font-size:14px;max-height:300px;overflow-y:auto"></div>
 </div>
 <div class="card">
  <h2 style="margin:0 0 6px;font-size:17px">APRS settings</h2>
  <label>APRS callsign (blank: this station's callsign)</label><input type="text" id="aprs-call" placeholder="DW3IRF-7" autocapitalize="characters">
  <label>Path</label><select id="aprs-pathsel"><option value="WIDE1-1">WIDE1-1</option>
   <option value="WIDE1-1,WIDE2-1">WIDE1-1, WIDE2-1</option><option value="WIDE1-1,WIDE2-2">WIDE1-1, WIDE2-2</option>
   <option value="">None (direct only)</option><option value="*">Other...</option></select>
  <input type="text" id="aprs-path" placeholder="e.g. WIDE2-1" autocapitalize="characters" hidden style="margin-top:6px">
  <label><input type="checkbox" id="aprs-beacon"> Send my position every</label>
  <div class="row"><input type="number" id="aprs-interval" min="10" step="5" style="flex:0 0 90px"><span style="align-self:center">minutes (10 or more)</span></div>
  <div class="row"><div style="flex:1"><label>Latitude</label><input type="text" id="aprs-lat" placeholder="not set -- tap the map" inputmode="decimal"></div>
   <div style="flex:1"><label>Longitude</label><input type="text" id="aprs-lon" placeholder="not set -- tap the map" inputmode="decimal"></div></div>
  <button id="b-aprs-gps" style="margin-top:6px">Use this phone's location</button>
  <div class="hint" id="aprs-gps-near"></div>
  <label>Map shows</label><select id="aprs-icons"><option value="1">APRS symbols</option><option value="0">Dots</option></select>
  <label>Symbol</label><select id="aprs-symbol"><option value="/-">House</option><option value="/&gt;">Car</option>
   <option value="/j">Jeep</option><option value="/k">Truck</option><option value="/[">Person (walking)</option>
   <option value="/r">Antenna / repeater</option><option value="/o">EOC</option><option value="/+">Red Cross</option></select>
  <label>Comment</label><input type="text" id="aprs-comment" maxlength="43">
  <label><input type="checkbox" id="aprs-sounds"> Sounds: one beep when a digipeater repeats my packet, two when a message is acked, three when a message comes in</label>
  <label>APRS TX level (dB from the TX level; louder until the digipeater repeats every packet)</label>
  <input type="number" id="aprs-level" min="-20" max="12" step="1" style="max-width:120px">
  <div class="row" style="margin-top:8px"><button id="b-aprs-save" class="primary">Save APRS settings</button>
   <button id="b-aprs-beaconnow">Send position now</button></div>
  <div class="hint" id="aprs-gps-note"></div>
 </div>
</section>

<section id="tab-packet" hidden>
 <div class="card">
  <div class="row"><b id="pk-state" style="align-self:center">Packet is off</b>
   <button id="b-pk-onoff" class="primary" style="flex:0 0 130px">Switch on</button></div>
  <div class="hint">Packet 1200 and 2400 on this radio, in place of UZ7HO: Winlink Express (Packet), LinBPQ or BPQ32
   connect to the KISS TCP ports below. 1200 works with UZ7HO 1200 and radios with a built-in TNC; 2400 is UZ7HO's
   "AFSK AX.25 2400bd". SARA FM sends only when no Winlink session is on the air.</div>
 </div>
 <div class="card">
  <h2 style="margin:0 0 6px;font-size:17px">Ports</h2>
  <div id="pk-ports" style="font-size:14px"></div>
 </div>
 <div class="card">
  <h2 style="margin:0 0 6px;font-size:17px">Monitor</h2>
  <div id="pk-mon" style="font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;max-height:300px;overflow-y:auto;white-space:pre"></div>
 </div>
 <div class="card">
  <h2 style="margin:0 0 6px;font-size:17px">Packet settings</h2>
  <label>1200 baud KISS TCP port</label><input type="number" id="pk-p1200" min="1024" max="65535" style="max-width:120px">
  <label><input type="checkbox" id="pk-use2400"> 2400 baud KISS TCP port</label><input type="number" id="pk-p2400" min="1024" max="65535" style="max-width:120px">
  <label>2400 centre frequency (Hz) -- the same as the centre box in UZ7HO (PAREDN: 1700)</label>
  <input type="number" id="pk-centre" min="1100" max="2300" step="5" style="max-width:120px">
  <label>Packet TX level (dB from the TX level; louder if the far station misses you)</label>
  <input type="number" id="pk-level" min="-20" max="12" step="1" style="max-width:120px">
  <label><input type="checkbox" id="pk-remote"> Allow programs on other computers (KISS has no password)</label>
  <div class="row" style="margin-top:8px"><button id="b-pk-save" class="primary">Save packet settings</button></div>
 </div>
</section>

<section id="tab-log" hidden><div class="card"><div class="row" style="margin-bottom:8px">
<button class="btn" id="b-report">Save report</button>
<span class="muted" id="report-note">this run's log and station details, as one file to send</span>
</div><div class="row" style="margin-bottom:8px">
<button class="btn" id="b-record">Record received audio</button>
<span class="muted" id="rec-note">60 s of what this station hears, as a .wav -- for when nothing decodes</span>
</div><div class="log" id="log"></div></div></section>

<section id="tab-setup" hidden><div class="card" id="setup"></div>
 <div class="btns" style="margin-top:8px"><button id="b-save" class="primary">Save settings</button>
 <button data-act="refresh_devices">Find devices</button><button data-act="test_ptt">Test PTT (2 s)</button>
 <button data-act="check_verityrf">Check VerityRF</button></div>
 <p class="hint">Device, PTT, KISS port and Modem changes restart SARA FM by itself. In VARA mode VerityRF
 has the radio: SARA FM's own modem, Chat, Terminal and Ping are off.</p>
 <div class="btns" id="winbtns" hidden style="margin-top:8px"><button id="b-win"></button>
 <button id="b-quit" class="stop">Close SARA FM</button></div>
 <div class="btns" id="pibtns" hidden style="margin-top:8px"><button id="b-restart">Restart SARA FM</button>
 <button id="b-reboot" class="stop" hidden>Reboot the Pi</button></div>
 <p class="hint" id="pihint" hidden></p>
 <p class="hint" id="winhint" hidden>On a slow PC, hiding the SARA FM window saves the most CPU: run it from this page instead.</p>
</section>
</div>
<script>
const $=id=>document.getElementById(id);let S=null,logSince=0,openPeer=null,setupBuilt=false;
async function act(action,args){try{await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,args:args||{}})});}catch(e){}setTimeout(poll,300);}
// v0.9.114: show the press. Ping and Tune take seconds before anything
// changes on screen, and without this the button looks dead.
function flash(b){if(!b)return;b.classList.remove('hit');void b.offsetWidth;
 b.classList.add('hit');setTimeout(()=>b.classList.remove('hit'),700);}
document.querySelectorAll('[data-act]').forEach(b=>b.onclick=()=>{flash(b);act(b.dataset.act);});
$('b-start').onclick=e=>{flash(e.currentTarget);act(S&&S.running?'stop':'start');};
let lvTouch=0;
function lvSend(){lvTouch=Date.now();act('levels',{tx:$('s-tx').value,rx:$('s-rx').value});}
function lvShow(){$('v-tx').textContent=$('s-tx').value+'%';$('v-rx').textContent=$('s-rx').value+' dB';}
['s-tx','s-rx'].forEach(id=>{$(id).oninput=()=>{lvTouch=Date.now();lvShow();};$(id).onchange=lvSend;});
function lvFromState(st){if(Date.now()-lvTouch<2000)return;
 const t=st.tx_level_pct,r=st.rx_gain_db;
 if(t!==undefined&&$('s-tx').value!=t)$('s-tx').value=t;
 if(r!==undefined&&$('s-rx').value!=r)$('s-rx').value=r;lvShow();}
// v0.9.127: record what the modem hears, from the phone. A station that
// decodes nothing is the one whose audio needs looking at, and a headless
// Pi has no Logs menu to start a recording from.
$('b-record').onclick=async()=>{const n=$('rec-note');
 if(!(S&&S.running)){n.textContent='press Start first';return;}
 n.textContent='recording - have the other station transmit now...';
 await act('record',{seconds:60});};
$('b-report').onclick=async()=>{const n=$('report-note');n.textContent='saving...';
 const before=S?S.report_seq:0;await act('save_report');
 for(let i=0;i<60;i++){await new Promise(r=>setTimeout(r,500));await poll();if(S&&S.report_seq!==before)break;}
 if(!S||S.report_seq===before){n.textContent='the report is taking long -- press Save report again';return;}
 if(S.report_error){n.textContent='could not save the report: '+S.report_error;return;}
 n.innerHTML='<a href="/report" download>download the report</a> - send this file for a test report';};
document.querySelectorAll('[role=tab]').forEach(t=>t.onclick=()=>{document.querySelectorAll('[role=tab]').forEach(x=>x.setAttribute('aria-selected',x===t));
 ['radio','chat','term','aprs','packet','log','setup'].forEach(n=>$('tab-'+n).hidden=n!==t.dataset.tab);if(t.dataset.tab==='setup')buildSetup(true);
 aprsTab=t.dataset.tab==='aprs';if(aprsTab)aprsBuilt=false;});
// v0.9.111: the Ping window's picture, drawn as SVG so it works on a phone.
// The colours and wording come from the state, which gets them from tuning.py
// -- the same call the desktop window makes -- so the two agree.
const SVGNS='http://www.w3.org/2000/svg';
function sv(tag,at,txt){const e=document.createElementNS(SVGNS,tag);
 for(const k in at)e.setAttribute(k,at[k]);if(txt!=null)e.textContent=txt;return e;}
function tower(g,x,base,top,facing){const col='#2b5d8a';
 g.appendChild(sv('line',{x1:x-9,y1:base,x2:x-2,y2:top,stroke:col,'stroke-width':1.6}));
 g.appendChild(sv('line',{x1:x+9,y1:base,x2:x+2,y2:top,stroke:col,'stroke-width':1.6}));
 for(let i=1;i<4;i++){const y=base-(base-top)*i/4,hw=9-7*i/4;
  g.appendChild(sv('line',{x1:x-hw,y1:y,x2:x+hw,y2:y,stroke:col,'stroke-width':.7}));}
 g.appendChild(sv('line',{x1:x,y1:top,x2:x,y2:top-7,stroke:col,'stroke-width':1.6}));
 for(let i=1;i<=3;i++)g.appendChild(sv('path',
  {d:`M ${x+facing*(2+i*3)} ${top-9-i*2} a ${i*3} ${i*3} 0 0 ${facing>0?1:0} 0 ${i*6}`,
   fill:'none',stroke:col,'stroke-width':1}));}
function drawPing(p){const svg=$('pingsvg');if(!svg)return;p=p||{state:'idle'};
 const key=JSON.stringify(p);if(svg.dataset.k===key)return;svg.dataset.k=key;
 while(svg.firstChild)svg.removeChild(svg.firstChild);
 const local=p.local||'(you)',remote=p.remote||'(station)',st=p.state||'idle';
 tower(svg,42,70,24,+1);tower(svg,278,70,24,-1);
 svg.appendChild(sv('text',{x:42,y:84,'text-anchor':'middle','font-size':11,
  'font-weight':'bold',fill:'currentColor'},local));
 svg.appendChild(sv('text',{x:278,y:84,'text-anchor':'middle','font-size':11,
  'font-weight':'bold',fill:'currentColor'},remote));
 const y=44,x0=62,x1=258;
 if(st==='ok'){svg.appendChild(sv('line',{x1:x0,y1:y,x2:x1,y2:y,stroke:'#1f9d3a','stroke-width':2}));
  svg.appendChild(sv('text',{x:160,y:y-5,'text-anchor':'middle','font-size':9,fill:'#1f9d3a'},
   p.rtt!=null?('round trip '+p.rtt.toFixed(1)+' s'):'reply'));}
 else if(st==='timeout'){svg.appendChild(sv('line',{x1:x0,y1:y,x2:x1,y2:y,stroke:'#d64545',
   'stroke-width':2,'stroke-dasharray':'6 4'}));
  svg.appendChild(sv('line',{x1:152,y1:y-8,x2:168,y2:y+8,stroke:'#d64545','stroke-width':2.5}));
  svg.appendChild(sv('line',{x1:152,y1:y+8,x2:168,y2:y-8,stroke:'#d64545','stroke-width':2.5}));
  svg.appendChild(sv('text',{x:160,y:y-14,'text-anchor':'middle','font-size':9,fill:'#d64545'},'no reply'));}
 else if(st==='pinging'){svg.appendChild(sv('line',{x1:x0,y1:y,x2:x1,y2:y,stroke:'#c98a00',
   'stroke-width':2,'stroke-dasharray':'5 4'}));
  svg.appendChild(sv('text',{x:160,y:y-5,'text-anchor':'middle','font-size':9,fill:'#c98a00'},
   'pinging'+(p.seq!=null?(' #'+p.seq):'')+'…'));}
 else svg.appendChild(sv('line',{x1:x0,y1:y,x2:x1,y2:y,stroke:'#9aa0a6','stroke-width':1,
   'stroke-dasharray':'4 4'}));
 const B=p.boxes||{you:[],they:[]};
 const head=(x,t)=>svg.appendChild(sv('text',{x:x,y:98,'text-anchor':'middle','font-size':9,
  fill:'currentColor'},t));
 head(78,'You hear '+remote);head(242,remote+' hears you');
 const col=(x0b,list)=>{(list||[]).forEach((b,i)=>{const by=104+i*15;
  svg.appendChild(sv('rect',{x:x0b,y:by,width:148,height:13,rx:2,fill:b.fill}));
  svg.appendChild(sv('text',{x:x0b+74,y:by+10,'text-anchor':'middle','font-size':9.5,
   'font-weight':'bold',fill:b.fg},b.label+': '+b.value));});};
 col(4,B.you);col(168,B.they);
 if(p.no_report)svg.appendChild(sv('text',{x:242,y:148,'text-anchor':'middle','font-size':7.5,
  fill:'#666'},'(no report: older SARA-PP)'));
 $('pingadvice').textContent=(p.advice||[]).join('\n');}

$('target').onchange=e=>act('target',{call:e.target.value.trim().toUpperCase()});
$('target-saved').onchange=e=>{const c=e.target.value;if(!c)return;
 $('target').value=c;act('target',{call:c});};
$('target').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();e.target.blur();}});
function pct(m){if(m.v==null)return 0;return Math.max(0,Math.min(100,(m.v-m.lo)/(m.hi-m.lo)*100));}
function lamp(id,on,color){$(id).style.background=on?color:'';}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function render(){const s=S;if(!s)return;
 if(s.settings)lvFromState(s.settings);
 $('call').textContent=(s.call||'SARA FM');$('ver').textContent=s.version;
 $('conn').textContent=s.running?'running':'stopped';
 if(s.mail_port){const m=$('mail');m.hidden=false;m.href=location.protocol+'//'+location.hostname+':'+s.mail_port+'/operator';}
 lamp('l-tx',s.lamps.tx,'var(--tx)');lamp('l-rx',s.lamps.rx,'var(--rx)');lamp('l-tcp',s.lamps.tcp,'var(--ok)');
 $('l-dcd').style.background=s.lamps.dcd&&s.lamps.dcd!=='#888'&&s.running?s.lamps.dcd:'';
 $('dcdtext').textContent=s.dcd_text?('DCD: '+s.dcd_text):'';
 for(const k of ['rx','snr','speed']){const m=s.meters[k];$('m-'+k).style.width=pct(m)+'%';$('m-'+k+'-c').textContent=m.cap||'';}
 // v0.9.113: the captions report the last decoded frame, so while nothing
 // decodes there is no number at all -- which is exactly when the levels are
 // being set. Show the live input level too.
 {const r=s.meters.rx,c=$('m-rx-c');
  // v0.9.126: the bar follows the loudest of the last few seconds, not the
  // instant this poll landed on. A pong lasts less than the gap between
  // polls, so the old bar sat still through every real signal and only
  // moved for continuous open-squelch hiss.
  const shown=(r.peak!=null)?r.peak:r.v;
  if(shown!=null)$('m-rx').style.width=pct({v:shown,lo:r.lo,hi:r.hi})+'%';
  if(shown!=null){
   const live=shown.toFixed(0)+' dBFS'+((r.peak!=null&&r.v!=null&&r.peak-r.v>=2)?' peak ('+r.v.toFixed(0)+' now)':' now');
   c.textContent=r.cap?(r.cap+'  ·  '+live):live;
   c.style.color=(shown>-3)?'#ff6b5e':(Math.abs(shown-r.target)<=r.window/2?'#5fd38d':'');}}
 const r=s.meters.rx,lo=(r.target-r.window/2-r.lo)/(r.hi-r.lo)*100,w=r.window/(r.hi-r.lo)*100;
 $('m-rx-band').style.left=lo+'%';$('m-rx-band').style.width=w+'%';
 $('modeline').textContent=s.mode_line||'';$('tune').textContent=s.tune||'Tune: not run yet';
 $('status').textContent=s.status||'';$('vara-result').textContent=s.vara_result?('VARA: '+s.vara_result):'';const bs=$('b-start');bs.textContent=s.running?'Stop':'Start';bs.className=s.running?'stop':'primary';
 // v0.9.115: a <datalist> filters its suggestions by what is already typed,
 // so after typing DX1PAR the saved DV1UK was hidden and the list looked
 // like it had lost it. A plain dropdown always shows every saved station.
 const sel=$('target'),sv=$('target-saved');
 const html='<option value="">Saved stations…</option>'+s.targets.map(t=>
   `<option value="${esc(t.call)}">${esc(t.call)}${t.loc?' — '+esc(t.loc):''}</option>`).join('');
 if(sv.dataset.h!==html){sv.innerHTML=html;sv.dataset.h=html;}
 if(document.activeElement!==sv)sv.value=s.targets.some(t=>t.call===s.target)?(s.target||''):'';
 if(document.activeElement!==sel)sel.value=s.target||'';
 drawPing(s.ping);
 if(s.rec){const rn=$('rec-note');
  if(s.rec.left>0)rn.textContent='recording - '+s.rec.left.toFixed(0)+' s left, have the other station transmit now';
  else if(s.rec.ready&&!rn.dataset.done){rn.dataset.done='1';
   rn.innerHTML='<a href="/recording" download>download the recording</a> - send this file for a look at the audio';}}
 $('tlevels').textContent=s.target_levels||'';
 const mx=s.mixer||{};
 $('notices').innerHTML=(mx.state?`<div class="notice warning">${esc(mx.text)}<div class="btns" style="margin-top:6px">`
  +(mx.put_back?`<button onclick="act('mixer_put_back')">Put the levels back</button> `:'')
  +`<button onclick="if(confirm('Keep the RA-Board\'s levels as they are now? SARA FM will put them back to these after a replug or reboot.'))act('mixer_keep')">Keep these levels</button></div></div>`:'')
  +(s.warnings||[]).map(w=>`<div class="notice warning">${esc(w)}</div>`).join('')+s.notices.map(n=>`<div class="notice ${n.kind}">${esc(n.text)}</div>`).join('')+(s.notices.length?'<button onclick="act(\'dismiss\')">Dismiss</button>':'');
 renderChat();renderTerm();renderAprs();renderPacket();if(!setupBuilt)buildSetup(false);
 const wb=s.platform==='win32';$('winbtns').hidden=!wb;$('winhint').hidden=!wb;
 if(wb){$('b-win').textContent=s.window_shown?'Hide window on the PC':'Show window on the PC';}
 const pw=s.power||{},lx=String(s.platform||'').startsWith('linux');$('pibtns').hidden=!lx;$('pihint').hidden=!lx;
 if(lx){$('b-reboot').hidden=!pw.reboot;if(!powerSent)$('pihint').textContent=(pw.service?'Restart SARA FM closes it and starts it again (about 15 s). ':'Restart SARA FM restarts the sound card, PTT and KISS port. ')
  +(pw.reboot?'Reboot the Pi stops LinBPQ and the webmail cleanly first.':'Reboot is not set up on this Pi: run the installer again to add it.');}}
// v0.9.245: Restart SARA FM / Reboot the Pi. The page goes quiet while it
// happens; poll() keeps trying and the page fills in again on its own.
var powerSent=false;
function powerNote(t){powerSent=true;$('pihint').textContent=t;setTimeout(()=>{powerSent=false;},120000);}
// v0.9.192: the SARA Terminal. The output box is only rewritten when the
// line count changes -- rebuilding it every poll would fight the operator's
// scrolling and lose a selection mid-drag on a phone.
let termSeen=-1,termTouched=0;
function renderTerm(){const t=S.term||{};
 if(!t.available){$('term-state').textContent='terminal not available';return;}
 const st=$('term-state');
 st.textContent=t.connected?('connected as '+(t.mycall||'')):(t.state||'not connected');
 $('b-term-conn').disabled=!!t.connected;$('b-term-disc').disabled=!t.connected;
 $('b-term-send').disabled=!t.connected;
 // Don't fight someone typing in these two boxes.
 if(Date.now()-termTouched>4000){
  if(t.mycall&&$('term-mycall').value!==t.mycall&&document.activeElement!==$('term-mycall'))
   $('term-mycall').value=t.mycall;
  const dl=$('term-targets');
  if(dl.childElementCount!==(t.targets||[]).length){dl.innerHTML='';
   (t.targets||[]).forEach(x=>{const o=document.createElement('option');o.value=x;dl.appendChild(o);});}
 }
 const lines=t.lines||[];const last=t.last||0;
 if(last===termSeen)return;termSeen=last;
 const box=$('term-out');
 const atEnd=box.scrollHeight-box.scrollTop-box.clientHeight<40;
 box.innerHTML='';
 lines.forEach(l=>{const d=document.createElement('div');
  d.textContent=l.text;
  if(l.kind==='me')d.style.color='#0a6';else if(l.kind==='sys')d.style.color='#a60';
  box.appendChild(d);});
 if(atEnd)box.scrollTop=1e9;}
$('b-term-conn').onclick=()=>{termSeen=-1;act('term_connect',{target:$('term-target').value,mycall:$('term-mycall').value});};
$('b-term-disc').onclick=()=>act('term_disconnect',{});
function termSend(){const v=$('term-line').value;if(!v)return;$('term-line').value='';act('term_send',{line:v});}
$('b-term-send').onclick=termSend;
$('term-line').addEventListener('keydown',e=>{if(e.key==='Enter')termSend();});
['term-mycall','term-target'].forEach(id=>$(id).addEventListener('input',()=>{termTouched=Date.now();}));

function renderChat(){const c=S.chat||{convs:[]};let unread=0;c.convs.forEach(x=>unread+=x.unread||0);
 $('unread').hidden=!unread;$('unread').textContent=unread;
 $('convs').innerHTML=c.convs.map(x=>`<button data-peer="${esc(x.peer)}"><span>${esc(x.net?'NET room':x.peer)}</span>${x.unread?`<span class="badge">${x.unread}</span>`:''}</button>`).join('')||'<p class="hint">No conversations yet.</p>';
 $('convs').querySelectorAll('button').forEach(b=>b.onclick=()=>openConv(b.dataset.peer));
 if(openPeer){const cv=c.convs.find(x=>x.peer===openPeer);const box=$('msgs');const atEnd=box.scrollTop+box.clientHeight>=box.scrollHeight-20;
  box.innerHTML=(cv?cv.msgs:[]).map(m=>`<div class="msg ${m.dir==='out'?'out':m.dir==='sys'?'sys':''}">${m.dir==='in'&&cv.peer==='*NET'?'<b>'+esc(m.frm)+'</b> ':''}${esc(m.text)}<small>${new Date(m.ts*1000).toLocaleTimeString()}${m.status?' · '+esc(m.status):''}${m.note?' · '+esc(m.note):''}</small></div>`).join('');
  if(atEnd)box.scrollTop=box.scrollHeight;if(cv&&cv.unread)act('chat_read',{peer:openPeer});}}
let aprsBuilt=false,aprsTab=false;
// v0.9.252: sounds -- heard back (1 beep), acked (2, rising), message in (3)
let AC=null,aprsEv=null;
function unlockAudio(){try{if(!AC)AC=new (window.AudioContext||window.webkitAudioContext)();if(AC.state==='suspended')AC.resume();}catch(e){}}
document.addEventListener('click',unlockAudio,{once:false});document.addEventListener('touchstart',unlockAudio,{once:false});
function beeps(freqs){if(!AC)return;let t=AC.currentTime+0.02;
 freqs.forEach(f=>{const o=AC.createOscillator(),g=AC.createGain();o.frequency.value=f;o.type='sine';
  g.gain.setValueAtTime(0,t);g.gain.linearRampToValueAtTime(0.25,t+0.01);g.gain.linearRampToValueAtTime(0,t+0.12);
  o.connect(g).connect(AC.destination);o.start(t);o.stop(t+0.13);t+=0.17;});}
function aprsSounds(a){const e=a.events||{};
 if(aprsEv&&a.cfg.sounds!==false){
  if((e.msg||0)>(aprsEv.msg||0))beeps([880,880,880]);
  else if((e.ack||0)>(aprsEv.ack||0))beeps([660,990]);
  else if((e.digi||0)>(aprsEv.digi||0))beeps([1320]);}
 aprsEv=e;
 const ld=a.last_digi;$('aprs-state').title=ld?('last heard back through '+(ld.by||'a digipeater')+', '+ago(ld.ago)+' ago'):'';}
function ago(s){return s<60?s+' s':s<3600?Math.round(s/60)+' min':Math.round(s/3600)+' h';}
function renderAprs(){const a=S.aprs;if(!a){$('aprs-state').textContent='APRS is not available in this version';return;}
 const on=a.cfg.enabled;$('b-aprs-onoff').textContent=on?'Switch off':'Switch on';
 $('aprs-state').textContent=on?('APRS '+(a.running?a.status:'waiting for the modem (Start)')+' as '+(a.mycall||'?')
   +(a.cfg.lat==null?' · position not set':'')
   +(a.next_beacon_s!=null?' · next position in '+ago(Math.max(0,a.next_beacon_s)):'')):'APRS is off';
 $('aunread').hidden=!a.unread;$('aunread').textContent=a.unread;
 if(aprsTab&&a.unread)act('aprs_read');
 const box=$('aprs-msgs');const atEnd=box.scrollTop+box.clientHeight>=box.scrollHeight-20;
 box.innerHTML=a.msgs.map(m=>`<div class="msg ${m.dir==='out'?'out':''}"><b>${m.dir==='out'?'to ':''}${esc(m.peer)}</b> ${esc(m.text)}<small>${ago(m.ago)} ago${m.dir==='out'?' · '+esc(m.state):''}</small></div>`).join('')||'<p class="hint">No APRS messages yet.</p>';
 if(atEnd)box.scrollTop=box.scrollHeight;
 $('aprs-heard').innerHTML=a.heard.map(h=>`<div style="padding:4px 0;border-bottom:1px solid var(--rule)"><b>${esc(h.call)}</b> · ${ago(h.ago)} ago${h.km!=null?' · '+h.km+' km '+h.deg+'°':''}${h.direct?' · direct':''}<br><small class="muted">${esc(h.path)}${h.comment?' · '+esc(h.comment):''}</small></div>`).join('')||'<p class="hint">Nothing heard yet.</p>';
 aprsSounds(a);
 if(aprsTab)drawAprsMap(a);
 if(!aprsBuilt){aprsBuilt=true;const c=a.cfg;$('aprs-call').value=c.callsign||'';setPath(c.path||'');$('aprs-icons').value=c.map_icons===false?'0':'1';
  $('aprs-beacon').checked=!!c.beacon;$('aprs-interval').value=c.interval_min;$('aprs-lat').value=c.lat??'';$('aprs-lon').value=c.lon??'';
  $('aprs-symbol').value=c.symbol||'/-';$('aprs-comment').value=c.comment||'';$('aprs-level').value=c.tx_level_db??6;$('aprs-sounds').checked=c.sounds!==false;}}
// v0.9.249: the map -- OpenStreetMap through Leaflet when the phone has the
// internet; without it, a range-and-bearing plot around this station.
let LMAP=null,LMK={},lTried=false,lFail=false,lFit=false;
function loadLeaflet(){if(lTried)return;lTried=true;
 const css=document.createElement('link');css.rel='stylesheet';css.href='https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css';document.head.appendChild(css);
 const js=document.createElement('script');js.src='https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js';
 js.onload=()=>{if(S&&S.aprs)drawAprsMap(S.aprs);};js.onerror=()=>{lFail=true;if(S&&S.aprs)drawAprsMap(S.aprs);};
 document.head.appendChild(js);setTimeout(()=>{if(!window.L){lFail=true;if(S&&S.aprs)drawAprsMap(S.aprs);}},8000);}
// v0.9.253: APRS symbols (aprs.fi set, github.com/hessu/aprs-symbols) or dots
function symCell(sym){if(!sym||sym.length<2)return null;const t=sym[0],i=sym.charCodeAt(1)-33;if(i<0||i>=94)return null;
 let sheet=t==='/'?0:1,ov=null;if(t!=='/'&&t!=='\\'){if(!/[0-9A-Z]/.test(t))return null;const j=t.charCodeAt(0)-33;ov=[Math.floor(j/16),j%16];}
 return {sheet,r:Math.floor(i/16),c:i%16,ov};}
function symHtml(sym){const q=symCell(sym);if(!q)return null;
 const bg=(sh,r,c)=>`<span style="position:absolute;inset:0;background:url(/aprs-sym/aprs-symbols-24-${sh}@2x.png) -${c*24}px -${r*24}px/384px 144px no-repeat"></span>`;
 return `<span style="position:relative;display:block;width:24px;height:24px">${bg(q.sheet,q.r,q.c)}${q.ov?bg(2,q.ov[0],q.ov[1]):''}</span>`;}
function symSvg(x,y,sym){const q=symCell(sym);if(!q)return null;
 const one=(sh,r,c)=>`<svg x="${(x-12).toFixed(1)}" y="${(y-12).toFixed(1)}" width="24" height="24" viewBox="${c*24} ${r*24} 24 24"><image href="/aprs-sym/aprs-symbols-24-${sh}@2x.png" width="384" height="144"/></svg>`;
 return one(q.sheet,q.r,q.c)+(q.ov?one(2,q.ov[0],q.ov[1]):'');}
let LMODE=null;
function drawAprsMap(a){const box=$('aprs-map'),c=a.cfg,pts=a.heard.filter(h=>h.lat!=null),icons=c.map_icons!==false;
 const me=(c.lat!=null&&c.lon!=null)?{lat:c.lat,lon:c.lon}:null;
 $('aprs-map-note').textContent=(pts.length?pts.length+' station(s) with a position':'No positions heard yet.')+' Tap the map to set your own position.';
 if(!lTried)loadLeaflet();
 if(window.L&&!lFail){
  if(!LMAP){box.innerHTML='';LMAP=L.map(box,{attributionControl:true});
   L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:18,attribution:'&copy; OpenStreetMap contributors · symbols aprs.fi'}).addTo(LMAP);
   LMAP.setView(me?[me.lat,me.lon]:[14.6,121.0],me?11:9);
   LMAP.on('click',e=>setLatLon(e.latlng.lat,e.latlng.lng));}
  if(LMODE!==icons){Object.keys(LMK).forEach(k=>{LMAP.removeLayer(LMK[k]);delete LMK[k];});LMODE=icons;}
  const seen={};
  const put=(k,lat,lon,html,col,sym)=>{seen[k]=1;if(LMK[k]){LMK[k].setLatLng([lat,lon]).setPopupContent(html);return;}
   const lbl=k==='*me'?(a.mycall||'me'):k;const ih=icons?symHtml(sym):null;
   const m=ih?L.marker([lat,lon],{icon:L.divIcon({html:ih,className:'',iconSize:[24,24],iconAnchor:[12,12]})})
             :L.circleMarker([lat,lon],{radius:k==='*me'?8:6,color:col,fillColor:col,fillOpacity:.8,weight:2});
   LMK[k]=m.bindPopup(html).bindTooltip(lbl,{permanent:true,direction:'right',offset:[ih?12:6,0]}).addTo(LMAP);};
  if(me)put('*me',me.lat,me.lon,'<b>'+esc(a.mycall||'This station')+'</b>','#2563a6',c.symbol);
  pts.forEach(h=>put(h.call,h.lat,h.lon,'<b>'+esc(h.call)+'</b><br>'+ago(h.ago)+' ago'+(h.km!=null?' · '+h.km+' km '+h.deg+'°':'')+(h.comment?'<br>'+esc(h.comment):'')+'<br><small>'+esc(h.path)+'</small>',h.direct?'#2f8a4e':'#c27a0a',h.sym));
  Object.keys(LMK).forEach(k=>{if(!seen[k]){LMAP.removeLayer(LMK[k]);delete LMK[k];}});
  if(!lFit&&(pts.length||me)){const ll=pts.map(h=>[h.lat,h.lon]);if(me)ll.push([me.lat,me.lon]);
   if(ll.length>1){LMAP.fitBounds(ll,{padding:[30,30],maxZoom:13});lFit=true;}}
  setTimeout(()=>LMAP.invalidateSize(),50);return;}
 if(!lFail){box.innerHTML='<p class="hint" style="padding:12px">Loading the map...</p>';return;}
 // no internet: range and bearing around this station
 if(!me){box.innerHTML='<p class="hint" style="padding:12px">No map tiles (no internet). Set this station\'s latitude and longitude below to see a range-and-bearing plot.</p>';return;}
 const near=pts.filter(h=>h.km!=null);const maxk=Math.max(5,...near.map(h=>h.km));
 const step=[5,10,20,25,50,100,200,500].find(x=>maxk/x<=4)||1000;const R=Math.ceil(maxk/step)*step;
 let g='<svg viewBox="-170 -170 340 340" width="100%" height="100%" style="font:10px system-ui">';
 for(let r=step;r<=R;r+=step){const rr=150*r/R;g+=`<circle r="${rr}" fill="none" stroke="var(--rule)"/><text x="3" y="${-rr+11}" fill="var(--muted)">${r} km</text>`;}
 g+='<text x="-4" y="-156" fill="var(--muted)">N</text>'+((icons&&symSvg(0,0,c.symbol))||'<circle r="4" fill="#2563a6"/>');
 const used=[];
 near.forEach(h=>{const rr=150*h.km/R,t=h.deg*Math.PI/180,x=rr*Math.sin(t),y=-rr*Math.cos(t),col=h.direct?'#2f8a4e':'#c27a0a';
  let ly=y+3;while(used.some(u=>Math.abs(u[0]-x)<70&&Math.abs(u[1]-ly)<11))ly+=11;used.push([x,ly]);
  const mark=(icons&&symSvg(x,y,h.sym))||`<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4" fill="${col}"/>`;
  g+=`<g><title>${esc(h.call)} ${h.km} km ${h.deg}°</title>${mark}<text x="${(x+(icons?13:6)).toFixed(1)}" y="${ly.toFixed(1)}" fill="var(--ink)">${esc(h.call)}</text></g>`;});
 box.innerHTML=g+'</svg>';$('aprs-map-note').textContent=near.length+' station(s) -- no internet: range and bearing from this station';}
// v0.9.255: packet 1200 / 2400
let pkBuilt=false;
function pkArgs(){return {port_1200:$('pk-p1200').value,use_2400:$('pk-use2400').checked,port_2400:$('pk-p2400').value,
 centre_2400:$('pk-centre').value,tx_level_db:$('pk-level').value,remote:$('pk-remote').checked};}
function renderPacket(){const p=S.packet;if(!p){$('pk-state').textContent='Packet is not available in this version';return;}
 const on=p.cfg.enabled;$('b-pk-onoff').textContent=on?'Switch off':'Switch on';
 $('pk-state').textContent=!on?'Packet is off':(p.decoder?'Packet on -- listening':'Packet on -- receive starts with the modem (Start)');
 $('pk-ports').innerHTML=['1200','2400'].map(b=>{const x=p.ports[b];
  if(b==='2400'&&!p.cfg.use_2400)return '<div><b>2400</b>: off</div>';
  if(x.err)return `<div><b>${b}</b>: not open -- ${esc(x.err)}</div>`;
  if(!x.open)return `<div><b>${b}</b>: port ${x.port} (opens when packet is on)</div>`;
  return `<div><b>${b}</b>: port ${x.port} open · ${x.clients} program(s) connected · ${x.rx} heard · ${x.tx} sent</div>`;}).join('')
  +'<p class="hint">LinBPQ / BPQ32: a KISS port with IPADDR 127.0.0.1 and the TCPPORT above. Winlink Express: Packet Winlink, KISS over TCP.</p>';
 $('pk-mon').innerHTML=p.monitor.map(m=>`<div style="color:${m.dir==='TX'?'var(--good,#1f6f3f)':'inherit'}">${m.dir} ${m.baud} ${esc(m.text)}</div>`).join('')||'<span class="muted">Nothing heard or sent yet.</span>';
 if(!pkBuilt){pkBuilt=true;const c=p.cfg;$('pk-p1200').value=c.port_1200;$('pk-use2400').checked=!!c.use_2400;
  $('pk-p2400').value=c.port_2400;$('pk-centre').value=c.centre_2400;$('pk-level').value=c.tx_level_db;$('pk-remote').checked=!!c.remote;}}
$('b-pk-onoff').onclick=()=>{const on=S&&S.packet&&S.packet.cfg.enabled;act(on?'packet_off':'packet_on',on?{}:pkArgs());};
$('b-pk-save').onclick=()=>act('packet_save',pkArgs());
$('b-aprs-onoff').onclick=()=>act(S&&S.aprs&&S.aprs.cfg.enabled?'aprs_off':'aprs_on');
$('b-aprs-send').onclick=()=>{const to=$('aprs-to').value.trim(),t=$('aprs-text').value.trim();if(to&&t){act('aprs_send',{to,text:t});$('aprs-text').value='';aprsCount();}};
$('aprs-text').onkeydown=e=>{if(e.key==='Enter')$('b-aprs-send').click();};
// v0.9.252: how much room is left in one APRS message (67 characters)
function aprsCount(){const n=$('aprs-text').value.length,left=67-n,c=$('aprs-count');
 c.textContent=left+' left';c.style.color=left<=0?'var(--bad)':left<=10?'var(--warn)':'';}
$('aprs-text').addEventListener('input',aprsCount);
$('b-aprs-bot').onclick=()=>{$('aprs-to').value='DX1PRD-1';$('aprs-text').focus();};
$('b-aprs-save').onclick=()=>act('aprs_save',{callsign:$('aprs-call').value.trim(),path:getPath(),map_icons:$('aprs-icons').value==='1',
 beacon:$('aprs-beacon').checked,interval_min:$('aprs-interval').value,lat:$('aprs-lat').value.trim(),lon:$('aprs-lon').value.trim(),
 symbol:$('aprs-symbol').value,comment:$('aprs-comment').value,tx_level_db:$('aprs-level').value,sounds:$('aprs-sounds').checked});
$('b-aprs-beaconnow').onclick=()=>act('aprs_beacon',{lat:$('aprs-lat').value.trim(),lon:$('aprs-lon').value.trim()});
$('b-aprs-gps').onclick=()=>{const n=$('aprs-gps-near');n.style.color='var(--warn)';
 if(!navigator.geolocation||!window.isSecureContext){
  n.textContent='Phones give their location only to secure (https) pages, and this page is plain http on your own network. Instead: tap your location on the map above (it fills these boxes), or type the numbers from a map app.';
  $('aprs-map').scrollIntoView({behavior:'smooth',block:'center'});return;}
 n.textContent='Asking the phone for its location...';
 navigator.geolocation.getCurrentPosition(p=>{setLatLon(p.coords.latitude,p.coords.longitude);n.style.color='';n.textContent='Got it -- press Save APRS settings.';},
  e=>{n.textContent='No location: '+e.message+' -- tap your location on the map instead.';},{enableHighAccuracy:true,timeout:15000});};
// v0.9.253: tap the map to set this station's position
function setLatLon(la,lo){$('aprs-lat').value=la.toFixed(4);$('aprs-lon').value=lo.toFixed(4);
 const n=$('aprs-gps-near');n.style.color='';n.textContent='Position '+la.toFixed(4)+', '+lo.toFixed(4)+' -- press Save APRS settings to keep it.';}
const PATHS=['WIDE1-1','WIDE1-1,WIDE2-1','WIDE1-1,WIDE2-2',''];
function setPath(v){v=(v||'').toUpperCase().replace(/\s/g,'');if(PATHS.includes(v)){$('aprs-pathsel').value=v;$('aprs-path').hidden=true;}
 else{$('aprs-pathsel').value='*';$('aprs-path').hidden=false;$('aprs-path').value=v;}}
function getPath(){const v=$('aprs-pathsel').value;return v==='*'?$('aprs-path').value.trim():v;}
$('aprs-pathsel').onchange=()=>{$('aprs-path').hidden=$('aprs-pathsel').value!=='*';};
function openConv(p){openPeer=p;$('chat-list').hidden=true;$('chat-conv').hidden=false;$('conv-title').textContent=p==='*NET'?'NET room':p;renderChat();$('msgs').scrollTop=1e9;}
$('b-back').onclick=()=>{openPeer=null;$('chat-list').hidden=false;$('chat-conv').hidden=true;};
$('b-newpeer').onclick=()=>{const p=$('newpeer').value.trim().toUpperCase();if(p){$('newpeer').value='';openConv(p);}};
$('b-send').onclick=()=>{const t=$('msgtext').value;if(t.trim()&&openPeer){act('chat_send',{to:openPeer,text:t});$('msgtext').value='';}};
$('msgtext').onkeydown=e=>{if(e.key==='Enter')$('b-send').click();};
$('b-cq').onclick=()=>act('chat_net',{kind:'cq',text:''});$('b-checkin').onclick=()=>act('chat_net',{kind:'checkin',text:''});
const FIELDS=[['modem_mode','Modem (SARA, or VARA FM through VerityRF)','select'],
 ['verityrf_path','VerityRF engine location (blank: SARA FM looks for it)','text'],
 ['vara_port','VARA port (Winlink Express / Pat / BPQ32 connect here; not the KISS port)','number'],
 ['vara_use_sara','Use SARA FM\'s sound card and PTT for VerityRF','check'],
 ['vara_remote','Allow Winlink programs on other computers to use the VARA port (no password on it)','check'],
 ['vara_drive','VARA drive level (dB, -30 to 0; VARA Tune saves one per station)','number'],
 ['vara_on_call','Auto: start VerityRF only when LinBPQ makes a VARA call (it stays connected)','check'],
 ['callsign','My callsign','text'],['modulation','Modulation','select'],['rx_gain_db','RX gain (dB)','number'],
 ['tx_level_pct','TX level (%)','number'],['tx_delay_ms','TX delay (ms)','number'],['input_device','Input device','select'],
 ['output_device','Output device','select'],['ptt','PTT','select'],['ra_board','RA-Board (CM108)','select'],
 ['serial_port','Serial port (RTS / DTR)','text'],['pi_gpio_pin','Pi GPIO pin (BCM)','number'],
 ['civ_address','CI-V radio or hex address','text'],['civ_baud','CI-V speed','number'],
 ['hamlib_host','rigctld host (for HAMLIB)','text'],['hamlib_port','rigctld port','number'],['dcd_mode','DCD mode','select'],
 ['gateway','This station is a gateway (one set of levels for every caller)','check'],['slow_pc_buffer','Slow PC mode: larger audio buffer, lighter window (buffer takes effect at Start)','check'],['no_coded_modes','No C modes: ask others not to send 16QAM / 64QAM Wide C here','check'],['digipeater','Digipeater on','check'],['digi_alias','Digipeater alias','text'],
 ['kiss_port','KISS TCP port (BPQ32 / Winlink Express)','number'],['remote_kiss','Allow KISS clients on other computers (a saved change restarts SARA FM)','check'],['kiss_allow','Allow from','text']];
function buildSetup(force){if(!S||(setupBuilt&&!force))return;const st=S.settings,op=S.options;
 $('setup').innerHTML=FIELDS.filter(f=>f[0] in st).map(([k,l,t])=>{const v=st[k];
  if(t==='select'){let o=(op[k]||[]).slice();if(v&&!o.includes(v))o.unshift(v);return `<label for="f-${k}">${l}</label><select id="f-${k}">${o.map(x=>`<option${x===v?' selected':''}>${esc(x)}</option>`).join('')}</select>`;}
  if(t==='check')return `<label><input type="checkbox" id="f-${k}"${v?' checked':''}> ${l}</label>`;
  return `<label for="f-${k}">${l}</label><input type="${t}" id="f-${k}" value="${esc(v)}">`;}).join('');
 const dl=op.serial_port||[];if(dl.length&&$('f-serial_port'))$('f-serial_port').setAttribute('placeholder',dl.join(', '));setupBuilt=true;}
$('b-save').onclick=()=>{const out={};FIELDS.forEach(([k,,t])=>{const el=$('f-'+k);if(!el)return;out[k]=t==='check'?el.checked:el.value;});
 if('vara_drive' in out){const d=Number(out.vara_drive);if(String(out.vara_drive).trim()===''||!(d>=-30&&d<=0)){alert('VARA drive level must be -30 to 0 dB, with the minus sign (e.g. -18).');return;}}
 act('set',{settings:out});setTimeout(()=>{setupBuilt=false;},800);};
$('b-win').onclick=()=>act(S&&S.window_shown?'hide_window':'show_window');
$('b-restart').onclick=()=>{if(confirm('Restart SARA FM? A Winlink session under way will be cut off.')){act('restart_app');powerNote('Restarting SARA FM -- this page comes back in about 15 seconds.');}};
$('b-reboot').onclick=()=>{if(confirm('Reboot the Pi? LinBPQ, SARA FM and the webmail all stop, and the radio is off the air for about a minute.')){act('reboot_pi');powerNote('Rebooting the Pi -- this page comes back in about a minute.');}};
$('b-quit').onclick=()=>{if(confirm('Close SARA FM on the PC? The radio goes off the air.'))act('quit');};
async function poll(){try{const r=await fetch('/api/state');S=await r.json();render();}catch(e){$('conn').textContent='no connection to SARA FM';}}
async function pollLog(){try{const r=await fetch('/api/log?since='+logSince);const j=await r.json();if(j.lines.length){const box=$('log');const atEnd=box.scrollTop+box.clientHeight>=box.scrollHeight-20;
 box.textContent+=j.lines.map(l=>l[1]+'  '+l[2]).join('\n')+'\n';logSince=j.lines[j.lines.length-1][0];
 if(box.textContent.length>200000)box.textContent=box.textContent.slice(-150000);if(atEnd)box.scrollTop=box.scrollHeight;}}catch(e){}}
poll();pollLog();
// v0.9.110: ask often enough to see a transmission begin. Idle, once a
// second is plenty and keeps a Raspberry Pi quiet.
let pollMs=0;
function schedulePoll(){const want=(S&&S.running)?350:1200;if(want===pollMs)return;pollMs=want;
 if(window._pt)clearInterval(window._pt);window._pt=setInterval(poll,want);}
schedulePoll();setInterval(schedulePoll,2000);setInterval(pollLog,2000);
</script></body></html>
"""
