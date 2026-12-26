"""v0.9.247: 'no sound from the radio' (DW3IRF, 23 Dec 2026) and the RA-Board
levels put back on every start of the modem, not only the program's."""
import sys, time, types
sys.path.insert(0, ".")
import numpy as np
import audio_io, web_ui
import sara_pingpong as sp

passed = failed = 0
def check(name, ok, extra=""):
    global passed, failed
    if ok: passed += 1; print("PASS", name)
    else: failed += 1; print("FAIL", name, extra)

E = audio_io.AudioEngine
eng = E.__new__(E)
t = 1000.0
# our ping: keyed for 1 s, crosstalk loud
for i in range(20):
    eng._ptt_keyed = True; eng._note_raw_peak(t + i * 0.05, 10 ** (-55 / 20))
eng._ptt_keyed = False; eng._last_tx_end = t + 1.0
for i in range(100):                                   # 5 s of a dead input
    eng._note_raw_peak(t + 1.0 + i * 0.05, 10 ** (-80 / 20))
pk = eng.raw_peak_between(t + 1.3, t + 6.0)
check("a dead input reads near the sound card's own noise", pk is not None and pk < -75, str(pk))
check("our own transmission is left out", eng.raw_peak_between(t, t + 0.9) is None)
check("no audio delivered at all reads as None", eng.raw_peak_between(t + 50, t + 60) is None)
# history is bounded
eng._note_raw_peak(t + 100, 0.1)
check("only the last 30 s are kept", all(t + 100 - x[0] <= E.RAW_HISTORY_S for x in eng._raw_hist))

logs = []
app = types.SimpleNamespace(engine=eng, _log=logs.append)
app.SILENT_AFTER = sp.App.SILENT_AFTER; app.SILENT_REPEAT_S = sp.App.SILENT_REPEAT_S
chk = lambda now: sp.App._check_silent_radio(app, "K6IRF-10", now=now)
chk(t + 6.0)
check("one silent timeout says nothing yet", not logs and app._silent_count == 1)
chk(t + 6.0)
check("two in a row: the log says no sound from the radio",
      len(logs) == 1 and "NO SOUND FROM THE RADIO" in logs[0] and "volume" in logs[0], str(logs))
chk(t + 6.0)
check("...and does not repeat it every ping", len(logs) == 1)
web_ui.time = types.SimpleNamespace(time=lambda: t + 10)
w = web_ui.pi_warnings(types.SimpleNamespace(_radio_silent=app._radio_silent), platform="linux")
check("the Pi page shows it as a warning", any("No sound from the radio" in x for x in w), str(w))
w = web_ui.pi_warnings(types.SimpleNamespace(_radio_silent=app._radio_silent), platform="win32")
check("...on the Pi page only", w == [])
web_ui.time = time

# a reply heard but not decoded moves the input: no warning, and it clears
eng._ptt_keyed = False; eng._last_tx_end = t + 200
for i in range(100):
    eng._note_raw_peak(t + 200 + i * 0.05, 10 ** ((-42 if 30 < i < 60 else -80) / 20))
chk(t + 205.5)
check("a reply that moved the input is not 'no sound'", app._silent_count == 0 and app._radio_silent is None)

# a pong from the far station resets the count
src = open("sara_pingpong.py").read()
check("a real pong resets the silent count", "self._silent_count, self._radio_silent = 0, None" in src)
check("every 'Started.' puts the RA-Board levels back on Linux",
      "App._mixer_tick(self, True, again=False)" in src.split('self._log(f"Started. ')[1][:900])

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
