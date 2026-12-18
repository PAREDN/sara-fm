"""Offline checks for v0.9.216: radio_lock.py (one radio, two modems),
gateway_role.py (volunteer / gateway, watching BPQ32's VerityRF) and the
PTT's use of the lock."""
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import radio_lock as rl        # noqa: E402
import gateway_role as gr      # noqa: E402
import vara_mode as vm         # noqa: E402
import ptt as ptt_mod          # noqa: E402

pas, fail = [0], []


def ok(name, cond, detail=""):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name}  {detail}")


tmp = tempfile.mkdtemp()

# ── radio_lock ──
ok("lock_path: off, a name in the shared folder, a path",
   rl.lock_path("") is None and rl.lock_path("PAREDN-RADIO") == os.path.join(rl.lock_dir(), "PAREDN-RADIO.lock")
   and rl.lock_path(os.path.join(tmp, "x.lock")) == os.path.join(tmp, "x.lock"))
ok("lock_dir: %ProgramData%\\PAREDN on Windows, /tmp elsewhere",
   rl.lock_dir() == ("/tmp" if not sys.platform.startswith("win") else
                     os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "PAREDN")))
path = os.path.join(tmp, "radio.lock")
a, b = rl.RadioLock(path), rl.RadioLock(path)
ok("a lock: taken at once when free", a.hold(1.0) and a.held)
t0 = time.monotonic()
got = b.hold(0.3)
ok("the other modem waits, then goes ahead without it after the longest wait",
   not got and not b.held and time.monotonic() - t0 >= 0.29)
a.release()
ok("released: the other gets it", b.hold(0.3))
b.release()
notes = []
off = rl.RadioLock("", log=notes.append)
ok("off: nothing to take, nothing logged", not off.enabled and not off.hold(1.0) and not notes)
noted = []
c = rl.RadioLock(path, log=noted.append)
a.hold(1.0)
c.hold(0.2)
ok("a wait that ran out is logged", any("transmitting anyway" in n for n in noted), str(noted))
a.release()

# another process holding it -- VerityRF stands in as a Python process taking the same lock
holder = subprocess.Popen([sys.executable, "-c", (
    "import sys,time; sys.path.insert(0, %r); import radio_lock as rl; "
    "l = rl.RadioLock(%r); l.hold(5); print('held', flush=True); time.sleep(0.8); l.release(); "
    "print('free', flush=True); time.sleep(0.5)") % (HERE, path)], stdout=subprocess.PIPE, text=True)
line = holder.stdout.readline().strip()
d = rl.RadioLock(path)
t0 = time.monotonic()
got = d.hold(5.0)
waited = time.monotonic() - t0
ok("another process's lock: waited for until it let go (0.8 s)",
   line == "held" and got and 0.4 < waited < 3.0, f"{line} {got} {waited:.2f}")
d.release()
holder.wait(10)

# a crashed holder: the OS frees it
crash = subprocess.Popen([sys.executable, "-c", (
    "import sys,os,time; sys.path.insert(0, %r); import radio_lock as rl; "
    "l = rl.RadioLock(%r); l.hold(5); print('held', flush=True); time.sleep(30)") % (HERE, path)],
    stdout=subprocess.PIPE, text=True)
crash.stdout.readline()
crash.kill()
crash.wait(10)
e = rl.RadioLock(path)
ok("a modem that crashed holding the radio leaves it free", e.hold(2.0))
e.release()

# the Rust fork's lock (if a built verityrf is next to this file's sibling repo) is checked there:
# crates/verityrf-host/src/radio_lock.rs one_holder_at_a_time_and_released_on_drop

# ── PTTController takes it ──
p1 = ptt_mod.PTTController(method=ptt_mod.PTT_VOX, radio_lock=path)
p2 = ptt_mod.PTTController(method=ptt_mod.PTT_VOX, radio_lock=path)
p1.ptt_on()
ok("PTT on: the radio lock is held", p1.radio.held)
ok("a second PTT on the same radio can't take it while the first transmits", not p2.radio.hold(0.2))
p1.ptt_off()
ok("PTT off: released", not p1.radio.held and p2.radio.hold(0.2))
p2.radio.release()
p3 = ptt_mod.PTTController(method=ptt_mod.PTT_VOX)
p3.ptt_on()
ok("no radio lock set (a volunteer station): PTT as before", not p3.radio.enabled and p3._keyed)
p3.ptt_off()
p1.ptt_on()
p1.close()
ok("closing the modem lets go of the radio", not p1.radio.held)

# ── roles ──
folder = tempfile.mkdtemp()
ok("no installer answer, no role in the settings: nothing applied", gr.role_to_apply({}, folder) == (None, None))
with open(os.path.join(folder, gr.ROLE_FILE), "w") as fh:
    fh.write("gateway\r\n")
role, preset = gr.role_to_apply({"modem_mode": vm.MODE_AUTO_NARROW, "callsign": "DU3FS"}, folder)
ok("installer said gateway: SARA mode, radio lock, watching VerityRF",
   role == gr.ROLE_GATEWAY and preset == {"modem_mode": vm.MODE_SARA, "radio_lock": "PAREDN-RADIO",
                                          "watch_verityrf": True}, str(preset))
ok("an upgrade (role already in the settings) keeps everything",
   gr.role_to_apply({"station_role": "gateway", "radio_lock": "VHF"}, folder) == (None, None))
with open(os.path.join(folder, gr.ROLE_FILE), "w", encoding="utf-8-sig") as fh:
    fh.write("Volunteer\n")
role, preset = gr.role_to_apply({}, folder)
ok("installer said volunteer (BOM, any case): no lock, no watching, the mode untouched",
   role == gr.ROLE_VOLUNTEER and "modem_mode" not in preset and preset["radio_lock"] == "")
with open(os.path.join(folder, gr.ROLE_FILE), "w") as fh:
    fh.write("server\n")
ok("an unknown word is ignored", gr.read_install_role(folder) is None)


# ── BPQ32's VerityRF, watched ──
def status(state="idle", peer="", ptt=False, rx=0, tx=0, snr=None, br="(1)  0 bps RX"):
    return {"state": state, "peer": peer, "ptt": ptt, "rx_bytes": rx, "tx_bytes": tx, "snr": snr,
            "bitrate_rx": br, "bitrate_tx": "(1)  0 bps TX", "level_db": -30.0, "sense": {}}


class FakeStream:
    def __init__(self):
        self.st, self.error, self.connected, self.started = None, None, False, False

    def start(self):
        self.started = True
        return self

    def stop(self):
        self.started = False

    def fresh(self):
        return self.st


now = [1000.0]
fs = FakeStream()
w = gr.GatewayWatch(clock=lambda: now[0], stream=fs).start()
fs.error = "[WinError 10061] No connection could be made"
lines, st = w.poll()
ok("VerityRF not running yet: said once, gently",
   len(lines) == 1 and "not running yet" in lines[0] and st is None, str(lines))
ok("...and not again", w.poll()[0] == [])
fs.error, fs.connected, fs.st = None, True, status()
lines, _ = w.poll()
ok("BPQ32 started it: said so", any("is running" in x for x in lines), str(lines))
fs.st = status("linked", "4I1JKA-10", rx=100, snr=15.0)
lines, st = w.poll()
ok("a VARA FM caller: the session is logged with the peer",
   lines == ["Gateway: VARA FM session with 4I1JKA-10 (VerityRF)."] and gr.GatewayWatch.busy(st), str(lines))
now[0] += 42
fs.st = status("linked", "4I1JKA-10", rx=12500, tx=900, snr=17.0, ptt=True)
w.poll()
fs.st = status("linked", "4I1JKA-10", rx=12500, tx=900, snr=16.0)
w.poll()
fs.st = status()
lines, st = w.poll()
ok("the session's end: how long, bytes each way, typical S/N",
   len(lines) == 1 and "42 s" in lines[0] and "received 12.2 kB" in lines[0] and "sent 900 bytes" in lines[0]
   and "S/N +16 dB" in lines[0], str(lines))
ok("idle again: SARA FM's own lamps and gauges", not gr.GatewayWatch.busy(st))
ok("a transmission alone (its ID, a ping answer) also takes the lamps", gr.GatewayWatch.busy(status(ptt=True)))
fs.st = status("linked", "DU2UXH", rx=10)
w.poll()
fs.st, fs.connected, fs.error = None, False, "connection refused"
lines, _ = w.poll()
ok("BPQ32 closed mid-session: the session ends, and VerityRF's going is said",
   len(lines) == 2 and "DU2UXH ended" in lines[0] and "VerityRF went away" in lines[0]
   and "stopped" in lines[1], str(lines))
w.stop()
ok("stopped: its stream stopped", not fs.started)

# the real StatusStream against nothing: never raises, reports the error
real = gr.GatewayWatch(port=1).start()
time.sleep(0.5)
lines, st = real.poll()
real.stop()
ok("the real stream with nothing listening: no exception, no status", st is None)

# ── v0.9.217: VARA Ping on a gateway ──
ok("ping_busy: both modems idle -> go", gr.ping_busy(False, status()) == "" and gr.ping_busy(False, None) == "")
ok("ping_busy: SARA FM transmitting -> wait", "SARA FM is transmitting" in gr.ping_busy(True, status()))
ok("ping_busy: BPQ32's VerityRF in a session -> wait, naming the station",
   "4I1JKA-10" in gr.ping_busy(False, status("linked", "4I1JKA-10")))
ok("ping_busy: BPQ32's VerityRF transmitting (its ID, a ping answer) -> wait",
   "transmitting" in gr.ping_busy(False, status(ptt=True)))
base_args = ["--no-config", "--port", "8300", "--bind", "0.0.0.0", "--kiss", "0", "--status-bind", "127.0.0.1",
             "--input", "Mic", "--ptt", "cm108"]
pa = gr.ping_args(base_args, 8310)
ok("ping_args: its own port, this PC only, no status port (8320 is BPQ32's); the rest kept",
   pa[pa.index("--port") + 1] == "8310" and pa[pa.index("--bind") + 1] == "127.0.0.1"
   and pa[-2:] == ["--status-port", "0"] and "--input" in pa and base_args[2] == "8300", str(pa))
tf = os.path.join(tmp, "verityrf.toml")
with open(tf, "w") as fh:
    fh.write('[modem]\nmode = "fm"\nfm_bandwidth = "narrow"\n')
ok("gateway_bandwidth: BPQ32's VerityRF's own (narrow)", gr.gateway_bandwidth(tf) == "narrow")
ok("gateway_bandwidth: unreadable -> wide", gr.gateway_bandwidth(os.path.join(tmp, "none.toml")) == "wide")

# the window's side: busy refuses, an old verityrf.exe refuses, idle starts one beside SARA FM
import types                   # noqa: E402
import sara_pingpong as sp     # noqa: E402
logs = []
started = []


class FakeVE:
    def __init__(self, exe, mode, extra_args=None, env=None):
        self.exe, self.mode, self.args, self.env = exe, mode, extra_args, env
        started.append(self)

    def start(self):
        pass

    def stop(self):
        self.stopped = True
        return "stopped"


gw = types.SimpleNamespace(engine=types.SimpleNamespace(_ptt_keyed=True), _log=logs.append,
                           station_role="gateway", radio_lock_name="PAREDN-RADIO",
                           _verityrf_exe=lambda: "/x/verityrf.exe", _gw_lock_ok={"/x/verityrf.exe": True})
ok("App: a gateway is told from a volunteer station", sp.App._is_paredn_gateway(gw)
   and not sp.App._is_paredn_gateway(types.SimpleNamespace(station_role="volunteer", radio_lock_name="")))
ok("App: SARA FM transmitting -> 'try again in a moment', nothing started",
   sp.App._gw_ping_start(gw, "4I1JKA") is None and "try again in a moment" in logs[-1] and not started, logs[-1:])
gw.engine._ptt_keyed = False
gw._gw_lock_ok = {"/x/verityrf.exe": False}
ok("App: a verityrf.exe without the radio lock is not started on a gateway",
   sp.App._gw_ping_start(gw, "4I1JKA") is None and "no radio lock" in logs[-1] and not started, logs[-1:])
gw._gw_lock_ok = {"/x/verityrf.exe": True}
gw._vara_sara_args = None
_saved = (sp.vara_mode.VerityEngine, sp.App._vara_sara_args, sp.App._vara_port)
sp.vara_mode.VerityEngine = FakeVE
sp.App._vara_sara_args = lambda self, exe: (list(base_args), {"VERITYRF_RIG_SERVE": "false"}, [])
sp.App._vara_port = lambda self: 8300
try:
    port = sp.App._gw_ping_start(gw, "4I1JKA")
finally:
    sp.vara_mode.VerityEngine, sp.App._vara_sara_args, sp.App._vara_port = _saved
v = started[-1] if started else None
ok("App: idle -> SARA FM's own VerityRF for the ping, beside SARA FM, with the radio lock",
   port == sp.vara_door.inner_port(8300) and v is not None and v.env.get("VERITYRF_PTT_RADIO_LOCK") == "PAREDN-RADIO"
   and v.args[-2:] == ["--status-port", "0"] and gw.engine is not None, str((port, v and v.args)))
gw._drain_vara = lambda v: None
sp.App._gw_ping_stop(gw, "VARA Ping")
ok("App: done -> that VerityRF stopped, SARA FM's modem untouched",
   getattr(v, "stopped", False) and gw._gw_ping_engine is None and gw.engine is not None)

# ── v0.9.218: a gateway answers SARA FM pings to its gateway callsign too ──
import protocol as proto       # noqa: E402


class SV:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


st = types.SimpleNamespace(call_var=SV("DV1UK"), ping_also_var=SV("dv1uk-10, DV1UK-4"))
ping = lambda to: proto.PingPongMessage.unpack(proto.make_ping("DW1IRF", to, 5))
ok("ping to the base call: answered as DV1UK", sp.App._ping_answer_as(st, ping("DV1UK")) == "DV1UK")
ok("ping to the gateway callsign: answered AS DV1UK-10 (the caller sees the station it called)",
   sp.App._ping_answer_as(st, ping("DV1UK-10")) == "DV1UK-10")
ok("...any listed one (BBS DV1UK-4); case and spaces don't matter",
   sp.App._ping_answer_as(st, ping("DV1UK-4")) == "DV1UK-4")
ok("an SSID not listed is another station: not answered", sp.App._ping_answer_as(st, ping("DV1UK-7")) is None)
ok("broadcast: answered with the station's own call", sp.App._ping_answer_as(st, ping(proto.BROADCAST)) == "DV1UK")
st2 = types.SimpleNamespace(call_var=SV("DW1IRF"), ping_also_var=SV(""))
ok("a volunteer station with nothing listed: as before", sp.App._ping_answer_as(st2, ping("DW1IRF")) == "DW1IRF"
   and sp.App._ping_answer_as(st2, ping("DW1IRF-10")) is None)
pong = proto.PingPongMessage.unpack(proto.make_pong("DV1UK-10", "DW1IRF", 5, 12.0, -30.0))
ok("DV1UK-10 fits the pong's callsign field whole", pong.from_call == "DV1UK-10")

# switching back to a volunteer station puts Auto back (DW1IRF: "cannot open connection")
vs_ = types.SimpleNamespace(station_role="gateway", modem_mode_var=SV(vm.MODE_SARA), gateway_var=SV(True),
                            _log=lambda m: None, _save_settings=lambda: None, _on_modem_mode_change=lambda: None,
                            role_var=None)
sp.App._set_role(vs_, gr.ROLE_VOLUNTEER)
ok("back to a volunteer station: Modem Auto again, no radio lock, per-caller levels",
   vs_.modem_mode_var.get() == vm.DEFAULT_MODE and vs_.radio_lock_name == "" and vs_.gateway_var.get() is False,
   str(vs_.modem_mode_var.get()))

# ── v0.9.219: a SARA FM ping while Auto has VerityRF up ──
side_logs = []


class FakeLive:
    def __init__(self, st):
        self.st = st

    def fresh(self):
        return self.st


class FakeEngine:
    def __init__(self):
        self.ptt, self.stopped = None, False

    def stop(self):
        self.stopped = True


def side_app(st):
    a = types.SimpleNamespace(vara=types.SimpleNamespace(live=FakeLive(st), running=True), engine=None,
                              bridge=None, _log=side_logs.append, _vping=None)
    a._connect = lambda: setattr(a, "engine", FakeEngine())
    return a


a1 = side_app(status("linked", "DV1UK-10"))
ok("VerityRF linked: no SARA ping (opening the RA-Board would cut a VARA transmission)",
   not sp.App._side_ping_start(a1) and a1.engine is None and "DV1UK-10" in side_logs[-1], side_logs[-1:])
a2 = side_app(status())
ok("VerityRF idle (the Winlink VARA FM session open, no link): SARA FM's modem starts for the ping",
   sp.App._side_ping_start(a2) and a2.engine is not None and a2._side_ping is True)
ok("...a second one meanwhile waits", not sp.App._side_ping_start(a2))
eng = a2.engine
sp.App._side_ping_end(a2)
ok("ping over: SARA FM's modem stops again, VerityRF untouched",
   eng.stopped and a2.engine is None and a2._side_ping is None and a2.vara is not None)

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
