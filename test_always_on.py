"""v0.9.243: a volunteer station that runs like a gateway (DW1IRF: "keep the
SARA FM running and always listening and when we open a session it just
connect to either packet kiss port or Vara tcp port"). SARA FM starts its own
VerityRF on the VARA port and keeps it beside SARA's modem; the two take turns
through the radio lock."""
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_TMP = tempfile.mkdtemp()
os.chdir(_TMP)
import gateway_role as gr          # noqa: E402
import vara_mode as vm             # noqa: E402
import sara_pingpong as sp         # noqa: E402

sp.App._settings_path = lambda self: os.path.join(_TMP, "sara_pp_settings.json")   # never the real one
pas, fail = [0], []


def ok(name, cond, detail=""):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name}  {detail}")


class SV:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


print("-- the role")
ok("a third role, always_on", gr.ROLE_ALWAYS_ON in gr.ROLES and len(gr.ROLES) == 3)
p = gr.preset_for(gr.ROLE_ALWAYS_ON)
ok("its preset: Modem SARA (VerityRF runs beside it), the radio lock, VerityRF watched",
   p["modem_mode"] == vm.MODE_SARA and p["radio_lock"] == "PAREDN-RADIO" and p["watch_verityrf"] is True)
ok("a gateway and an always-on station share the radio; a plain volunteer doesn't",
   gr.shares_radio("gateway") and gr.shares_radio("always_on") and not gr.shares_radio("volunteer")
   and not gr.shares_radio(None))
ok("messages name BPQ32's VerityRF only on a gateway",
   gr.vrf_name("gateway") == "BPQ32's VerityRF" and gr.vrf_name("always_on") == "VerityRF")
d = os.path.join(_TMP, "inst")
os.makedirs(d)
open(os.path.join(d, gr.ROLE_FILE), "w").write("always_on\n")
role, preset = gr.role_to_apply({}, d)
ok("the installer's answer always_on is applied on first start", role == "always_on" and preset["radio_lock"])
ok("...an upgrade that already has a role keeps it", gr.role_to_apply({"station_role": "volunteer"}, d) == (None, None))
ok("the role labels list it", sp.App.ROLE_LABELS.get("always_on") == "Volunteer, always on")

print("\n-- PTT both modems can key")
ok("RA-Board (CM108): fine (each opens it, as on every gateway)", gr.always_on_problem("CM108", "win32") == "")
ok("VOX and Hamlib: fine", gr.always_on_problem("VOX", "win32") == "" and gr.always_on_problem("HAMLIB", "win32") == "")
for m in ("RTS", "DTR", "CI-V"):
    ok(f"{m}: refused, a COM port opens in one program only", "COM port" in gr.always_on_problem(m, "win32"))
ok("not on the Pi (Auto's On call is its answer)", "Windows" in gr.always_on_problem("CM108", "linux"))

print("\n-- VerityRF's options")
args = ["--no-config", "--port", "8310", "--bind", "0.0.0.0", "--kiss", "0", "--input", "Mic"]
a = gr.always_on_args(args, 8300, 8320)
ok("the VARA port itself (8300), on this PC only, with its status port 8320",
   a[a.index("--port") + 1] == "8300" and a[a.index("--bind") + 1] == "127.0.0.1"
   and a[a.index("--status-port") + 1] == "8320", a)
ok("the rest kept (KISS off, sound card)", "--kiss" in a and "Mic" in a and args[2] == "8310")
ok("radio 2: 8400, status 8420", gr.always_on_args(args, 8400, gr.status_port(8400))[2] == "8400")

print("\n-- Keeper: VerityRF kept running like BPQ32 keeps a gateway's")


class FE:
    def __init__(self):
        self.running, self.exit_code, self.stopped = True, None, False

    def stop(self):
        self.stopped, self.running = True, False
        return "stopped"


made = []


def make():
    e = FE()
    made.append(e)
    return e


t = [0.0]
k = gr.Keeper(make, clock=lambda: t[0], restarts=vm.Restarts(limit=2, window=600, clock=lambda: t[0]))
ok("nothing starts while the radio is busy (opening the RA-Board would cut a transmission)",
   k.poll(idle=False) == [] and not made)
k.poll(idle=True)
ok("idle: started", len(made) == 1 and k.running)
k.poll(idle=True)
ok("...and only once", len(made) == 1)
made[0].running, made[0].exit_code = False, 3
lines = k.poll(idle=False)
ok("it quit while the radio was busy: said, not restarted yet", "quit" in lines[0] and len(made) == 1, lines)
k.poll(idle=True)
ok("...restarted once idle", len(made) == 2 and k.running)
made[1].running = False
k.poll(idle=True)
made[2].running = False
lines = k.poll(idle=True)
ok("quitting over and over: left stopped after the limit, and why",
   k.gave_up and "left stopped" in lines[0] and len(made) == 3, lines)
k2 = gr.Keeper(lambda: (_ for _ in ()).throw(RuntimeError("no engine")), clock=lambda: t[0])
lines = k2.poll(idle=True)
ok("a start that fails says why and waits before trying again",
   "no engine" in lines[0] and k2.poll(idle=True) == [], lines)
t[0] += gr.Keeper.RETRY_S + 1
ok("...then tries again", "no engine" in "".join(k2.poll(idle=True)))
made.clear()
k3 = gr.Keeper(make, clock=lambda: t[0])
k3.poll(idle=True)
k3.restart_wanted = True
k3.poll(idle=False)
ok("new settings (VARA Tune's drive): no restart while busy", len(made) == 1 and not made[0].stopped)
lines = k3.poll(idle=True)
ok("...restarted when idle", made[0].stopped and len(made) == 2 and "restarted" in " ".join(lines), lines)
ok("stop() stops it", k3.stop() == "stopped" and k3.engine is None)

print("\n-- the session log words")
tr = gr.SessionTracker(role="always_on")
ok("an always-on station's lines say VARA FM, not Gateway / BPQ32",
   "BPQ32" not in " ".join(tr.reachable(True)) and tr.reachable(False) == ["VARA FM: VerityRF's readings stopped."])
ok("a gateway's are as before", "BPQ32's VerityRF" in gr.SessionTracker().reachable(True)[0])
ok("ping_busy names VerityRF", gr.ping_busy(True, None) == "SARA FM is transmitting"
   and "BPQ32" not in gr.ping_busy(False, {"state": "linked", "peer": "X"}, who="VerityRF"))

print("\n-- switching a station to always on")
logs = []
_aop = gr.always_on_problem
gr.always_on_problem = lambda m, platform=None: _aop(m, "win32")      # as on the volunteers' Windows PCs


def app(ptt="CM108", role="volunteer", mode=vm.MODE_AUTO_WIDE):
    return types.SimpleNamespace(station_role=role, modem_mode_var=SV(mode), gateway_var=SV(False),
                                 ptt_var=SV(ptt), kiss_port_var=SV("8105"), vara_port_var=SV("8300"),
                                 _log=logs.append, _save_settings=lambda: None,
                                 _on_modem_mode_change=lambda: None, role_var=None, radio_number=1)


a1 = app()
sp.App._set_role(a1, gr.ROLE_ALWAYS_ON)
ok("RA-Board: always on -- Modem SARA, radio lock, VerityRF watched, per-caller levels kept",
   a1.station_role == "always_on" and a1.modem_mode_var.get() == vm.MODE_SARA
   and a1.radio_lock_name == "PAREDN-RADIO" and a1.watch_verityrf and a1.gateway_var.get() is False)
ok("...VARA FM wide, as Auto had it", a1.own_vrf_bw == "wide")
ok("...the log says how Winlink Express is set up (auto-launch off, VARA port 8300)",
   any("auto-launch" in m and "8300" in m for m in logs), logs[-3:])
sp.App._messagebox_backup = sp.messagebox.showinfo
sp.messagebox.showinfo = lambda *a, **k: None
a2 = app(ptt="RTS")
sp.App._set_role(a2, gr.ROLE_ALWAYS_ON)
ok("RTS (Digirig Mobile): refused, the station stays a volunteer on Auto",
   a2.station_role == "volunteer" and a2.modem_mode_var.get() == vm.MODE_AUTO_WIDE
   and any("COM port" in m for m in logs))
stopped = []
a1._own_vrf = types.SimpleNamespace(engine=FE(), stop=lambda: stopped.append(1) or "stopped")
a1._gw_watch = None
sp.App._set_role(a1, gr.ROLE_VOLUNTEER)
ok("back to a plain volunteer: its VerityRF stopped, Auto (wide) again, no lock",
   stopped and a1.modem_mode_var.get() == vm.MODE_AUTO_WIDE and a1.radio_lock_name == "")
sp.messagebox.showinfo = sp.App._messagebox_backup

print("\n-- keeping it running")
starts = []


def keep_app(engine_keyed=False, role="always_on"):
    a = types.SimpleNamespace(station_role=role, engine=types.SimpleNamespace(_ptt_keyed=engine_keyed),
                              _own_vrf=None, _gw_ping_engine=None, _vping=None, _log=logs.append)
    return a


orig_make, orig_drain = sp.App._own_vrf_make, sp.App._drain_vara
sp.App._own_vrf_make = lambda self: starts.append(1) or FE()
sp.App._drain_vara = lambda self, v: None
try:
    ka = keep_app(engine_keyed=True)
    sp.App._own_vrf_poll(ka)
    ok("SARA transmitting: VerityRF waits", not starts)
    ka.engine._ptt_keyed = False
    sp.App._own_vrf_poll(ka)
    ok("SARA idle: VerityRF started beside it", len(starts) == 1 and ka._own_vrf.running)
    ka.engine = None
    sp.App._own_vrf_poll(ka)
    ok("SARA's modem stopped (Stop): VerityRF stops with it", ka._own_vrf.engine is None)
    kb = keep_app(role="volunteer")
    sp.App._own_vrf_poll(kb)
    ok("a plain volunteer station never starts one", len(starts) == 1 and kb._own_vrf is None)
finally:
    sp.App._own_vrf_make, sp.App._drain_vara = orig_make, orig_drain

print("\n-- the VARA port at start")
src = open(os.path.join(HERE, "sara_pingpong.py"), encoding="utf-8").read()
ok("SARA FM's early VARA door stays shut on an always-on station (8300 is VerityRF's)",
   'if role in ("gateway", "always_on")' in src)
ok("the VerityRF it starts gets the radio lock", "VERITYRF_PTT_RADIO_LOCK=self.radio_lock_name or" in src)
ok("closing SARA FM stops it", "k = getattr(self, \"_own_vrf\", None)" in src)
bat = open(os.path.join(HERE, "build_exe.bat"), encoding="utf-8").read()
ok("the build puts VCRUNTIME140.dll next to verityrf.exe (4F1PUZ-10)",
   "dist\\SARA-FM\\verityrf\\" in bat and "VCRUNTIME140.dll" in bat)
iss = open(os.path.join(HERE, "installer", "SARA-FM.iss"), encoding="utf-8").read()
ok("the installer offers 'Volunteer station, always on'", "always on" in iss and "'always_on'" in iss)

print("\n-- v0.9.244: the Pi on call after a VARA Ping (DW3IRF)")
D = types.SimpleNamespace
H = sp.App._door_holds_vara
ok("no door / nobody on it: VerityRF not held", not H(None) and not H(D(active=False, on_call=True, calling=False)))
ok("LinBPQ on the door on call, no call: not held (VerityRF stops after the ping)",
   not H(D(active=True, on_call=True, calling=False)))
ok("...a call under way: held", H(D(active=True, on_call=True, calling=True)))
ok("Windows Auto, Winlink Express's VARA session on the door: held", H(D(active=True, on_call=False, calling=False)))
calls = []
fake_srv = object()
sp_app = types.SimpleNamespace(_side_ping=None, vara=types.SimpleNamespace(live=None), _vping=None,
                               _vara_ptt_srv=fake_srv, engine=None, bridge=None, _log=logs.append)
orig = (sp.App._stop_ptt_server, sp.App._start_ptt_server)
sp.App._stop_ptt_server = lambda self: (calls.append("stop"), setattr(self, "_vara_ptt_srv", None))
sp.App._start_ptt_server = lambda self: (calls.append("start"), setattr(self, "_vara_ptt_srv", fake_srv))[-1] or True


def _connect():
    calls.append("connect" + ("" if sp_app._vara_ptt_srv is None else " WHILE HELD"))
    sp_app.engine = types.SimpleNamespace(stop=lambda: calls.append("engine stop"))


sp_app._connect = _connect
sp_app._adopt_stuck_ptt = lambda *a: None
sp_app._stop_bridge = lambda: None
try:
    ok("a SARA ping beside idle VerityRF starts", sp.App._side_ping_start(sp_app))
    ok("...VerityRF's PTT (holding the RA-Board) is let go before SARA's modem opens it",
       calls[:2] == ["stop", "connect"], calls)
    sp.App._side_ping_end(sp_app)
    ok("...and taken back after SARA's modem stopped", calls[-2:] == ["engine stop", "start"], calls)
finally:
    sp.App._stop_ptt_server, sp.App._start_ptt_server = orig

print(f"\n{pas[0]} passed, {len(fail)} failed")
sys.exit(1 if fail else 0)
