"""v0.9.246: the RA-Board's levels on the Pi (pi_mixer.py), against a fake
card that behaves like DW3IRF's CM108 -- including the replug of 19 Dec 2026."""
import os
import sys
import tempfile
import types

import pi_mixer

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  ok    {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}  {extra}")


AMIXER = """Simple mixer control 'Speaker',0
  Capabilities: pvolume pswitch pswitch-joined
  Playback channels: Front Left - Front Right
  Limits: Playback 0 - 151
  Mono:
  Front Left: Playback 100 [66%] [-15.00dB] [on]
Simple mixer control 'PCM',0
  Capabilities: pvolume pswitch pswitch-joined
  Playback channels: Front Left - Front Right
  Limits: Playback 0 - 37
  Mono:
  Front Left: Playback {pcm} [73%] [-10.00dB] [on]
  Front Right: Playback {pcm} [73%] [-10.00dB] [on]
Simple mixer control 'Mic',0
  Capabilities: pvolume pvolume-joined cvolume cvolume-joined pswitch pswitch-joined cswitch cswitch-joined
  Playback channels: Mono
  Capture channels: Mono
  Limits: Playback 0 - 31 Capture 0 - 35
  Mono: Playback 0 [0%] [-23.00dB] [off] Capture {mic} [29%] [-2.00dB] [on]
Simple mixer control 'Auto Gain Control',0
  Capabilities: pswitch pswitch-joined
  Playback channels: Mono
  Mono: Playback [{agc}]
"""

STATE = """state.Device {{
\tcontrol.1 {{
\t\tiface MIXER
\t\tname 'Mic Playback Volume'
\t\tvalue 0
\t}}
\tcontrol.2 {{
\t\tiface MIXER
\t\tname 'Mic Capture Volume'
\t\tvalue {mic}
\t\tcomment {{
\t\t\taccess 'read write'
\t\t\trange '0 - 35'
\t\t}}
\t}}
\tcontrol.3 {{
\t\tiface MIXER
\t\tname 'PCM Playback Volume'
\t\tvalue.0 {pcm}
\t\tvalue.1 {pcm}
\t}}
\tcontrol.4 {{
\t\tiface MIXER
\t\tname 'Auto Gain Control'
\t\tvalue {agc}
\t}}
}}
"""


class Card:
    """amixer and alsactl for one fake card 3."""
    def __init__(self, pcm=27, mic=10, agc=False, fail_store=False):
        self.pcm, self.mic, self.agc = pcm, mic, agc
        self.fail_store = fail_store
        self.calls = []

    def run(self, cmd):
        self.calls.append(cmd)
        r = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd[0] == "amixer":
            if cmd[2] != "3":
                r.returncode = 1
                r.stderr = "Invalid card number"
            else:
                r.stdout = AMIXER.format(pcm=self.pcm, mic=self.mic, agc="on" if self.agc else "off")
        elif cmd[0] == "alsactl" and cmd[3] == "store":
            if self.fail_store:
                r.returncode = 1
                r.stderr = "Permission denied"
            else:
                with open(cmd[2], "w") as fh:
                    fh.write(STATE.format(pcm=self.pcm, mic=self.mic, agc="true" if self.agc else "false"))
        elif cmd[0] == "alsactl" and cmd[3] == "restore":
            lv = pi_mixer.parse_state(open(cmd[2]).read())
            self.pcm, self.mic, self.agc = lv["pcm"], lv["mic"], lv["agc"]
        return r

    def replug(self):
        """What DW3IRF's RA-Board came back at."""
        self.pcm, self.mic, self.agc = 14, 35, False


print("== reading the card ==")
check("the card number comes from the device SARA FM uses",
      pi_mixer.card_of("1: USB Audio Device: - (hw:3,0)") == 3 and pi_mixer.card_of("default") is None)
lv = pi_mixer.parse_levels(AMIXER.format(pcm=27, mic=10, agc="off"))
check("PCM, Mic and AGC are read as raw values", lv.get("pcm") == 27 and lv.get("mic") == 10 and lv.get("agc") is False,
      str(lv))
check("...the Mic's capture range, not its playback range", lv.get("mic_max") == 35, str(lv))
check("'Limits: Playback 0 - 37' is not read as a level of 0", lv.get("pcm") != 0)
st = pi_mixer.parse_state(STATE.format(pcm=27, mic=10, agc="false"))
check("the kept file is read back the same way", st == {"pcm": 27, "mic": 10, "agc": False}, str(st))
check("Mic at its maximum is called out", any("maximum" in b for b in pi_mixer.sane({"mic": 35, "mic_max": 35})))
check("AGC on is called out", any("Auto Gain Control" in b for b in pi_mixer.sane({"agc": True})))
check("good levels are not", pi_mixer.sane(lv) == [])

d = tempfile.mkdtemp()

print("== first start: the levels are kept ==")
card = Card()
m = pi_mixer.Mixer(d, run=card.run)
r = m.check(3, at_start=True)
check("sane levels with nothing kept yet are kept", r["state"] == "ok" and os.path.exists(m.path), str(r))
check("...and the log says so", "kept as this station's own" in r["text"])

print("== the replug ==")
card.replug()
m2 = pi_mixer.Mixer(d, run=card.run)          # SARA FM starting again (or the Pi rebooting)
r = m2.check(3, at_start=True)
check("at start, a replugged card is put back by itself", r["state"] == "restored", str(r))
check("...to this station's levels", (card.pcm, card.mic) == (27, 10), f"{card.pcm} {card.mic}")
check("...and SARA FM says what it found and what it did",
      "Mic 35" in r["text"] and "PCM 14" in r["text"] and "Mic 10" in r["text"], r["text"])

card.replug()
r = m2.check(3, at_start=False)
check("v0.9.247: a replug while running (Mic back at its maximum) is put back by itself",
      r["state"] == "restored" and (card.pcm, card.mic) == (27, 10), str(r))
card.pcm = 20
r = m2.check(3, at_start=False)
check("while running, any other change is only reported", r["state"] == "changed" and card.pcm == 20, str(r))
ok, txt = m2.put_back(3)
check("'Put the levels back' puts them back", ok and (card.pcm, card.mic) == (27, 10), txt)

card.pcm = 24                                  # the operator turns it down over SSH, on purpose
r = m2.check(3, at_start=False)
check("an operator's own change is reported, not undone", r["state"] == "changed" and card.pcm == 24)
ok, txt = m2.keep(3)
check("'Keep these levels' makes them the station's own", ok and m2.check(3, False)["state"] == "ok")
card.replug()
m2.check(3, at_start=True)
check("...and those are what a later replug comes back to", (card.pcm, card.mic) == (24, 10))

class Gone(Card):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.gone = False

    def run(self, cmd):
        if self.gone and cmd[0] == "amixer":
            return types.SimpleNamespace(returncode=1, stdout="", stderr="Invalid card number")
        return super().run(cmd)


card = Gone(pcm=24)
m3 = pi_mixer.Mixer(d, run=card.run)
m3.check(3, at_start=True)
card.gone = True
check("unplugged while running: nothing to read", m3.check(3, False)["state"] == "unread")
card.gone = False
card.replug()
r = m3.check(3, at_start=False)
check("plugged back in while running: put back by itself, like a fresh start",
      r["state"] == "restored" and (card.pcm, card.mic) == (24, 10), str(r))
check("the AGC switch's real name ('... Playback Switch') is read from the kept file",
      pi_mixer.parse_state("name 'Auto Gain Control Playback Switch'\nvalue true\n") == {"agc": True})

print("== v0.9.247: a quick replug, told by the USB device number ==")
d4 = tempfile.mkdtemp()
card = Card()
dev = {"id": "001/005"}
m4 = pi_mixer.Mixer(d4, run=card.run, usb_id=lambda c: dev["id"])
m4.check(3, at_start=True)
card.pcm = 20                                  # factory PCM, but Mic left where it was
dev["id"] = "001/006"                          # the kernel's new number for the replugged card
r = m4.check(3, at_start=False)
check("a new USB device number while running means a replug: put back",
      r["state"] == "restored" and card.pcm == 27, str(r))
card.pcm = 20
r = m4.check(3, at_start=False)
check("the same device number again: an operator's change, only reported", r["state"] == "changed", str(r))
root = tempfile.mkdtemp()
os.makedirs(os.path.join(root, "card3"))
open(os.path.join(root, "card3", "usbbus"), "w").write("001/005\n")
check("usbbus is read from /proc/asound/cardN", pi_mixer.usb_id_of(3, root) == "001/005")
check("...and a card without one gives ''", pi_mixer.usb_id_of(4, root) == "")

print("== nothing kept, and the card is wrong ==")
d2 = tempfile.mkdtemp()
card = Card(mic=35)
m = pi_mixer.Mixer(d2, run=card.run)
r = m.check(3, at_start=True)
check("a clipping card is not kept as the station's own", r["state"] == "unkept" and not os.path.exists(m.path), str(r))
check("...and the page is told why", "maximum" in r["text"])

print("== failures are said, not raised ==")
d3 = tempfile.mkdtemp()
card = Card(fail_store=True)
m = pi_mixer.Mixer(d3, run=card.run)
r = m.check(3, at_start=True)
check("a store that fails leaves it unkept", r["state"] == "unkept")
m = pi_mixer.Mixer(d3, run=Card().run)
check("a card that isn't there is 'unread'", m.check(5, True)["state"] == "unread")
check("put back with nothing kept says so", m.put_back(3) == (False, "no levels have been kept yet"))
boom = pi_mixer.Mixer(d3, run=lambda cmd: (_ for _ in ()).throw(FileNotFoundError("amixer")))
check("no amixer on the system: 'unread', no exception", boom.check(3, True)["state"] == "unread")

print("== the page ==")
import web_ui


class A:
    pass


a = A()
a._mixer_state = {"state": "changed", "text": "The RA-Board's levels changed"}
v = web_ui.mixer_view(a)
check("a change shows a warning with both buttons", v.get("state") == "changed" and v.get("put_back") is True)
a._mixer_state = {"state": "unkept", "text": "x"}
check("unkept shows 'Keep' only", web_ui.mixer_view(a).get("put_back") is False)
a._mixer_state = {"state": "restored", "text": "x"}
check("put back at start needs nothing on the page (it is in the log)", web_ui.mixer_view(a) == {})
check("both actions are allowed", {"mixer_put_back", "mixer_keep"} <= web_ui.ACTIONS)
check("the page draws the buttons", "act('mixer_put_back')" in web_ui.PAGE and "act('mixer_keep')" in web_ui.PAGE)
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sara_pingpong.py")).read()
check("SARA FM checks at start on Linux, then every 30 s",
      "App._mixer_tick(app, True)" in src and "pi_mixer.CHECK_S" in src)

print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
