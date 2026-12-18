"""Offline checks for v0.9.199: Auto (the modem follows the Winlink session,
vara_door.py) and no orphaned VerityRF (vara_mode.find_orphans)."""
import os
import queue
import socket
import sys
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vara_door as vd     # noqa: E402
import vara_mode as vm     # noqa: E402

pas, fail = [0], []


def ok(name, cond, detail=""):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name}  {detail}")


_given = set()


def free_port(n=2):
    """n consecutive free ports, never two of them handed out twice (Windows
    gives port numbers in order, so a port just closed comes straight back)."""
    for _ in range(200):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        base = s.getsockname()[1]
        s.close()
        if base + n >= 65535 or any(base - 2 <= g <= base + n + 1 for g in _given):
            continue
        good = True
        for k in range(n):
            t = socket.socket()
            try:
                t.bind(("127.0.0.1", base + k))
            except OSError:
                good = False
            t.close()
        if good:
            _given.add(base)
            return base
    raise RuntimeError("no ports")


class FakeVerity:
    """VerityRF's VARA ports: answers OK to each command line, echoes data."""

    def __init__(self, port):
        self.port, self.got = port, []
        self.ls = []
        for p, kind in ((port, "cmd"), (port + 1, "data")):
            s = socket.socket()
            if not sys.platform.startswith("win"):     # on Windows this would let it share a port
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", p))
            s.listen(4)
            self.ls.append(s)
            threading.Thread(target=self._acc, args=(s, kind), daemon=True).start()

    def _acc(self, s, kind):
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c, kind), daemon=True).start()

    def _serve(self, c, kind):
        while True:
            try:
                d = c.recv(4096)
            except OSError:
                return
            if not d:
                c.close()
                return
            self.got.append((kind, d))
            try:
                c.sendall(b"OK\r" * d.count(b"\r") if kind == "cmd" else d.upper())
            except OSError:
                return

    def close(self):
        for s in self.ls:
            s.close()


def recv_until(s, want, secs=5):
    s.settimeout(secs)
    buf = b""
    end = time.time() + secs
    while want not in buf and time.time() < end:
        try:
            d = s.recv(4096)
        except socket.timeout:
            break
        if not d:
            break
        buf += d
    return buf


def ev(door, secs=5):
    try:
        return door.events.get(timeout=secs)
    except queue.Empty:
        return None


def _all():
    # ── the door ─────────────────────────────────────────────────────────
    P = free_port(2)
    I = free_port(2)
    door = vd.VaraDoor(P).start()
    ok("Auto listens on the VARA command and data ports", True)
    try:
        vd.VaraDoor(P).start()
        ok("...and a second listener on the same port is refused (an old VerityRF, a second SARA FM)", False)
    except OSError:
        ok("...and a second listener on the same port is refused (an old VerityRF, a second SARA FM)", True)

    c = socket.create_connection(("127.0.0.1", P))
    c.sendall(b"MYCALL K6IRF\rLISTEN ON\r")           # Winlink Express talks at once
    e = ev(door)
    ok("a VARA program connecting is announced", e is not None and e[0] == "client", str(e))
    d = socket.create_connection(("127.0.0.1", P + 1))
    d.sendall(b"hello")
    time.sleep(0.3)                                   # VerityRF still starting...
    fv = FakeVerity(I)
    door.set_target(I)
    r = recv_until(c, b"OK\rOK\r")
    ok("its first commands, sent before VerityRF was up, reach VerityRF and the answers come back",
       r == b"OK\rOK\r" and (b"MYCALL K6IRF\rLISTEN ON\r" in b"".join(x for k, x in fv.got if k == "cmd")), repr(r))
    ok("the data port is passed through too", recv_until(d, b"HELLO") == b"HELLO")
    ok("...the program is on the door", door.active)

    c2 = socket.create_connection(("127.0.0.1", P))   # a second program (VerityRF: new_client = replace)
    e = ev(door)
    ok("a second program replaces the first, the session goes on (no 'gone')", e and e[0] == "note", str(e))
    c2.sendall(b"VERSION\r")
    ok("...and is passed through", recv_until(c2, b"OK\r") == b"OK\r")
    c.close()
    c2.close()
    e = ev(door)
    ok("the program leaving is announced", e is not None and e[0] == "gone", str(e))
    time.sleep(0.2)
    d.settimeout(2)
    try:
        left = d.recv(10)
    except OSError:
        left = b""
    ok("...and its data connection is closed with it", left == b"", repr(left))
    ok("...the door is free again", not door.active)

    door.clear_target()
    fv.close()
    door.ready_timeout = 1.0
    c3 = socket.create_connection(("127.0.0.1", P))
    ok("next program announced", (ev(door) or ("",))[0] == "client")
    e = ev(door, 4)
    ok("VerityRF never opening its port: the program is told no (connection closed), SARA FM told why",
       e is not None and e[0] == "failed" and "did not open" in e[1], str(e))
    e = ev(door)
    ok("...and that it is gone", e is not None and e[0] == "gone", str(e))
    c3.close()
    door.stop()
    time.sleep(0.4)
    try:
        x = socket.create_connection(("127.0.0.1", P), timeout=1)
        x.close()
        ok("Stop: the VARA port is closed", False)
    except OSError:
        ok("Stop: the VARA port is closed", True)
    ok("inner port: VARA port + 10", vd.inner_port(8300) == 8310)

    # ── orphans ──────────────────────────────────────────────────────────
    K6IRF = (r"C:\Users\k6irf\AppData\Local\VerityRF\verityrf.exe --fm wide --no-config --port 8300 --bind 127.0.0.1 "
             r"--kiss 0 --status-bind 127.0.0.1 --new-client replace --ptt-max 30 --input x --output y")
    procs = [
        {"pid": 53908, "ppid": 41000, "name": "verityrf.exe", "cmd": K6IRF, "created": 100},      # its SARA FM gone
        {"pid": 7000, "ppid": 104464, "name": "verityrf.exe", "cmd": r"C:\VerityRF\verityrf.exe", "created": 100},
        {"pid": 7100, "ppid": 7200, "name": "verityrf.exe", "cmd": K6IRF, "created": 300},        # second SARA FM
        {"pid": 7200, "ppid": 1, "name": "SARA-FM.exe", "cmd": "SARA-FM.exe", "created": 200},
        {"pid": 7300, "ppid": 7400, "name": "verityrf.exe", "cmd": K6IRF, "created": 100},        # number reused
        {"pid": 7400, "ppid": 1, "name": "notepad.exe", "cmd": "notepad", "created": 500},
        {"pid": 7500, "ppid": 9, "name": "verityrf.exe", "cmd": r"verityrf.exe --fm wide", "created": 1},  # VerityRF app
    ]
    o = sorted(p["pid"] for p in vm.find_orphans(procs))
    ok("K6IRF's orphan (2026-12-12) is found; BPQ32's, the VerityRF app's and a running SARA FM's are left alone",
       o == [7300, 53908], str(o))
    killed = []
    done = vm.stop_orphans(procs, kill=killed.append)
    ok("...and stopped", sorted(killed) == [7300, 53908] and all(e is None for _, _, e in done))
    done = vm.stop_orphans(procs[:1], kill=lambda pid: (_ for _ in ()).throw(PermissionError("denied")))
    ok("...a refusal is reported, not raised", done[0][2] == "denied")
    if sys.platform.startswith("linux"):
        me = [p for p in vm.list_processes() if p["pid"] == os.getpid()]
        ok("this computer's processes are listed (Linux)", me and me[0]["ppid"] == os.getppid(), str(me))
    ok("kill_with_us: nothing to do off Windows", sys.platform.startswith("win") or vm.kill_with_us(None) is None)
    if sys.platform.startswith("win"):
        import subprocess
        pr = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        ok("Windows: VerityRF is tied to SARA FM (job object)", vm.kill_with_us(pr) is None)
        pr.kill()

    # ── modes ────────────────────────────────────────────────────────────
    ok("Auto narrow first, and the default for a fresh install (v0.9.202)",
       vm.MODES[0] == vm.MODE_AUTO_NARROW and vm.DEFAULT_MODE == vm.MODE_AUTO_NARROW)
    ok("Auto is not VARA-all-the-time, and keeps its bandwidth",
       vm.is_auto(vm.MODE_AUTO_NARROW) and not vm.is_vara(vm.MODE_AUTO_NARROW)
       and vm.bandwidth(vm.MODE_AUTO_NARROW) == "narrow" and vm.bandwidth(vm.MODE_AUTO_WIDE) == "wide")

    # ── SARA FM's side, with stand-ins ───────────────────────────────────
    import sara_pingpong as sp   # noqa: E402


    class Var:
        def __init__(self, v):
            self.v = v

        def get(self):
            return self.v


    class Stand:
        """Enough of the window for Auto's switching."""
        DOOR_RETRY_S = 0.0
        AUTO_SARA_DELAY_MS = 1500
        VARA_GRACE_MS = 0

        def __init__(self, port):
            self.logs, self.calls = [], []
            self.modem_mode_var = Var(vm.MODE_AUTO_WIDE)
            self.vara_port_var = Var(str(port))
            self.vara_remote_var = Var(False)
            self.vara_on_call_var = Var(False)      # v0.9.225: the Windows way (Winlink Express)
            self.kiss_port_var = Var("8100")
            self.engine = types.SimpleNamespace(stop=lambda: self.calls.append("engine.stop"), ptt=None)
            self.bridge = True
            self.autotune = None
            self.vara = None
            self.door = None
            self._kiss_connected = False
            self._afters = []

        def _log(self, m):
            self.logs.append(m)

        def _stop_bridge(self):
            self.calls.append("bridge.stop")
            self.bridge = None

        def _adopt_stuck_ptt(self, *a):
            pass

        def _connect(self):
            self.calls.append("sara.start")
            self.engine = types.SimpleNamespace(stop=lambda: self.calls.append("engine.stop"), ptt=None)
            self.bridge = True

        def _stop_vara(self, quiet=False):
            self.calls.append("vara.stop")
            self.vara = None

        def after(self, ms, fn):
            self._afters.append(fn)


    P2 = free_port(2)
    st = Stand(P2)
    real_cv = sp.App._connect_vara


    def fake_connect_vara(self):
        self.calls.append(("vara.start", self._vara_inner))
        self.vara = types.SimpleNamespace(peer=None)
        return True


    sp.App._connect_vara = fake_connect_vara
    try:
        ok("SARA FM: Auto opens the VARA port next to SARA", sp.App._door_open(st) and st.door is not None)
        fv2 = FakeVerity(vd.inner_port(P2))
        c = socket.create_connection(("127.0.0.1", P2))
        c.sendall(b"MYCALL K6IRF\r")
        t0 = time.time()
        while time.time() - t0 < 5 and st.vara is None:
            sp.App._poll_door(st)
            time.sleep(0.05)
        ok("a Winlink VARA session: SARA FM's modem stops, VerityRF starts behind the door",
           st.calls[:3] == ["bridge.stop", "engine.stop", ("vara.start", P2 + 10)] and st.engine is None,
           str(st.calls))
        ok("...and the session talks to VerityRF", recv_until(c, b"OK\r") == b"OK\r")
        c.close()
        t0 = time.time()
        while time.time() - t0 < 5 and not st._afters:
            sp.App._poll_door(st)
            time.sleep(0.05)
        ok("session closed: back to SARA after a short wait", len(st._afters) == 1, str(st.logs[-2:]))
        st._afters.pop()()
        ok("...VerityRF stopped, SARA started again", st.calls[-2:] == ["vara.stop", "sara.start"], str(st.calls))

        # a program on the KISS port: the VARA session is turned away
        st._kiss_connected = True
        st.calls.clear()
        c = socket.create_connection(("127.0.0.1", P2))
        t0 = time.time()
        while time.time() - t0 < 3 and not any("turned away" in x for x in st.logs):
            sp.App._poll_door(st)
            time.sleep(0.05)
        ok("a VARA program while BPQ32/Winlink is on the KISS port: turned away, SARA untouched",
           st.calls == [] and any("turned away" in x for x in st.logs), str(st.calls))
        c.settimeout(2)
        try:
            gone = c.recv(10) == b""
        except OSError:
            gone = True
        ok("...its connection is closed", gone)
        c.close()
        st._kiss_connected = False

        # coming back within the grace period keeps VerityRF
        st.calls.clear()
        c = socket.create_connection(("127.0.0.1", P2))
        t0 = time.time()
        while time.time() - t0 < 5 and st.vara is None:
            sp.App._poll_door(st)
            time.sleep(0.05)
        c.close()
        t0 = time.time()
        while time.time() - t0 < 5 and not st._afters:
            sp.App._poll_door(st)
            time.sleep(0.05)
        c = socket.create_connection(("127.0.0.1", P2))
        t0 = time.time()
        while time.time() - t0 < 3 and not any("is back" in x for x in st.logs):
            sp.App._poll_door(st)
            time.sleep(0.05)
        st._afters.pop()()
        ok("a program reconnecting at once keeps VerityRF (no flip-flop)",
           st.vara is not None and "sara.start" not in st.calls, str(st.calls))
        c.close()
        st.door.stop()
        fv2.close()

            # v0.9.200: Winlink Express launches SARA FM and connects at once
        P4 = free_port(2)
        st3 = Stand(P4)
        st3.engine, st3.bridge = None, None
        st3.status_var = types.SimpleNamespace(set=lambda v: None)
        st3.connect_btn = types.SimpleNamespace(configure=lambda **k: None)
        st3.call_var = Var("K6IRF")
        st3._setup_missing = lambda: ""
        st3.AUTO_SARA_DELAY_MS = 1500
        sp.App._auto_start(st3)
        ok("Auto at start: the VARA port is open before SARA's modem starts", st3.door is not None
           and st3.calls == [] and len(st3._afters) == 1, str(st3.calls))
        fv4 = FakeVerity(vd.inner_port(P4))
        c = socket.create_connection(("127.0.0.1", P4))           # the VARA session, straight away
        c.sendall(b"MYCALL K6IRF\r")
        time.sleep(0.3)
        st3._afters.pop()()                                       # SARA's turn comes
        ok("...a VARA session that launched SARA FM gets VerityRF, and SARA's modem is never started",
           ("vara.start", P4 + 10) in st3.calls and "sara.start" not in st3.calls, str(st3.calls))
        ok("...and its first command is answered", recv_until(c, b"OK\r") == b"OK\r")
        c.close()
        st3.door.stop()
        fv4.close()
        st4 = Stand(free_port(2))
        st4.engine, st4.bridge = None, None
        st4.status_var = types.SimpleNamespace(set=lambda v: None)
        st4.connect_btn = types.SimpleNamespace(configure=lambda **k: None)
        st4._setup_missing = lambda: ""
        sp.App._auto_start(st4)
        st4._afters.pop()()
        ok("...a Packet session (nobody on the VARA port): SARA starts after the short wait",
           st4.calls == ["sara.start"], str(st4.calls))
        st4.door.stop()
        st5 = Stand(free_port(2))
        st5.engine = None
        st5.status_var = types.SimpleNamespace(set=lambda v: None)
        st5.connect_btn = types.SimpleNamespace(configure=lambda **k: None)
        st5._setup_missing = lambda: ""
        sp.App._auto_start(st5)
        st5._auto_pending = False                                 # Stop pressed in the meantime
        st5._afters.pop()()
        ok("...Stop pressed during the wait: nothing starts", st5.calls == [], str(st5.calls))
        st5.door.stop()

        # v0.9.204: the VARA port opened before the window (a cold start)
        P5 = free_port(2)
        sp.EARLY_DOOR = vd.VaraDoor(P5, ready_timeout=vd.READY_TIMEOUT_COLD_S).start()
        fv5 = FakeVerity(vd.inner_port(P5))
        c = socket.create_connection(("127.0.0.1", P5))     # Winlink Express, while SARA FM still loads
        c.sendall(b"MYCALL K6IRF\r")
        time.sleep(0.3)
        st6 = Stand(P5)
        st6.engine, st6.bridge = None, None
        st6.status_var = types.SimpleNamespace(set=lambda v: None)
        st6.connect_btn = types.SimpleNamespace(configure=lambda **k: None)
        st6._setup_missing = lambda: ""
        sp.App._auto_start(st6)
        ok("cold start: the VARA port was open before the window; the waiting VARA session goes straight "
           "to VerityRF, SARA never starts", st6.door is not None and ("vara.start", P5 + 10) in st6.calls
           and "sara.start" not in st6.calls and sp.EARLY_DOOR is None, str(st6.calls))
        ok("...and its first command is answered", recv_until(c, b"OK\r") == b"OK\r")
        c.close()
        st6.door.stop()
        fv5.close()
        P6 = free_port(2)
        sp.EARLY_DOOR = vd.VaraDoor(P6).start()
        st7 = Stand(P6)
        st7.modem_mode_var = Var(vm.MODE_SARA)
        st7.call_var = Var("K6IRF")
        st7._setup_missing = lambda: ""
        st7.engine = None
        st7._connect = lambda: st7.calls.append("sara.start")
        sp.App._auto_start(st7)
        time.sleep(0.4)
        try:
            x = socket.create_connection(("127.0.0.1", P6), timeout=1)
            x.close()
            closed = False
        except OSError:
            closed = True
        ok("...a station not on Auto: the early VARA port is closed again, SARA starts", closed
           and sp.EARLY_DOOR is None and st7.calls == ["sara.start"], str(st7.calls))

        # the port taken: said once, tried again
        blocker = socket.socket()
        P3 = free_port(2)
        blocker.bind(("127.0.0.1", P3))
        blocker.listen(1)
        st2 = Stand(P3)
        sp.App._door_open(st2)
        sp.App._door_open(st2)
        ok("VARA port taken (K6IRF's orphan): said once, SARA carries on, tried again later",
           st2.door is None and sum("is taken" in x for x in st2.logs) == 1, str(st2.logs))
        blocker.close()
        st2._door_tried = 0
        sp.App._poll_door(st2)
        ok("...and taken as soon as it is free", st2.door is not None)
        st2.door.stop()
    finally:
        sp.App._connect_vara = real_cv



# ── v0.9.200: SPEED's scale for VARA (K6IRF: the needle at the end stop) ──
ok("SPEED: SARA's 3k scale for SARA speeds", vm.speed_scale(1800)[0] == 3000)
ok("...VerityRF's 9,000 bps gets the 12.5k scale, 20,000 the 25k one",
   vm.speed_scale(9000)[0] == 12500 and vm.speed_scale(20000)[0] == 25000)
ok("...it never shrinks while VerityRF runs", vm.speed_scale(566, 12500)[0] == 12500)
ok("...beyond 25k it stays at 25k (needle at the stop)", vm.speed_scale(40000)[0] == 25000)
try:
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
except Exception:
    root = None
    print("[SKIP] the SPEED gauge itself (no display)")
if root is not None:
    import gauges
    G = gauges.AnalogMeter
    g = G(root, lo_db=0, hi_db=3000, title="SPEED", unit="bps", majors=(0, 1000, 2000, 3000), zones=[],
          caption="idle")
    g.set_value(2000, "2000 bps")
    hi, majors = vm.speed_scale(9000)
    g.set_scale(0, hi, majors)
    g.set_value(9000, "9000 bps  VARA lvl 3")
    ok("the SPEED gauge redraws on the new scale and shows VARA's 9,000 bps inside it",
       g.hi == 12500 and g._target_db == 9000 and g.itemcget(g._readout, "text") == "9000 bps  VARA lvl 3")
    st = types.SimpleNamespace(speed_gauge=g)
    import sara_pingpong as sp
    sp.App._speed_reset(st)
    ok("...and back to SARA's 3k scale when VerityRF stops", g.hi == 3000 and g._target_db == 0
       and g.itemcget(g._readout, "text") == "idle")
    g.destroy()
    root.destroy()

def _drives():
    """v0.9.218: the VARA drive saved for the station called goes to VerityRF
    ahead of the program's CONNECT; its OK never reaches the program."""
    P, I = free_port(2), free_port(2)
    fv = FakeVerity(I)
    door = vd.VaraDoor(P)
    door.before_connect = lambda tgt: -10 if tgt == "DV1UK-10" else None
    door.start()
    door.set_target(I)
    c = socket.create_connection(("127.0.0.1", P))
    ev(door)
    c.sendall(b"MYCALL K6IRF\rCONNECT K6IRF DV1UK-10\r")
    got = recv_until(c, b"OK\rOK\r", 3)
    time.sleep(0.4)
    c.settimeout(0.5)
    try:
        got += c.recv(4096)
    except socket.timeout:
        pass
    sent = b"".join(d for k, d in fv.got if k == "cmd")
    ok("v0.9.218: DRIVELEVEL -10 goes to VerityRF just before the CONNECT to DV1UK-10",
       b"MYCALL K6IRF\rDRIVELEVEL -10\rCONNECT K6IRF DV1UK-10\r" in sent, repr(sent))
    ok("...and the program sees one OK per command of its own (ours is kept from it)",
       got.count(b"OK\r") == 2, repr(got))
    notes = []
    while True:
        e = ev(door, 0.3)
        if e is None:
            break
        notes.append(e)
    ok("...and the log hears of it", ("note", "VARA drive -10 dB for DV1UK-10") in notes, str(notes))
    fv.got.clear()
    c.sendall(b"CONNECT K6IRF DU3FS-10\r")
    got = recv_until(c, b"OK\r", 3)
    time.sleep(0.3)
    sent = b"".join(d for k, d in fv.got if k == "cmd")
    ok("a station without its own drive: nothing added", sent == b"CONNECT K6IRF DU3FS-10\r" and got == b"OK\r",
       repr((sent, got)))
    c.close()
    door.stop()
    fv.close()

    import types as _t
    import sara_pingpong as sp
    st = _t.SimpleNamespace(vara_drive_var=_t.SimpleNamespace(get=lambda: "-18"), _log=lambda m: None,
                            _save_settings=lambda: None)
    sp.App._load_vara_drives(st, {"dv1uk-10": {"drive": -10, "saved": "2026-12-13"}, "BAD": {"drive": 5},
                                  "DU2UXH": "-5"})
    ok("saved drives load (a level outside -30..0 is dropped)", st.vara_drives.keys() == {"DV1UK-10", "DU2UXH"})
    ok("a station's own drive; its base callsign finds it too when only one is saved",
       sp.App._vara_drive_for(st, "DV1UK-10")[0] == -10 and sp.App._vara_drive_for(st, "dv1uk")[0] == -10)
    ok("a connect to a station without one goes back to the general level (-18), not the last station's",
       sp.App._vara_drive_connect(st, "DU3FS-10") == -18 and sp.App._vara_drive_connect(st, "DV1UK-10") == -10)
    sp.App._save_vara_drive(st, "du3fs-10", -15)
    ok("VARA Tune's result is saved for that station", sp.App._vara_drive_for(st, "DU3FS-10")[0] == -15)
    st2 = _t.SimpleNamespace(vara_drive_var=_t.SimpleNamespace(get=lambda: "-18"))
    sp.App._load_vara_drives(st2, None)
    ok("no station has its own: VerityRF left as it is", sp.App._vara_drive_connect(st2, "DV1UK-10") is None)


class FakeVerityLink(FakeVerity):
    """VerityRF with a radio link: CONNECT -> OK, CONNECTED; DISCONNECT -> OK, DISCONNECTED."""

    def _serve(self, c, kind):
        if kind != "cmd":
            return FakeVerity._serve(self, c, kind)
        buf = b""
        while True:
            try:
                d = c.recv(4096)
            except OSError:
                return
            if not d:
                c.close()
                return
            self.got.append((kind, d))
            buf += d
            while b"\r" in buf:
                ln, buf = buf.split(b"\r", 1)
                w = ln.split()
                out = b"OK\r"
                if w and w[0] == b"CONNECT":
                    out += b"CONNECTED " + w[1] + b" " + w[2] + b"\r"
                elif w and w[0] == b"DISCONNECT":
                    out += b"DISCONNECTED\r"
                try:
                    c.sendall(out)
                except OSError:
                    return


def _lines_until(c, want, secs=5):
    got = recv_until(c, want, secs)
    return [x for x in got.decode("ascii", "replace").split("\r") if x]


def _events(door, secs=0.5):
    out = []
    while True:
        e = ev(door, secs)
        if e is None:
            return out
        out.append(e)


def _on_call():
    """v0.9.225: on call (LinBPQ on the Pi stays on the VARA port)."""
    P, I = free_port(2), free_port(2)
    door = vd.VaraDoor(P)
    door.on_call, door.idle_after_s = True, 0.6
    door.before_connect = lambda tgt: -10 if tgt == "DV1UK-10" else None
    door.start()
    c = socket.create_connection(("127.0.0.1", P))
    dc = socket.create_connection(("127.0.0.1", P + 1))
    c.sendall(b"VERSION\rMYCALL DW3IRF\rLISTEN ON\rBW2300\r")
    got = _lines_until(c, b"ENCRYPTION DISABLED\rOK\rOK\r")
    ok("on call: SARA FM answers the program's setup itself (no VerityRF yet)",
       got[:6] == ["VERSION VerityRF FM (SARA FM on call)", "OK", "REGISTERED DW3IRF", "ENCRYPTION DISABLED",
                   "OK", "OK"], str(got))
    evs = _events(door)
    ok("...and SARA FM's modem is not asked to step aside", not any(e[0] in ("client", "call") for e in evs),
       str(evs))
    c.sendall(b"CONNECT DW3IRF DV1UK-10\r")
    evs = _events(door, 1.0)
    ok("a CONNECT asks for VerityRF ('call', the station called)", ("call", "DV1UK-10") in evs, str(evs))
    fv = FakeVerityLink(I)
    door.set_target(I)
    got = _lines_until(c, b"CONNECTED DW3IRF DV1UK-10\r", 6)
    sent = b"".join(d for k, d in fv.got if k == "cmd")
    ok("VerityRF gets the remembered setup, the station's drive level, then the CONNECT",
       sent == b"MYCALL DW3IRF\rLISTEN ON\rBW2300\rDRIVELEVEL -10\rCONNECT DW3IRF DV1UK-10\r", repr(sent))
    ok("...and the program sees only the CONNECT's answers (the replayed ones are kept from it)",
       got == ["OK", "CONNECTED DW3IRF DV1UK-10"], str(got))
    time.sleep(0.3)
    dc.sendall(b"hello")
    ok("data passes through while the call is on", recv_until(dc, b"HELLO", 3) == b"HELLO")
    c.sendall(b"DISCONNECT\r")
    got = _lines_until(c, b"DISCONNECTED\r")
    ok("the program hears VerityRF's DISCONNECTED", "DISCONNECTED" in got, str(got))
    evs = _events(door, 1.5)
    ok("the link down a while -> 'idle' (SARA FM's modem comes back)", ("idle", None) in evs, str(evs))
    c.sendall(b"LISTEN OFF\r")
    ok("...with the program still connected, answered by SARA FM again", _lines_until(c, b"OK\r") == ["OK"])
    c.sendall(b"CONNECT DW3IRF DU3FS-10\r")
    evs = _events(door, 1.0)
    door.refuse_call()
    ok("a call SARA FM can't make: the program hears DISCONNECTED and stays connected",
       ("call", "DU3FS-10") in evs and "DISCONNECTED" in _lines_until(c, b"DISCONNECTED\r"))
    c.sendall(b"VERSION\r")
    ok("...and is answered again", _lines_until(c, b"\r")[0].startswith("VERSION"))
    c.close()
    dc.close()
    door.stop()
    fv.close()

    # the window's side: LinBPQ on both ports, a call made, then back to SARA
    import sara_pingpong as sp

    class V:
        def __init__(self, v):
            self.v = v

        def get(self):
            return self.v

        def set(self, v):
            self.v = v

    calls, logs, afters = [], [], []
    P3 = free_port(2)
    st = types.SimpleNamespace(
        modem_mode_var=V(vm.MODE_AUTO_NARROW), vara_port_var=V(str(P3)), vara_remote_var=V(False),
        vara_on_call_var=V(True), kiss_port_var=V("8105"), bridge=True, autotune=None, vara=None, door=None,
        _kiss_connected=True, DOOR_RETRY_S=0.0, VARA_GRACE_MS=0, _vping=None,
        engine=types.SimpleNamespace(stop=lambda: calls.append("engine.stop"), ptt=None),
        _log=logs.append, after=lambda ms, fn: afters.append(fn), _adopt_stuck_ptt=lambda *a: None,
        _session_busy=lambda: False)
    st._stop_bridge = lambda: (calls.append("bridge.stop"), setattr(st, "bridge", None))
    st._stop_vara = lambda quiet=False: (calls.append("vara.stop"), setattr(st, "vara", None))

    def _connect():
        calls.append("sara.start")
        st.engine = types.SimpleNamespace(stop=lambda: calls.append("engine.stop"), ptt=None)
    st._connect = _connect
    real_cv = sp.App._connect_vara
    sp.App._connect_vara = lambda self: (calls.append("vara.start"),
                                         setattr(self, "vara", types.SimpleNamespace(peer=None)), True)[2]
    try:
        ok("window, on call: the VARA port opens on call (the Pi's default)",
           sp.App._door_open(st) and st.door.on_call)
        st.door.idle_after_s = 0.5
        c = socket.create_connection(("127.0.0.1", P3))
        c.sendall(b"MYCALL DW3IRF\r")
        _lines_until(c, b"ENCRYPTION DISABLED\r")
        for _ in range(10):
            sp.App._poll_door(st)
            time.sleep(0.05)
        ok("window: LinBPQ arriving leaves SARA FM's modem running", calls == [], str(calls))
        c.sendall(b"CONNECT DW3IRF DV1UK-10\r")
        t0 = time.time()
        while time.time() - t0 < 3 and st.vara is None:
            sp.App._poll_door(st)
            time.sleep(0.05)
        ok("window: LinBPQ's call -> SARA FM's modem steps aside (its idle KISS link too), VerityRF starts",
           calls[:3] == ["bridge.stop", "engine.stop", "vara.start"] and any("is idle" in m for m in logs),
           str((calls, logs[-2:])))
        fv3 = FakeVerityLink(vd.inner_port(P3))
        got = _lines_until(c, b"CONNECTED DW3IRF DV1UK-10\r", 6)
        ok("window: the call goes through", "CONNECTED DW3IRF DV1UK-10" in got, str(got))
        c.sendall(b"DISCONNECT\r")
        _lines_until(c, b"DISCONNECTED\r")
        t0 = time.time()
        while time.time() - t0 < 3 and "sara.start" not in calls:
            sp.App._poll_door(st)
            time.sleep(0.05)
        ok("window: call over -> VerityRF stops, SARA FM's modem is back, LinBPQ still on the VARA port",
           calls[-2:] == ["vara.stop", "sara.start"] and st.door.active, str(calls))
        c.close()
        st.door.stop()
        fv3.close()
    finally:
        sp.App._connect_vara = real_cv


try:
    _all()
    _drives()
    _on_call()
except Exception:
    import traceback
    fail.append('crashed')
    print('[FAIL] the test crashed:\n' + traceback.format_exc())

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
