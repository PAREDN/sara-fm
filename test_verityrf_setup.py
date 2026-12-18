"""Offline checks for verityrf_setup.py (v0.9.197): the VerityRF gateway
setup, with DU3FS's real devices and the settings file that worked there."""
import os
import sys
import tempfile
import tomllib
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verityrf_setup as vs    # noqa: E402
import vara_mode as vm         # noqa: E402

pas, fail = [0], []


def ok(name, cond, detail=""):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name}  {detail}")


# DU3FS, 2026-12-11: verityrf.exe --list-devices, both radios plugged in
PLUGGED = """cpal source: Microphone (USB PnP Sound Device)
cpal source: Microphone (2- USB PnP Sound Device)
cpal sink: Speakers (3- High Definition Audio Device)
cpal sink: Speakers (2- USB PnP Sound Device)
cpal sink: Speakers (USB PnP Sound Device)
"""
# ...with the VHF radio's interface unplugged
UNPLUGGED = """cpal source: Microphone (USB PnP Sound Device)
cpal sink: Speakers (3- High Definition Audio Device)
cpal sink: Speakers (USB PnP Sound Device)
"""
PA = b"\\\\?\\HID#VID_0D8C&PID_013A&MI_03#7&ed63c79&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
PB = b"\\\\?\\HID#VID_0D8C&PID_013C&MI_03#7&f0632ba&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
BOTH = [(PA, 0x0D8C, 0x013A), (PB, 0x0D8C, 0x013C)]

# DU3FS's working file, as typed in by hand on 2026-12-11 (v0.9.235: status_port written out --
# 8320 is VerityRF's default, so the same file; a second radio's says 8420)
DU3FS = tomllib.loads('''
[host]
bind = "127.0.0.1"
cmd_port = 8300
kiss_port = 0
status_port = 8320
status_bind = "127.0.0.1"
new_client = "replace"
[modem]
fm_drive = -18
mode = "fm"
fm_bandwidth = "wide"
[audio]
input = "Microphone (2- USB PnP Sound Device)"
output = "Speakers (2- USB PnP Sound Device)"
[ptt]
method = "cm108"
cm108_device = "0d8c:013c"
cm108_gpio = 3
max = 30.0
[rig]
serve = false
''')

# ── unplug, plug back ────────────────────────────────────────────────
off, on = vs.snapshot(UNPLUGGED, [(PA, 0x0D8C, 0x013A)]), vs.snapshot(PLUGGED, BOTH)
d = vs.found(off, on)
s, probs = vs.choose(d, on)
ok("DU3FS: unplugging the VHF radio finds its sound card -- the \"2-\" one, not the UHF radio's",
   s.get("input") == "Microphone (2- USB PnP Sound Device)" and s.get("output") == "Speakers (2- USB PnP Sound Device)",
   str((s, probs)))
ok("...and its RA-Board, 013c (\"RA board should be 2 for VHF\")", s.get("cm108_device") == "0d8c:013c", str(s))
ok("...with nothing left to ask", probs == [], str(probs))

renamed = vs.snapshot(PLUGGED.replace("2- USB", "4- USB"), BOTH)
s2, _ = vs.choose(vs.found(off, renamed), renamed)
ok("Windows numbering it differently when it comes back: the name it has NOW is used",
   s2.get("input") == "Microphone (4- USB PnP Sound Device)", str(s2))

s3, p3 = vs.choose(vs.found(on, on), on)
ok("pressing the second button before Windows found it: says so, guesses nothing",
   not s3 and any("No microphone" in p for p in p3) and any("No RA-Board" in p for p in p3), str(p3))
both_off = vs.snapshot("cpal sink: Speakers (3- High Definition Audio Device)\n", [])
s4, p4 = vs.choose(vs.found(both_off, on), on)
ok("both radios unplugged at once: refuses to pick one", "input" not in s4 and "cm108_device" not in s4
   and any("More than one" in p for p in p4), str(p4))
same = [(PA, 0x0D8C, 0x013C), (PB, 0x0D8C, 0x013C)]
s5, p5 = vs.choose(vs.found(vs.snapshot(UNPLUGGED, same[:1]), vs.snapshot(PLUGGED, same)), vs.snapshot(PLUGGED, same))
ok("v0.9.217, two boards with the same USB id on Windows (K6IRF: the radio's and the PC speakers'): "
   "the one plugged back in, by its Windows device path",
   s5.get("cm108_device") == PB.decode() and not p5, str((s5, p5)))
ok("v0.9.217: the PTT list names boards as SARA FM does, each with what VerityRF is told",
   vs.board_choices(same) == [("RA-Board-1 (0d8c:013c)", PA.decode()), ("RA-Board-2 (0d8c:013c)", PB.decode())]
   and vs.board_choices(BOTH) == [("RA-Board-1 (0d8c:013a)", "0d8c:013a"), ("RA-Board-2 (0d8c:013c)", "0d8c:013c")])
_twin_toml = tomllib.loads(vs.render({"input": "Mic", "output": "Spk", "ptt": "cm108", "cm108_device": PB.decode(),
                                      "cm108_gpio": 3, "bandwidth": "wide", "port": 8300}))
ok("...and a Windows device path survives verityrf.toml as written",
   _twin_toml["ptt"]["cm108_device"] == PB.decode())

# ── the file ─────────────────────────────────────────────────────────
setting = dict(s, port=8300, bandwidth="wide", ptt="cm108", cm108_gpio=3)
ok("the settings are complete", vs.validate(setting) == [], str(vs.validate(setting)))
text = vs.render(setting)
got = tomllib.loads(text)
ok("the file written is DU3FS's working file, value for value", got == DU3FS,
   str({k: v for k, v in vm._walk(got) if dict(vm._walk(DU3FS)).get(k) != v}))
ok("...plain ASCII", text.isascii())
odd = dict(setting, input='Mikrofon (USB-Audiogerät) "VHF"', output="Lautsprecher (USB-Audiogerät)")
t2 = vs.render(odd)
ok("a sound card with an umlaut or quotes still makes an ASCII file VerityRF reads back exactly",
   t2.isascii() and tomllib.loads(t2)["audio"]["input"] == 'Mikrofon (USB-Audiogerät) "VHF"')
ok("VOX: no RA-Board lines", "cm108" not in vs.render(dict(setting, ptt="vox"))
   and vs.validate(dict(setting, ptt="vox", cm108_device="")) == [])
ok("COM-port PTT is not guessed at (VerityRF's file has no key SARA FM has seen for the port)",
   any("not one this setup writes" in p for p in vs.validate(dict(setting, ptt="serial"))))
ok("a bad port, bandwidth or pin is refused",
   len(vs.validate(dict(setting, port="83O0", bandwidth="medium", cm108_gpio=7))) == 3)
ok("no sound card chosen is refused", len(vs.validate({"ptt": "vox"})) == 2)

# where it goes
ok("Windows: %APPDATA%\\verityrf\\verityrf.toml",
   vs.config_path({"APPDATA": r"C:\Users\Admin\AppData\Roaming"}, "win32").replace("/", "\\")
   == r"C:\Users\Admin\AppData\Roaming\verityrf\verityrf.toml")

tmp = tempfile.mkdtemp()
path = os.path.join(tmp, "verityrf", "verityrf.toml")
ok("a fresh PC: written, no copy needed", vs.write(setting, path) is None and os.path.exists(path))
with open(path, "w") as fh:
    fh.write('[modem]\nmode = "hf"\nlisten = true\n[station]\nmycalls = ["DU3FS"]\n')
old = open(path).read()
ok("settings the old file had that the new one drops are named",
   vs.kept_out(old, setting) == ["modem.listen", "station.mycalls"], str(vs.kept_out(old, setting)))
bak = vs.write(setting, path, clock=lambda f: "20261212-0600")
ok("an existing file is copied before it is replaced",
   bak and bak.endswith(".20261212-0600.bak") and open(bak).read() == old
   and tomllib.loads(open(path).read()) == DU3FS)

# VerityRF reads it back
full = vs.render(setting) + '\n[station]\nmycalls = []\n'   # --print-config shows defaults too
ok("--print-config showing the new values: it took", vs.verify(full, setting) == [])
DEFAULTS = '[host]\nbind = "0.0.0.0"\ncmd_port = 8300\nkiss_port = 8100\n[rig]\nserve = true\n'
bad = vs.verify(DEFAULTS, setting)
ok("--print-config still on defaults (DU3FS's first try: file not written): every difference named",
   any("host.bind" in b for b in bad) and any("kiss_port" in b for b in bad) and any("rig.serve" in b for b in bad),
   str(bad))
ok("--print-config unreadable: says so", "could not be read" in vs.verify("not toml [[[", setting)[0])
calls = []
r = vs.print_config("/x/verityrf", run=lambda c, **k: calls.append(c) or types.SimpleNamespace(
    stdout=b"\x1b[32m[host]\x1b[0m\n", stderr=b"", returncode=0), platform="linux")
ok("print_config asks VerityRF itself, WITH its settings file", calls == [["/x/verityrf", "--print-config"]]
   and r.strip() == "[host]", repr(r))

# putting verityrf.exe in place
src = os.path.join(tmp, "Downloads", "verityrf-windows-x86_64")
os.makedirs(src)
for n in ("verityrf.exe", "LICENSE", "README.md", "other.zip"):
    open(os.path.join(src, n), "w").write(n)
dest = os.path.join(tmp, "install", "VerityRF")   # not tmp\\verityrf: Windows folder names ignore case
exe, why = vs.install(os.path.join(src, "verityrf.exe"), dest)
ok("verityrf.exe and its licence copied to the folder BPQ32 starts it from",
   why is None and exe == os.path.join(dest, "verityrf.exe")
   and sorted(os.listdir(dest)) == ["LICENSE", "README.md", "verityrf.exe"], str((exe, why, os.listdir(dest))))
ok("already there: nothing copied", vs.install(exe, dest) == (exe, None))

lines = vs.bpq_lines(r"C:\VerityRF\verityrf.exe", 8300)
ok("BPQ32's line for the VARA port", r"ADDR 127.0.0.1 8300 PATH C:\VerityRF\verityrf.exe" in "\n".join(lines))

# ── the window, driven as a person would (skipped with no display) ──
try:
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
except Exception:
    root = None
    print("[SKIP] the setup window (no display)")
if root is not None:
    import verityrf_setup_window as vw
    logged = []
    state = {"devs": PLUGGED, "boards": BOTH}
    exe_path = os.path.join(dest, "verityrf.exe")
    cfg_home = tempfile.mkdtemp()
    os.environ["APPDATA"] = cfg_home
    os.environ["XDG_CONFIG_HOME"] = cfg_home
    w = vw.VerityRFSetup(root, exe=exe_path, log=logged.append,
                         boards_fn=lambda: state["boards"], devices_fn=lambda exe: state["devs"])

    def settle(secs=1.0):
        import time as _t
        end = _t.time() + secs
        while _t.time() < end:
            root.update()
            _t.sleep(0.02)
    settle()
    ok("window: opens with this PC's sound cards and boards listed",
       list(w.in_box.cget("values")) == ["Microphone (USB PnP Sound Device)", "Microphone (2- USB PnP Sound Device)"]
       and list(w.board_box.cget("values")) == ["RA-Board-1 (0d8c:013a)", "RA-Board-2 (0d8c:013c)"],
       str(w.board_box.cget("values")))
    state.update(devs=UNPLUGGED, boards=[(PA, 0x0D8C, 0x013A)])
    w._read("off")
    settle()
    state.update(devs=PLUGGED, boards=BOTH)
    w._read("on")
    settle()
    ok("window: unplug / plug back fills in DU3FS's VHF radio",
       (w.in_var.get(), w.out_var.get(), w.board_var.get())
       == ("Microphone (2- USB PnP Sound Device)", "Speakers (2- USB PnP Sound Device)", "RA-Board-2 (0d8c:013c)"),
       str((w.in_var.get(), w.board_var.get(), w.find_var.get())))
    w.copy_var.set(False)
    w._print = None
    vs_print = vs.print_config
    vs.print_config = lambda exe, **k: open(vs.config_path(), encoding="ascii").read()   # VerityRF echoing it
    w._write()
    settle()
    vs.print_config = vs_print
    text_out = w.out.get("1.0", "end")
    ok("window: writes the file and VerityRF reads it back as DU3FS's",
       tomllib.loads(open(vs.config_path()).read()) == DU3FS and "reads them back correctly" in text_out
       and "ADDR 127.0.0.1 8300 PATH" in text_out, text_out[-400:])
    ok("window: SARA FM's log says it was written and checked", any("written and checked" in x for x in logged))
    # v0.9.216: a gateway -- the radio is shared with SARA FM
    w.radio_lock = "PAREDN-RADIO"

    def echo_new(exe, **k):          # PAREDN's VerityRF 0.1.28-paredn.2: knows ptt.radio_lock
        t = open(vs.config_path(), encoding="ascii").read()
        return t if "radio_lock" in t else '[ptt]\nradio_lock = ""\n'
    vs.print_config = echo_new
    w._write()
    settle()
    cfg = tomllib.loads(open(vs.config_path()).read())
    out2 = w.out.get("1.0", "end")
    ok("window, gateway: the radio lock goes in verityrf.toml and is read back",
       cfg["ptt"].get("radio_lock") == "PAREDN-RADIO" and out2.count("reads them back correctly") >= 2,
       str(cfg["ptt"]))
    ok("window, gateway: the log names the radio lock", any("radio lock PAREDN-RADIO" in x for x in logged))
    vs.print_config = lambda exe, **k: open(vs.config_path(), encoding="ascii").read().replace(
        'radio_lock = "PAREDN-RADIO"', "")                   # an older VerityRF: no such key
    w._write()
    settle()
    cfg = tomllib.loads(open(vs.config_path()).read())
    ok("window, gateway, older verityrf.exe: no radio_lock written (it would refuse the file), and said so",
       "radio_lock" not in cfg["ptt"] and "has no radio lock" in w.out.get("1.0", "end"))
    # v0.9.217 (K6IRF): BPQ32 running VerityRF blocked the copy -- the settings are written anyway
    vs_install, vs_inst = vs.install, vs.installed_exe
    vs.install = lambda exe, d: (None, "Could not copy into C:\\VerityRF: VerityRF is probably running")
    vs.installed_exe = lambda d=None: exe_path
    vs.print_config = lambda exe, **k: (open(vs.config_path(), encoding="ascii").read()
                                   if os.path.exists(vs.config_path()) else "")
    os.remove(vs.config_path())
    w.copy_var.set(True)
    w._write()
    settle()
    ok("copy blocked by a running VerityRF: settings still written, with the installed one",
       os.path.exists(vs.config_path()) and "Not copied" in w.out.get("1.0", "end")
       and w.exe_var.get() == exe_path, repr((os.path.exists(vs.config_path()), w.exe_var.get(), exe_path,
                                               [l for l in w.out.get("1.0", "end").splitlines() if "copied" in l.lower()])))
    vs.install, vs.installed_exe = vs_install, vs_inst
    vs.print_config = vs_print
    w.radio_lock = ""
    w.port_var.set("80")
    w._write()
    ok("window: a bad port writes nothing", "Not written" in w.out.get("1.0", "end"))
    w.destroy()
    w2 = vw.VerityRFSetup(root, exe=exe_path, log=logged.append, sara_board=PB,
                          boards_fn=lambda: BOTH, devices_fn=lambda exe: PLUGGED)
    settle()
    ok("v0.9.217: SARA FM's own RA-Board comes up first (both modems key the same radio)",
       w2.board_var.get() == "RA-Board-2 (0d8c:013c)" and w2.settings()["cm108_device"] == "0d8c:013c",
       w2.board_var.get())
    ok("v0.9.217: the window is called Set up VARA FM", w2.title().startswith("Set up VARA FM"))
    _cfg = tomllib.loads(open(vs.config_path()).read())
    ok("v0.9.219: it opens with what verityrf.toml has (K6IRF: blank every time)",
       w2.in_var.get() == _cfg["audio"]["input"] and w2.out_var.get() == _cfg["audio"]["output"]
       and w2.bw_var.get() == _cfg["modem"]["fm_bandwidth"], str((w2.in_var.get(), _cfg["audio"])))
    w2.destroy()
    root.destroy()

# v0.9.216: render / wanted with the radio lock
_s = {"input": "Mic (2- USB PnP Sound Device)", "output": "Speakers (2- USB PnP Sound Device)", "ptt": "cm108",
      "cm108_device": "0d8c:013c", "cm108_gpio": 3, "bandwidth": "wide", "port": 8300, "radio_lock": "PAREDN-RADIO"}
_t = tomllib.loads(vs.render(_s))
ok("render: radio_lock under [ptt] for a gateway", _t["ptt"]["radio_lock"] == "PAREDN-RADIO")
ok("render: no radio_lock when none is asked for",
   "radio_lock" not in tomllib.loads(vs.render(dict(_s, radio_lock="")))["ptt"])
ok("wanted: checks the radio lock was read back", vs.wanted(_s).get("ptt.radio_lock") == "PAREDN-RADIO")
ok("knows_radio_lock: paredn.2's --print-config has the key; paredn.1's hasn't",
   vs.knows_radio_lock('[ptt]\nmethod = "host"\nradio_lock = ""\n')
   and not vs.knows_radio_lock('[ptt]\nmethod = "host"\n') and not vs.knows_radio_lock(""))

# v0.9.219: the window opens with the radio already chosen
_cur_path = os.path.join(tmp, "cur.toml")
with open(_cur_path, "w") as fh:
    fh.write(vs.render(dict(_s, radio_lock="")))
_c = vs.current(_cur_path)
ok("current(): verityrf.toml read back as the window's fields",
   _c["input"] == _s["input"] and _c["cm108_device"] == "0d8c:013c" and _c["bandwidth"] == "wide"
   and _c["port"] == 8300 and _c["ptt"] == "cm108", str(_c))
ok("current(): none yet -> {}", vs.current(os.path.join(tmp, "none.toml")) == {})
_names = ["Microphone (2- USB Audio Device)", "Microphone (Realtek(R) Audio)"]
ok("SARA FM's (cut-off) name finds VerityRF's sound card",
   vs.match_device("Microphone (2- USB Audio Devic", _names) == _names[0]
   and vs.match_device("Line In (Other)", _names) is None and vs.match_device("", _names) is None)

# v0.9.223: VerityRF's VARA FM digipeater
_d = dict(_s, radio_lock="", digipeater="DV1UK-8")
_dt = tomllib.loads(vs.render(_d))
ok("render: fm_digipeater under [modem] when one is set", _dt["modem"]["fm_digipeater"] == "DV1UK-8")
ok("render: none when empty", "fm_digipeater" not in tomllib.loads(vs.render(dict(_d, digipeater="")))["modem"])
ok("wanted: the digipeater read back", vs.wanted(_d)["modem.fm_digipeater"] == "DV1UK-8")
ok("validate: a callsign with SSID passes, nonsense doesn't",
   not vs.validate(_d) and any("digipeater" in p for p in vs.validate(dict(_d, digipeater="DV1UK-99")))
   and any("digipeater" in p for p in vs.validate(dict(_d, digipeater="HELLO WORLD"))))
with open(_cur_path, "w") as fh:
    fh.write(vs.render(_d))
ok("current(): the digipeater comes back into the window", vs.current(_cur_path).get("digipeater") == "DV1UK-8")

# v0.9.236 (DX1FLR: "The VARA FM audio is too hot while the SARA FM is just right"): BPQ32's
# VerityRF took VerityRF's own -5 dB; verityrf.toml now carries the drive level
_t = tomllib.loads(vs.render(dict(setting, drive="-22")))
ok("the VARA drive level goes in verityrf.toml (fm_drive)", _t["modem"]["fm_drive"] == -22, str(_t["modem"]))
ok("...PAREDN's -18 when none is given (VerityRF's own default is -5)",
   tomllib.loads(vs.render({k: v for k, v in setting.items() if k != "drive"}))["modem"]["fm_drive"] == -18)
ok("...and is checked when read back", vs.wanted(dict(setting, drive=-22))["modem.fm_drive"] == -22)
ok("a level outside -30..0 is refused, saying why",
   any("-30 to 0" in p for p in vs.validate(dict(setting, drive="5"))) and vs.validate(dict(setting, drive="-12")) == [])
_d = tempfile.mkdtemp()
_p = os.path.join(_d, "v.toml")
open(_p, "w").write(vs.render(dict(setting, drive=-21)))
ok("the window opens with the file's level", vs.current(_p).get("drive") == -21, str(vs.current(_p)))

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
