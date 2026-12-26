"""v0.9.246 -- the RA-Board's mixer levels on Linux (the Pi).

DW3IRF, 19 Dec 2026: the RA-Board was unplugged and plugged back in. The
card came back at its own defaults -- Mic capture at its maximum (+23 dB),
PCM playback at 14 (-23 dB) -- and the station went deaf: pings went out,
no pong was ever decoded, and nothing on the page said why. Half an hour
went on it, with someone who knew what amixer was. A volunteer in the field
would not get it back at all.

So SARA FM keeps the levels the station works with, in a file of its own
(alsactl's state format, in SARA FM's folder: no sudo needed), and:

* at start, a card whose levels differ from that file is put back to it --
  the usual cause is a replug or a fresh card, and SARA FM says what it did;
* while running, a change is only REPORTED, with one tap to put the levels
  back and one to keep the new ones -- it may be an operator turning a knob
  over SSH, and SARA FM must not fight them;
* v0.9.247 (DW3IRF, 20 Dec 2026): except a replug. Unplugged and back
  within one 30 s look (now 5 s), the card never read as gone, so its factory levels
  (Mic 35, PCM 14) were only reported, and the next VARA ping went out at
  them and was not answered. A replug is now told apart two ways: the USB
  device number in /proc/asound/cardN/usbbus changes (the kernel gives a
  replugged device a new one), or Mic jumps to its maximum, which is where
  an RA-Board comes back and which no working station uses. Either is put
  back at once, as at start;
* with no file yet, the levels are kept as soon as they look sane (Mic not
  at its maximum, Auto Gain Control off); while they don't, the page says so.

Three controls are compared: PCM playback (transmit), Mic capture (receive)
and the Auto Gain Control switch. alsactl saves and restores the whole card,
so whatever else the operator set comes back too.
"""
import os
import re
import subprocess

STATE_NAME = "ra-board-levels.state"
CHECK_S = 5.0          # v0.9.247: was 30 -- a replug is put back before the next call goes out


def card_of(device_label: str):
    """'1: USB Audio Device: - (hw:3,0)' -> 3, or None."""
    m = re.search(r"\bhw:(\d+)", str(device_label or ""))
    return int(m.group(1)) if m else None


def _ctl(text: str, name: str) -> str:
    """The lines of one 'Simple mixer control' block of amixer output."""
    out, take = [], False
    for ln in str(text).splitlines():
        if ln.startswith("Simple mixer control"):
            take = f"'{name}'" in ln
            continue
        if take:
            out.append(ln)
    return "\n".join(out)


def parse_levels(amixer_text: str) -> dict:
    """amixer -c N output -> {"pcm": raw, "mic": raw, "agc": True/False} with
    only the controls this card has. Raw values: the one number that means the
    same thing everywhere (dB and % differ between cards)."""
    lv = {}
    pcm = _ctl(amixer_text, "PCM")
    m = re.search(r"Playback (\d+) \[", pcm)
    if m:
        lv["pcm"] = int(m.group(1))
    mic = _ctl(amixer_text, "Mic")
    m = re.search(r"Capture (\d+) \[", mic)
    if m:
        lv["mic"] = int(m.group(1))
    m = re.search(r"Limits:.*Capture (\d+) - (\d+)", mic)
    if m:
        lv["mic_max"] = int(m.group(2))
    agc = _ctl(amixer_text, "Auto Gain Control")
    if agc:
        lv["agc"] = "[on]" in agc
    return lv


def describe(lv: dict) -> str:
    parts = []
    if "mic" in lv:
        parts.append(f"Mic {lv['mic']}")
    if "pcm" in lv:
        parts.append(f"PCM {lv['pcm']}")
    if "agc" in lv:
        parts.append("Auto Gain Control " + ("ON" if lv["agc"] else "off"))
    return ", ".join(parts) or "no levels read"


def same(a: dict, b: dict) -> bool:
    keys = ("pcm", "mic", "agc")
    return all(a.get(k) == b.get(k) for k in keys if k in a and k in b)


def sane(lv: dict) -> list:
    """What is plainly wrong with these levels, whatever was kept."""
    bad = []
    if lv.get("agc"):
        bad.append("Auto Gain Control is ON -- it chases the signal and wrecks decoding")
    if "mic" in lv and "mic_max" in lv and lv["mic"] >= lv["mic_max"]:
        bad.append(f"the receive level (Mic) is at its maximum ({lv['mic']}) -- that is what an RA-Board "
                   f"comes back at after it is unplugged, and the input clips")
    return bad


def usb_id_of(card, root: str = "/proc/asound") -> str:
    """The card's USB bus/device ("001/005"), or "" -- a replugged device gets a
    new device number, even in the same socket."""
    try:
        with open(os.path.join(root, f"card{int(card)}", "usbbus"), encoding="ascii", errors="replace") as fh:
            return fh.read().strip()
    except (OSError, ValueError, TypeError):
        return ""


class Mixer:
    """The RA-Board's levels against the ones SARA FM keeps. `run` is
    subprocess.run (tests pass a fake)."""

    def __init__(self, folder: str, run=None, usb_id=None):
        self.path = os.path.join(folder, STATE_NAME)
        self._run = run or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=5))
        self._usb_id = usb_id or usb_id_of
        self.kept = None          # levels in the kept file, as last read
        self.card = None
        self._seen_usb = None     # v0.9.247: the card's USB device, as last seen

    def _call(self, cmd) -> tuple:
        try:
            r = self._run(cmd)
            return r.returncode, (r.stdout or "") + (r.stderr or "")
        except Exception as e:
            return 1, str(e)

    def live(self, card) -> dict:
        rc, out = self._call(["amixer", "-c", str(card)])
        return parse_levels(out) if rc == 0 else {}

    def keep(self, card) -> tuple:
        """Save the card's levels as the station's own. -> (ok, text)"""
        lv = self.live(card)
        if not lv:
            return False, "could not read the RA-Board's levels"
        rc, out = self._call(["alsactl", "-f", self.path, "store", str(card)])
        if rc != 0:
            return False, f"could not save them ({out.strip()[:120]})"
        self.kept = lv
        return True, describe(lv)

    def put_back(self, card) -> tuple:
        """Restore the kept levels onto the card. -> (ok, text)"""
        if not os.path.exists(self.path):
            return False, "no levels have been kept yet"
        rc, out = self._call(["alsactl", "-f", self.path, "restore", str(card)])
        after = self.live(card)
        if rc != 0 and not (self.kept and same(after, self.kept)):
            return False, f"alsactl could not restore them ({out.strip()[:120]})"
        return True, describe(after)

    def check(self, card, at_start: bool) -> dict:
        """One look. -> {"state": ok | restored | changed | unkept | unread,
        "live": levels, "kept": levels, "text": what to tell the operator}"""
        self.card = card
        lv = self.live(card)
        if not lv:
            self._gone = True
            return {"state": "unread", "live": {}, "kept": self.kept, "text": ""}
        if getattr(self, "_gone", False):
            # unplugged and back while SARA FM ran: the same as a fresh start --
            # nobody turned a knob, the card just came back at its defaults
            at_start, self._gone = True, False
        uid = self._usb_id(card)
        replugged = bool(uid and self._seen_usb and uid != self._seen_usb)      # v0.9.247
        if uid:
            self._seen_usb = uid
        if self.kept is None and os.path.exists(self.path):
            self.kept = self._levels_in_file(card) or None
        if self.kept is None:
            bad = sane(lv)
            if not bad:
                ok, txt = self.keep(card)
                if ok:
                    return {"state": "ok", "live": lv, "kept": self.kept,
                            "text": f"RA-Board levels kept as this station's own: {txt}."}
            return {"state": "unkept", "live": lv, "kept": None,
                    "text": "RA-Board levels not kept yet: " + "; ".join(bad)}
        if same(lv, self.kept):
            return {"state": "ok", "live": lv, "kept": self.kept, "text": ""}
        if not replugged and self.kept is not None:
            # v0.9.247: Mic at its maximum is where an RA-Board comes back after a
            # replug -- and it clips, so no working station keeps it there
            replugged = ("mic" in lv and "mic_max" in lv and lv["mic"] >= lv["mic_max"]
                         and self.kept.get("mic", lv["mic"]) < lv["mic_max"])
        if at_start or replugged:
            ok, txt = self.put_back(card)
            if ok:
                return {"state": "restored", "live": self.live(card), "kept": self.kept,
                        "text": f"The RA-Board came back with different levels ({describe(lv)}) -- usually it "
                                f"was unplugged. Put back to this station's own: {txt}."}
        return {"state": "changed", "live": lv, "kept": self.kept,
                "text": f"The RA-Board's levels changed: now {describe(lv)}, this station's own are "
                        f"{describe(self.kept)}."}

    def _levels_in_file(self, card) -> dict:
        """The kept levels, read back by applying nothing: alsactl's file holds
        raw values under the control names amixer shows."""
        try:
            with open(self.path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return {}
        return parse_state(text)


def parse_state(text: str) -> dict:
    """alsactl state file -> the same levels as parse_levels."""
    lv, name, iface = {}, None, None
    for ln in str(text).splitlines():
        s = ln.strip()
        m = re.match(r"name\s+'(.*)'", s)
        if m:
            name = m.group(1)
            continue
        m = re.match(r"value(?:\.0)?\s+(\S+)", s)
        if m and name:
            v = m.group(1)
            if name == "PCM Playback Volume" and v.isdigit():
                lv["pcm"] = int(v)
            elif name == "Mic Capture Volume" and v.isdigit():
                lv["mic"] = int(v)
            elif name.startswith("Auto Gain Control"):        # '... Playback Switch' on a CM108
                lv["agc"] = v == "true"
            name = None if not s.startswith("value.0") else name
        if s.startswith("}"):
            name = None
    return lv
