"""v0.9.235: two radios at one station (VHF and UHF gateways: DU3FS, DV1UK,
DV1OTT, 4I1JKA). Each radio's copy of SARA FM and its VerityRF must share
nothing that makes one radio wait for the other or read the other's readings."""
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_TMP = tempfile.mkdtemp()
os.chdir(_TMP)
import gateway_role as gr          # noqa: E402
import verityrf_setup as vs        # noqa: E402
import vara_mode as vm             # noqa: E402
import second_radio as sr          # noqa: E402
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


print("-- each radio its own ports, lock and VerityRF settings file")
ok("radio 1: VARA 8300, status 8320, lock PAREDN-RADIO (as every gateway has now)",
   gr.vara_port_for(1) == 8300 and gr.status_port(8300) == 8320 and gr.lock_name(1) == "PAREDN-RADIO")
ok("radio 2: VARA 8400, status 8420, lock PAREDN-RADIO-2",
   gr.vara_port_for(2) == 8400 and gr.status_port(8400) == 8420 and gr.lock_name(2) == "PAREDN-RADIO-2")
used = lambda p: {p, p + 1, p + 10, p + 11, p + 20, p + 30}
ok("the two VerityRFs' ports (VARA, data, inner, status, PTT) never overlap",
   not (used(8300) & used(8400)))
ok("radio 1's VerityRF file is verityrf.toml, radio 2's verityrf-radio2.toml",
   vs.config_path(env={"APPDATA": "C:\\A"}, platform="win32").endswith("verityrf.toml")
   and vs.config_path(env={"APPDATA": "C:\\A"}, platform="win32", radio=2).endswith("verityrf-radio2.toml"))
d = os.path.join(_TMP, "f1")
os.makedirs(d)
ok("a copy with no station-radio.txt is radio 1", gr.read_install_radio(d) == 1)
open(os.path.join(d, gr.RADIO_FILE), "w").write("2\n")
ok("...with one saying 2, radio 2", gr.read_install_radio(d) == 2)
open(os.path.join(d, gr.RADIO_FILE), "w").write("junk")
ok("...anything else, radio 1", gr.read_install_radio(d) == 1)

print("\n-- VerityRF's settings for the second radio")
s = {"input": "Mic (UHF)", "output": "Spk (UHF)", "ptt": "cm108", "cm108_device": "0d8c:013c",
     "cm108_gpio": 3, "bandwidth": "wide", "port": "8400", "radio_lock": "PAREDN-RADIO-2"}
t = vs.render(s)
ok("its file has its own VARA port and status port", "cmd_port = 8400" in t and "status_port = 8420" in t, t)
ok("...and the second radio's lock", 'radio_lock = "PAREDN-RADIO-2"' in t)
ok("radio 1's file keeps status port 8320", "status_port = 8320" in vs.render(dict(s, port="8300")))
ok("the read-back check expects the status port too", vs.wanted(s).get("host.status_port") == 8420)
calls = []
vs.print_config("C:\\VerityRF\\verityrf.exe", run=lambda a, **k: calls.append(a) or types.SimpleNamespace(stdout=b""),
                config="C:\\A\\verityrf\\verityrf-radio2.toml")
ok("the check reads the second radio's own file (--config)",
   calls and calls[0][1:] == ["--config", "C:\\A\\verityrf\\verityrf-radio2.toml", "--print-config"], calls)
lines = vs.bpq_lines("C:\\VerityRF\\verityrf.exe", 8400, "C:\\A\\verityrf\\verityrf-radio2.toml")
ok("BPQ32's second VARA port starts VerityRF with that file",
   any("ADDR 127.0.0.1 8400 PATH C:\\VerityRF\\verityrf.exe --config C:\\A\\verityrf\\verityrf-radio2.toml" in x
       for x in lines), lines)
ok("...radio 1's line is as before", any(x.strip() == "ADDR 127.0.0.1 8300 PATH C:\\VerityRF\\verityrf.exe"
                                         for x in vs.bpq_lines("C:\\VerityRF\\verityrf.exe", 8300)))

print("\n-- SARA FM's own VerityRF (volunteer Auto, VARA Ping) on radio 2")
args, env, probs = vm.sara_args({"input_device": "a", "output_device": "b", "ptt": "VOX", "vara_port": "8410",
                                 "status_port": 8420}, "", [])
ok("it is told its own status port", "--status-port" in args and args[args.index("--status-port") + 1] == "8420",
   args)
pa = gr.ping_args(args, 8410)
ok("a gateway's ping VerityRF still has no status port (only one --status-port, 0)",
   pa.count("--status-port") == 1 and pa[pa.index("--status-port") + 1] == "0", pa)

print("\n-- the copy finds out which radio it is")
V = lambda v: types.SimpleNamespace(get=lambda: v[0], set=lambda x: v.__setitem__(0, x))
st = types.SimpleNamespace(vara_port_var=V(["8300"]), kiss_port_var=V(["8105"]), station_role="gateway",
                           radio_lock_name="", after=lambda *a: None, _log=print, _save_settings=lambda: None)
sp.App._apply_radio(st, {}, d)
ok("a first start of radio 1 changes nothing", st.radio_number == 1 and st.vara_port_var.get() == "8300")
open(os.path.join(d, gr.RADIO_FILE), "w").write("2\n")
sp.App._apply_radio(st, {}, d)
ok("first start as radio 2: VARA port 8400, KISS port 8106",
   st.radio_number == 2 and st.vara_port_var.get() == "8400" and st.kiss_port_var.get() == "8106",
   (st.vara_port_var.get(), st.kiss_port_var.get()))
ok("...and a gateway's radio lock is PAREDN-RADIO-2", sp.App._radio_lock_for(st, "PAREDN-RADIO") == "PAREDN-RADIO-2")
st.kiss_port_var.set("8206")
sp.App._apply_radio(st, {"radio_number": 2}, d)
ok("later starts keep the station's own ports (8206 set for BPQ32)", st.kiss_port_var.get() == "8206")
st2 = types.SimpleNamespace(vara_port_var=V(["8400"]), radio_number=2, radio_lock_name="PAREDN-RADIO-2",
                            _log=lambda m: None, _save_settings=lambda: None, _gw_watch=None)
sp.App._set_radio(st2, 1)
ok("Settings: back to radio 1 moves the default VARA port and the lock",
   st2.radio_number == 1 and st2.vara_port_var.get() == "8300" and st2.radio_lock_name == "PAREDN-RADIO",
   (st2.vara_port_var.get(), st2.radio_lock_name))

print("\n-- Add a second radio on this PC: the copy")
src = os.path.join(_TMP, "SARA-FM")
os.makedirs(os.path.join(src, "_internal", "x"))
os.makedirs(os.path.join(src, "logs"))
for f, txt in (("SARA-FM.exe", "exe"), ("_internal/x/lib.pyd", "lib"), ("sara_pp_settings.json", "{}"),
               ("logs/a.log", "log"), ("station-role.txt", "gateway"), ("sara_pp_levels_DU3FS.json", "{}"),
               ("unins000.exe", "u")):
    open(os.path.join(src, f), "w").write(txt)
dest = os.path.join(_TMP, "SARA-FM-2")
appdata = os.path.join(_TMP, "appdata")
exe, why = sr.make(src, dest, role="gateway", startup=True, env={"APPDATA": appdata})
ok("the program is copied", why is None and os.path.isfile(os.path.join(dest, "SARA-FM.exe"))
   and os.path.isfile(os.path.join(dest, "_internal", "x", "lib.pyd")), why)
ok("...not the first radio's settings, levels, logs or uninstaller",
   not any(os.path.exists(os.path.join(dest, f)) for f in
           ("sara_pp_settings.json", "logs", "sara_pp_levels_DU3FS.json", "unins000.exe")))
ok("...it says radio 2, gateway", open(os.path.join(dest, gr.RADIO_FILE)).read().strip() == "2"
   and open(os.path.join(dest, gr.ROLE_FILE)).read().strip() == "gateway")
ok("a gateway's second radio starts with Windows, and again after a crash",
   os.path.isfile(os.path.join(dest, sr.KEEP_RUNNING))
   and dest in open(os.path.join(sr.startup_dir({"APPDATA": appdata}), sr.STARTUP_NAME)).read())
open(os.path.join(dest, "sara_pp_settings.json"), "w").write("{}")
exe2, why2 = sr.make(src, dest, env={"APPDATA": appdata})
ok("a second radio that already has its settings is left alone", exe2 is None and "already" in why2, why2)

print("\n-- v0.9.237: a gateway whose VerityRF has no drive level is told so (DX1FLR)")
_c = os.path.join(_TMP, "vrf.toml")
open(_c, "w").write('[host]\ncmd_port = 8300\n[modem]\nmode = "fm"\nfm_bandwidth = "wide"\n')
w = gr.drive_warning(_c)
ok("no fm_drive: a warning naming -5 dB and the fix", w and "-5 dB" in w and "Set up VARA FM" in w and _c in w, w)
open(_c, "w").write('[modem]\nmode = "fm"\nfm_drive = -18\n')
ok("fm_drive -18: nothing to say", gr.drive_warning(_c) is None)
open(_c, "w").write('[modem]\nfm_drive = -6\n')
ok("fm_drive -6: a gentler note", "fm_drive -6" in (gr.drive_warning(_c) or ""))
ok("no file (not a VerityRF gateway yet): nothing", gr.drive_warning(os.path.join(_TMP, "none.toml")) is None)
logged = []
stg = types.SimpleNamespace(watch_verityrf=True, vara=None, _gw_watch=None, radio_number=1, vara_port_var=V(["8300"]),
                            _log=logged.append, after=lambda *a: None)
_orig = gr.drive_warning
gr.drive_warning = lambda path=None, radio=1: _orig(_c, radio)
open(_c, "w").write('[modem]\nmode = "fm"\n')
class _W:
    def __init__(self, **k): pass
    def start(self): return self
    def stop(self): pass
    def fresh(self): return None
    def events(self): return []
_GW = gr.GatewayWatch
gr.GatewayWatch = _W
try:
    sp.App._poll_gateway(stg)
except Exception:
    pass
stg._gw_watch = None
try:
    sp.App._poll_gateway(stg)
except Exception:
    pass
gr.GatewayWatch, gr.drive_warning = _GW, _orig
ok("the gateway's log says it once a run", sum("no VARA drive level" in m for m in logged) == 1, logged)

print("\n-- v0.9.238: an unanswered VARA ping says why it may be (DV1UK-10 -> DW1IRF-10)")
h = sp.App._vara_no_answer_hint(None, "DW1IRF-10")
ok("names the open-and-listening VARA program, the callsign and the bandwidth",
   "listening" in h and "DW1IRF-10 is not DW1IRF" in h and "narrow" in h, h)
ok("...a plain callsign isn't told to try itself", "is not" not in sp.App._vara_no_answer_hint(None, "K6IRF"))

print(f"\n{pas[0]} passed, {len(fail)} failed")
sys.exit(1 if fail else 0)
