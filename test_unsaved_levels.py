# The "NOT SAVED" warning on the Ping window (v0.9.168).
#
# Field (DW1IRF, 2026-11-27): he ran Auto-Tune to DV1UK, dialled TX 28% / RX
# 24 dB, and did not press Save. The header still read "Saved levels: RX +27
# dB, TX 12%". When DV1UK pinged BACK, his station answered at the saved 12%
# -- DV1UK saw S/N +12 with the data carriers RED, against S/N +24 and green
# from the other direction minutes earlier. Twelve dB on the same link in the
# same evening, from one unpressed button.
#
# A gateway auto-saves and announces APPROVED in bold; everyone else got a
# grey hint that reads like boilerplate. These tests hold the window to
# saying it plainly, in the place the saved levels are shown.
import sys, os, re
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1
                else os.path.dirname(os.path.abspath(__file__)))

pas = [0]; fail = []
def ok(w, c, d=''):
    if c: pas[0] += 1; print("  ok   ", w)
    else: fail.append(w); print("  FAIL ", w, '--', d)

src = open(os.path.join(sys.path[0], "sara_pingpong.py")).read()
m = re.search(r"\n    def _saved_levels_text.*?\n    def _current_profile", src, re.S)
body = m.group(0)[:-len("\n    def _current_profile")]

class Var:
    def __init__(self, v=""): self._v = v
    def get(self): return self._v
    def set(self, v): self._v = v
class Lab:
    def __init__(self): self.fg = "#555"
    def configure(self, foreground=None): self.fg = foreground

ns = {}
exec("class T:\n" + body +
     "\n    def _find_target(self, c): return self._t"
     "\n    def _current_profile(self): return self._now\n", ns)
T = ns["T"]

def mk(saved, now):
    t = T()
    t._t = ("DV1UK", "Malabon City", saved) if saved else None
    t._now = now
    t.target_var = Var("DV1UK")
    t.target_prof_var = Var()
    t.target_prof_label = Lab()
    t._prof_fg_normal = "#555"
    return t

print("== unsaved levels ==")
# His exact case.
SAVED = {"rx_gain_db": 27, "tx_level_pct": 12, "saved": "2026-11-27"}
NOW   = {"rx_gain_db": 24, "tx_level_pct": 28, "saved": "2026-11-27"}
t = mk(SAVED, NOW); t._mark_levels_unsaved()
msg = t.target_prof_var.get()
ok("the saved levels are still shown", "RX +27 dB, TX 12%" in msg, msg)
ok("...and it says plainly they are NOT saved", "NOT SAVED" in msg, msg)
ok("...naming what the sliders actually hold", "TX 28%" in msg and "RX +24 dB" in msg, msg)
ok("...and why it matters, in the operator's terms",
   "keeps transmitting at the saved levels" in msg, msg)
ok("...and the line turns red", t.target_prof_label.fg == "#c0392b", t.target_prof_label.fg)

# Only TX differs -- do not claim RX does.
t = mk({"rx_gain_db": 24, "tx_level_pct": 12, "saved": "x"}, NOW); t._mark_levels_unsaved()
msg = t.target_prof_var.get()
ok("only the level that differs is named", "TX 28%" in msg and "RX" not in msg.split("sliders say")[1], msg)

# Matching -- his screenshot after pressing Save.
t = mk({"rx_gain_db": 24, "tx_level_pct": 28, "saved": "2026-11-27"}, NOW)
t.target_prof_label.fg = "#c0392b"
t._mark_levels_unsaved()
msg = t.target_prof_var.get()
ok("once saved, no warning", "NOT SAVED" not in msg, msg)
ok("...the saved line reads normally", "Saved levels: RX +24 dB, TX 28%" in msg, msg)
ok("...and the colour goes back", t.target_prof_label.fg == "#555", t.target_prof_label.fg)

# A station with nothing saved must not be nagged about a mismatch.
t = mk(None, NOW); t._mark_levels_unsaved()
msg = t.target_prof_var.get()
ok("a station with no saved levels says so, without a warning",
   "No saved levels" in msg and "NOT SAVED" not in msg, msg)
ok("...and is not coloured red", t.target_prof_label.fg == "#555", t.target_prof_label.fg)

# The sliders must drive it, and saving must clear it.
ok("moving a slider re-checks", 'self.rx_gain_db_var.trace_add("write", self._mark_levels_unsaved)' in src)
ok("...both sliders", 'self.tx_level_var.trace_add("write", self._mark_levels_unsaved)' in src)
ok("pressing Save clears it", re.search(r"_store_profile.*?_mark_levels_unsaved\(\)", src, re.S) is not None)

print(f"\n{pas[0]} passed, {len(fail)} failed")
sys.exit(1 if fail else 0)
