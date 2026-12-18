"""v0.9.226: SARA FM keys the radio for VerityRF (ptt_server.py): the
rigctld commands VerityRF's PTT uses, and the radio never left keyed."""
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ptt_server      # noqa: E402
import vara_mode as vm  # noqa: E402

pas, fail = [0], []


def ok(name, cond, detail=""):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name}  {detail}")


class FakePTT:
    def __init__(self, broken=False):
        self.on, self.calls, self.broken = False, [], broken

    def ptt_on(self):
        if self.broken:
            raise OSError("board gone")
        self.on = True
        self.calls.append("on")

    def ptt_off(self):
        self.on = False
        self.calls.append("off")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def ask(c, cmd):
    c.sendall((cmd + "\n").encode())
    buf = b""
    while not buf.endswith(b"\n"):
        buf += c.recv(100)
    return buf.decode().strip()


fp = FakePTT()
srv = ptt_server.PttServer(fp, free_port()).start()
c = socket.create_connection(("127.0.0.1", srv.port))
ok("t: not keyed", ask(c, "t") == "0")
ok("T 1 keys SARA FM's PTT, RPRT 0", ask(c, "T 1") == "RPRT 0" and fp.on)
ok("t: keyed", ask(c, "t") == "1")
ok("T 0 releases it", ask(c, "T 0") == "RPRT 0" and not fp.on)
ok("anything else: RPRT -11, as rigctld says (nothing keyed)", ask(c, "F 145000000") == "RPRT -11" and not fp.on)
ask(c, "T 1")
c.close()
time.sleep(0.3)
ok("VerityRF's connection gone while keyed: released", not fp.on and fp.calls[-1] == "off")
srv.stop()

fp2 = FakePTT()
srv2 = ptt_server.PttServer(fp2, free_port(), max_key_s=0.6).start()
c2 = socket.create_connection(("127.0.0.1", srv2.port))
ask(c2, "T 1")
time.sleep(1.4)
ok("keyed past the backstop: SARA FM releases it", not fp2.on)
ask(c2, "T 1")
srv2.stop()
ok("the server stopping releases the radio", not fp2.on)
c2.close()

notes = []
srv3 = ptt_server.PttServer(FakePTT(broken=True), free_port(), log=notes.append).start()
c3 = socket.create_connection(("127.0.0.1", srv3.port))
ok("a PTT that fails: RPRT -1 (VerityRF says so), and the log hears why",
   ask(c3, "T 1") == "RPRT -1" and any("board gone" in n for n in notes))
c3.close()
srv3.stop()

# vara_mode: VerityRF told to key through SARA FM
s = {"input_device": "USB Audio Device: - (hw:2,0)", "output_device": "USB Audio Device: - (hw:2,0)",
     "ptt": "CM108", "ra_board_path": b"1-1.4:1.3", "gpio_label": "GPIO3 (0x04)", "vara_port": "8300",
     "ptt_via": "127.0.0.1:8330"}
devs = "cpal source: plughw:CARD=Device,DEV=0\ncpal sink: plughw:CARD=Device,DEV=0\n"
_real = vm._alsa_card_id
vm.alsa_device.__defaults__ = (lambda n: "Device" if n == 2 else None,)
try:
    args, env, problems = vm.sara_args(s, devs, [(b"1-1.4:1.3", 0x0D8C, 0x12)])
finally:
    vm.alsa_device.__defaults__ = (_real,)
ok("the Pi: VerityRF keys through SARA FM (--ptt rigctld 127.0.0.1:8330), sound card by ALSA name",
   not problems and args[args.index("--ptt") + 1] == "rigctld" and args[args.index("--rigctld") + 1] == "127.0.0.1:8330"
   and "--cm108" not in args and args[args.index("--input") + 1] == "plughw:CARD=Device,DEV=0", str((args, problems)))
ok("Linux: VerityRF told to use ALSA through cpal (the Pi build has no PulseAudio)",
   args[args.index("--backend") + 1] == "cpal" if sys.platform.startswith("linux") else "--backend" not in args)
if sys.platform.startswith("linux"):
    _a, _e, _p = vm.sara_args(dict(s, rx_gain_db="24"), devs, [(b"1-1.4:1.3", 0x0D8C, 0x12)])
    ok("v0.9.230 Linux: VerityRF gets SARA FM's RX gain as its input gain, held to its +20 dB",
       _e.get("VERITYRF_AUDIO_INPUT_GAIN_DB") == "20.0", str(_e))
    _a, _e, _p = vm.sara_args(dict(s, rx_gain_db="13"), devs, [(b"1-1.4:1.3", 0x0D8C, 0x12)])
    ok("...13 dB as 13 dB", _e.get("VERITYRF_AUDIO_INPUT_GAIN_DB") == "13.0")
args, env, problems = vm.sara_args(dict(s, ptt="Pi GPIO"), devs.replace("plughw:CARD=Device,DEV=0", "x"), [])
ok("Pi GPIO PTT works for VerityRF too (it had none)", not any("GPIO keying" in p for p in problems), str(problems))
args, env, problems = vm.sara_args(dict(s, ptt="VOX", ptt_via=None), devs, [])
ok("VOX stays VOX", args[args.index("--ptt") + 1] == "vox")

# the window's side: SARA FM's PTT for VerityRF is opened before it can key (v0.9.228)
import types                    # noqa: E402
import sara_pingpong as sp      # noqa: E402


class V:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v


made = []


class FakeController:
    def __init__(self, **k):
        self.k, self.opened = k, False
        made.append(self)

    def open(self):
        self.opened = True

    def ptt_on(self):
        if not self.opened:
            raise RuntimeError("not open")

    def ptt_off(self):
        pass

    def close(self):
        self.closed = True


_real_pc = sp.PTTController
sp.PTTController = FakeController
try:
    w = types.SimpleNamespace(ptt_var=V(sp.PTT_CM108), _ra_boards=[("RA-Board-1", b"1-1.4:1.3", "CM108")],
                              ra_board_combo=types.SimpleNamespace(current=lambda: 0), gpio_pin_var=V("GPIO3 (0x04)"),
                              vara_port_var=V(str(free_port() - 30)), _log=lambda m: None,
                              _log_from_thread=lambda m: None, _refresh_ra_boards=lambda: None)
    started = sp.App._start_ptt_server(w)
    srv_, ctl = w._vara_ptt_srv
    ok("window: SARA FM's PTT for VerityRF is opened, on the RA-Board and pin SARA FM uses",
       started and ctl.opened and ctl.k == {"method": sp.PTT_CM108, "ra_board_path": b"1-1.4:1.3", "gpio_pin": 4})
    cc = socket.create_connection(("127.0.0.1", srv_.port))
    ok("...so VerityRF's T 1 keys it", ask(cc, "T 1") == "RPRT 0" and srv_.keyed)
    cc.close()
    sp.App._stop_ptt_server(w)
    ok("...and stopping releases and closes it", getattr(ctl, "closed", False) and not srv_.keyed)
finally:
    sp.PTTController = _real_pc

# v0.9.231: a VARA Ping's answer in the phone's ping picture
st = types.SimpleNamespace(call_var=V("DW3IRF"), target_var=V("K6IRF"), ping_state=None)
st._ping_rec = lambda **kw: sp.App._ping_rec(st, **kw)
sp.App._vara_ping_picture(st, {"ok": True, "method": "ping", "target": "K6IRF", "snr": 21.1, "vu": 4,
                               "their_snr": 25.0, "their_vu": -28})
ok("VARA Ping answered: the phone's boxes show both directions' S/N",
   st.ping_state["state"] == "ok" and st.ping_state["you"] == [21.1, None] and st.ping_state["they"] == [25.0, None]
   and st.ping_state["remote"] == "K6IRF" and any("VU here 4" in a for a in st.ping_state["advice"]), str(st.ping_state))
sp.App._vara_ping_picture(st, {"ok": False, "target": "K6IRF", "error": "K6IRF did not answer the VARA FM ping"})
ok("...no answer: shown as a timeout, saying why",
   st.ping_state["state"] == "timeout" and "did not answer" in st.ping_state["advice"][0])

# v0.9.232: a VARA Tune's answer in the phone's ping picture -- the best level's averages
import vara_ping as _vp
stats = _vp.DriveStats()
for d, ts, us in ((-15, 21.3, 18.0), (-15, 21.1, 19.0), (0, 3.4, 18.5)):
    stats.add(d, {"ok": True, "method": "ping", "their_snr": ts, "their_vu": -25, "snr": us})
vpo = types.SimpleNamespace(target="K6IRF", stats=stats)
st.ping_state = None
sp.App._vara_tune_picture(st, vpo, {"ok": True, "best": -15, "replies": 3, "pings": 3, "summary": stats.summary()})
ok("VARA Tune: the boxes show the best drive level's average S/N, both ways",
   st.ping_state["state"] == "ok" and abs(st.ping_state["they"][0] - 21.2) < 0.01
   and abs(st.ping_state["you"][0] - 18.5) < 0.01 and st.ping_state["remote"] == "K6IRF"
   and "best drive -15" in st.ping_state["advice"][0], str(st.ping_state))
sp.App._vara_tune_picture(st, vpo, {"ok": False, "error": "K6IRF answered none of the 5 pings"})
ok("...none answered: a timeout saying so", st.ping_state["state"] == "timeout" and "none" in st.ping_state["advice"][0])

# v0.9.232: VerityRF's status port opens late -- the gauges still follow within a second
import http.server, threading as _th, socket as _so, time as _t
import vara_mode as _vm
_s = _so.socket(); _s.bind(("127.0.0.1", 0)); _port = _s.getsockname()[1]; _s.close()
ss = _vm.StatusStream(port=_port).start()
class _H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        for _ in range(6):
          try:
            self.wfile.write(b'event: status\ndata: {"type":"status","state":"idle","level_db":-31.0}\n\n'); self.wfile.flush(); _t.sleep(0.25)
          except OSError:
            return
_t.sleep(1.0)                                    # VerityRF starting: refused meanwhile
_srv = http.server.HTTPServer(("127.0.0.1", _port), _H)
_th.Thread(target=_srv.serve_forever, daemon=True).start()
_t0 = _t.time()
while ss.fresh() is None and _t.time() - _t0 < 3:
    _t.sleep(0.05)
got = _t.time() - _t0
ss.stop(); _srv.shutdown()
ok("status port opening 1 s late: readings arrive within a second (was 3 s, after a 5 s ping was nearly over)",
   ss.fresh() is not None or got < 1.0, f"{got:.2f}s")

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
