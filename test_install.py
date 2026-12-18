"""Offline checks for v0.9.202: the installer, settings carried over to an
installed SARA FM, the console window minimized, and the Flex-style gauges."""
import json
import os
import re
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sara_pingpong as sp    # noqa: E402
import vara_mode as vm        # noqa: E402

pas, fail = [0], []


def ok(name, cond, detail=""):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name}  {detail}")


# ── settings carried over to an installed SARA FM ────────────────────
home = tempfile.mkdtemp()
dl = os.path.join(home, "Downloads")


def put(folder, call, age_s, extra=None):
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, "sara_pp_settings.json")
    with open(p, "w") as fh:
        json.dump(dict({"callsign": call}, **(extra or {})), fh)
    t = time.time() - age_s
    os.utime(p, (t, t))
    return p


put(os.path.join(dl, "sara-fm-0.9.150-win64", "SARA-FM"), "K6IRF", 9000)
newest = os.path.join(dl, "sara-fm-0.9.201-source", "dist", "SARA-FM")
put(newest, "K6IRF", 60, {"input_device": "Microphone (2- USB PnP Sound Device)"})
with open(os.path.join(newest, "sara_pp_speed.json"), "w") as fh:
    fh.write("{}")
put(os.path.join(dl, "blank", "SARA-FM"), "", 1)                     # never set up: not taken
installed = os.path.join(home, "AppData", "Local", "Programs", "SARA FM")
os.makedirs(installed)
ok("the SARA FM used last is found (K6IRF's habit: a new folder in Downloads each version)",
   sp.find_previous_install(installed, [dl]) == newest, str(sp.find_previous_install(installed, [dl])))
note = sp.carry_over_settings(installed, env={"USERPROFILE": home}, platform="test")
got = json.load(open(os.path.join(installed, "sara_pp_settings.json")))
ok("first start of the installed SARA FM: callsign, sound card... brought over, and said so",
   got.get("callsign") == "K6IRF" and got.get("input_device", "").startswith("Microphone (2-")
   and os.path.exists(os.path.join(installed, "sara_pp_speed.json")) and newest in note, note)
ok("...only once: with settings of its own, nothing is copied again",
   sp.carry_over_settings(installed, env={"USERPROFILE": home}, platform="test") == "")
# v0.9.203 (K6IRF: the window never came up): a huge first folder no longer
# starves the rest, and the search has a time limit
big = os.path.join(home, "Huge")
for i in range(40):
    os.makedirs(os.path.join(big, f"d{i}", "x", "y"), exist_ok=True)
ok("a huge folder searched first no longer uses up the search: Downloads is still looked at",
   sp.find_previous_install(installed + "-other", [(big, 4), (dl, 4)], max_dirs=50) == newest)
tick = iter(range(10 ** 6))
ok("...and the whole search stops at its time limit",
   sp.find_previous_install(installed + "-other", [(big, 4), (dl, 4)], deadline_s=5,
                            clock=lambda: next(tick)) in (None, newest))
ok("no earlier SARA FM: nothing happens", sp.carry_over_settings(tempfile.mkdtemp(),
                                                                  env={"USERPROFILE": tempfile.mkdtemp()},
                                                                  platform="test") == "")

# ── the console window ───────────────────────────────────────────────
class K32:
    def __init__(self, hwnd, pids):
        self.hwnd, self.pids = hwnd, pids

    def GetConsoleWindow(self):
        return self.hwnd

    def GetConsoleProcessList(self, arr, n):
        for i, p in enumerate(self.pids):
            arr[i] = p
        return len(self.pids)


class U32:
    def __init__(self):
        self.calls = []

    def ShowWindow(self, h, how):
        self.calls.append((h, how))
        return 1


u = U32()
ok("SARA FM's own console window is minimized at start, without taking the focus",
   sp.minimize_own_console("win32", K32(77, [os.getpid()]), u) and u.calls == [(77, 7)], str(u.calls))
u = U32()
ok("...but a Command Prompt it was started from is left alone",
   not sp.minimize_own_console("win32", K32(77, [1234, os.getpid()]), u) and u.calls == [])
ok("...and nothing on Linux or with no console", not sp.minimize_own_console("linux")
   and not sp.minimize_own_console("win32", K32(0, []), U32()))

# ── the installer ────────────────────────────────────────────────────
iss = open(os.path.join(HERE, "installer", "SARA-FM.iss"), encoding="utf-8").read()
ok("installer: no administrator rights, into C:\\SARA-FM where a user finds it (v0.9.229)",
   "PrivilegesRequired=lowest" in iss and r"DefaultDirName=C:\SARA-FM" in iss and "{localappdata}" not in iss)
ok("...closes a running SARA FM (and its VerityRF) to update in place", "CloseApplications=force" in iss)
ok("...'Start with Windows' uses the same shortcut name as SARA FM's own setting",
   r'Name: "{userstartup}\SARA FM"' in iss and sp.App.STARTUP_LINK == "SARA FM.lnk")
ok("...a fixed AppId, so a new version replaces the old one", re.search(r"AppId=\{\{[0-9A-F-]{36}\}", iss))
bat = open(os.path.join(HERE, "build_exe.bat"), encoding="utf-8", errors="replace").read()
ok("build_exe.bat builds the installer when Inno Setup is there, and adds VerityRF's engine with its source note",
   "installer\\SARA-FM.iss" in bat and "SOURCE.txt" in bat and "dist\\SARA-FM\\verityrf" in bat)
ok("...and VerityRF's engine is where SARA FM looks for it",
   any(c.replace("/", "\\").endswith("\\verityrf\\verityrf.exe") or c.endswith("/verityrf/verityrf")
       for c in vm.candidates("", "C:\\Programs\\SARA FM", env={}, platform="win32")) or
   any(os.path.join("verityrf", vm.exe_name("win32")) in c for c in vm.candidates("", "X", env={}, platform="win32")))

# ── the Flex-style meter ─────────────────────────────────────────────
try:
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
except Exception:
    root = None
    print("[SKIP] the meters (no display)")
if root is not None:
    import gauges
    import tuning
    m = gauges.FlexMeter(root, target_db=tuning.TARGET_LEVEL_DBFS, target_window_db=tuning.TARGET_WINDOW_DB,
                         title="RX LEVEL", unit="dBFS", caption="Last frame: ---")
    ok("Flex meter: half the height of the needle meter, same calls",
       m.winfo_reqheight() <= 80 and isinstance(m, gauges.AnalogMeter))
    m.set_frame_level(tuning.TARGET_LEVEL_DBFS)
    ok("...an in-target frame reads green, with the yellow peak marker on the bar",
       m.itemcget(m._readout, "fill") == m.GREEN_LIT and m.coords(m._peak_mark)[0] > m._bx0)
    m.set_frame_level(-1)
    ok("...near clipping reads red", m.itemcget(m._readout, "fill") == m.RED_LIT)
    m._place_needle(-1)
    ok("...and the bar turns red past the clip point", m.itemcget(m._fill, "fill") == m.RED)
    m._place_needle(-40)
    ok("...Flex blue below the target", m.itemcget(m._fill, "fill") == m.FLEX_BLUE)
    s = gauges.FlexMeter(root, lo_db=0, hi_db=40, majors=(0, 10, 20, 30, 40), title="S/N", unit="dB",
                         zones=[(0, 8, gauges.FlexMeter.RED), (8, 12, gauges.FlexMeter.AMBER),
                                (12, 40, gauges.FlexMeter.GREEN)])
    s._place_needle(15)
    ok("S/N bar: the colour of the zone it is in", s.itemcget(s._fill, "fill") == s.GREEN)
    sp_ = gauges.FlexMeter(root, lo_db=0, hi_db=3000, majors=(0, 1000, 2000, 3000), title="SPEED", unit="bps",
                           zones=[])
    hi, majors = vm.speed_scale(4800)
    sp_.set_scale(0, hi, majors)
    sp_.set_value(4800, "4,800 bps delivered")
    ok("SPEED: VARA's 4,800 bps on a 6k scale, inside it (K6IRF: the needle at the end stop)",
       sp_.hi == 6000 and sp_._target_db == 4800 and sp_.itemcget(sp_._readout, "text") == "4,800 bps delivered")
    sp_._place_needle(4800)                 # where the bar is drawn, without waiting for its swing
    x = sp_.coords(sp_._fill)[2]
    ok("...the bar ends at 80% of the scale", abs((x - sp_._bx0) / (sp_._bx1 - sp_._bx0) - 0.8) < 0.03, str(x))
    root.destroy()

ok("Auto narrow is a fresh install's modem", vm.DEFAULT_MODE == vm.MODE_AUTO_NARROW)
try:
    import tkinter as tk
    import ping_window
    root = tk.Tk()
    root.withdraw()
    pw = ping_window.PingWindow(root, on_vara_ping=lambda: None, on_vara_tune=lambda: None,
                                target_var=tk.StringVar(root, "4I1JKA-10"))
    ok("Ping window: a VARA Tune button beside VARA Ping", pw.vara_tune_btn is not None
       and pw.vara_tune_btn.cget("text") == "VARA Tune")
    pw.set_vara_pinging("K6IRF", "4I1JKA-10")
    pw.set_vara_result({"ok": True, "target": "4I1JKA-10", "connect_s": 3.1, "snr": 7.5, "level": 1, "bps": 566,
                        "bw": "WIDE"})
    texts = [pw.canvas.itemcget(i, "text") for i in pw.canvas.find_all() if pw.canvas.type(i) == "text"]
    ok("VARA Ping in the Ping window: S/N in 'You hear', the far side marked as not reported by VARA",
       "S/N: +8 dB" in texts and "(VARA does not report this)" in texts
       and pw.status_var.get() == "VARA FM wide: 4I1JKA-10 answered in 3.1 s, level 1 (566 bps)",
       str((texts, pw.status_var.get())))
    pw.set_vara_result({"ok": True, "method": "ping", "target": "4I1JKA", "snr": 10.8, "vu": -23,
                        "their_snr": 15.9, "their_vu": -33})
    texts = [pw.canvas.itemcget(i, "text") for i in pw.canvas.find_all() if pw.canvas.type(i) == "text"]
    ok("VARA FM ping (PAREDN VerityRF) in the Ping window: both sides filled, as in VARA FM's own",
       "S/N: +11 dB" in texts and "S/N: +16 dB" in texts and "Level: -23 dBFS" in texts
       and "Input: -33 dBFS" in texts and "(VARA does not report this)" not in texts, str(texts))
    pw.set_vara_result({"ok": False, "target": "4I1JKA-10", "error": "4I1JKA-10 did not answer"})
    ok("...and a station that didn't answer says so there", "did not answer" in pw.status_var.get())
    root.destroy()
except tk.TclError:
    print("[SKIP] the Ping window (no display)")

# ── v0.9.203: an installed copy switches a saved SARA to Auto, once ──
la = tempfile.mkdtemp()
inst = os.path.join(la, "Programs", "SARA FM")
ok("the installed copy is told from an unzipped one", sp.is_installed_copy(inst, {"LOCALAPPDATA": la})
   and not sp.is_installed_copy(os.path.join(home, "Downloads", "x", "dist", "SARA-FM"), {"LOCALAPPDATA": la}))


class MV:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


def stand_in():
    s = types.SimpleNamespace(modem_mode_var=MV(vm.MODE_SARA), logs=[])
    s.after = lambda ms, fn: s.logs.append(fn)
    s._log = lambda m: None
    s._save_settings = lambda: None
    return s


os.environ["LOCALAPPDATA"] = la
s1 = stand_in()
ok("K6IRF: settings brought in say Modem SARA -> the installed copy switches to Auto narrow",
   sp.App._auto_once(s1, {"modem_mode": vm.MODE_SARA}, here=inst) and s1.modem_mode_var.get() == vm.MODE_AUTO_NARROW)
s2 = stand_in()
ok("...only once: a station that chooses SARA again afterwards keeps it",
   not sp.App._auto_once(s2, {"modem_mode": vm.MODE_SARA, "auto_once_done": True}, here=inst)
   and s2.modem_mode_var.get() == vm.MODE_SARA)
s3 = stand_in()
ok("...a gateway's unzipped SARA FM keeps SARA (VARA FM's port 8300 stays free)",
   not sp.App._auto_once(s3, {"modem_mode": vm.MODE_SARA}, here=os.path.join(home, "gw", "SARA-FM"))
   and s3.modem_mode_var.get() == vm.MODE_SARA)
s4 = stand_in()
s4.modem_mode_var.set(vm.MODE_VARA_WIDE)
ok("...a station already on a VARA or Auto mode is left as it is",
   not sp.App._auto_once(s4, {"modem_mode": vm.MODE_VARA_WIDE}, here=inst)
   and s4.modem_mode_var.get() == vm.MODE_VARA_WIDE)

# ── v0.9.229: installed in C:\SARA-FM (AppData is hidden) ─────────────
c_dir = os.path.join(home, "C_SARA-FM")
os.makedirs(c_dir, exist_ok=True)
ok("a folder SARA-FM-Setup didn't make is not an installed copy", not sp.is_installed_copy(c_dir, env={}))
with open(os.path.join(c_dir, "station-role.txt"), "w") as fh:
    fh.write("volunteer\n")
ok("v0.9.229: C:\\SARA-FM with the installer's station-role.txt is the installed copy (Auto once, etc.)",
   sp.is_installed_copy(c_dir, env={}))

# ── v0.9.216: the installer's role ───────────────────────────────────
import gateway_role as gr      # noqa: E402
gw_dir = os.path.join(home, "gwinst")
os.makedirs(gw_dir, exist_ok=True)
with open(os.path.join(gw_dir, gr.ROLE_FILE), "w") as fh:
    fh.write("gateway\n")
g1 = stand_in()
g1.modem_mode_var.set(vm.MODE_AUTO_NARROW)
role = sp.App._apply_role(g1, {"modem_mode": vm.MODE_AUTO_NARROW}, here=gw_dir)
ok("installed as a gateway: SARA mode, radio lock and watching BPQ32's VerityRF",
   role == gr.ROLE_GATEWAY and g1.modem_mode_var.get() == vm.MODE_SARA and g1.radio_lock_name == "PAREDN-RADIO"
   and g1.watch_verityrf and g1.station_role == gr.ROLE_GATEWAY)
ok("...and a gateway installed under Programs\\SARA FM is never switched to Auto",
   not sp.App._auto_once(g1, {"modem_mode": vm.MODE_SARA}, here=inst) and g1.modem_mode_var.get() == vm.MODE_SARA)
g2 = stand_in()
g2.modem_mode_var.set(vm.MODE_AUTO_WIDE)
sp.App._apply_role(g2, {"station_role": "volunteer", "radio_lock": "", "modem_mode": vm.MODE_AUTO_WIDE},
                   here=gw_dir)
ok("an upgrade keeps the role in the settings (the installer's file is not applied again)",
   g2.station_role == gr.ROLE_VOLUNTEER and g2.modem_mode_var.get() == vm.MODE_AUTO_WIDE and not g2.radio_lock_name)
with open(os.path.join(gw_dir, "sara_pp_settings.json"), "w") as fh:
    json.dump({"modem_mode": "Auto (narrow)"}, fh)
_saved_exe = sys.executable
try:
    sys.frozen = True
    sys.executable = os.path.join(gw_dir, "SARA-FM.exe")
    ok("a gateway's first start opens no early VARA door (BPQ32's VerityRF has port 8300)",
       sp._early_vara_door(True) is None)
finally:
    sys.executable = _saved_exe
    del sys.frozen

# ── v0.9.203: VARA Ping ──────────────────────────────────────────────
import socket
import threading
import vara_ping as vp


class FakeVara:
    """VerityRF's VARA host ports, as a VARA Ping meets them."""

    def __init__(self, answer=True, sn_late=0.0, can_ping=False, ping_answer=True):
        self.answer, self.got, self.sn_late = answer, [], sn_late
        self.can_ping, self.ping_answer = can_ping, ping_answer
        self.drive = -5
        self.best_drive = None      # v0.9.212: the far station hears this drive level best
        self.ls = []
        for _ in range(20):
            a = socket.socket()
            a.bind(("127.0.0.1", 0))
            port = a.getsockname()[1]
            b = socket.socket()
            try:
                b.bind(("127.0.0.1", port + 1))
            except OSError:
                a.close()
                b.close()
                continue
            self.port, self.ls = port, [a, b]
            break
        for s, k in zip(self.ls, ("cmd", "data")):
            s.listen(2)
            threading.Thread(target=self._acc, args=(s, k), daemon=True).start()

    def _acc(self, s, k):
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            if k == "cmd":
                threading.Thread(target=self._cmd, args=(c,), daemon=True).start()

    def _cmd(self, c):
        buf = b""
        while True:
            try:
                d = c.recv(1024)
            except OSError:
                return
            if not d:
                return
            buf += d
            while b"\r" in buf:
                ln, buf = buf.split(b"\r", 1)
                t = ln.decode()
                self.got.append(t)
                if t.startswith("MYCALL"):
                    c.sendall(b"OK\r")
                elif t.startswith("DRIVELEVEL"):
                    self.drive = int(t.split()[1])
                    c.sendall(b"OK\r")
                elif t.startswith("PING") and self.best_drive is not None:
                    # the far end's S/N of the ping falls 0.5 dB per dB away from its best drive
                    snr = 15.0 - abs(self.drive - self.best_drive) / 2
                    vu = -33 + (self.drive + 18)
                    c.sendall(f"OK\rPINGACK 4I1JKA {snr:.1f} {vu} 10.8 -23\r".encode())
                elif t.startswith("PING"):
                    # an unchanged VerityRF: WRONG (an unknown command); the PAREDN build: the
                    # real VARA FM ping (verityrf-paredn, PINGACK them-S/N them-VU us-S/N us-VU)
                    if not self.can_ping:
                        c.sendall(b"WRONG\r")
                    else:
                        c.sendall(b"OK\rPTT ON\rPTT OFF\r")
                        time.sleep(0.2)
                        c.sendall(b"PINGACK 4I1JKA 15.9 -33 10.8 -23\r" if self.ping_answer
                                  else b"PINGFAIL 4I1JKA TIMEOUT\r")
                elif t.startswith("CONNECT"):
                    c.sendall(b"OK\rPENDING\r")
                    time.sleep(0.2)
                    if self.answer and self.sn_late:
                        # as VerityRF really does it on the calling side (K6IRF, 0.9.206): no SN with
                        # the answer; one for the station's first frame after our GO
                        c.sendall(b"CONNECTED K6IRF 4I1JKA-10 NARROW\rBITRATE (1) 566 bps\r")
                        time.sleep(self.sn_late)
                        c.sendall(b"SN 7.5\r")
                    elif self.answer:
                        c.sendall(b"CONNECTED K6IRF 4I1JKA-10 NARROW\rBITRATE (3) 2400 bps\rSN 15.9\r")
                    else:
                        c.sendall(b"DISCONNECTED\r")
                elif t == "DISCONNECT":
                    c.sendall(b"DISCONNECTED\r")

    def close(self):
        for s in self.ls:
            try:
                s.shutdown(socket.SHUT_RDWR)      # wakes the accept() blocked in its thread
            except OSError:
                pass
            s.close()


fv = FakeVara()
r = vp.VaraPing(fv.port, "k6irf", "4i1jka-10", listen_s=0.5).run()
ok("VARA Ping: MYCALL, CONNECT, then S/N and level read, and DISCONNECT",
   r["ok"] and r["snr"] == 19.4 and r["level"] == 3 and r["bps"] == 2400 and r["bw"] == "NARROW"
   and fv.got[:3] == ["MYCALL K6IRF", "PING K6IRF 4I1JKA-10", "CONNECT K6IRF 4I1JKA-10"] and "DISCONNECT" in fv.got, str((r, fv.got)))
ok("...said in one line", vp.result_text(r).startswith("4I1JKA-10 answered on VARA FM in")
   and "S/N +19 dB" in vp.result_text(r) and "level 3 (2400 bps)" in vp.result_text(r), vp.result_text(r))
fv.close()
fv = FakeVara()
fv.got.clear()
t0 = time.time()
r = vp.VaraPing(fv.port, "K6IRF", "4I1JKA-10").run()
took = time.time() - t0
ok("v0.9.206: shortened -- DISCONNECT as soon as the link is up, S/N still read", r["ok"] and r["snr"] == 19.4
   and took < 2.0 and fv.got[-1] == "DISCONNECT", f"{took:.2f}s {r} {fv.got}")
fv.close()
fv = FakeVara(sn_late=1.5)
t0 = time.time()
r = vp.VaraPing(fv.port, "K6IRF", "4I1JKA-10").run()
took = time.time() - t0
ok("K6IRF 0.9.206/0.9.209: the S/N comes 1.5 s after CONNECTED (VerityRF's 7.5 = VARA FM's 11.0) -- waited for, then DISCONNECT at once",
   r["snr"] == 11.0 and r["snr_verityrf"] == 7.5 and 1.5 < took < 3.0 and fv.got[-1] == "DISCONNECT", f"{took:.2f}s {r}")
fv.close()
# v0.9.210: VerityRF's PAREDN build -- the real VARA FM ping, both directions, no link
fv = FakeVara(can_ping=True)
fv.got.clear()
r = vp.VaraPing(fv.port, "DW1IRF", "4I1JKA").run()
ok("PAREDN VerityRF: PING, and both directions come back -- K6IRF's VARA FM ping figures",
   r["ok"] and r["method"] == "ping" and (r["their_snr"], r["their_vu"], r["snr"], r["vu"]) == (15.9, -33, 10.8, -23)
   and not any(x.startswith("CONNECT") for x in fv.got), str((r, fv.got)))
fv.got.clear()
r = vp.VaraPing(fv.port, "DW1IRF", "4I1JKA", drive=-10).run()
_i = [k for k, x in enumerate(fv.got) if x.startswith("DRIVELEVEL")]
ok("v0.9.218: a station's own VARA drive goes ahead of the PING",
   r["ok"] and _i and fv.got[_i[0]] == "DRIVELEVEL -10" and fv.got.index("PING DW1IRF 4I1JKA") > _i[0], str(fv.got))
ok("...said in one line", vp.result_text(r) == "4I1JKA answered the VARA FM ping: they hear you S/N +15.9 dB "
   "(VU -33 dB), you hear them S/N +10.8 dB (VU -23 dB).", vp.result_text(r))
fv.close()
fv = FakeVara(can_ping=True, ping_answer=False)
r = vp.VaraPing(fv.port, "DW1IRF", "4I1JKA").run()
ok("...no reply to the ping: said so, and no link is tried", not r["ok"] and "did not answer the VARA FM ping"
   in r["error"] and not any(x.startswith("CONNECT") for x in fv.got), str((r, fv.got)))
fv.close()
fv = FakeVara()
fv.got.clear()
r = vp.VaraPing(fv.port, "K6IRF", "4I1JKA-10", listen_s=0.5).run()
ok("an unchanged VerityRF answers PING with WRONG: the short link test instead",
   r["ok"] and r["method"] == "link" and "CONNECT K6IRF 4I1JKA-10" in fv.got, str(fv.got))
fv.close()
fv = FakeVara(answer=False)
r = vp.VaraPing(fv.port, "K6IRF", "DX1XX-10").run()
ok("...a station that doesn't answer is said so", not r["ok"] and "did not answer" in vp.result_text(r),
   vp.result_text(r))
fv.close()
r = vp.VaraPing(fv.port, "K6IRF", "DX1XX-10", ready_s=0.5).run()
ok("...VerityRF not there: says so", not r["ok"] and "port" in (r["error"] or ""), str(r))

# v0.9.205: through an open Winlink VARA session's connection (K6IRF)
import vara_door as vd
fv = FakeVara()
for _ in range(50):
    s0 = socket.socket()
    s0.bind(("127.0.0.1", 0))
    dp = s0.getsockname()[1]
    s0.close()
    try:
        door = vd.VaraDoor(dp).start()
        break
    except OSError:
        continue
door.set_target(fv.port)
wl = socket.create_connection(("127.0.0.1", dp))          # Winlink Express's VARA FM session
wl.sendall(b"MYCALL K6IRF\r")
wl.settimeout(3)
ok("the Winlink session talks to VerityRF through SARA FM", wl.recv(100) == b"OK\r")
seen = []
r = {}
th = threading.Thread(target=lambda: r.setdefault("r", vp.VaraPing(0, "K6IRF", "4I1JKA-10", listen_s=0.5,
                                                                    link=vp.DoorLink(door)).run()))
th.start()
time.sleep(0.1)
wl.sendall(b"LISTEN ON\r")                               # Winlink Express says something meanwhile
th.join(10)
rr = r.get("r") or {}
ok("VARA Ping through the open Winlink session: CONNECT, S/N and level, DISCONNECT",
   rr.get("ok") and rr.get("snr") == 19.4 and "CONNECT K6IRF 4I1JKA-10" in fv.got and "DISCONNECT" in fv.got
   and not any(x.startswith("MYCALL") for x in fv.got[1:]), str((rr, fv.got)))
wl.settimeout(1.0)
try:
    back = wl.recv(200)
except socket.timeout:
    back = b""
ok("...Winlink Express sees none of the ping, and what it sent meanwhile goes on afterwards",
   b"CONNECTED" not in back and b"DISCONNECTED" not in back and fv.got[-1] == "LISTEN ON", repr((back, fv.got[-2:])))
wl.close()
door.stop()
fv.close()

# v0.9.211: pings averaged per drive level (K6IRF's three pings, 2026-12-12)
ds = vp.DriveStats()
for d, ts, tv, os_ in ((-8, 8.6, -21, 6.3), (-18, 12.0, -30, 9.0), (-18, 10.0, -32, 8.0), (-30, 5.7, -18, 8.6)):
    ds.add(d, {"ok": True, "method": "ping", "their_snr": ts, "their_vu": tv, "snr": os_})
ok("VARA Ping averaged per drive level, the best marked",
   ds.summary() == ["drive -8 dB: they hear you S/N +8.6 dB, VU -21 dB (average of 1 ping)",
                    "drive -18 dB: they hear you S/N +11.0 dB, VU -31 dB (average of 2 pings)   <- best so far",
                    "drive -30 dB: they hear you S/N +5.7 dB, VU -18 dB (average of 1 ping)"], str(ds.summary()))
ok("...a failed ping or the link test (no far-end figures) is not counted",
   not ds.add(-18, {"ok": False}) and not ds.add(-18, {"ok": True, "method": "link", "snr": 9})
   and not ds.add(None, {"ok": True, "method": "ping", "their_snr": 9}))

# v0.9.212: VARA Auto-Tune -- the drive level the far station hears best
fv = FakeVara(can_ping=True)
fv.best_drive = -22
r = vp.VaraTune(fv.port, "DW1IRF", "4I1JKA", gap_s=0, coarse=(-30, -26, -22, -18, -14, -10), per_level=2,
               fine_step=2).run()
ok("VARA Auto-Tune finds the drive level the far station hears best (-22 dB), and leaves VerityRF on it",
   r["ok"] and r["best"] == -22 and fv.drive == -22 and r["replies"] == r["pings"] and r["pings"] >= 12,
   str((r.get("best"), fv.drive, r.get("pings"), r.get("summary"))))
ok("...with a closer look either side of it", any(x.startswith("drive -20 dB") for x in r["summary"])
   and any(x.startswith("drive -24 dB") for x in r["summary"]), str(r["summary"]))
ok("...said in one line", vp.tune_text(r).startswith("VARA Auto-Tune: best drive level -22 dB"), vp.tune_text(r))
fv.close()
fv = FakeVara(can_ping=True)
fv.best_drive = -12
fv.ping_answer = True
r = vp.VaraTune(fv.port, "DW1IRF", "4I1JKA", gap_s=0, coarse=(-30, -18, -6), per_level=2, fine_step=2).run()
ok("...a best drive between the coarse steps is found by the closer look (-12 -> nearest checked)",
   r["ok"] and r["best"] in (-18, -16, -6, -8), str(r.get("summary")))
fv.close()
# v0.9.213: 5 pings, -20..0 dB (K6IRF: gateways heard VerityRF 8-14 dB quieter than VARA FM)
fv = FakeVara(can_ping=True)
fv.best_drive = -5
r1 = vp.VaraTune(fv.port, "DW1IRF", "4I1JKA", gap_s=0).run()
ok("VARA Tune: 5 pings, one at each of -20, -15, -10, -5 and 0 dB, the loud end included",
   r1["ok"] and r1["pings"] == 5 and r1["best"] == -5, str(r1))
t1 = vp.VaraTune(fv.port, "DW1IRF", "4I1JKA", gap_s=0)
r2 = vp.VaraTune(fv.port, "DW1IRF", "4I1JKA", gap_s=0, prior=t1.stats).run()
prior = vp.DriveStats()
prior.add(-5, {"ok": True, "method": "ping", "their_snr": 15.0})
r3 = vp.VaraTune(fv.port, "DW1IRF", "4I1JKA", gap_s=0, prior=prior).run()
ok("...a second run adds to the station's earlier results",
   r3["ok"] and "average of 2 pings" in [x for x in r3["summary"] if x.startswith("drive -5 dB")][0], str(r3["summary"]))
fv.close()
fv = FakeVara()
r = vp.VaraTune(fv.port, "DW1IRF", "4I1JKA", gap_s=0).run()
ok("...an unchanged VerityRF (no PING): says Auto-Tune needs PAREDN's VerityRF", not r["ok"]
   and "PAREDN's VerityRF" in r["error"], str(r))
fv.close()
fv = FakeVara(can_ping=True, ping_answer=False)
r = vp.VaraTune(fv.port, "DW1IRF", "4I1JKA", gap_s=0, coarse=(-30, -18)).run()
ok("...no pongs at all: says so", not r["ok"] and "answered none" in r["error"], str(r))
fv.close()

# SARA FM's side: SARA steps aside for the ping, and comes back
fv = FakeVara()


class Stand2:
    VPING_POLL_MS = 0

    def __init__(self):
        self.logs, self.calls, self.afters = [], [], []
        self.target_var, self.call_var = MV("4I1JKA-10"), MV("K6IRF")
        self.modem_mode_var = MV(vm.MODE_SARA)
        self.vara_port_var = MV(str(fv.port - 10))
        self.status_var = MV("")
        self.engine = types.SimpleNamespace(stop=lambda: self.calls.append("sara.stop"), ptt=None)
        self.bridge, self.autotune, self.vara, self.door = True, None, None, None
        self._kiss_connected = False

    def _log(self, m):
        self.logs.append(m)

    def _stop_bridge(self):
        self.bridge = None

    def _adopt_stuck_ptt(self, *a):
        pass

    def after(self, ms, fn):
        self.afters.append(fn)

    def _stop_vara(self, quiet=False):
        self.calls.append("vara.stop")
        self.vara = None

    def _connect(self):
        self.calls.append("sara.start")


real = sp.App._connect_vara
sp.App._connect_vara = lambda self: (self.calls.append(("vara.start", self._vara_inner)),
                                     setattr(self, "vara", types.SimpleNamespace(live=None))) and True or True
try:
    st = Stand2()
    sp.App._vara_ping(st)
    end = time.time() + 10
    while st.afters and time.time() < end:
        st.afters.pop(0)()
        time.sleep(0.05)
    ok("VARA Ping from SARA: SARA's modem steps aside, VerityRF starts, the ping runs, SARA comes back",
       st.calls[0] == "sara.stop" and st.calls[1] == ("vara.start", fv.port) and st.calls[-2:] == ["vara.stop", "sara.start"]
       and any("answered on VARA FM" in m for m in st.logs), str((st.calls, st.logs[-3:])))
    fv.close()
    fv = FakeVara(can_ping=True)
    fv.best_drive = -10
    st3 = Stand2()
    st3.vara_port_var = MV(str(fv.port - 10))
    st3.vara_drive_var = MV("-18")
    vp.VaraTune.PER_LEVEL = 1
    sp.App._vara_ping(st3, tune=True)
    end = time.time() + 30
    while st3.afters and time.time() < end:
        st3.afters.pop(0)()
        time.sleep(0.05)
    vp.VaraTune.PER_LEVEL = 2
    ok("VARA Tune from SARA FM: the best drive level found (-10 dB) is set in Devices > Modem, then back to SARA",
       st3.vara_drive_var.get() == "-10" and st3.calls[-2:] == ["vara.stop", "sara.start"]
       and any("best drive level -10 dB" in m for m in st3.logs), str((st3.vara_drive_var.get(), st3.logs[-4:])))
    st2 = Stand2()
    st2._kiss_connected = True
    st2._session_busy = lambda: True
    sp.App._vara_ping(st2)
    ok("...not while a Packet session moves data on the KISS port", st2.calls == [] and "KISS" in st2.logs[-1])
    st4 = Stand2()
    st4._kiss_connected = True
    st4._session_busy = lambda: False
    st4._connect_vara_ok = False
    _seen = []
    sp.App._connect_vara = lambda self: (_seen.append("vara"), False)[1]
    sp.App._vara_ping(st4)
    ok("v0.9.224 (the Pi): LinBPQ idle on the KISS port -> the ping goes ahead, saying LinBPQ is dropped",
       _seen == ["vara"] and any("is idle" in m for m in st4.logs), str(st4.logs[-3:]))
finally:
    sp.App._connect_vara = real
    fv.close()

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
