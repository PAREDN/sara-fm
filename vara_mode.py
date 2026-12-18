# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""
vara_mode.py -- VARA FM through the VerityRF engine, as a second mode of
SARA FM (v0.9.194).

Why: PAREDN's 28 gateways run VARA FM. Field (DW1IRF -> 4I1JKA-10,
2026-12-11), the same five test messages that take SARA FM 5:50 took
VerityRF 4:47. Both have a fixed cost per session -- SARA FM's is SMALLER
(about 29 s against 41 s) -- and then VARA moves data about three times
faster (about 5,000 bps against 1,570 bps), because it sends large blocks
between turnarounds while AX.25 turns round every 7 frames. With VerityRF
a station reaches every gateway at that speed without the gateways
changing at all.

What this module does, and what it deliberately does not:
  - It finds VerityRF's engine (verityrf / verityrf.exe), starts it with
    "--fm wide|narrow", reads everything it prints, and stops it.
  - It does NOT write VerityRF's configuration. VerityRF keeps its own
    (sound card, PTT, host ports) in its own verityrf.toml, set up once with
    its own app -- the way DW1IRF ran it on the air. Its configuration keys
    are not published in full, and guessing a PTT or port key is how a radio
    ends up keyed, or BPQ32 attached to the wrong modem. check() collects
    what VerityRF itself reports (--help, --print-config, --list-devices,
    --list-hid) so the keys can be confirmed from a station report.
  - The radio and sound card belong to ONE modem at a time. The caller
    (sara_pingpong.App) stops SARA FM's own modem completely before
    starting this one, and the other way round.

Pure logic plus subprocess: no Tk, no audio. Tested against a fake engine.
"""

from __future__ import annotations

import collections
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Callable, Optional

MODE_SARA = "SARA"
MODE_VARA_WIDE = "VARA FM wide (VerityRF)"
MODE_VARA_NARROW = "VARA FM narrow (VerityRF)"
# v0.9.199: SARA, and VerityRF while a VARA program (a Winlink Express VARA FM
# session, Pat, BPQ32) is connected to the VARA port -- see vara_door
MODE_AUTO_WIDE = "Auto: SARA, or VARA FM wide for a VARA session"
MODE_AUTO_NARROW = "Auto: SARA, or VARA FM narrow for a VARA session"
MODES = (MODE_AUTO_NARROW, MODE_AUTO_WIDE, MODE_SARA, MODE_VARA_NARROW, MODE_VARA_WIDE)
# v0.9.202 (K6IRF): a fresh install runs Auto, VARA FM narrow -- what an
# ordinary FM radio and a volunteer's Winlink Express need
DEFAULT_MODE = MODE_AUTO_NARROW


def is_vara(mode: str) -> bool:
    """VerityRF all the time (not Auto)."""
    return mode in (MODE_VARA_WIDE, MODE_VARA_NARROW)


def is_auto(mode: str) -> bool:
    return mode in (MODE_AUTO_WIDE, MODE_AUTO_NARROW)


def bandwidth(mode: str) -> str:
    return "narrow" if mode in (MODE_VARA_NARROW, MODE_AUTO_NARROW) else "wide"


# ── finding the engine ───────────────────────────────────────────────

def exe_name(platform: str = sys.platform) -> str:
    return "verityrf.exe" if platform.startswith("win") else "verityrf"


def candidates(explicit: str, app_dir: str, env=None, platform: str = sys.platform,
               which: Callable[[str], Optional[str]] = shutil.which) -> list:
    """Where to look, in order. An explicit setting wins; then next to SARA
    FM (so a station can carry its own copy); then PATH; then where VerityRF's
    installers usually put it."""
    env = os.environ if env is None else env
    name = exe_name(platform)
    out = []
    if explicit:
        e = explicit.strip().strip('"')
        out.append(os.path.join(e, name) if os.path.isdir(e) else e)
    out += [os.path.join(app_dir, name), os.path.join(app_dir, "verityrf", name)]
    w = which(name) or (which("verityrf") if name != "verityrf" else None)
    if w:
        out.append(w)
    if platform.startswith("win"):
        for base in (env.get("LOCALAPPDATA"), env.get("ProgramFiles"), env.get("ProgramFiles(x86)")):
            if base:
                for sub in ("VerityRF", os.path.join("Programs", "VerityRF"), "VerityRF Modem"):
                    out.append(os.path.join(base, sub, name))
    else:
        home = env.get("HOME", "")
        out += ["/usr/local/bin/verityrf", "/usr/bin/verityrf", "/opt/verityrf/verityrf"]
        if home:
            out.append(os.path.join(home, ".local", "bin", "verityrf"))
    seen, uniq = set(), []
    for p in out:
        if p and p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def find_engine(explicit: str, app_dir: str, env=None, platform: str = sys.platform,
                which=shutil.which, is_file: Callable[[str], bool] = os.path.isfile) -> Optional[str]:
    for p in candidates(explicit, app_dir, env, platform, which):
        if is_file(p):
            return p
    return None


def build_command(exe: str, mode: str, config: str = "", extra=None) -> list:
    cmd = [exe, "--fm", bandwidth(mode)]
    if config:
        cmd += ["--config", config]
    return cmd + list(extra or [])


def command_text(cmd: list) -> str:
    """The command line as one could type it: names with spaces quoted."""
    return " ".join(f'"{c}"' if (" " in str(c) or not str(c)) else str(c) for c in cmd)


# ── SARA FM's settings, as VerityRF's command line (v0.9.195) ────────
#
# Every option here is from VerityRF 0.1.28's own --help (DU3FS,
# 2026-12-11), not from guesses at its configuration file:
#   --no-config        use no config file -- only what SARA FM passes
#   --port P           command port (data port: the next one)
#   --bind ADDR        command/data/KISS ports; 0.0.0.0 by default, with NO
#                      password -- anyone who can reach the PC could key the
#                      radio -- so 127.0.0.1 unless the operator allows more
#   --kiss 0           KISS off: in VARA mode SARA FM's own KISS is stopped,
#                      and VerityRF's would send VARA broadcasts if BPQ32
#                      found it on SARA FM's old port
#   --status-bind      VerityRF's web page, kept on this machine
#   --new-client replace   BPQ32 restarted reconnects without being refused
#   --input/--output   cpal device names (--list-devices: "cpal source: ...")
#   --ptt cm108|serial|vox|rigctld, --cm108 VID:PID|path, --cm108-gpio N,
#   --serial PORT, --rigctld HOST:PORT, --ptt-max SECS
# Two settings have no command-line option, so they go through the
# VERITYRF_<SECTION>_<KEY> environment variable every config key has
# (v0.9.196, from DU3FS's --print-config):
#   [rig] serve = true, serve_bind = "0.0.0.0:4532" -- by default VerityRF
#     serves Hamlib's rigctld protocol, which can key the transmitter, on
#     rigctld's own port, on every interface, with no password: off
#     (VERITYRF_RIG_SERVE=false). SARA FM never uses it, and a station that
#     keys by HAMLIB needs that port for the real rigctld.
#   [ptt] serial_line = "rts" (lowercase) -- DTR is "dtr".

DEFAULT_VARA_PORT = 8300
DEFAULT_VARA_DRIVE = -18     # v0.9.208: VARA FM's drive level on PAREDN's DX1PRD interfaces
PTT_MAX_S = 30
_RE_DEV = re.compile(r"^\s*(\w+)\s+(source|sink):\s*(.+?)\s*$")
_RE_GPIO = re.compile(r"GPIO\s*(\d)", re.I)


def parse_devices(text: str) -> tuple:
    """VerityRF's --list-devices -> ([input names], [output names])."""
    srcs, sinks = [], []
    for ln in clean(text or "").splitlines():
        m = _RE_DEV.match(ln)
        if m:
            (srcs if m.group(2) == "source" else sinks).append(m.group(3))
    return srcs, sinks


def resolve_device(name: str, candidates: list) -> Optional[str]:
    """SARA FM's device name -> VerityRF's, or None if it isn't there or
    can't be told apart. An exact match wins; otherwise one name a prefix of
    the other (PortAudio cuts Windows names at 31 characters)."""
    if not name:
        return None
    n = _norm(name)
    exact = [c for c in candidates if _norm(c) == n]
    if len(exact) == 1:
        return exact[0]
    pre = [c for c in candidates if same_device(name, c)]
    if len(pre) == 1:
        return pre[0]
    return alsa_device(name, candidates)          # v0.9.224: the Pi


_RE_HW = re.compile(r"\(hw:(\d+),(\d+)\)")


def _alsa_card_id(card: int, root: str = "/proc/asound"):
    try:
        with open(os.path.join(root, f"card{int(card)}", "id"), encoding="ascii") as fh:
            return fh.read().strip() or None
    except OSError:
        return None


def alsa_device(name: str, candidates: list, card_id=_alsa_card_id):
    """v0.9.224 (the Pi, DW3IRF): SARA FM's PortAudio name on Linux --
    "USB Audio Device: - (hw:2,0)" -- -> VerityRF's ALSA name for the same
    card. ALSA names it by the card's id ("plughw:CARD=Device,DEV=0"), not
    its number, so the number is looked up in /proc/asound. plughw first: it
    converts the sample rate, as PortAudio does for SARA FM."""
    m = _RE_HW.search(name or "")
    if not m:
        return None
    cid = card_id(int(m.group(1)))
    if not cid:
        return None
    dev = m.group(2)
    for pre in ("plughw", "hw", "sysdefault"):
        want = f"{pre}:CARD={cid},DEV={dev}" if pre != "sysdefault" else f"sysdefault:CARD={cid}"
        hit = [c for c in candidates if c.strip().lower() == want.lower()]
        if hit:
            return hit[0]
    return None


def cm108_device_arg(path, boards: list) -> tuple:
    """The --cm108 value for SARA FM's RA-Board: its USB id when no other
    board shares it (stable when Windows renumbers -- see
    ptt.follow_renumbered), else a /dev/hidraw path; otherwise refuse. A wrong
    guess keys the OTHER radio -- on a gateway, VARA FM's or SARA FM's.
    boards: [(path, vendor_id, product_id)] (ptt.cm108_usb_ids)."""
    me = [b for b in boards if b[0] == path]
    if not me:
        return None, "the RA-Board chosen in SARA FM is not on USB now (Settings > Devices > Detect)"
    vid, pid = me[0][1], me[0][2]
    if sum(1 for b in boards if (b[1], b[2]) == (vid, pid)) == 1:
        return f"{vid:04x}:{pid:04x}", None
    p = path.decode("utf-8", "replace") if isinstance(path, bytes) else str(path)
    if p.startswith("/dev/hidraw"):
        return p, None
    # v0.9.217 (K6IRF: the radio's RA-Board and a CM108 for the PC's speakers, both 0d8c:0012):
    # on Windows VerityRF opens a board by the same hidapi path SARA FM sees (cm108.rs, open_path).
    # It names the USB port, so it holds while the board stays in the same socket.
    if p.startswith("\\\\?\\") and "HID#" in p.upper():
        return p, None
    return None, (f"{len(boards)} RA-Boards share the USB id {vid:04x}:{pid:04x}, so VerityRF can't be "
                  f"told which one keys this radio. Untick \"Use SARA FM's sound card and PTT\" and set "
                  f"VerityRF's PTT in its own settings.")


def sara_args(s: dict, devices_text: str, boards: list) -> tuple:
    """SARA FM's settings -> (VerityRF options, environment, problems).
    Nothing is started while there are problems: each says what to change.
    s: input_device, output_device, ptt, ra_board_path, gpio_label,
       serial_port, hamlib_host, hamlib_port, vara_port, vara_remote."""
    problems, env = [], {"VERITYRF_RIG_SERVE": "false"}
    # v0.9.208 (K6IRF): VerityRF's own drive level is -5 dB; VARA FM on the same
    # interface runs at -18 dB. 13 dB hotter over-deviates the transmitter, the
    # gateway hears it distorted, and the link sits at level 1. SARA FM hands
    # VerityRF the drive level set in Devices > Modem (VARA FM's scale, -30..0 dB).
    if s.get("vara_drive") not in (None, ""):
        try:
            drive = int(round(float(str(s["vara_drive"]).strip())))
            if not -30 <= drive <= 0:
                raise ValueError
            env["VERITYRF_MODEM_FM_DRIVE"] = str(drive)
        except ValueError:
            problems.append(f"VARA drive level \"{s['vara_drive']}\" must be a number from -30 to 0 dB "
                            f"(VARA FM's own, e.g. -18).")
    # v0.9.214 (K6IRF): SARA FM's TX delay is how long this radio needs between PTT and
    # audio (600 ms at DW1IRF, keyed over RemoteRig). VerityRF keys only 50 ms ahead by
    # default (ptt.lead), so the start of each transmission went out before the radio was on
    # the air: gateways heard VerityRF's pings 7 dB worse than VARA FM's (which has its own
    # TX Delay). VerityRF is handed the same lead (0-2 s).
    if s.get("tx_delay_ms") not in (None, ""):
        try:
            lead = max(0.0, min(2.0, float(str(s["tx_delay_ms"]).strip()) / 1000.0))
            env["VERITYRF_PTT_LEAD"] = f"{lead:.3f}"
        except ValueError:
            pass
    try:
        port = int(str(s.get("vara_port") or DEFAULT_VARA_PORT).strip())
        if not 1024 <= port <= 65534:
            raise ValueError
    except ValueError:
        problems.append(f"VARA port \"{s.get('vara_port')}\" must be a number from 1024 to 65534 "
                        f"(VARA FM's usual one is {DEFAULT_VARA_PORT}).")
        port = DEFAULT_VARA_PORT
    log_dir = s.get("log_dir")
    args = ["--no-config", "--port", str(port),
            "--bind", "0.0.0.0" if s.get("vara_remote") else "127.0.0.1",
            "--kiss", "0", "--status-bind", "127.0.0.1", "--new-client", "replace",
            "--ptt-max", str(PTT_MAX_S)]
    if s.get("status_port"):
        # v0.9.235: a second radio's VerityRF (VARA port 8400) has its own status
        # port (8420); VerityRF's default, 8320, is the first radio's
        args += ["--status-port", str(int(s["status_port"]))]
    if log_dir:
        args += ["--log", str(log_dir)]
    if sys.platform.startswith("linux") and s.get("rx_gain_db") not in (None, ""):
        # v0.9.230 (DW3IRF): on the Pi the interface's capture level is set low and SARA FM
        # makes up the rest in software (RX gain +24 dB), so VerityRF heard VARA pongs some
        # 20 dB down and decoded none ("no S/N"). It is handed SARA FM's RX gain as its own
        # input gain (VerityRF takes -20..+20 dB). Windows keeps its recording level set for
        # VARA, as VARA FM users have it, so nothing is added there.
        try:
            g = max(-20.0, min(20.0, float(str(s["rx_gain_db"]).strip())))
            env["VERITYRF_AUDIO_INPUT_GAIN_DB"] = f"{g:.1f}"
        except ValueError:
            pass
    if sys.platform.startswith("linux"):
        # v0.9.227 (DW3IRF): VerityRF's default on Linux is PulseAudio, which PAREDN's Pi build
        # leaves out ("Audio backend failed: not available in this build"). The device names SARA
        # FM hands it ("plughw:CARD=Device,DEV=0") are ALSA's, through cpal.
        args += ["--backend", "cpal"]
    srcs, sinks = parse_devices(devices_text)
    if not srcs and not sinks:
        problems.append("VerityRF listed no sound devices (verityrf --list-devices).")
    else:
        for label, name, cands, flag in (("input", s.get("input_device"), srcs, "--input"),
                                         ("output", s.get("output_device"), sinks, "--output")):
            got = resolve_device(name or "", cands)
            if got is None:
                problems.append(f"SARA FM's {label} device \"{name}\" isn't one VerityRF can be told "
                                f"apart: it lists {', '.join(cands) or 'none'}.")
            else:
                args += [flag, got]
    method = str(s.get("ptt") or "").upper()
    if s.get("ptt_via") and method != "VOX":
        # v0.9.226 (DW3IRF, the Pi): SARA FM keys the radio for VerityRF, through a small
        # rigctld-style PTT server of its own (ptt_server.py). On the Pi SARA FM opens the
        # RA-Board through libusb, which takes it from the kernel: no /dev/hidraw is left for
        # VerityRF ("PTT device '0d8c:0012' not found"). Any PTT SARA FM has (CM108, Pi GPIO,
        # RTS/DTR, CI-V, Hamlib) then works for VerityRF too, with VerityRF's own lead and tail.
        args += ["--ptt", "rigctld", "--rigctld", str(s["ptt_via"])]
        method = "VIA"
    if method == "VIA":
        pass
    elif method == "VOX":
        args += ["--ptt", "vox"]
    elif method == "CM108":
        dev, why = cm108_device_arg(s.get("ra_board_path"), boards)
        m = _RE_GPIO.search(str(s.get("gpio_label") or ""))
        if why:
            problems.append(why)
        elif not m:
            problems.append(f"GPIO pin \"{s.get('gpio_label')}\" not understood.")
        else:
            args += ["--ptt", "cm108", "--cm108", dev, "--cm108-gpio", m.group(1)]
    elif method in ("RTS", "DTR"):
        port_s = str(s.get("serial_port") or "").strip()
        if not port_s:
            problems.append("Pick the serial port for RTS / DTR PTT (Settings > Devices > Serial port).")
        else:
            args += ["--ptt", "serial", "--serial", port_s]
            if method == "DTR":
                env["VERITYRF_PTT_SERIAL_LINE"] = "dtr"
    elif method == "HAMLIB":
        args += ["--ptt", "rigctld", "--rigctld",
                 f"{s.get('hamlib_host') or '127.0.0.1'}:{s.get('hamlib_port') or 4532}"]
    elif method in ("CI-V", "CIV"):
        problems.append("VerityRF has no CI-V keying. For this radio choose HAMLIB (rigctld) in SARA FM, or "
                        "untick \"Use SARA FM's sound card and PTT\" and set the radio up in VerityRF itself "
                        "(its Hamlib support: --ptt hamlib with [rig]).")
    elif method in ("PI GPIO", "PIGPIO"):
        problems.append("VerityRF has no Raspberry Pi GPIO keying. Use an RA-Board (CM108), VOX or a serial "
                        "port's RTS for VARA mode, or untick \"Use SARA FM's sound card and PTT\".")
    else:
        problems.append(f"PTT method \"{s.get('ptt')}\" has no VerityRF equivalent.")
    return args, env, problems


# ── reading what it prints ───────────────────────────────────────────

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CALL = r"([A-Z0-9]{1,3}[0-9][A-Z0-9]{0,4}(?:-\d{1,2})?)"
_RE_SESSION = re.compile(r"\bdisconnected\b.*?\bTX:\s*(\d+)\s*Bytes.*?\bRX:\s*(\d+)\s*Bytes"
                         r".*?Session Time:\s*((?:\d+:)?\d+:\d+)", re.I)
_RE_CLIENT = re.compile(r"\b(Command|Data) port (\d+): client (\S+) (connected|disconnected)", re.I)
_RE_CONNECTED = re.compile(r"(?<![\w-])" + _CALL + r"\s+connected\b")
_RE_SNR = re.compile(r"(?:" + _CALL + r"\s+)?Average S/N:\s*([-+]?\d+(?:\.\d+)?)\s*dB", re.I)
_RE_DISC = re.compile(r"\bdisconnected\b|\bDISCONNECT command\b", re.I)
_RE_PROBLEM = re.compile(r"\b(error|failed|failure|panic(?:ked)?|cannot|can't|could not|unable|denied|"
                         r"address already in use|not found|no such)\b", re.I)


# v0.9.197, field (DU3FS): the engine's window shows only start-up lines;
# connects and sessions go to its activity log FILE, announced at start:
#   "activity log C:\\Users\\Admin\\AppData\\Roaming\\verityrf\\verityrf.log"
_RE_ACTIVITY_PATH = re.compile(r"\bactivity log\s+(\S.*?)\s*$")
# lines read from that file are interpreted from it alone -- were the window
# to repeat them, each session would be counted twice
FROM_FILE = ("connected", "session", "snr", "disconnected", "client")


def activity_log_path(line: str) -> Optional[str]:
    m = _RE_ACTIVITY_PATH.search(clean(line))
    return m.group(1) if m else None


def clean(line: str) -> str:
    return _ANSI.sub("", line).rstrip("\r\n")


def _secs(t: str) -> int:
    parts = [int(p) for p in t.split(":")]
    s = 0
    for p in parts:
        s = s * 60 + p
    return s


def parse_line(line: str) -> Optional[dict]:
    """One line VerityRF printed -> what happened, or None. Written from the
    activity log of DW1IRF's first session (2026-12-11); anything else it
    prints is kept and logged as-is, just not interpreted."""
    s = clean(line)
    m = _RE_CLIENT.search(s)
    if m:
        return {"kind": "client", "port_kind": m.group(1).lower(), "port": int(m.group(2)),
                "addr": m.group(3), "state": m.group(4).lower()}
    m = _RE_SESSION.search(s)
    if m:
        secs = _secs(m.group(3))
        tx, rx = int(m.group(1)), int(m.group(2))
        return {"kind": "session", "tx": tx, "rx": rx, "secs": secs,
                "bps": round(8 * (tx + rx) / secs) if secs else 0}
    m = _RE_SNR.search(s)
    if m:
        return {"kind": "snr", "call": m.group(1), "snr": float(m.group(2))}
    m = _RE_CONNECTED.search(s)
    if m and not re.search(r"\bclient\b", s, re.I):
        return {"kind": "connected", "call": m.group(1)}
    # trouble before a plain disconnect: "panicked at device disconnected"
    # is a crash, not a link coming down
    if _RE_PROBLEM.search(s):
        return {"kind": "problem", "text": s.strip()}
    if _RE_DISC.search(s):
        return {"kind": "disconnected"}
    return None


def session_text(s: dict) -> str:
    """One session, from its own 'session' event -- never 'the latest one':
    by the time the GUI reads an event, the engine may have finished another."""
    m, sec = divmod(s["secs"], 60)
    who = f" with {s['peer']}" if s.get("peer") else ""
    snr = f", S/N {s['snr']:.1f} dB" if s.get("snr") is not None else ""
    return (f"session{who}: sent {s['tx']} B, received {s['rx']} B in {m}:{sec:02d} "
            f"({s['bps']} bps{snr})")


class LineRate:
    """Log every interesting line, but not a flood of the rest: at most
    `limit` ordinary lines per `window` seconds, then one line saying how
    many were left out. The station report keeps what matters without a
    chatty engine pushing everything else out of it."""

    def __init__(self, limit: int = 30, window: float = 10.0, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._start = None
        self._n = 0
        self.dropped = 0

    def admit(self, important: bool) -> tuple:
        """-> (show this line, a 'left out' note to log first or None)"""
        now = self.clock()
        note = None
        if self._start is None or now - self._start >= self.window:
            if self.dropped:
                note = f"({self.dropped} more VerityRF lines in the last {self.window:.0f} s not shown)"
            self._start, self._n, self.dropped = now, 0, 0
        if important:
            return True, note
        self._n += 1
        if self._n <= self.limit:
            return True, note
        self.dropped += 1
        return False, note


# ── running it ───────────────────────────────────────────────────────

class VerityEngine:
    """One running VerityRF engine. Everything it prints, and its exit, are
    put on `events` (a queue) for the GUI thread to drain -- nothing here
    calls back into Tk."""

    GRACE_S = 2.5          # after the polite stop request, before terminating
    KILL_S = 2.0           # after terminating, before killing

    def __init__(self, exe: str, mode: str, config: str = "", extra_args=None, env=None,
                 popen=subprocess.Popen, clock=time.monotonic, platform: str = sys.platform):
        self.exe, self.mode, self.config = exe, mode, config
        self.cmd = build_command(exe, mode, config, extra_args)
        self.env = dict(env or {})
        self._popen, self.clock, self.platform = popen, clock, platform
        self.proc = None
        self.events: "queue.Queue" = queue.Queue()
        self.lines = collections.deque(maxlen=200)
        self.sessions = collections.deque(maxlen=50)
        self.peer: Optional[str] = None
        self.last_snr: Optional[float] = None
        self.clients: dict = {}
        self.problems = 0
        self.started_at: Optional[float] = None
        self.exit_code: Optional[int] = None
        self._stopping = False
        self._reader: Optional[threading.Thread] = None
        self.activity_path: Optional[str] = None
        self._tail: Optional[threading.Thread] = None
        self._tail_stop = threading.Event()
        self.live: Optional["StatusStream"] = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.exit_code is None

    def start(self):
        kw = dict(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if self.env:
            kw["env"] = dict(os.environ, **self.env)
        if self.platform.startswith("win"):
            # no console window popping up (and see stop() on why there is
            # no Ctrl-Break)
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        self.proc = self._popen(self.cmd, **kw)
        self.job_problem = kill_with_us(self.proc) if self.platform.startswith("win") else None
        self.started_at = self.clock()
        self._reader = threading.Thread(target=self._read, name="verityrf-reader", daemon=True)
        self._reader.start()

    def _read(self):
        out = self.proc.stdout
        try:
            for raw in iter(out.readline, b""):
                line = clean(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)
                if line.strip():
                    self._feed(line)
        except (OSError, ValueError):
            pass
        rc = self.proc.wait()
        self._end_follow()                 # its last activity lines first, then the exit
        self.exit_code = rc
        self.events.put(("exit", rc, self._stopping))

    def _feed(self, line: str, source: str = "stdout"):
        if source == "stdout" and self._tail is None:
            path = activity_log_path(line)
            if path:
                self.follow(path)
        ev = parse_line(line)
        if source == "stdout" and self._tail is not None and ev and ev["kind"] in FROM_FILE:
            ev = None
        self.lines.append(line)
        if ev:
            k = ev["kind"]
            if k == "connected":
                self.peer = ev["call"]
            elif k == "snr":
                self.last_snr = ev["snr"]
            elif k == "session":
                ev = dict(ev, peer=self.peer, snr=self.last_snr)
                self.sessions.append(ev)
                self.peer = None
            elif k == "disconnected":
                pass
            elif k == "client":
                self.clients[ev["port_kind"]] = ev["state"] == "connected"
            elif k == "problem":
                self.problems += 1
        self.events.put(("line", line, ev))

    TAIL_EVERY_S = 0.5

    def follow(self, path: str):
        """Read the activity log as VerityRF writes it: new lines only (what
        was there before this start is an old run), through rotation
        (log.max_mb / keep: the file starts again smaller)."""
        self.activity_path = path
        self._tail_stop.clear()
        self._tail = threading.Thread(target=self._follow, args=(path,), name="verityrf-activity",
                                      daemon=True)
        self._tail.start()

    def _follow(self, path: str):
        pos, buf = None, b""
        try:
            pos = os.path.getsize(path)     # what is there already is an earlier run's
        except OSError:
            pos = 0                         # not there yet: everything in it will be new
        while True:
            stopping = self._tail_stop.is_set()
            try:
                size = os.path.getsize(path)
            except OSError:
                size = None
            if size is not None:
                if pos is None:
                    pos = size
                elif size < pos:            # rotated or emptied: the new file from its start
                    pos, buf = 0, b""
                if size > pos:
                    try:
                        with open(path, "rb") as fh:
                            fh.seek(pos)
                            data = fh.read()
                            pos = fh.tell()
                    except OSError:
                        data = b""
                    buf += data
                    *done, buf = buf.split(b"\n")
                    for raw in done:
                        line = clean(raw.decode("utf-8", "replace"))
                        if line.strip():
                            self._feed(line, source="activity")
            if stopping:
                return
            self._tail_stop.wait(self.TAIL_EVERY_S)

    def stop(self, wait=time.sleep) -> str:
        """Stop it: politely first, then terminate, then kill. Returns how it
        ended -- 'polite', 'terminated', 'killed', or 'not running'."""
        p = self.proc
        if p is None or p.poll() is not None:
            return "not running"
        self._stopping = True
        if self.platform.startswith("win"):
            # Straight to terminate. There is no console to send Ctrl-Break
            # to (SARA FM's window has none, and VerityRF runs without one),
            # and a Ctrl-Break aimed at a process group that is not on the
            # caller's console can be delivered to EVERY process on it
            # instead -- from a Command Prompt, SARA FM itself, or the test
            # run of build_exe.bat. VerityRF cannot release its PTT when
            # terminated; SARA FM does it afterwards (ptt.release_line).
            how, grace = "terminated", False
        else:
            try:
                p.send_signal(signal.SIGINT)
            except (OSError, ValueError):
                pass
            how, grace = "polite", True
        if not grace or not self._wait_exit(p, self.GRACE_S):
            how = "terminated"
            try:
                p.terminate()
            except OSError:
                pass
            if not self._wait_exit(p, self.KILL_S):
                how = "killed"
                try:
                    p.kill()
                except OSError:
                    pass
                self._wait_exit(p, self.KILL_S)
        if self._reader is not None:
            self._reader.join(timeout=2.0)
        self._end_follow()
        return how

    def watch_status(self, port: int = None) -> "StatusStream":
        """v0.9.198: live readings from VerityRF's status port."""
        self.live = StatusStream(port or DEFAULT_STATUS_PORT).start()
        return self.live

    def _end_follow(self):
        """One last read (the session summary is often the last line written),
        then stop following -- the activity file and the status port."""
        live, self.live = self.live, None
        if live is not None:
            live.stop()
        if self._tail is not None:
            self._tail_stop.set()
            self._tail.join(timeout=2.0)

    @staticmethod
    def _wait_exit(p, secs: float) -> bool:
        try:
            p.wait(timeout=secs)
            return True
        except subprocess.TimeoutExpired:
            return False

    def status_text(self) -> str:
        if self.proc is None:
            return "not started"
        if not self.running:
            return f"stopped (exit code {self.exit_code})"
        if self.peer:
            return f"connected to {self.peer}"
        if self.clients.get("command"):
            return "ready (Winlink program attached)"
        return "running, waiting for a Winlink program to attach"

    def last_session_text(self) -> str:
        if not self.sessions:
            return ""
        return "last " + session_text(self.sessions[-1])


class Restarts:
    """When VerityRF quits by itself: start it again, but not forever --
    3 restarts in 10 minutes, then leave it stopped and say so. A station
    nobody is watching gets its modem back after a crash; one that crashes
    on start does not thrash."""

    def __init__(self, limit: int = 3, window: float = 600.0, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._times = collections.deque()

    def allow(self) -> bool:
        now = self.clock()
        while self._times and now - self._times[0] > self.window:
            self._times.popleft()
        if len(self._times) >= self.limit:
            return False
        self._times.append(now)
        return True


# ── no orphans (v0.9.199) ────────────────────────────────────────────
# K6IRF, 2026-12-12: a SARA FM ended from Task Manager left its VerityRF
# running, alone, on the radio's sound card and PTT. Winlink Express's VARA
# session then worked through it, while the SARA FM it opened showed nothing.
# Windows does not end a program's children with it; a job object that is
# closed when SARA FM ends does.

_JOB = None


def kill_with_us(proc) -> Optional[str]:
    """Windows: VerityRF ends when this SARA FM ends, however it ends.
    -> None, or why it could not be arranged (then the sweep at the next
    start is the backstop)."""
    global _JOB
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        if _JOB is None:
            class Basic(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class Io(ctypes.Structure):
                _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]

            class Ext(ctypes.Structure):
                _fields_ = [("Basic", Basic), ("Io", Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]
            job = k.CreateJobObjectW(None, None)
            if not job:
                return f"CreateJobObject failed ({ctypes.get_last_error()})"
            info = Ext()
            info.Basic.LimitFlags = 0x2000                     # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                return f"SetInformationJobObject failed ({ctypes.get_last_error()})"
            _JOB = job                                         # kept open for SARA FM's whole life
        if not k.AssignProcessToJobObject(_JOB, int(proc._handle)):
            return f"AssignProcessToJobObject failed ({ctypes.get_last_error()})"
    except Exception as e:
        return str(e)
    return None


SARA_SIGNATURE = ("--no-config", "--new-client", "--status-bind")


def find_orphans(procs: list) -> list:
    """VerityRF engines a SARA FM started (its options give it away) whose
    SARA FM is gone. procs: [{pid, ppid, name, cmd, created}] (created: any
    number that grows with time). A VerityRF that BPQ32 or the VerityRF app
    started, or one whose SARA FM is still running (a second SARA FM on the
    same PC), is left alone."""
    by_pid = {p["pid"]: p for p in procs}
    out = []
    for p in procs:
        if not str(p.get("name", "")).lower().startswith("verityrf"):
            continue
        cmd = p.get("cmd") or ""
        if not all(sig in cmd for sig in SARA_SIGNATURE):
            continue
        parent = by_pid.get(p.get("ppid"))
        reused = (parent is not None and parent.get("created") is not None and p.get("created") is not None
                  and parent["created"] > p["created"])        # the number went to a later program
        if parent is None or reused:
            out.append(p)
    return out


_PS_LIST = ("Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,CommandLine,"
            "@{n='Created';e={if($_.CreationDate){$_.CreationDate.ToFileTimeUtc()}else{0}}} | "
            "ConvertTo-Json -Compress")


def list_processes(run=subprocess.run, platform: str = sys.platform) -> list:
    if platform.startswith("win"):
        try:
            r = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_LIST], capture_output=True,
                    timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            data = json.loads((r.stdout or b"[]").decode("utf-8", "replace") or "[]")
        except Exception:
            return []
        if isinstance(data, dict):
            data = [data]
        return [{"pid": d.get("ProcessId"), "ppid": d.get("ParentProcessId"), "name": d.get("Name") or "",
                 "cmd": d.get("CommandLine") or "", "created": d.get("Created")} for d in data]
    out = []
    for pid in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/stat") as fh:
                st = fh.read()
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmd = fh.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
        except OSError:
            continue
        name = st[st.find("(") + 1:st.rfind(")")]
        rest = st[st.rfind(")") + 2:].split()
        out.append({"pid": int(pid), "ppid": int(rest[1]), "name": name, "cmd": cmd, "created": int(rest[19])})
    return out


def stop_orphans(procs=None, kill=None) -> list:
    """Stop them. -> [(pid, command line, error or None)]."""
    procs = list_processes() if procs is None else procs
    kill = kill or (lambda pid: os.kill(pid, signal.SIGTERM))
    done = []
    for p in find_orphans(procs):
        try:
            kill(p["pid"])
            done.append((p["pid"], p["cmd"], None))
        except Exception as e:
            done.append((p["pid"], p["cmd"], str(e)))
    return done


# ── live readings from VerityRF's status port (v0.9.198) ─────────────
# K6IRF, 2026-12-11, VerityRF 0.1.28: GET /events on the status port (8320)
# is a server-sent event stream -- "spectrum" ~20/s (the waterfall),
# "status" ~4/s (snr, bitrate_rx/tx, peer, state, ptt, level_db, sense...),
# "system" every 2 s, and "log", "light" and "constellation" as they happen.
# /api answers "not found". Bound to 127.0.0.1 it asks for no token.

DEFAULT_STATUS_PORT = 8320
# v0.9.200, field (K6IRF): VARA FM runs to ~25 kbps (wide) -- the needle sat
# at SPEED's 3k end stop. The scale grows to fit, never shrinks while VerityRF
# runs, and goes back to SARA's when it stops.
SPEED_SCALES = ((3000, (0, 500, 1000, 1500, 2000, 2500, 3000)),
                (6000, (0, 1000, 2000, 3000, 4000, 5000, 6000)),
                (12500, (0, 2500, 5000, 7500, 10000, 12500)),
                (25000, (0, 5000, 10000, 15000, 20000, 25000)))


def speed_scale(bps, current_hi: float = 3000) -> tuple:
    """-> (hi, majors): the smallest scale that shows bps, no smaller than now."""
    for hi, majors in SPEED_SCALES:
        if hi >= current_hi and (bps or 0) <= hi:
            return hi, majors
    return SPEED_SCALES[-1]
LIVE_STALE_S = 2.0
_RE_BITRATE = re.compile(r"\((\d+)\)\s*(\d+)\s*bps")


def parse_bitrate(text) -> tuple:
    """"(1)  566 bps RX" -> (1, 566); (None, None) if it isn't that."""
    m = _RE_BITRATE.search(text or "")
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def parse_sse(lines, want=("status",)):
    """Server-sent events -> (event, data dict). Only the kinds in want are
    decoded: the spectrum alone is ~100 kB a second of JSON."""
    event, data = None, []
    for raw in lines:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        line = line.rstrip("\r\n")
        if not line:
            if event in want and data:
                try:
                    yield event, json.loads("\n".join(data))
                except ValueError:
                    pass
            event, data = None, []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:") and event in want:
            data.append(line[5:].lstrip())


def live_view(st: dict) -> dict:
    """One status event -> what SARA FM's gauges and lamps show."""
    lvl_rx, bps_rx = parse_bitrate(st.get("bitrate_rx"))
    lvl_tx, bps_tx = parse_bitrate(st.get("bitrate_tx"))
    sense = st.get("sense") or {}
    linked = st.get("state") == "linked"
    return {"linked": linked, "peer": st.get("peer") if linked else None,
            "snr": st.get("snr"), "bps": max([b for b in (bps_rx, bps_tx) if b] or [0]) or None,
            # v0.9.215 (K6IRF: "VARA lvl" stuck at 1 at full speed): the level of the direction
            # carrying the data -- the faster one. Sending, the station's answers are short
            # acknowledgements that stay at level 1 while our own level climbs.
            "speed_level": (lvl_tx if (bps_tx or 0) > (bps_rx or 0) else lvl_rx) or lvl_rx or lvl_tx,
            "ptt": bool(st.get("ptt")),
            "rx": bool(sense.get("vara") or sense.get("busy")) and not st.get("ptt"),
            "level_db": st.get("level_db"), "bw": st.get("fm_bw"),
            "rx_bytes": st.get("rx_bytes"), "tx_bytes": st.get("tx_bytes")}


class Delivered:
    """v0.9.201: VerityRF's byte counts -> delivered bps, measured the way
    SARA FM's own SPEED is (throughput.ThroughputMeter, each direction, the
    faster shown). VARA's "(3) 2400 bps" is its speed level's rate while
    sending; this is what actually got through, pauses and all.

    K6IRF's capture: tx_bytes counts what the program handed VerityRF
    (8969 at once, a whole message) and "buffer" what is still waiting
    (187) -- so sent = tx_bytes - buffer. rx_bytes is what VerityRF handed
    the program. Both start again with each link (link_t0)."""

    def __init__(self, clock=time.time):
        import throughput
        self.clock = clock
        self.rx, self.tx = throughput.ThroughputMeter(), throughput.ThroughputMeter()
        self._last = None
        self._link = None

    def update(self, st: dict) -> Optional[float]:
        now = self.clock()
        rx, tx = st.get("rx_bytes"), st.get("tx_bytes")
        if st.get("state") != "linked" or rx is None or tx is None:
            self._last = None
            return None
        sent = max(0, int(tx) - int(st.get("buffer") or 0))
        link = (st.get("peer"), st.get("link_t0"))
        if self._last is None or link != self._link or rx < self._last[0] or sent < self._last[1]:
            self.rx.reset(now)
            self.tx.reset(now)
            self._last, self._link = (rx, sent), link
            return 0.0
        drx, dtx = rx - self._last[0], sent - self._last[1]
        if drx:
            self.rx.add(drx, now)
        if dtx:
            self.tx.add(dtx, now)
        self._last = (rx, sent)
        return max(self.rx.rate_bps(now), self.tx.rate_bps(now))


def speed_caption(delivered: Optional[float], view: dict) -> str:
    lvl = f"VARA lvl {view['speed_level']}" if view.get("speed_level") else "VARA"
    nominal = f" ({view['bps']})" if view.get("bps") else ""
    if delivered is None:
        return f"{lvl}{nominal}"
    return f"{delivered:,.0f} bps delivered \u00b7 {lvl}{nominal}"


class StatusStream:
    """Follows VerityRF's /events on 127.0.0.1 in a thread and keeps the
    latest status event. Reconnects (VerityRF restarting); never raises."""
    RETRY_S = 3.0
    FIRST_RETRY_S = 0.4       # v0.9.232: VerityRF's status port opens ~1 s after start; a 5 s VARA
                              # ping was over before the 3 s retry, so the RX gauge never moved
    FIRST_FOR_S = 15.0
    READ_TIMEOUT_S = 2.0      # VerityRF sends a status every 0.25 s: silence this long means start again

    def __init__(self, port: int = DEFAULT_STATUS_PORT, host: str = "127.0.0.1", clock=time.monotonic):
        self.url = f"http://{host}:{int(port)}/events"
        self.clock = clock
        self.latest: Optional[dict] = None
        self.latest_at: Optional[float] = None
        self.error: Optional[str] = None      # last failure, for the log (once)
        self.connected = False
        self._stop = threading.Event()
        self._resp = None
        self._thread = threading.Thread(target=self._run, name="verityrf-status", daemon=True)
        self.ever_connected = False
        self._t0 = clock()

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        r = self._resp
        if r is not None:
            try:                                  # wake a read blocked in the other thread
                r.fp.raw._sock.shutdown(2)
            except Exception:
                pass
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def fresh(self) -> Optional[dict]:
        if self.latest is None or self.latest_at is None:
            return None
        return self.latest if self.clock() - self.latest_at < LIVE_STALE_S else None

    def _run(self):
        import urllib.request
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never a proxy
        while not self._stop.is_set():
            try:
                self._resp = opener.open(urllib.request.Request(
                    self.url, headers={"Accept": "text/event-stream"}), timeout=self.READ_TIMEOUT_S)
                self.connected, self.error = True, None
                self.ever_connected = True
                for _, st in parse_sse(self._resp):
                    self.latest, self.latest_at = st, self.clock()
                    if self._stop.is_set():
                        break
            except Exception as e:
                if not self._stop.is_set() and not (self.latest is not None and "timed out" in str(e)):
                    self.error = str(e) or e.__class__.__name__
            finally:
                self.connected = False
                r, self._resp = self._resp, None
                if r is not None:
                    try:
                        r.close()
                    except Exception:
                        pass
            quick = not self.ever_connected and self.clock() - self._t0 < self.FIRST_FOR_S
            self._stop.wait(self.FIRST_RETRY_S if quick else self.RETRY_S)


# ── Check VerityRF ───────────────────────────────────────────────────

CHECK_FLAGS = ("--help", "--print-config", "--print-env-vars", "--list-devices", "--list-hid")
SARA_ENV_NAMES = ("VERITYRF_RIG_SERVE", "VERITYRF_PTT_SERIAL_LINE", "VERITYRF_MODEM_FM_DRIVE",
                  "VERITYRF_PTT_LEAD", "VERITYRF_AUDIO_INPUT_GAIN_DB")
CHECK_MAX_LINES = 80


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", name or "").strip().lower()


def same_device(sara_name: str, other: str) -> bool:
    """SARA FM's names come from PortAudio, which cuts Windows names at 31
    characters ("Microphone (USB PnP Sound Devic"); VerityRF shows them
    whole. One a prefix of the other, ignoring case and spacing, is a match."""
    a, b = _norm(sara_name), _norm(other)
    if not a or not b:
        return False
    return a.startswith(b) or b.startswith(a)


def _toml(text: str):
    try:
        import tomllib
    except ImportError:          # Python < 3.11
        return None
    try:
        return tomllib.loads(text)
    except Exception:
        return None


def _walk(d, prefix=""):
    if isinstance(d, dict):
        for k, v in d.items():
            yield from _walk(v, f"{prefix}.{k}" if prefix else str(k))
    else:
        yield prefix, d


def analyse_config(text: str, sara: dict) -> list:
    """Warnings from comparing VerityRF's --print-config with SARA FM's
    settings. `sara`: input_device, output_device, ptt, kiss_port."""
    warn = []
    kiss = str(sara.get("kiss_port") or "").strip()
    cfg = _toml(text)
    if cfg is not None:
        flat = dict(_walk(cfg))
        for key, val in flat.items():
            k = key.lower()
            if "kiss" in k and kiss and str(val) == kiss:
                warn.append(f"VerityRF's KISS port ({key} = {val}) is SARA FM's KISS port too. In VARA "
                            f"mode BPQ32 would attach to VerityRF there and send VARA broadcasts. Change "
                            f"one of them, or turn VerityRF's KISS off.")
        for which, sk in (("input", "input_device"), ("output", "output_device")):
            mine = sara.get(sk) or ""
            theirs = [v for k, v in flat.items() if k.lower() in (f"audio.{which}",)]
            if theirs and mine and isinstance(theirs[0], str) and theirs[0].strip() \
                    and not same_device(mine, theirs[0]):
                warn.append(f"VerityRF's {which} device is \"{theirs[0]}\" but SARA FM's is \"{mine}\". "
                            f"They must be the same sound card, or VARA mode uses a different radio.")
        if flat.get("rig.serve") is True:
            bind = str(flat.get("rig.serve_bind", ""))
            warn.append(f"VerityRF serves Hamlib's rigctld protocol on {bind or 'its default address'} "
                        f"([rig] serve = true): that can key the transmitter, it has no password, and "
                        + ("it is open to the network. " if bind.startswith("0.0.0.0") else "")
                        + "With \"Use SARA FM's sound card and PTT\" SARA FM turns it off; on VerityRF's own "
                        "settings, set serve = false under [rig].")
        method = str(flat.get("ptt.method", "")).lower()
        sp = str(sara.get("ptt") or "").upper()
        if method:
            ok = ((sp == "CM108" and ("cm108" in method or "hid" in method))
                  or (sp in ("RTS", "DTR") and ("serial" in method or sp.lower() in method))
                  or (sp == "VOX" and "vox" in method)
                  or (sp in ("HAMLIB", "CIV") and ("rigctld" in method or "hamlib" in method)))
            if not ok:
                warn.append(f"VerityRF keys the radio with ptt.method = \"{method}\", SARA FM with {sp}. "
                            f"Check that both key the same radio.")
    else:
        # not TOML (or no tomllib): the one clash worth catching by eye
        for ln in text.splitlines():
            if "kiss" in ln.lower() and kiss and re.search(r"\b" + re.escape(kiss) + r"\b", ln):
                warn.append(f"VerityRF's configuration mentions KISS on port {kiss}, SARA FM's KISS port: "
                            f"\"{ln.strip()}\". In VARA mode BPQ32 could attach to the wrong modem.")
    return warn


def list_devices(exe: str, run=subprocess.run, timeout: float = 15.0, platform: str = sys.platform) -> str:
    """VerityRF's --list-devices output ('' if it couldn't be run)."""
    kw = {}
    if platform.startswith("win"):
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        r = run([exe, "--list-devices"], capture_output=True, timeout=timeout, **kw)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    text = (r.stdout or b"") + (r.stderr or b"")
    return clean(text.decode("utf-8", "replace") if isinstance(text, bytes) else text)


def check(exe: str, sara: dict, run=subprocess.run, timeout: float = 20.0,
          platform: str = sys.platform, outputs: Optional[dict] = None) -> list:
    """Run VerityRF's own reporting options and return lines for the log and
    the station report: what it printed for each, then any clash found."""
    out = [f"VerityRF engine: {exe}"]
    cfg_text = env_text = ""
    kw = {}
    if platform.startswith("win"):
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    for flag in CHECK_FLAGS:
        try:
            r = run([exe, flag], capture_output=True, timeout=timeout, **kw)
            text = (r.stdout or b"") + (r.stderr or b"")
            text = text.decode("utf-8", "replace") if isinstance(text, bytes) else text
            text = clean(text)
            rc = r.returncode
        except subprocess.TimeoutExpired:
            out.append(f"--- verityrf {flag}: no answer in {timeout:.0f} s")
            continue
        except OSError as e:
            out.append(f"--- verityrf {flag}: could not run it ({e})")
            continue
        lines = [l for l in text.splitlines()]
        more = len(lines) - CHECK_MAX_LINES
        out.append(f"--- verityrf {flag}  (exit code {rc})")
        out += ["    " + l for l in lines[:CHECK_MAX_LINES]]
        if more > 0:
            out.append(f"    ... {more} more lines")
        if flag == "--print-config":
            cfg_text = text
        if flag == "--print-env-vars":
            env_text = text
        if outputs is not None:
            outputs[flag] = text
    warnings = analyse_config(cfg_text, sara) if cfg_text else []
    if env_text:
        for name in SARA_ENV_NAMES:
            if name not in env_text:
                warnings.append(f"This VerityRF doesn't list {name}, which SARA FM uses to set it -- tell the "
                                f"SARA FM developers which version this is (verityrf --version).")
    if warnings:
        out.append("Problems found:")
        out += ["  - " + w for w in warnings]
    elif cfg_text:
        out.append("No clash found between VerityRF's configuration and SARA FM's.")
    return out
