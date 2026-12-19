"""v0.9.245: the Pi settings that silently broke VARA at DW3IRF, and the report link."""
import sys
import web_ui
import vara_mode

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  ok    {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}  {extra}")


class V:
    def __init__(self, v): self.v = v
    def get(self): return self.v
    def set(self, v): self.v = v


class App:
    def __init__(self, mode=vara_mode.MODE_AUTO_NARROW, use=True, oncall=True, drive="-18"):
        self.modem_mode_var, self.vara_use_sara_var = V(mode), V(use)
        self.vara_on_call_var, self.vara_drive_var = V(oncall), V(drive)
        self.logs = []
    def _log(self, m): self.logs.append(m)
    def _save_settings(self): pass


print("== drive level ==")
for v, want in (("-18", True), ("-30", True), ("0", True), ("10", False), ("-31", False), ("", False), ("x", False)):
    check(f"drive {v!r} is {'accepted' if want else 'refused'}", web_ui.drive_ok(v) is want)

a = App(drive="-15")
ui = web_ui.WebUI(a, port=0)
ui._apply_settings({"vara_drive": "10"})
check("a drive of 10 sent from the page is not saved", a.vara_drive_var.get() == "-15")
check("... and the log says why", any("-30 to 0" in m for m in a.logs))
ui._apply_settings({"vara_drive": "-12"})
check("a good drive is saved", a.vara_drive_var.get() == "-12")
check("the page refuses it before sending", "VARA drive level must be -30 to 0 dB" in web_ui.PAGE)

print("== warnings on the page ==")
w = lambda **k: web_ui.pi_warnings(App(**k), platform="linux")
check("a correct Pi has no warnings", w() == [])
check("sound card box off: warned", any("Use SARA FM's sound card" in x for x in w(use=False)))
check("On call off in Auto: warned", any("only when LinBPQ makes a VARA call" in x for x in w(oncall=False)))
check("drive 10: warned", any("VARA drive level is 10" in x for x in w(drive="10")))
check("all three at once: three warnings", len(w(use=False, oncall=False, drive="10")) == 3)
check("SARA-only mode: none of these matter", w(mode=vara_mode.MODE_SARA, use=False, oncall=False, drive="10") == [])
check("VARA mode: On call is not asked about", w(mode=vara_mode.MODE_VARA_NARROW, oncall=False) == [])
check("Windows: no Pi warnings", web_ui.pi_warnings(App(use=False), platform="win32") == [])
check("the page shows them", "s.warnings||[]" in web_ui.PAGE)

print("== messages ==")
src = open("sara_pingpong.py").read()
check("on Linux the drive error does not say to untick the box",
      'if sys.platform.startswith("linux") else' in src and "on Linux VerityRF has no sound card of its own" in src)
check("VerityRF starting with no sound card is noticed", '"Audio backend failed" in line' in src)
check("... and the ping names it instead of just 'busy'", "VerityRF had no sound card" in src)

print("== report link ==")
check("the page waits for the report to be saved", "S.report_seq!==before" in web_ui.PAGE)
check("the fixed 1.2 s wait is gone", "},1200);};" not in web_ui.PAGE)


class RA:
    def __init__(self, ok): self.ok = ok; self.logs = []
    def _log(self, m): self.logs.append(m)
    def write_report(self, d):
        if not self.ok: raise OSError("disk full")
        return "/tmp/r.txt"


for ok in (True, False):
    r = RA(ok); u = web_ui.WebUI(r, port=0)
    u._do("save_report", {})
    check(f"report {'saved' if ok else 'failed'}: the page is told it finished",
          u._report_seq == 1 and (u._report_error == "") is ok)

print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
