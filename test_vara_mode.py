# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""
test_vara_mode.py -- VARA mode (v0.9.194): VARA FM through the VerityRF
engine. Run on its own or from test_offline.py.

The engine here is a FAKE: a small script that prints the lines of DW1IRF's
first VerityRF session (2026-12-11, five messages to 4I1JKA-10) and then
stops politely, refuses to, or crashes -- the three ways a real one ends.
"""

import os
import queue
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import types
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vara_mode as vm          # noqa: E402

pas, fail = [0], []


def ok(name, cond, detail=""):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name}" + (f" -- {detail}" if detail else ""))


# DW1IRF's activity log, 2026-12-11, verbatim
FIELD_LOG = """\
2026-12-11 20:11:14    Command port 8900: client 127.0.0.1:56430 connected
2026-12-11 20:11:14    Data port 8901: client 127.0.0.1:56431 connected
2026-12-11 20:11:42    DW1IRF connected
2026-12-11 20:12:30    DISCONNECT command received
2026-12-11 20:12:30    DW1IRF Average S/N: 16.6 dB
2026-12-11 20:12:30    Disconnected      TX: 5572 Bytes (Max: 4252 bps)   RX: 88 Bytes (Max: 566 bps)   Session Time: 00:48
2026-12-11 20:14:27    DW1IRF connected
2026-12-11 20:15:13    DISCONNECT command received
2026-12-11 20:15:14    DW1IRF Average S/N: 16.8 dB
2026-12-11 20:15:14    Disconnected      TX: 3155 Bytes (Max: 3188 bps)   RX: 88 Bytes (Max: 566 bps)   Session Time: 00:47
2026-12-11 20:24:33    Data port 8901: client 127.0.0.1:56431 disconnected
2026-12-11 20:24:33    Command port 8900: client 127.0.0.1:56430 disconnected"""


# ── modes and command line ───────────────────────────────────────────
ok("SARA is not VARA; both VARA modes are", not vm.is_vara(vm.MODE_SARA)
   and vm.is_vara(vm.MODE_VARA_WIDE) and vm.is_vara(vm.MODE_VARA_NARROW))
ok("the command line asks VerityRF for VARA FM at the chosen bandwidth",
   vm.build_command("/x/verityrf", vm.MODE_VARA_WIDE) == ["/x/verityrf", "--fm", "wide"]
   and vm.build_command("v.exe", vm.MODE_VARA_NARROW, "c.toml") == ["v.exe", "--fm", "narrow", "--config", "c.toml"])


# ── finding the engine ───────────────────────────────────────────────
files = {os.path.join(r"C:\SARA", "verityrf", "verityrf.exe"), os.path.join("/home/pi/sara-fm", "verityrf")}
isf = lambda p: p in files
ok("Windows: found in a 'verityrf' folder next to SARA FM",
   vm.find_engine("", r"C:\SARA", env={}, platform="win32", which=lambda n: None,
                  is_file=isf) == os.path.join(r"C:\SARA", "verityrf", "verityrf.exe"))
ok("Linux: found right next to SARA FM",
   vm.find_engine("", "/home/pi/sara-fm", env={"HOME": "/home/pi"}, platform="linux",
                  which=lambda n: None, is_file=isf) == os.path.join("/home/pi/sara-fm", "verityrf"))
ok("an explicit location is tried first",
   vm.candidates("/opt/x/verityrf", "/app", env={}, platform="linux", which=lambda n: None)[0] == "/opt/x/verityrf")
c = vm.candidates("", r"C:\SARA", env={"LOCALAPPDATA": r"C:\Users\k6irf\AppData\Local"}, platform="win32",
                  which=lambda n: None)
ok("Windows: VerityRF's per-user install folders are searched",
   any(p.endswith(os.path.join("VerityRF", "verityrf.exe")) and "AppData" in p for p in c), str(c))
ok("on the PATH counts", vm.find_engine("", "/nowhere", env={}, platform="linux",
                                        which=lambda n: "/usr/bin/verityrf",
                                        is_file=lambda p: p == "/usr/bin/verityrf") == "/usr/bin/verityrf")
ok("not installed: None, never a guess", vm.find_engine("", "/nowhere", env={}, platform="linux",
                                                         which=lambda n: None, is_file=lambda p: False) is None)


# ── reading what it prints ───────────────────────────────────────────
evs = [vm.parse_line(l) for l in FIELD_LOG.splitlines()]
kinds = [e["kind"] if e else None for e in evs]
ok("the field log's Winlink program attaching is read as a client on the command port",
   evs[0] == {"kind": "client", "port_kind": "command", "port": 8900, "addr": "127.0.0.1:56430",
              "state": "connected"}, str(evs[0]))
ok("...a link coming up names the station", evs[2] == {"kind": "connected", "call": "DW1IRF"}, str(evs[2]))
ok("...a disconnect request is a disconnect", kinds[3] == "disconnected")
ok("...the session's S/N is read", evs[4] == {"kind": "snr", "call": "DW1IRF", "snr": 16.6}, str(evs[4]))
ok("...and the session summary: bytes each way, and time",
   evs[5] == {"kind": "session", "tx": 5572, "rx": 88, "secs": 48, "bps": round(8 * 5660 / 48)}, str(evs[5]))
ok("...the program detaching at the end", evs[-1]["kind"] == "client" and evs[-1]["state"] == "disconnected")
ok("a client line is never mistaken for a station connecting",
   all(e["kind"] != "connected" for e in evs if e and "client" in str(e)))
ok("a terminal-coloured log line reads the same once the colours are stripped",
   vm.parse_line("\x1b[32m INFO\x1b[0m verityrf: 4I1JKA-10 connected") == {"kind": "connected", "call": "4I1JKA-10"})
ok("trouble is noticed", vm.parse_line("ERROR audio: could not open device \"Speakers\"")["kind"] == "problem"
   and vm.parse_line("bind 127.0.0.1:8300: Address already in use")["kind"] == "problem")
ok("an ordinary line is kept but not interpreted", vm.parse_line("listening for VARA FM, wide") is None)


# ── not drowning the log ─────────────────────────────────────────────
t = [0.0]
r = vm.LineRate(limit=3, window=10.0, clock=lambda: t[0])
shown = [r.admit(False)[0] for _ in range(6)]
ok("ordinary lines: the first few in a window are shown, the rest counted", shown == [True] * 3 + [False] * 3)
ok("an interpreted line is always shown, however chatty the engine", r.admit(True) == (True, None))
t[0] = 11.0
show, note = r.admit(False)
ok("the next window says how many were left out", show and note and "3 more VerityRF lines" in note, str(note))

t = [0.0]
rs = vm.Restarts(limit=3, window=600, clock=lambda: t[0])
seq = [rs.allow() for _ in range(4)]
ok("crash restarts: three in ten minutes, not a fourth", seq == [True, True, True, False])
t[0] = 601
ok("...and allowed again once the window has passed", rs.allow())


# ── Check VerityRF ───────────────────────────────────────────────────
ok("a Windows name cut at 31 characters by PortAudio matches VerityRF's whole name",
   vm.same_device("Microphone (USB PnP Sound Devic", "Microphone (USB PnP Sound Device)")
   and not vm.same_device("Microphone (USB PnP Sound Devic", "Microphone (Realtek Audio)"))
sara = {"input_device": "Microphone (USB PnP Sound Devic", "output_device": "Speakers (USB PnP Sound Device)",
        "ptt": "CM108", "kiss_port": "8100"}
good_cfg = textwrap.dedent('''
    [audio]
    input = "Microphone (USB PnP Sound Device)"
    output = "Speakers (USB PnP Sound Device)"
    [ptt]
    method = "cm108"
    cm108_gpio = 3
    [kiss]
    port = 8101
''')
bad_cfg = textwrap.dedent('''
    [audio]
    input = "Microphone (Realtek Audio)"
    output = "Speakers (USB PnP Sound Device)"
    [ptt]
    method = "vox"
    [kiss]
    port = 8100
''')
ok("a VerityRF configuration that matches SARA FM's raises nothing", vm.analyse_config(good_cfg, sara) == [])
w = vm.analyse_config(bad_cfg, sara)
ok("VerityRF's KISS port on SARA FM's KISS port is caught (BPQ32 would attach to the wrong modem)",
   any("KISS" in x and "8100" in x for x in w), str(w))
ok("...a different sound card is caught", any("input device" in x for x in w), str(w))
ok("...and a different way of keying the radio", any("ptt.method" in x for x in w), str(w))
ok("not TOML: the KISS clash is still caught by eye",
   any("8100" in x for x in vm.analyse_config("kiss listening on 127.0.0.1:8100\nother stuff", sara)))

calls = []


def fake_run(cmd, capture_output, timeout, **kw):
    calls.append(cmd[1])
    if cmd[1] == "--list-hid":
        raise subprocess.TimeoutExpired(cmd, timeout)
    out = {"--help": b"usage: verityrf [OPTIONS]\n" + b"line\n" * 100,
           "--print-config": bad_cfg.encode(),
           "--list-devices": b"Input devices:\n  Microphone (Realtek Audio)\n",
           "--print-env-vars": b"| VERITYRF_RIG_SERVE | rig.serve |\n| VERITYRF_PTT_SERIAL_LINE | ptt.serial_line |\n| VERITYRF_MODEM_FM_DRIVE | modem.fm_drive |\n| VERITYRF_PTT_LEAD | ptt.lead |\n| VERITYRF_AUDIO_INPUT_GAIN_DB | audio.input_gain_db |\n"}[cmd[1]]
    return types.SimpleNamespace(stdout=out, stderr=b"", returncode=0)


lines = vm.check("/x/verityrf", sara, run=fake_run, platform="linux")
text = "\n".join(lines)
ok("Check runs VerityRF's own five reports", calls == list(vm.CHECK_FLAGS) and len(calls) == 5, str(calls))
ok("...and finds the environment variables SARA FM relies on", "doesn't list VERITYRF" not in text)
ok("...keeps a long one short", "more lines" in text)
ok("...says so when one doesn't answer, and carries on", "--list-hid: no answer" in text)
ok("...and ends with the clashes it found", "Problems found:" in text and "KISS" in text)
# DU3FS, 2026-12-11: verityrf.exe --no-config --print-config, verbatim (the parts this reads)
DU3FS_CONFIG = textwrap.dedent('''
    # host.status_token generated at start (status_bind reaches beyond this machine)
    [station]
    mycalls = []
    cw_id = false

    [host]
    bind = "0.0.0.0"
    cmd_port = 8300
    kiss_port = 8100
    status_port = 8320
    status_bind = "0.0.0.0"
    status_token = ""
    new_client = "replace"

    [modem]
    mode = "hf"
    fm_bandwidth = "narrow"
    fm_drive = -5
    amp = 0.19
    fm_retries = 2

    [audio]
    backend = "cpal"
    input = ""
    output = ""

    [ptt]
    method = "host"
    serial_line = "rts"
    cm108_device = ""
    cm108_gpio = 3
    lead = 0.05
    max = 30.0

    [rig]
    model = 0
    serve = true
    serve_bind = "0.0.0.0:4532"
''')
w = vm.analyse_config(DU3FS_CONFIG, sara)
ok("DU3FS's defaults: VerityRF's KISS port 8100 is SARA FM's -- caught", any("host.kiss_port" in x for x in w), str(w))
ok("...its rigctld server open to the network -- caught", any("rigctld" in x and "network" in x for x in w), str(w))
ok("...PTT 'host' (VerityRF keys nothing itself) against SARA FM's RA-Board -- caught",
   any('"host"' in x for x in w), str(w))
ok("...but an EMPTY sound card setting is 'not set', not 'a different sound card'",
   not any("device is" in x for x in w), str(w))

def fake_run_old(cmd, capture_output, timeout, **kw):
    out = b"" if cmd[1] != "--print-env-vars" else b"| VERITYRF_PTT_SERIAL_LINE | ptt.serial_line |\n"
    return types.SimpleNamespace(stdout=out, stderr=b"", returncode=0)
lines = vm.check("/x/verityrf", sara, run=fake_run_old, platform="linux")
ok("a VerityRF that doesn't know a setting SARA FM sets through its environment is reported",
   any("doesn't list VERITYRF_RIG_SERVE" in l for l in lines), str(lines[-3:]))

lines = vm.check("/x/verityrf", sara, run=lambda *a, **k: (_ for _ in ()).throw(OSError("No such file")),
                 platform="linux")
ok("an engine that won't run is reported, not a crash", any("could not run it" in l for l in lines))


# ── the engine itself, as a real process ─────────────────────────────
FAKE = textwrap.dedent(r'''
    import os, signal, sys, time
    mode = os.environ.get("FAKE_MODE", "polite")
    print("verityrf fake " + " ".join(sys.argv[1:]), flush=True)
    if mode == "file":
        # as VerityRF 0.1.28 really does (DU3FS): start-up lines in the window,
        # the activity in a FILE it names at start -- plus one window line that
        # repeats an activity line, which must not count twice
        path = os.environ["FAKE_ACTIVITY"]
        print("[2026-12-12T21:16:26Z INFO  verityrf] VARA FM wide, busy detection normal", flush=True)
        print("[2026-12-12T21:16:26Z INFO  verityrf] activity log " + path, flush=True)
        time.sleep(0.3)
        print("[2026-12-12T21:16:27Z INFO  verityrf] DW1IRF connected", flush=True)
        with open(path, "a") as fh:
            for line in open(os.environ["FAKE_LOG"]):
                fh.write(line)
                fh.flush()
                time.sleep(0.02)
        while True:
            time.sleep(0.05)
    if mode == "polite":
        signal.signal(signal.SIGINT, lambda *a: (print("stopping, PTT released", flush=True), sys.exit(0)))
    elif mode == "stubborn":
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    for line in open(os.environ["FAKE_LOG"]):
        print(line.rstrip("\n"), flush=True)
        time.sleep(0.01)
    if mode == "crash":
        print("thread 'audio' panicked at device disconnected", flush=True)
        sys.exit(3)
    while True:
        time.sleep(0.05)
''')
tmp = tempfile.mkdtemp(prefix="sara_vara_")
fake_py = os.path.join(tmp, "fake_engine.py")
with open(fake_py, "w") as fh:
    fh.write(FAKE)
log_path = os.path.join(tmp, "field.log")
with open(log_path, "w") as fh:
    fh.write(FIELD_LOG + "\n")
# A placeholder where SARA FM looks for the engine (so it is "found"); what
# actually runs is the fake script, through THIS Python -- the same on
# Windows and Linux. (v0.9.194 first build, field: a /bin/sh wrapper here
# crashed the test on Windows, which cannot run one, and stopped the build.)
exe = os.path.join(tmp, vm.exe_name())
with open(exe, "w") as fh:
    fh.write("placeholder\n")
os.environ["FAKE_LOG"] = log_path
WIN = sys.platform.startswith("win")


class FakeEngine(vm.VerityEngine):
    """The real VerityEngine -- start, read, stop, exit -- running the fake."""

    def __init__(self, exe, mode, config="", **kw):
        super().__init__(exe, mode, config, **kw)
        self.cmd = [sys.executable, fake_py] + self.cmd[1:]


def drain(e, until, secs=8.0):
    got, t0 = [], time.time()
    while time.time() - t0 < secs:
        try:
            item = e.events.get(timeout=0.2)
        except queue.Empty:
            continue
        got.append(item)
        if until(item, got):
            break
    return got


os.environ["FAKE_MODE"] = "polite"
e = FakeEngine(exe, vm.MODE_VARA_WIDE)
e.start()
got = drain(e, lambda it, g: it[0] == "line" and "Command port 8900" in it[1] and "disconnected" in it[1])
lines = [it[1] for it in got if it[0] == "line"]
ok("the real engine is started with --fm wide", any("--fm wide" in l for l in lines), str(lines[:2]))
ok("everything it prints arrives, in order", lines[1:1 + 12] == FIELD_LOG.splitlines(), f"{len(lines)} lines")
ok("both sessions are recorded with the station, the S/N and the bytes",
   [(s["peer"], s["snr"], s["tx"]) for s in e.sessions] == [("DW1IRF", 16.6, 5572), ("DW1IRF", 16.8, 3155)],
   str(list(e.sessions)))
ok("the session summary reads well", e.last_session_text() ==
   "last session with DW1IRF: sent 3155 B, received 88 B in 0:47 (552 bps, S/N 16.8 dB)", e.last_session_text())
ok("with the Winlink program detached, the status says it is waiting", "waiting" in e.status_text(), e.status_text())
how = e.stop()
got = drain(e, lambda it, g: it[0] == "exit", secs=4)
if WIN:
    # no console to send Ctrl-Break to from here, as with SARA FM's own
    # window: it ends terminated -- why SARA FM releases the PTT itself
    ok("Stop (Windows): terminated, never a Ctrl-Break that could reach this console", how == "terminated", how)
else:
    ok("Stop: asked politely, it stops by itself", how == "polite", how)
    ok("...its last words are kept", any("PTT released" in it[1] for it in got if it[0] == "line"))
ok("...and its exit is marked as expected", got and got[-1][0] == "exit" and got[-1][2] is True, str(got[-1:]))
ok("stopping it twice is harmless", e.stop() == "not running")

os.environ["FAKE_MODE"] = "stubborn"
e = FakeEngine(exe, vm.MODE_VARA_NARROW)
e.GRACE_S = 0.5
e.start()
drain(e, lambda it, g: it[0] == "line" and "DW1IRF connected" in it[1])
how = e.stop()
ok("an engine that ignores the polite request is terminated (as on Windows, where there is no console "
   "to send Ctrl-Break to)", how == "terminated", how)
ok("...and it is gone", not e.running)

# The Windows stop, exercised on any platform: started normally, then told
# it is on Windows -- it must terminate at once, with no signal sent that a
# console could pass on to every process on it.
os.environ["FAKE_MODE"] = "polite"
e = FakeEngine(exe, vm.MODE_VARA_WIDE)
e.start()
drain(e, lambda it, g: it[0] == "line" and "DW1IRF connected" in it[1])
e.platform = "win32"
sent = []
real_send = e.proc.send_signal
e.proc.send_signal = lambda sig: (sent.append(sig), real_send(sig))
t0 = time.time()
how = e.stop()
ok("Windows stop: terminated straight away -- no Ctrl-Break, no 2.5 s wait",
   how == "terminated" and time.time() - t0 < 2.0 and not e.running
   # terminate() itself is SIGTERM on Linux; what must never go out is an interrupt
   and all(s == signal.SIGTERM for s in sent),
   f"{how}, signals {sent}, {time.time() - t0:.1f} s")

os.environ["FAKE_MODE"] = "crash"
e = FakeEngine(exe, vm.MODE_VARA_WIDE)
e.start()
got = drain(e, lambda it, g: it[0] == "exit")
ok("a crash arrives as an UNexpected exit with its exit code", got and got[-1] == ("exit", 3, False), str(got[-1:]))
ok("...its last words are read as trouble", any(it[0] == "line" and it[2] and it[2]["kind"] == "problem"
                                               for it in got))
ok("...and the status says it stopped", e.status_text() == "stopped (exit code 3)", e.status_text())


# ── v0.9.197: the activity log FILE ──────────────────────────────────
ok("the start-up line naming the activity log is read (DU3FS, VerityRF 0.1.28)",
   vm.activity_log_path("\x1b[90m[\x1b[0m2026-12-12T21:16:26Z \x1b[32mINFO \x1b[0m verityrf\x1b[90m]\x1b[0m activity log "
                        "C:\\Users\\Admin\\AppData\\Roaming\\verityrf\\verityrf.log")
   == "C:\\Users\\Admin\\AppData\\Roaming\\verityrf\\verityrf.log")
for fresh in (True, False):
    act = os.path.join(tmp, f"activity_{fresh}.log")
    if not fresh:
        with open(act, "w") as fh:
            fh.write("2026-12-10 09:00:00    OLDCALL connected\n")     # an earlier run's
    os.environ["FAKE_ACTIVITY"] = act
    os.environ["FAKE_MODE"] = "file"
    e = FakeEngine(exe, vm.MODE_VARA_WIDE)
    e.start()
    got = drain(e, lambda it, g: it[0] == "line" and "56430 disconnected" in it[1], secs=10)
    lines = [it[1] for it in got if it[0] == "line"]
    tag = "a fresh install (no file yet)" if fresh else "a file left by an earlier run"
    ok(f"{tag}: the sessions in VerityRF's activity FILE arrive",
       [(x["peer"], x["tx"]) for x in e.sessions] == [("DW1IRF", 5572), ("DW1IRF", 3155)], str(list(e.sessions)))
    ok(f"{tag}: ...the window's repeat of a connect is logged but not counted",
       sum(1 for it in got if it[0] == "line" and it[2] and it[2]["kind"] == "connected") == 2,
       str([it[1] for it in got if it[0] == "line" and it[2] and it[2]["kind"] == "connected"]))
    if not fresh:
        ok("...and an earlier run's lines are not read as this one's", not any("OLDCALL" in l for l in lines))
    e.stop()
ok("following stops with the engine", not (e._tail and e._tail.is_alive()))

# rotation: VerityRF starts the file again smaller (log.max_mb / keep)
rot = os.path.join(tmp, "rotating.log")
with open(rot, "w") as fh:
    fh.write("x" * 4000 + "\n")
r = vm.VerityEngine(exe, vm.MODE_VARA_WIDE)
r.TAIL_EVERY_S = 0.05
r.follow(rot)
time.sleep(0.2)
with open(rot, "w") as fh:                       # rotated: a new, shorter file
    fh.write("2026-12-12 08:00:00    4I1JKA-10 connected\n")
t0 = time.time()
while time.time() - t0 < 3 and r.peer is None:
    time.sleep(0.05)
ok("a rotated activity log is followed into the new file", r.peer == "4I1JKA-10", str(r.peer))
r._end_follow()

# ── releasing the radio afterwards (ptt.release_line) ────────────────
import ptt as P          # noqa: E402


class FakeHidDev:
    log = []

    def open_path(self, p):
        self.p = p

    def set_nonblocking(self, n):
        pass

    def write(self, data):
        if len(data) != 5:
            raise OSError("stall")
        FakeHidDev.log.append((self.p, list(data)))
        return 5

    def close(self):
        FakeHidDev.log.append((self.p, "closed"))


fake_hid = types.ModuleType("hid")
fake_hid.device = FakeHidDev
sys.modules["hid"] = fake_hid
with patch.object(P, "_find_cm108_devices", lambda: [("RA-Board-1", b"A")]):
    done, what = P.release_line(P.PTT_CM108, ra_board_path=b"A", gpio_pin=0x04)
writes = [x for x in FakeHidDev.log if x[1] != "closed"]
ok("CM108 after VerityRF: a release goes out (at the 5-byte length a libusb interface takes) and the handle closes",
   done and writes and all(w[1][2] == 0x00 for w in writes) and FakeHidDev.log[-1] == (b"A", "closed"),
   str(FakeHidDev.log))
ok("...and nothing on the way keys the radio", not any(w[1][2] != 0x00 for w in writes))
with patch.object(P, "_find_cm108_devices", lambda: []):
    done, what = P.release_line(P.PTT_CM108, ra_board_path=b"A", gpio_pin=0x04)
ok("board unplugged: says it could not, no exception", not done and "could not be opened" in what, what)
sys.modules.pop("hid", None)

ser = types.ModuleType("serial")
ser.events = []


class S:
    def __init__(self, port=None, baudrate=9600, timeout=None):
        self.port, self.baudrate, self._r, self._d, self.is_open = port, baudrate, None, None, False
        if port is not None:
            self.open()

    def open(self):
        self.is_open = True
        ser.events.append(("open", self.port, self._r, self._d))

    def close(self):
        ser.events.append(("close", self.port))

    rts = property(lambda s: s._r, lambda s, v: (setattr(s, "_r", v), ser.events.append(("rts", v))))
    dtr = property(lambda s: s._d, lambda s, v: (setattr(s, "_d", v), ser.events.append(("dtr", v))))


ser.Serial = S
sys.modules["serial"] = ser
done, what = P.release_line(P.PTT_RTS, port="COM8")
ok("RTS after VerityRF: the port is borrowed with both lines low BEFORE it opens, RTS dropped, port closed",
   done and ser.events[2] == ("open", "COM8", False, False) and ("rts", True) not in ser.events
   and ser.events[-1] == ("close", "COM8"), str(ser.events))
sys.modules.pop("serial", None)
ok("VOX and HAMLIB: nothing of ours to release", P.release_line(P.PTT_VOX)[0] is False
   and P.release_line(P.PTT_HAMLIB)[0] is False)


# ── the app ──────────────────────────────────────────────────────────
import sara_pingpong as sp          # noqa: E402
import web_ui                       # noqa: E402


class Var:
    def __init__(self, v=""):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


def app(mode=vm.MODE_VARA_WIDE, **kw):
    logs = []
    a = types.SimpleNamespace(
        engine=None, vara=None, bridge=None, autotune=None, modem_mode_var=Var(mode),
        verityrf_path_var=Var(""), vara_use_sara_var=Var(False), vara_port_var=Var("8300"),
        vara_remote_var=Var(False), in_dev_var=Var(""), out_dev_var=Var(""), ptt_var=Var("CM108"), gpio_pin_var=Var("GPIO3 (0x04)"),
        ra_board_combo=types.SimpleNamespace(current=lambda: 0), _ra_boards=[("RA-Board-1", b"A", "CM108")],
        serial_port_var=Var(""), status_var=Var(""), call_var=Var("DW1IRF"),
        connect_btn=types.SimpleNamespace(configure=lambda **k: None), _update_mode_controls=lambda: None,
        _engine_sig=lambda: ("sig",), _log=logs.append, after=lambda ms, fn: a._after.append((ms, fn)),
        _after=[], logs=logs, VARA_RESTART_DELAY_MS=5000)
    for name in ("_modem_mode", "_verityrf_explicit", "_verityrf_exe", "_connect_vara", "_stop_vara",
                 "_poll_vara", "_drain_vara", "_on_vara_exit", "_restart_vara", "_ptt_release_args",
                 "_vara_backstop", "_vara_report_line", "_running", "_disconnect", "_test_ptt"):
        setattr(a, name, types.MethodType(getattr(sp.App, name), a))
    a.__dict__.update(kw)
    return a


released = []
with patch.object(sp.ptt_mod, "release_line", lambda m, **k: (released.append((m, k)), (True, "RA-Board PTT released"))[1]), \
        patch.object(sp, "app_dir", lambda: tmp), patch.object(sp.messagebox, "showerror", lambda *x: None), \
        patch.object(vm, "VerityEngine", FakeEngine):
    a = app(verityrf_path_var=Var(exe))
    os.environ["FAKE_MODE"] = "polite"
    a._connect_vara()
    ok("Start in VARA mode runs VerityRF, not SARA FM's modem",
       a.vara is not None and a.vara.running and a.engine is None and a._running())
    ok("...and says what is off meanwhile", any("Chat, Terminal" in l for l in a.logs))
    t0 = time.time()          # Windows: a slower Python start, and antivirus looking first
    while time.time() - t0 < 10 and not any("56430 disconnected" in l for l in a.logs):
        a._poll_vara()
        time.sleep(0.1)
    ok("VerityRF's lines reach SARA FM's log (and so the station report)",
       any(l.startswith("VerityRF: ") and "DW1IRF connected" in l for l in a.logs))
    ok("...each session summarised in SARA FM's own words",
       [l for l in a.logs if l.startswith("VARA mode: session")] ==
       ["VARA mode: session with DW1IRF: sent 5572 B, received 88 B in 0:48 (943 bps, S/N 16.6 dB)",
        "VARA mode: session with DW1IRF: sent 3155 B, received 88 B in 0:47 (552 bps, S/N 16.8 dB)"],
       str([l for l in a.logs if l.startswith("VARA mode")]))
    ok("the status line shows VerityRF's state", "VARA FM wide (VerityRF)" in a.status_var.get(), a.status_var.get())
    ok("the station report names the mode, the engine and the last session",
       "VARA FM wide (VerityRF) --" in a._vara_report_line() and "last session" in a._vara_report_line())
    a.logs.clear()
    a._test_ptt()
    ok("Test PTT refuses while VerityRF has the radio", any("VerityRF has the radio" in l for l in a.logs))
    a._stop_vara()
    ok("Stop: VerityRF stops, then SARA FM releases the radio's PTT itself",
       a.vara is None and released == [("CM108", {"ra_board_path": b"A", "gpio_pin": 4})], str(released))
    ok("...and says it did", any("RA-Board PTT released after VerityRF" in l for l in a.logs))

    # crash: released, restarted -- but not forever
    released.clear()
    os.environ["FAKE_MODE"] = "crash"
    a = app(verityrf_path_var=Var(exe))
    a._connect_vara()
    first = a.vara
    t0 = time.time()
    while time.time() - t0 < 6 and not released:
        a._poll_vara()
        time.sleep(0.1)
    ok("VerityRF crashing: the radio is released at once", released and released[0][0] == "CM108")
    ok("...and a restart is scheduled", a._after and a._after[0][0] == 5000 and
       any("starting VerityRF again" in l for l in a.logs))
    a._after.pop(0)[1]()
    ok("...which starts a new engine", a.vara is not first and a.vara is not None)
    a._vara_restarts = vm.Restarts(limit=0)
    released.clear()
    t0 = time.time()
    while time.time() - t0 < 6 and not released:
        a._poll_vara()
        time.sleep(0.1)
    ok("crashing again past the limit: released, and left stopped -- no loop",
       released and a.vara is None and not a._after and "kept stopping" in a.status_var.get(), a.status_var.get())

    # not installed
    a = app(verityrf_path_var=Var(""))
    errs = []
    with patch.object(sp.messagebox, "showerror", lambda t, m: errs.append((t, m))), \
            patch.object(vm, "find_engine", lambda *x, **k: None):
        a._connect_vara()
    ok("VerityRF not installed: one clear message saying where to put it, nothing started",
       a.vara is None and errs and "verityrf" in errs[0][1] and "Looked in" in errs[0][1], str(errs))

    # SARA FM's modem running when VARA is chosen: it is stopped first
    os.environ["FAKE_MODE"] = "polite"
    stopped = []
    a = app(verityrf_path_var=Var(exe), engine=types.SimpleNamespace(stop=lambda: stopped.append(1), ptt=None))
    a._disconnect = lambda: (stopped.append("disconnect"), setattr(a, "engine", None))
    a._connect_vara()
    ok("two modems never share the radio: SARA FM's own stops before VerityRF starts",
       stopped == ["disconnect"] and a.engine is None and a.vara is not None)
    a._stop_vara(quiet=True)

    # the Stop button (_disconnect) stops VerityRF too
    os.environ["FAKE_MODE"] = "polite"
    released.clear()
    a = app(verityrf_path_var=Var(exe))
    a._connect_vara()
    a._disconnect()
    ok("the Stop button stops VerityRF, releases the radio, and the status says Stopped",
       a.vara is None and released and a.status_var.get() == "Stopped" and not a._running())

    # a settings change waits while VerityRF is moving a Winlink session
    a = app(_autorun=True, _restart_waiting=False, _run_sig=("old",),
            vara=types.SimpleNamespace(running=True, peer="4I1JKA-10"))
    a._session_busy = lambda: False
    a._setup_missing = lambda: ""
    restarted = []
    a._restart = lambda why: restarted.append(why)
    a._retry_pending_restart = lambda: None
    sp.App._settings_closed(a)
    ok("switching Modem mid-session waits for the Winlink session to finish",
       not restarted and a._restart_waiting and any("restarts when the Winlink session is idle" in l
                                                    for l in a.logs), str(a.logs))
    a.vara.peer = None
    a._restart_waiting = False
    sp.App._settings_closed(a)
    ok("...and goes ahead once it has", restarted == ["Settings changed"], str(restarted))

    b = app(in_dev_var=Var(""), out_dev_var=Var(""))
    ok("VARA mode doesn't ask for SARA FM's sound card (VerityRF has its own settings)",
       sp.App._setup_missing(b) == "")
    b.modem_mode_var.set(vm.MODE_SARA)
    ok("...SARA mode still does", sp.App._setup_missing(b) == "devices")

# ── v0.9.195: SARA FM's settings handed to VerityRF ──────────────────
# DU3FS, 2026-12-11: VerityRF 0.1.28's own output, verbatim
DU3FS_DEVICES = """cpal source: Microphone (USB PnP Sound Device)
cpal source: Microphone (2- USB PnP Sound Device)
cpal sink: Speakers (3- High Definition Audio Device)
cpal sink: Speakers (2- USB PnP Sound Device)
cpal sink: Speakers (USB PnP Sound Device)
other serial ports: COM1"""
PA = b"\\\\?\\HID#VID_0D8C&PID_013A&MI_03#7&ed63c79&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
PB = b"\\\\?\\HID#VID_0D8C&PID_013C&MI_03#7&f0632ba&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
DU3FS_BOARDS = [(PA, 0x0D8C, 0x013A), (PB, 0x0D8C, 0x013C)]

srcs, sinks = vm.parse_devices(DU3FS_DEVICES)
ok("DU3FS's --list-devices: two inputs, three outputs, the serial port line ignored",
   srcs == ["Microphone (USB PnP Sound Device)", "Microphone (2- USB PnP Sound Device)"]
   and len(sinks) == 3, str((srcs, sinks)))
ok("SARA FM's name, cut at 31 characters by PortAudio, finds VerityRF's -- and not the '2-' twin",
   vm.resolve_device("Microphone (USB PnP Sound Devic", srcs) == "Microphone (USB PnP Sound Device)")
ok("...the '2-' one finds its own", vm.resolve_device("Microphone (2- USB PnP Sound Dev", srcs)
   == "Microphone (2- USB PnP Sound Device)")
ok("...a device VerityRF doesn't list: None, never the nearest guess",
   vm.resolve_device("Microphone (Realtek Audio)", srcs) is None)
ok("DU3FS's two RA-Boards have different USB ids, so each can be named by its id",
   vm.cm108_device_arg(PA, DU3FS_BOARDS) == ("0d8c:013a", None)
   and vm.cm108_device_arg(PB, DU3FS_BOARDS) == ("0d8c:013c", None))
twins = [(PA, 0x0D8C, 0x0012), (PB, 0x0D8C, 0x0012)]
dev, why = vm.cm108_device_arg(PA, twins)
ok("v0.9.217, two boards with the SAME id on Windows: told apart by their Windows device paths",
   dev == PA.decode() and why is None and vm.cm108_device_arg(PB, twins)[0] == PB.decode(), str((dev, why)))
ok("...a path that is neither a Windows HID path nor /dev/hidraw: still refused, saying why",
   vm.cm108_device_arg(b"odd", [(b"odd", 0x0D8C, 0x12), (b"odd2", 0x0D8C, 0x12)])[0] is None)
ok("...on a Pi, the /dev/hidraw path tells them apart",
   vm.cm108_device_arg(b"/dev/hidraw1", [(b"/dev/hidraw0", 0x0D8C, 0x12), (b"/dev/hidraw1", 0x0D8C, 0x12)])
   == ("/dev/hidraw1", None))
ok("a board no longer on USB is reported, not guessed", vm.cm108_device_arg(b"gone", DU3FS_BOARDS)[0] is None)

base = {"input_device": "Microphone (2- USB PnP Sound Dev", "output_device": "Speakers (2- USB PnP Sound Devi",
        "ptt": "CM108", "ra_board_path": PB, "gpio_label": "GPIO3 (0x04)", "vara_port": "8300"}
with patch.object(vm.sys, "platform", "win32"):          # DU3FS is Windows (v0.9.227: Linux adds --backend)
    args, env, probs = vm.sara_args(base, DU3FS_DEVICES, DU3FS_BOARDS)
ok("DU3FS's VARA radio: the whole command line, from SARA FM's settings",
   probs == [] and env == {"VERITYRF_RIG_SERVE": "false"} and args == [
       "--no-config", "--port", "8300", "--bind", "127.0.0.1", "--kiss", "0", "--status-bind", "127.0.0.1",
       "--new-client", "replace", "--ptt-max", "30",
       "--input", "Microphone (2- USB PnP Sound Device)", "--output", "Speakers (2- USB PnP Sound Device)",
       "--ptt", "cm108", "--cm108", "0d8c:013c", "--cm108-gpio", "3"], str((args, probs)))
ok("...VARA's ports only on this PC unless allowed (no password on them)",
   vm.sara_args(dict(base, vara_remote=True), DU3FS_DEVICES, DU3FS_BOARDS)[0][3:5] == ["--bind", "0.0.0.0"])
ok("...VerityRF's own KISS port off (SARA FM's is stopped in VARA mode; BPQ32 must not find VARA there)",
   args[5:7] == ["--kiss", "0"])
ok("a chosen port is used (BPQ32 or Winlink Express set to 8900)",
   vm.sara_args(dict(base, vara_port="8900"), DU3FS_DEVICES, DU3FS_BOARDS)[0][1:3] == ["--port", "8900"])
p = vm.sara_args(dict(base, vara_port="8100x"), DU3FS_DEVICES, DU3FS_BOARDS)[2]
ok("a port that isn't a number is caught", any("VARA port" in x for x in p), str(p))
a2, e2, p2 = vm.sara_args(dict(base, ptt="DTR", serial_port="COM7"), DU3FS_DEVICES, [])
ok("DTR: serial PTT on that port, the line chosen through VerityRF's own environment variable",
   "--serial" in a2 and a2[a2.index("--serial") + 1] == "COM7"
   and e2 == {"VERITYRF_RIG_SERVE": "false", "VERITYRF_PTT_SERIAL_LINE": "dtr"}
   and not p2, str((a2, e2, p2)))
a3, e3, p3 = vm.sara_args(dict(base, ptt="RTS", serial_port="COM7"), DU3FS_DEVICES, [])
ok("RTS: serial PTT (VerityRF's default line), no line setting", e3 == {"VERITYRF_RIG_SERVE": "false"}
   and "serial" in a3 and not p3)
ok("VerityRF's own rigctld server is always turned off (it could key the radio, from the network, "
   "with no password, on rigctld's port)", all(vm.sara_args(dict(base, ptt=m, serial_port="COM7"),
                                                            DU3FS_DEVICES, DU3FS_BOARDS)[1].get("VERITYRF_RIG_SERVE")
                                               == "false" for m in ("CM108", "RTS", "DTR", "VOX", "HAMLIB")))
ok("VOX", vm.sara_args(dict(base, ptt="VOX"), DU3FS_DEVICES, [])[0][-2:] == ["--ptt", "vox"])
ok("HAMLIB: rigctld at SARA FM's host and port",
   vm.sara_args(dict(base, ptt="HAMLIB", hamlib_host="127.0.0.1", hamlib_port="4532"), DU3FS_DEVICES, [])[0][-4:]
   == ["--ptt", "rigctld", "--rigctld", "127.0.0.1:4532"])
p4 = vm.sara_args(dict(base, ptt="CI-V"), DU3FS_DEVICES, [])[2]
ok("CI-V: refused with what to do instead (VerityRF has no CI-V keying)", any("HAMLIB" in x for x in p4), str(p4))
p5 = vm.sara_args(dict(base, ptt="Pi GPIO"), DU3FS_DEVICES, [])[2]
ok("Pi GPIO: refused with what to do instead", any("Raspberry Pi GPIO" in x for x in p5), str(p5))
p6 = vm.sara_args(dict(base, input_device="Microphone (Realtek Audio)"), DU3FS_DEVICES, DU3FS_BOARDS)[2]
ok("a sound card VerityRF doesn't list: refused, listing the ones it does",
   any("Microphone (USB PnP Sound Device)" in x and "Realtek" in x for x in p6), str(p6))
ok("the command line reads as one would type it, names with spaces quoted",
   vm.command_text(["v.exe", "--input", "Microphone (2- USB PnP Sound Device)", "--fm", "wide"])
   == 'v.exe --input "Microphone (2- USB PnP Sound Device)" --fm wide')

with patch.object(sp.ptt_mod, "release_line", lambda m, **k: (True, "released")), \
        patch.object(sp, "app_dir", lambda: tmp), patch.object(vm, "VerityEngine", FakeEngine), \
        patch.object(vm, "list_devices", lambda exe, **k: DU3FS_DEVICES), \
        patch.object(sp.ptt_mod, "cm108_usb_ids", lambda: DU3FS_BOARDS), \
        patch.object(sp.App, "_vara_ptt_via_sara", lambda self: False):     # v0.9.226: the Windows way
    os.environ["FAKE_MODE"] = "polite"
    a = app(verityrf_path_var=Var(exe), vara_use_sara_var=Var(True),
            in_dev_var=Var("3: Microphone (2- USB PnP Sound Dev"), out_dev_var=Var("7: Speakers (2- USB PnP Sound Devi"),
            _ra_boards=[("RA-Board-1", PA, "CM108"), ("RA-Board-2", PB, "CM108")],
            ra_board_combo=types.SimpleNamespace(current=lambda: 1))
    a._connect_vara()
    cmd = a.vara.cmd if a.vara else []
    ok("...its logs go next to SARA FM's, where a station report finds them",
       "--log" in cmd and cmd[cmd.index("--log") + 1].endswith(os.path.join("logs", "verityrf")), str(cmd))
    ok("Start: VerityRF gets SARA FM's sound card, its RA-Board by USB id, and the VARA port",
       a.vara is not None and "--no-config" in cmd and cmd[cmd.index("--cm108") + 1] == "0d8c:013c"
       and cmd[cmd.index("--input") + 1] == "Microphone (2- USB PnP Sound Device)", str(cmd))
    ok("...and the log says where Winlink Express / BPQ32 connect",
       any("VARA port 8300 (data 8301)" in l for l in a.logs), str(a.logs[-2:]))
    a._stop_vara(quiet=True)

    errs = []
    with patch.object(sp.messagebox, "showerror", lambda t_, m: errs.append(m)):
        b = app(verityrf_path_var=Var(exe), vara_use_sara_var=Var(True), ptt_var=Var("CI-V"),
                in_dev_var=Var("3: Microphone (2- USB PnP Sound Dev"), out_dev_var=Var("7: Speakers (2- USB PnP Sound Devi"))
        b._connect_vara()
    ok("a setting VerityRF can't take: one message saying what to change, nothing started",
       b.vara is None and errs and "CI-V" in errs[0] and "Nothing was started" in errs[0], str(errs))

    c = app(verityrf_path_var=Var(exe), vara_use_sara_var=Var(False))
    c._connect_vara()
    ok("unticked: VerityRF runs on its own settings, SARA FM passes nothing but the mode",
       c.vara is not None and c.vara.cmd[-2:] == ["--fm", "wide"] and "--no-config" not in c.vara.cmd,
       str(c.vara.cmd if c.vara else None))
    c._stop_vara(quiet=True)


# the gauges after a session
class G:
    GREEN_LIT, AMBER_LIT, RED_LIT = "g", "a", "r"

    def __init__(self):
        self.calls = []

    def set_value(self, v, caption="", color=""):
        self.calls.append((v, caption, color))


gs = types.SimpleNamespace(speed_gauge=G(), snr_gauge=G())
sp.App._vara_gauges(gs, {"kind": "connected", "call": "4I1JKA-10"}, None)
sp.App._vara_gauges(gs, {"kind": "session", "tx": 14823, "rx": 88, "secs": 64, "bps": 1864,
                         "peer": "4I1JKA-10", "snr": 14.9}, None)
ok("VARA on SARA FM's gauges: the link named while it is up",
   gs.speed_gauge.calls[0] == (None, "VARA link: 4I1JKA-10", ""), str(gs.speed_gauge.calls))
ok("...after the session, its speed and S/N held on SPEED and S/N",
   gs.speed_gauge.calls[-1][0] == 1864 and "VARA" in gs.speed_gauge.calls[-1][1]
   and gs.snr_gauge.calls[-1][0] == 14.9 and "S/N +15 dB" in gs.snr_gauge.calls[-1][1],
   str((gs.speed_gauge.calls[-1], gs.snr_gauge.calls[-1])))
sp.App._vara_gauges(types.SimpleNamespace(), {"kind": "session", "bps": 1, "snr": 1.0}, None)
ok("...and a window without gauges (Gauges hidden, the Pi) is no error", True)

# backstop with two boards and no choice: refuse to guess
a = app(_ra_boards=[])
with patch.object(sp, "enumerate_ra_boards", lambda: [("RA-Board-1", b"A", "CM108"), ("RA-Board-2", b"B", "CM108")]):
    ok("two RA-Boards and none chosen: no release on a guessed board (it could be VARA FM's radio)",
       a._ptt_release_args() == ("CM108", None))

# the phone page
ok("the phone page has the VARA port and both options",
   all(k in web_ui.SETTINGS for k in ("vara_port", "vara_use_sara", "vara_remote")))
ok("the phone page can set the Modem and the VerityRF location",
   web_ui.SETTINGS["modem_mode"] == ("modem_mode_var", "choice") and "verityrf_path" in web_ui.SETTINGS
   and "check_verityrf" in web_ui.ACTIONS)
ok("...and counts VerityRF as running", web_ui._running(types.SimpleNamespace(_running=lambda: True, engine=None)))
ok("...offers the three modes", web_ui._modem_modes() == list(vm.MODES))

import threading
# ── v0.9.198: live readings from VerityRF's status port ──────────────
EV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata", "verityrf_events_k6irf.txt")
evs = list(vm.parse_sse(open(EV, "rb")))
ok("K6IRF's /events: the status events are read, the spectrum skipped",
   len(evs) > 20 and all(k == "status" for k, _ in evs), str(len(evs)))
ok("...the other kinds can be asked for",
   {k for k, _ in vm.parse_sse(open(EV, "rb"), want=("log", "system"))} == {"log", "system"})
ok("the speed level is read from \"(1)  566 bps RX\"", vm.parse_bitrate("(1)  566 bps RX") == (1, 566)
   and vm.parse_bitrate("") == (None, None))
first, last = vm.live_view(evs[0][1]), vm.live_view(evs[-1][1])
ok("K6IRF linked to 4I1JKA-10: S/N 18.3, 566 bps level 1, keyed",
   first["linked"] and first["peer"] == "4I1JKA-10" and first["snr"] == 18.3 and first["bps"] == 566
   and first["speed_level"] == 1 and first["ptt"] and not first["rx"], str(first))
ok("...the new S/N (SN 15.9) arrives with the next status", last["snr"] == 15.9, str(last))
rxing = [vm.live_view(s) for _, s in evs if (s.get("sense") or {}).get("vara")]
ok("...and VerityRF hearing VARA lights RX", rxing and all(v["rx"] for v in rxing))
ok("not linked: no station named", vm.live_view({"state": "idle", "peer": "X"})["peer"] is None)

import http.server
import socketserver
body = open(EV, "rb").read()


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/events":
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"not found")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            self.wfile.write(body)
            self.wfile.flush()
            time.sleep(3)
        except OSError:
            pass

    def log_message(self, *a):
        pass


class TS(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


srv = TS(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
ls = vm.StatusStream(srv.server_address[1]).start()
t0 = time.time()
while time.time() - t0 < 5 and (ls.latest is None or ls.latest.get("snr") != 15.9):
    time.sleep(0.05)
ok("the status port is followed: the latest status kept", ls.latest is not None and ls.latest.get("snr") == 15.9
   and ls.fresh() is not None, str(ls.latest and ls.latest.get("snr")))
t1 = time.time()
ls.stop()
ok("...and stops promptly", time.time() - t1 < 2.5 and not ls._thread.is_alive())
srv.shutdown()
srv.server_close()
dead = vm.StatusStream(srv.server_address[1])
dead.RETRY_S = 0.1
dead.start()
t0 = time.time()
while time.time() - t0 < 6 and not dead.error:      # Windows takes ~2 s to refuse a connection
    time.sleep(0.05)
ok("nothing listening on the status port: an error to log, no crash", dead.error and dead.latest is None, str(dead.error))
dead.stop()

# SARA FM's window, fed one live status
class Lamp:
    def __init__(self):
        self.on = None

    def set(self, on, color=None):
        self.on = on


class Meter(G):
    def __init__(self):
        super().__init__()
        self.levels = []

    def set_level(self, v):
        self.levels.append(v)


class FakeLive:
    error = None

    def __init__(self, st):
        self.st = st

    def fresh(self):
        return self.st


wa = types.SimpleNamespace(speed_gauge=G(), snr_gauge=G(), gauge=Meter(), tx_lamp=Lamp(), rx_lamp=Lamp(),
                           _log=lambda m: None)
sp.App._vara_live(wa, types.SimpleNamespace(live=FakeLive(evs[0][1])))
ok("live: TX lamp on while VerityRF keys the radio",
   wa.tx_lamp.on is True and wa.rx_lamp.on is False)
ok("live: SPEED starts at the link's first reading, with VARA's level in the caption; S/N follows",
   wa.speed_gauge.calls[-1][0] == 0 and "VARA lvl 1 (566)" in wa.speed_gauge.calls[-1][1]
   and wa.snr_gauge.calls[-1][0] == 18.3, str((wa.speed_gauge.calls, wa.snr_gauge.calls)))

# v0.9.201: delivered speed from K6IRF's real byte counts, on the capture's own clock
clk = [0.0]
dl = vm.Delivered(clock=lambda: clk[0])
rates = []
for _, s in evs:
    clk[0] = s["t"]
    rates.append((s["t"], s.get("buffer"), dl.update(s)))
first_sent = next(i for i, r in enumerate(rates) if r[1] == 0)
ok("delivered: nothing counted while the message only sits in VerityRF's buffer (tx_bytes - buffer)",
   all(r[2] == 0 for r in rates[:first_sent]), str(rates[:first_sent]))
fin = rates[-1][2]
ok("...then the 187 bytes sent and 3 received show as a delivered rate (~200 bps over the capture)",
   150 < fin < 300, f"{fin:.0f}")
ok("...below VARA's level-1 rate (566), as delivered speed should be", fin < 566)
ok("...the caption gives both", vm.speed_caption(fin, vm.live_view(evs[-1][1]))
   == f"{fin:,.0f} bps delivered \u00b7 VARA lvl 1 (566)")
nl = vm.Delivered(clock=lambda: clk[0])
ok("...a new link starts again from zero", nl.update(dict(evs[-1][1], link_t0=1.0)) == 0.0
   and dl.update(dict(evs[-1][1], link_t0=2.0, rx_bytes=0, tx_bytes=0, buffer=0)) == 0.0)
ok("...not linked: no reading", dl.update({"state": "idle"}) is None)
ok("live: RX LEVEL is left alone while transmitting", wa.gauge.levels == [])
rx_st = next(s for _, s in evs if (s.get("sense") or {}).get("vara"))
sp.App._vara_live(wa, types.SimpleNamespace(live=FakeLive(rx_st)))
ok("live: receiving -- RX lamp, and RX LEVEL shows VerityRF's input level",
   wa.rx_lamp.on is True and wa.tx_lamp.on is False and wa.gauge.levels[-1] == rx_st["level_db"])
n = len(wa.speed_gauge.calls)
sp.App._vara_live(wa, types.SimpleNamespace(live=FakeLive(dict(rx_st, state="idle"))))
ok("live: no link -- the last session's figures stay held", len(wa.speed_gauge.calls) == n)
notes = []
wb = types.SimpleNamespace(_log=notes.append, _vara_live_note=None)
fl = FakeLive(None)
fl.error = "HTTP Error 401: Unauthorized"
sp.App._vara_live(wb, types.SimpleNamespace(live=fl))
sp.App._vara_live(wb, types.SimpleNamespace(live=fl))
ok("live: the status port refusing (a token) is logged once", len(notes) == 1 and "401" in notes[0], str(notes))

# v0.9.208: VerityRF's drive level (K6IRF: -5 dB default vs VARA FM's -18)
base = {"input_device": "Microphone (2- USB PnP Sound Device)", "output_device": "Speakers (2- USB PnP Sound Device)",
        "ptt": "VOX", "vara_port": "8300"}
a1, e1, p1 = vm.sara_args(dict(base, vara_drive="-18"), DU3FS_DEVICES, [])
ok("drive level handed to VerityRF on VARA FM's scale (-18 dB)", e1.get("VERITYRF_MODEM_FM_DRIVE") == "-18" and not p1,
   str((e1, p1)))
_, e2, p2 = vm.sara_args(dict(base, vara_drive="5"), DU3FS_DEVICES, [])
ok("...out of range (-30..0) refused, nothing started", p2 and "drive level" in p2[0])
_, e3, _ = vm.sara_args(dict(base), DU3FS_DEVICES, [])
ok("...not set: VerityRF's own", "VERITYRF_MODEM_FM_DRIVE" not in e3)
ok("...and the name is one SARA FM checks VerityRF knows", "VERITYRF_MODEM_FM_DRIVE" in vm.SARA_ENV_NAMES)

# v0.9.214: SARA FM's TX delay is VerityRF's PTT lead (K6IRF: 600 ms over RemoteRig vs VerityRF's 50 ms)
_, e4, p4 = vm.sara_args(dict(base, tx_delay_ms="600"), DU3FS_DEVICES, [])
ok("SARA FM's TX delay (600 ms) handed to VerityRF as its PTT lead (0.600 s)", e4.get("VERITYRF_PTT_LEAD") == "0.600"
   and not p4, str(e4))
_, e5, _ = vm.sara_args(dict(base, tx_delay_ms="5000"), DU3FS_DEVICES, [])
ok("...held to VerityRF's 2 s at most", e5.get("VERITYRF_PTT_LEAD") == "2.000")
ok("...a name SARA FM checks VerityRF knows", "VERITYRF_PTT_LEAD" in vm.SARA_ENV_NAMES)

# v0.9.215: the level of the direction carrying the data (K6IRF: "lvl 1" at full speed)
lv = vm.live_view({"state": "linked", "peer": "4I1JKA-10", "bitrate_rx": "(1)  566 bps RX",
                   "bitrate_tx": "(9)  8400 bps TX"})
ok("sending: the speed level shown is ours (9), not the station's level-1 acknowledgements",
   lv["speed_level"] == 9 and lv["bps"] == 8400, str(lv))
lv = vm.live_view({"state": "linked", "bitrate_rx": "(7)  5200 bps RX", "bitrate_tx": "(1)  566 bps TX"})
ok("...receiving: the station's (7)", lv["speed_level"] == 7, str(lv))

# v0.9.224: the Pi -- PortAudio's "(hw:2,0)" -> VerityRF's ALSA name for that card
_alsa = ["default", "hw:CARD=Headphones,DEV=0", "plughw:CARD=Headphones,DEV=0", "hw:CARD=Device,DEV=0",
         "plughw:CARD=Device,DEV=0", "sysdefault:CARD=Device"]
_ids = {0: "Headphones", 2: "Device"}
ok("Pi: the RA-Board's card by number -> plughw by its id",
   vm.alsa_device("USB Audio Device: - (hw:2,0)", _alsa, card_id=_ids.get) == "plughw:CARD=Device,DEV=0")
ok("Pi: no plughw listed -> hw", vm.alsa_device("USB Audio Device: - (hw:2,0)", _alsa[:4], card_id=_ids.get)
   == "hw:CARD=Device,DEV=0")
ok("Pi: an unknown card number, or a name without (hw:N,M): none (SARA FM says so)",
   vm.alsa_device("X (hw:5,0)", _alsa, card_id=_ids.get) is None
   and vm.alsa_device("Microphone (2- USB Audio Device)", _alsa, card_id=_ids.get) is None)
_tmp_asound = tempfile.mkdtemp()
os.makedirs(os.path.join(_tmp_asound, "card2"))
open(os.path.join(_tmp_asound, "card2", "id"), "w").write("Device\n")
ok("Pi: the card's id is read from /proc/asound/cardN/id", vm._alsa_card_id(2, root=_tmp_asound) == "Device"
   and vm._alsa_card_id(3, root=_tmp_asound) is None)

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
