"""v0.9.221: SARA Setup and Devices show only what a VARA FM user expects
until "Show advanced settings" is ticked (K6IRF's list)."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_TMP = tempfile.mkdtemp()
os.chdir(_TMP)
import sara_pingpong as sp   # noqa: E402

sp.App._settings_path = lambda self: os.path.join(_TMP, "sara_pp_settings.json")   # never the real one

pas, fail = [0], []


def ok(name, cond, detail=""):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name}  {detail}")


def titles(box):
    return [w.cget("text") for w in box.pack_slaves() if "text" in w.keys()]


app = sp.App()
app.withdraw()
ok("a new install starts simple", app.advanced_var.get() is False)
ok("SARA Setup, simple: Station and the KISS port",
   titles(app.setup_win) == ["Station", "BPQ32 / Winlink Express (KISS TCP)"], str(titles(app.setup_win)))
br = [w for w in app.setup_win.pack_slaves() if "text" in w.keys() and "KISS" in w.cget("text")][0]
ok("...of the KISS frame just the port row", len(br.pack_slaves()) == 1)
ok("Devices, simple: Sound card and PTT", titles(app.devices_win) == ["Sound card and PTT"], str(titles(app.devices_win)))
ok("the ping callsigns field is in the simple view", app.ping_also_var is not None)
app.advanced_var.set(True)
app._on_advanced_change()
ok("advanced: everything, in its order",
   titles(app.setup_win) == ["Station", "BPQ32 / Winlink Express (KISS TCP)", "SARA Chat over the network",
                             "Link", "Digipeater"]
   and titles(app.devices_win) == ["Sound card and PTT", "Modem", "Levels and timing", "RX level now"],
   str((titles(app.setup_win), titles(app.devices_win))))
ok("...the KISS frame whole again", len(br.pack_slaves()) >= 5)
ok("...and remembered", app._settings_dict()["show_advanced"] is True)
app.advanced_var.set(False)
app._on_advanced_change()
ok("back to simple", titles(app.devices_win) == ["Sound card and PTT"])
app.destroy()
print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
