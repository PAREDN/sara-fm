"""VerityRF gateway setup (v0.9.197) -- the logic, without Tk.

A gateway's BPQ32 starts verityrf.exe itself with no options (DU3FS,
2026-12-11), so everything VerityRF needs must be in its own settings file,
%APPDATA%\\verityrf\\verityrf.toml. Getting that file right by hand took an
afternoon at DU3FS. Two radios, two "USB PnP Sound Device"s, two RA-Boards,
and VerityRF's defaults open its ports to the whole network.

This module:
  * finds the radio's sound card and RA-Board by what disappears and comes
    back when its USB plug is pulled and put back (no guessing between "2-"
    and no-number, or 013a and 013c);
  * writes the file with the settings DU3FS ended up with -- ports on this
    PC only, VerityRF's KISS port off (BPQ32 uses the VARA port), its rig
    control server off (it can key the transmitter);
  * keeps a copy of any file it replaces;
  * reads the file back through VerityRF itself (--print-config) to prove
    it took.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from typing import Optional

import vara_mode as vm

INSTALL_DIR_WIN = r"C:\VerityRF"
BANDWIDTHS = ("wide", "narrow")
GPIOS = (1, 2, 3, 4)


# ── finding the radio by unplugging it ───────────────────────────────

def snapshot(devices_text: str, boards: list) -> dict:
    """What is on this PC now: VerityRF's --list-devices output and the
    RA-Boards SARA FM sees ([(path, vid, pid)], ptt.cm108_usb_ids)."""
    srcs, sinks = vm.parse_devices(devices_text)
    return {"inputs": srcs, "outputs": sinks, "boards": list(boards or [])}


def found(unplugged: dict, plugged: dict) -> dict:
    """What came back when the radio's interface was plugged in again --
    named as it is NOW (Windows may give it a new number)."""
    def new(key, ident=lambda x: x):
        had = {ident(x) for x in unplugged.get(key, [])}
        return [x for x in plugged.get(key, []) if ident(x) not in had]
    return {"inputs": new("inputs"), "outputs": new("outputs"),
            "boards": new("boards", ident=lambda b: b[0])}


def choose(diff: dict, plugged: dict) -> tuple:
    """-> (settings, problems). settings has input, output, cm108_device
    (only what could be told for certain). A problem says what to do."""
    s, problems = {}, []
    for key, what in (("inputs", "microphone (input)"), ("outputs", "speaker (output)")):
        got = diff.get(key, [])
        if len(got) == 1:
            s[key[:-1]] = got[0]
        elif not got:
            problems.append(f"No {what} came back when the interface was plugged in. Was it the radio's "
                            f"USB plug? Wait until Windows has found it before pressing the second button.")
        else:
            problems.append(f"More than one {what} came back ({', '.join(got)}). Unplug only the one radio "
                            f"interface, or choose its sound card below.")
    boards = diff.get("boards", [])
    if len(boards) == 1:
        arg, why = vm.cm108_device_arg(boards[0][0], plugged.get("boards", []))
        if arg:
            s["cm108_device"] = arg
        else:
            problems.append(why)
    elif not boards:
        problems.append("No RA-Board (CM108) came back -- if this radio is keyed some other way, "
                        "choose the PTT below.")
    else:
        problems.append("More than one RA-Board came back. Unplug only the one radio interface.")
    return s, problems


def board_choices(boards: list) -> list:
    """v0.9.217: [(label, --cm108 value)] for the PTT list, named as SARA FM's
    Devices window names them (RA-Board-1, -2: the order USB lists them,
    ptt.enumerate_ra_boards), with the USB id: "RA-Board-1 (0d8c:0012)".
    A board VerityRF can't be told apart is left out."""
    out = []
    for i, b in enumerate(boards or [], 1):
        arg, _ = vm.cm108_device_arg(b[0], boards)
        if arg:
            out.append((f"RA-Board-{i} ({b[1]:04x}:{b[2]:04x})", arg))
    return out


def installed_exe(dest_dir: str = INSTALL_DIR_WIN):
    """v0.9.217: the verityrf.exe SARA-FM-Setup put where BPQ32 starts it, or None."""
    p = os.path.join(dest_dir, "verityrf.exe")
    return p if os.path.isfile(p) else None


# ── the settings file ────────────────────────────────────────────────

def _drive(s: dict) -> int:
    """VerityRF's TX drive (modem.fm_drive, dB below full scale, -30..0)."""
    try:
        return max(-30, min(0, int(str(s.get("drive", vm.DEFAULT_VARA_DRIVE)).strip())))
    except ValueError:
        return vm.DEFAULT_VARA_DRIVE


def config_name(radio: int = 1) -> str:
    """v0.9.235: the second radio's VerityRF has a file of its own, handed to it
    with --config (BPQ32 starts the first one with no options)."""
    return "verityrf.toml" if int(radio or 1) <= 1 else f"verityrf-radio{int(radio)}.toml"


def config_path(env=None, platform: str = sys.platform, radio: int = 1) -> str:
    env = os.environ if env is None else env
    if platform.startswith("win"):
        base = env.get("APPDATA") or os.path.join(env.get("USERPROFILE", "C:\\"), "AppData", "Roaming")
        return os.path.join(base, "verityrf", config_name(radio))
    base = env.get("XDG_CONFIG_HOME") or os.path.join(env.get("HOME", "~"), ".config")
    return os.path.join(base, "verityrf", config_name(radio))


def _q(text: str) -> str:
    """A TOML string in plain ASCII: Windows' editors and PowerShell 5 write
    other encodings that VerityRF reads as a broken file."""
    out = []
    for ch in str(text):
        if ch in '"\\':
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) > 0x7E:
            out.append(f"\\u{ord(ch):04X}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def validate(s: dict) -> list:
    p = []
    if not s.get("input"):
        p.append("No microphone (input) chosen for the radio.")
    if not s.get("output"):
        p.append("No speaker (output) chosen for the radio.")
    try:
        port = int(s.get("port", vm.DEFAULT_VARA_PORT))
        if not 1024 <= port <= 65534:
            raise ValueError
    except (TypeError, ValueError):
        p.append("The VARA port must be a number from 1024 to 65534 (BPQ32's ADDR line uses the same one).")
    if s.get("bandwidth", "wide") not in BANDWIDTHS:
        p.append("Bandwidth must be wide or narrow.")
    try:
        if not -30 <= int(str(s.get("drive", vm.DEFAULT_VARA_DRIVE)).strip()) <= 0:
            raise ValueError
    except ValueError:
        p.append(f"The VARA drive level \"{s.get('drive')}\" must be a whole number of dB from -30 to 0 "
                 f"(PAREDN's interfaces: about {vm.DEFAULT_VARA_DRIVE}).")
    if s.get("digipeater") and not re.fullmatch(r"[A-Z0-9]{3,6}(-([0-9]|1[0-5]))?", s["digipeater"]):
        p.append(f"The VARA FM digipeater callsign \"{s['digipeater']}\" is not a callsign "
                 f"(e.g. DV1UK-8, SSID 0-15). Leave it empty for no digipeater.")
    ptt = s.get("ptt", "cm108")
    if ptt == "cm108":
        if not s.get("cm108_device"):
            p.append("No RA-Board chosen for PTT.")
        if int(s.get("cm108_gpio", 3)) not in GPIOS:
            p.append("The RA-Board's PTT pin must be GPIO 1-4 (DX1PRD boards: 3).")
    elif ptt != "vox":
        # VerityRF 0.1.28's file has no key for the COM port that SARA FM has
        # seen it print, so this setup doesn't guess one
        p.append(f"PTT \"{ptt}\" is not one this setup writes (RA-Board or VOX). Set it in VerityRF's "
                 f"own settings.")
    return p


def render(s: dict) -> str:
    """The file DU3FS ended up with, for this radio."""
    port = int(s.get("port", vm.DEFAULT_VARA_PORT))
    lines = ["# Written by SARA FM's Set up VARA FM (gateway, " + time.strftime("%Y-%m-%d %H:%M") + ").",
             "# BPQ32 starts verityrf.exe with no options, so these are its settings.",
             "# Ports on this PC only; VerityRF's KISS port and rig control server off.",
             "[host]",
             'bind = "127.0.0.1"',
             f"cmd_port = {port}",
             "kiss_port = 0",
             f"status_port = {port + 20}",          # v0.9.235: 8320 for 8300, 8420 for a second radio's 8400
             'status_bind = "127.0.0.1"',
             'new_client = "replace"',
             "",
             "[modem]",
             'mode = "fm"',
             f"fm_bandwidth = {_q(s.get('bandwidth', 'wide'))}",
             # v0.9.236 (DX1FLR): VerityRF's own default is -5 dB, far hotter than VARA FM's
             # level on PAREDN's interfaces; without it BPQ32's VerityRF overdrove the radio
             f"fm_drive = {_drive(s)}",
             ] + ([f"fm_digipeater = {_q(s['digipeater'])}"] if s.get("digipeater") else []) + [
             "",
             "[audio]",
             f"input = {_q(s['input'])}",
             f"output = {_q(s['output'])}",
             "",
             "[ptt]"]
    ptt = s.get("ptt", "cm108")
    lines.append(f"method = {_q(ptt)}")
    if ptt == "cm108":
        lines += [f"cm108_device = {_q(s['cm108_device'])}", f"cm108_gpio = {int(s.get('cm108_gpio', 3))}"]
    lines += [f"max = {float(vm.PTT_MAX_S):.1f}"]
    if s.get("radio_lock"):
        # v0.9.216: the radio is shared with SARA FM: neither keys it while the other is
        lines += ["# Shared with SARA FM on this PC: neither transmits while the other is.",
                  f"radio_lock = {_q(s['radio_lock'])}"]
    lines += ["", "[rig]", "serve = false", ""]
    return "\n".join(lines)


def current(path: str = None) -> dict:
    """v0.9.219 (K6IRF): what verityrf.toml holds now, as the setup window's
    fields (input, output, ptt, cm108_device, cm108_gpio, bandwidth, port), so
    the window opens with the radio already chosen. {} when there is none."""
    try:
        with open(path or config_path(), encoding="utf-8") as fh:
            cfg = vm._toml(fh.read()) or {}
    except (OSError, ValueError):
        return {}
    a, p, m, h = (cfg.get(k) or {} for k in ("audio", "ptt", "modem", "host"))
    out = {}
    for key, val in (("input", a.get("input")), ("output", a.get("output")), ("ptt", p.get("method")),
                     ("cm108_device", p.get("cm108_device")), ("cm108_gpio", p.get("cm108_gpio")),
                     ("bandwidth", m.get("fm_bandwidth")), ("port", h.get("cmd_port")),
                     ("digipeater", m.get("fm_digipeater")), ("drive", m.get("fm_drive"))):
        if val not in (None, ""):
            out[key] = val
    return out


def match_device(name: str, names: list):
    """SARA FM's name for a sound card -> the same card in VerityRF's list
    (exact, else the one that starts the same way: Windows cuts long names
    differently for different programs). None when not exactly one fits."""
    if not name:
        return None
    if name in names:
        return name
    n = name.strip().lower()
    hits = [x for x in names if x.lower().startswith(n[:28]) or n.startswith(x.lower()[:28])]
    return hits[0] if len(hits) == 1 else None


def knows_radio_lock(print_config_text: str) -> bool:
    """v0.9.216: PAREDN's VerityRF 0.1.28-paredn.2 and later have ptt.radio_lock. An
    older verityrf.exe refuses a file that sets it, so the setup leaves it out there."""
    cfg = vm._toml(print_config_text or "")
    return bool(cfg) and "radio_lock" in (cfg.get("ptt") or {})


def wanted(s: dict) -> dict:
    """The values --print-config must show afterwards."""
    w = {"host.bind": "127.0.0.1", "host.cmd_port": int(s.get("port", vm.DEFAULT_VARA_PORT)),
         "host.kiss_port": 0, "host.status_bind": "127.0.0.1", "modem.mode": "fm",
         "host.status_port": int(s.get("port", vm.DEFAULT_VARA_PORT)) + 20,
         "modem.fm_bandwidth": s.get("bandwidth", "wide"), "audio.input": s["input"],
         "modem.fm_drive": _drive(s),
         "audio.output": s["output"], "ptt.method": s.get("ptt", "cm108"), "rig.serve": False}
    if s.get("digipeater"):                       # v0.9.223: VerityRF's VARA FM digipeater
        w["modem.fm_digipeater"] = s["digipeater"]
    if w["ptt.method"] == "cm108":
        w["ptt.cm108_device"] = s["cm108_device"]
        w["ptt.cm108_gpio"] = int(s.get("cm108_gpio", 3))
    if s.get("radio_lock"):
        w["ptt.radio_lock"] = s["radio_lock"]
    return w


def verify(print_config_text: str, s: dict) -> list:
    """VerityRF's own --print-config against what was written: [] when it took."""
    cfg = vm._toml(print_config_text or "")
    if cfg is None:
        return ["VerityRF's --print-config could not be read, so the settings could not be checked. "
                "Run it yourself: verityrf.exe --print-config"]
    have = dict(vm._walk(cfg))
    bad = []
    for k, v in wanted(s).items():
        if have.get(k) != v:
            bad.append(f"{k} is {have.get(k)!r}, not {v!r}")
    return bad


def kept_out(old_text: str, s: dict) -> list:
    """Settings the old file had that the new one leaves to VerityRF's
    defaults (a copy of the old file is kept)."""
    cfg = vm._toml(old_text or "")
    if not cfg:
        return []
    mine = set(dict(vm._walk(vm._toml(render(s)) or {})))
    return sorted(k for k, _ in vm._walk(cfg) if k not in mine)


def write(s: dict, path: str, clock=time.strftime) -> Optional[str]:
    """Write the file; an existing one is copied first. -> the copy's path."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    backup = None
    if os.path.exists(path):
        backup = path + "." + clock("%Y%m%d-%H%M%S") + ".bak"
        shutil.copy2(path, backup)
    tmp = path + ".new"
    with open(tmp, "w", encoding="ascii", newline="\r\n" if os.name == "nt" else "\n") as fh:
        fh.write(render(s))
    os.replace(tmp, path)
    return backup


def print_config(exe: str, run=subprocess.run, timeout: float = 15.0, platform: str = sys.platform,
                 config: str = None) -> str:
    kw = {}
    if platform.startswith("win"):
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        r = run([exe] + (["--config", config] if config else []) + ["--print-config"],
                capture_output=True, timeout=timeout, **kw)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"# could not run: {e}"
    out = r.stdout or b""
    return vm.clean(out.decode("utf-8", "replace") if isinstance(out, bytes) else out)


# ── putting verityrf.exe where BPQ32 will find it ────────────────────

def install(exe: str, dest_dir: str = INSTALL_DIR_WIN) -> tuple:
    """Copy verityrf.exe, and what was unpacked beside it, into dest_dir.
    -> (installed exe path, problem or None)."""
    src_dir = os.path.dirname(os.path.abspath(exe))
    dest_exe = os.path.join(dest_dir, os.path.basename(exe))
    if os.path.normcase(os.path.abspath(src_dir)) == os.path.normcase(os.path.abspath(dest_dir)):
        return dest_exe, None
    try:
        os.makedirs(dest_dir, exist_ok=True)
        for name in os.listdir(src_dir):
            p = os.path.join(src_dir, name)
            if os.path.isfile(p) and (p == exe or name.lower().endswith((".dll", ".txt", ".md", ".toml"))
                                      or name.lower().startswith(("license", "copying", "readme"))):
                shutil.copy2(p, os.path.join(dest_dir, name))
    except PermissionError:
        return None, (f"Could not copy into {dest_dir}: VerityRF is probably running (BPQ32 starts it). "
                      f"Close BPQ32, then try again.")
    except OSError as e:
        return None, f"Could not copy into {dest_dir}: {e}"
    return dest_exe, None


def bpq_lines(exe: str, port: int, config: str = None) -> list:
    """config: the second radio's own file (v0.9.235), handed to VerityRF by BPQ32's PATH."""
    path = f"{exe} --config {config}" if config else exe
    return ["In BPQ32.cfg, the VARA port for this radio starts VerityRF and connects to it:",
            f"    ADDR 127.0.0.1 {int(port)} PATH {path}",
            "Keep the rest of that port's block as it is (DU3FS: unchanged from VARA FM).",
            f"Restart BPQ32. VerityRF's window should say \"VARA FM wide\" (or narrow) and "
            f"\"host interface on 127.0.0.1:{int(port)} / 127.0.0.1:{int(port) + 1}\".",
            "If callers get no answer, add  listen = true  under [modem] (VerityRF answers only when told to "
            "listen; BPQ32 normally tells it)."] + ([
            "This is the station's second radio: its own VARA port in BPQ32 (a second VARA PORT block), "
            "its own settings file. If BPQ32 does not start it with that PATH (some BPQ32 versions take "
            "no options there), start it with a shortcut instead: "
            f"\"{exe}\" --config \"{config}\", and leave PATH out of that port."] if config else [])
