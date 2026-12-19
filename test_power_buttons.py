"""v0.9.245: Restart SARA FM / Reboot the Pi from the Pi's web page."""
import os
import sys
import web_ui

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok    {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeApp:
    def __init__(self):
        self.logs, self.later, self.restarts = [], [], []
        self.destroyed = False

    def _log(self, m):
        self.logs.append(str(m))

    def after(self, ms, fn):
        self.later.append(fn)
        fn()

    def destroy(self):
        self.destroyed = True

    def _restart(self, why):
        self.restarts.append(why)


class Allowed:
    def __init__(self, ok):
        self.ok = ok

    def allowed(self):
        return self.ok


def make(power=None):
    a = FakeApp()
    ui = web_ui.WebUI(a, port=0)
    ui._power = power
    return a, ui


print("== actions ==")
check("restart_app and reboot_pi are allowed actions",
      {"restart_app", "reboot_pi"} <= web_ui.ACTIONS)

os.environ["INVOCATION_ID"] = "test"
a, ui = make()
ui._do("restart_app", {})
check("under systemd: Restart closes SARA FM ...", a.destroyed)
check("... with the exit code systemd restarts on", getattr(a, "_exit_code", 0) == web_ui.EXIT_RESTART == 75)
check("... and does not just restart the sound card", not a.restarts)

del os.environ["INVOCATION_ID"]
a, ui = make()
ui._do("restart_app", {})
check("started by hand: Restart does not close it (nothing would bring it back)", not a.destroyed)
check("... it restarts the sound card, PTT and KISS port instead", a.restarts == ["Restart from the web page"])

calls = []
real = web_ui.reboot_pi
web_ui.reboot_pi = lambda popen=None: calls.append(1) or ""
a, ui = make(Allowed(False))
ui._do("reboot_pi", {})
check("no sudo rule: Reboot does nothing ...", not calls)
check("... and says how to set it up", any("installer" in m for m in a.logs))
a, ui = make(None)
ui._do("reboot_pi", {})
check("not Linux: Reboot does nothing", not calls)
a, ui = make(Allowed(True))
ui._do("reboot_pi", {})
check("with the rule: Reboot starts the powerdown script", calls == [1])
web_ui.reboot_pi = real

seen = {}


def popen(cmd, **kw):
    seen["cmd"], seen["kw"] = cmd, kw


check("reboot_pi runs exactly `sudo -n paredn-powerdown reboot`",
      real(popen) == "" and seen["cmd"] == ["sudo", "-n", "/usr/local/sbin/paredn-powerdown", "reboot"])
check("... in a session of its own, with no terminal to wait on",
      seen["kw"].get("start_new_session") is True)
check("a failure to start is reported, not raised",
      real(lambda *a, **k: (_ for _ in ()).throw(OSError("no sudo"))) == "no sudo")

print("== the sudo check ==")
t = [1000.0]
answers = [False, True]
pc = web_ui.PowerCheck(run=lambda: answers.pop(0), clock=lambda: t[0])
pc._check()                                     # what the thread does
check("a NO is reported", pc.allowed() is False)
pc._busy = True                                 # keep the test free of threads
t[0] += 30
check("... and kept for a while", pc.allowed() is False)
pc._busy = False
t[0] += 31
pc.allowed()                                     # stale: starts a re-check
import time as _t
for _ in range(50):
    if pc._ok:
        break
    _t.sleep(0.02)
check("... then asked again, so a rule installed later is picked up", pc.allowed() is True)

print("== page and program ==")
check("the page has both buttons",
      'id="b-restart"' in web_ui.PAGE and 'id="b-reboot"' in web_ui.PAGE)
check("Reboot stays hidden unless the station can do it",
      "$('b-reboot').hidden=!pw.reboot" in web_ui.PAGE)
check("both ask before doing anything",
      web_ui.PAGE.count("confirm('Re") >= 2)
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sara_pingpong.py")).read()
check("SARA FM exits with the restart code after its window closes",
      'code = int(getattr(app, "_exit_code", 0) or 0)' in src and "sys.exit(code)" in src)
unit = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pi", "install_pi.sh")).read()
check("sara-fm.service restarts on that code (Restart=on-failure)", "Restart=on-failure" in unit)

print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
