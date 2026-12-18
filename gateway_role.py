"""v0.9.216 (PAREDN): the two kinds of SARA FM station, and what a gateway
adds.

A volunteer station runs SARA FM as its one modem: Auto switches between
SARA and VerityRF by what Winlink asks for.

A PAREDN gateway runs BPQ32, which starts its own VerityRF (C:\\VerityRF,
ADDR 127.0.0.1 8300 PATH ...) for VARA FM callers, and SARA FM as a second
modem for SARA FM callers, on ONE radio. So on a gateway SARA FM:
  - stays in SARA mode (BPQ32's VerityRF answers VARA callers);
  - takes the shared radio lock (radio_lock.py) so the two never transmit
    together -- BPQ32's VerityRF takes the same lock (ptt.radio_lock in its
    verityrf.toml);
  - watches that VerityRF's status port and logs each VARA session, with its
    lamps and gauges shown while SARA FM itself is quiet (GatewayWatch).

The installer asks which kind this station is and writes the answer to
station-role.txt next to SARA-FM.exe. The first start applies it; an
upgrade keeps the role already in the settings."""

import os
import time

import vara_mode

ROLE_VOLUNTEER = "volunteer"
ROLE_GATEWAY = "gateway"
# v0.9.243 (DW1IRF): "a SARA FM version for users where it will work similar to
# a Gateway ... we don't have to close and open the application each time we
# change winlink express session" -- "we will just keep the SARA FM running and
# always listening and when we open a session it just connect to either packet
# kiss port or Vara tcp port." A volunteer station run like a gateway, with SARA
# FM itself in BPQ32's place: it starts its own VerityRF on the VARA port and
# keeps it running beside SARA's modem. Winlink Express's Packet session goes to
# the KISS port, its VARA FM session to VerityRF's port, and nothing switches.
ROLE_ALWAYS_ON = "always_on"
ROLES = (ROLE_VOLUNTEER, ROLE_GATEWAY, ROLE_ALWAYS_ON)
ROLE_FILE = "station-role.txt"

RADIO_LOCK_NAME = "PAREDN-RADIO"
GATEWAY_STATUS_PORT = vara_mode.DEFAULT_STATUS_PORT      # what verityrf_setup writes (8320)

# v0.9.235 (DW1IRF): "How can we use SARA FM if we have 2 radios like in our
# DU3FS Gateway. VHF and UHF" -- DU3FS, DV1UK, DV1OTT and 4I1JKA run two.
# Each radio gets its own copy of SARA FM (its own folder, settings, sound card,
# RA-Board and KISS port) and, on a gateway, its own VerityRF in BPQ32. The
# copies must not share anything that would make one radio wait for the
# other, or read the other's readings:
#   radio 1: VARA port 8300 (status 8320), lock PAREDN-RADIO,   verityrf.toml
#   radio 2: VARA port 8400 (status 8420), lock PAREDN-RADIO-2, verityrf-radio2.toml
# Each VerityRF uses its VARA port, +1, +10, +11, +20 and +30, so 100 apart
# never overlap. The callsign and SSIDs are the same on both radios (-10
# gateway, -4 BBS, -8 digipeater on all 30 PAREDN gateways).
RADIO_FILE = "station-radio.txt"
RADIOS = (1, 2)
SECOND_RADIO_DIR_WIN = r"C:\SARA-FM-2"


def read_install_radio(folder: str) -> int:
    """Which radio this copy is for: station-radio.txt, else 1."""
    try:
        with open(os.path.join(folder, RADIO_FILE), encoding="utf-8-sig") as f:
            n = int(f.read().strip() or "1")
    except (OSError, ValueError):
        return 1
    return n if n in RADIOS else 1


def lock_name(radio: int = 1) -> str:
    return RADIO_LOCK_NAME if int(radio or 1) <= 1 else f"{RADIO_LOCK_NAME}-{int(radio)}"


def vara_port_for(radio: int = 1) -> int:
    return vara_mode.DEFAULT_VARA_PORT + 100 * (max(1, int(radio or 1)) - 1)


def status_port(vara_port) -> int:
    """VerityRF's status port beside a VARA port: 8300 -> 8320 (VerityRF's own default)."""
    try:
        return int(vara_port) + 20
    except (TypeError, ValueError):
        return vara_mode.DEFAULT_STATUS_PORT

# What the gateway role sets. A volunteer keeps Auto (the installed copy's default).
GATEWAY_PRESET = {"modem_mode": vara_mode.MODE_SARA, "radio_lock": RADIO_LOCK_NAME,
                  "watch_verityrf": True}
VOLUNTEER_PRESET = {"radio_lock": "", "watch_verityrf": False}
ALWAYS_ON_PRESET = {"modem_mode": vara_mode.MODE_SARA, "radio_lock": RADIO_LOCK_NAME,
                    "watch_verityrf": True}


def preset_for(role: str) -> dict:
    return dict({ROLE_GATEWAY: GATEWAY_PRESET, ROLE_ALWAYS_ON: ALWAYS_ON_PRESET}.get(role, VOLUNTEER_PRESET))


def shares_radio(role) -> bool:
    """SARA FM's modem and a VerityRF run side by side on one radio, taking
    turns through the radio lock: a gateway (BPQ32's VerityRF) and an
    always-on volunteer station (SARA FM's own)."""
    return role in (ROLE_GATEWAY, ROLE_ALWAYS_ON)


def vrf_name(role) -> str:
    """Whose VerityRF the log and messages talk about."""
    return "BPQ32's VerityRF" if role == ROLE_GATEWAY else "VerityRF"


# v0.9.243: the PTT methods both modems can key at once. An RA-Board (CM108, also
# the Digirig Lite) is opened by each of them, as on every PAREDN gateway; VOX
# needs nothing; rigctld takes several clients. A COM port (RTS/DTR, CI-V: a
# Digirig Mobile) opens in one program only.
ALWAYS_ON_PTT = ("CM108", "VOX", "HAMLIB")


def always_on_problem(ptt_method, platform: str = None) -> str:
    """Why this station can't run always-on, or ""."""
    import sys
    platform = platform or sys.platform
    if not platform.startswith("win"):
        return ("Always on is for Windows for now. On the Pi, Auto with \"start VerityRF only when the "
                "VARA program makes a call\" keeps LinBPQ connected the whole time.")
    m = str(ptt_method or "").upper()
    if m not in ALWAYS_ON_PTT:
        return (f"PTT by {ptt_method} goes through a COM port, which only one program can open, so SARA FM "
                f"and VerityRF can't both key the radio with it. Always on needs an RA-Board (CM108, or a "
                f"Digirig Lite), VOX or Hamlib. Keep Auto for this station.")
    return ""


def always_on_args(args: list, port: int, status: int) -> list:
    """SARA FM's VerityRF options (vara_mode.sara_args) for the always-on
    VerityRF: the VARA port on this PC only, with its status port."""
    out = list(args)
    for flag, val in (("--port", str(int(port))), ("--bind", "127.0.0.1"), ("--status-port", str(int(status)))):
        if flag in out:
            out[out.index(flag) + 1] = val
        else:
            out += [flag, val]
    return out


def read_install_role(folder: str):
    """The installer's answer, or None."""
    try:
        with open(os.path.join(folder, ROLE_FILE), encoding="utf-8-sig") as f:
            word = f.read().strip().lower()
    except OSError:
        return None
    return word if word in ROLES else None


def role_to_apply(settings: dict, folder: str):
    """(role, preset) to apply at start, or (None, None).

    - The settings already name a role: an upgrade -- keep everything.
    - Else the installer's answer, if any (a first install, or an upgrade
      from a SARA FM older than roles: the station's own settings stay, only
      the role's keys are added)."""
    if (settings or {}).get("station_role") in ROLES:
        return None, None
    role = read_install_role(folder)
    if role in ROLES:
        return role, preset_for(role)
    return None, None


def _short(n) -> str:
    n = int(n or 0)
    return f"{n / 1024:.1f} kB" if n >= 10240 else f"{n} bytes"


class SessionTracker:
    """VerityRF status events -> log lines: when BPQ32's VerityRF comes and
    goes, and each VARA session (peer, how long, bytes each way, S/N)."""

    def __init__(self, clock=time.time, role: str = ROLE_GATEWAY):
        self.clock = clock
        self.role = role
        self.tag = "Gateway" if role == ROLE_GATEWAY else "VARA FM"
        self.peer = None
        self.t0 = None
        self.rx = self.tx = 0
        self.snr = []
        self.up = None            # VerityRF reachable (None: not known yet)

    def reachable(self, ok: bool, why: str = "") -> list:
        if ok == self.up:
            return []
        first, self.up = self.up is None, ok
        gw = self.role == ROLE_GATEWAY
        if ok:
            return [f"{self.tag}: {vrf_name(self.role)} is running -- VARA FM sessions will show here."]
        out = []
        if self.peer is not None:
            out += self._end("VerityRF went away")
        if first:
            if gw:
                out.append("Gateway: BPQ32's VerityRF is not running yet (it starts with BPQ32)"
                           + (f" -- {why}" if why else "") + ".")
        else:
            out.append("Gateway: BPQ32's VerityRF stopped (BPQ32 closed or restarting)." if gw
                       else "VARA FM: VerityRF's readings stopped.")
        return out

    def feed(self, st: dict) -> list:
        view = vara_mode.live_view(st)
        out = []
        if view["linked"]:
            peer = view["peer"] or "?"
            if self.peer is not None and peer != self.peer:
                out += self._end()
            if self.peer is None:
                self.peer, self.t0 = peer, self.clock()
                self.rx = self.tx = 0
                self.snr = []
                out.append(f"{self.tag}: VARA FM session with {peer} (VerityRF).")
            self.rx = max(self.rx, int(view["rx_bytes"] or 0))
            self.tx = max(self.tx, int(view["tx_bytes"] or 0))
            if view["snr"] is not None:
                self.snr.append(float(view["snr"]))
        elif self.peer is not None:
            out += self._end()
        return out

    def _end(self, why: str = "") -> list:
        secs = max(0.0, self.clock() - (self.t0 or self.clock()))
        snr = ""
        if self.snr:
            s = sorted(self.snr)
            snr = f", S/N {s[len(s) // 2]:+.0f} dB"
        line = (f"{self.tag}: VARA FM session with {self.peer} ended -- {secs:.0f} s, "
                f"received {_short(self.rx)}, sent {_short(self.tx)}{snr}"
                + (f" ({why})" if why else "") + ".")
        self.peer = None
        return [line]


class GatewayWatch:
    """Follows BPQ32's VerityRF (127.0.0.1:8320). `live` is the same
    StatusStream that SARA FM's own VerityRF uses, so the window's live
    gauges can read it the same way."""

    def __init__(self, port: int = GATEWAY_STATUS_PORT, clock=time.time, stream=None,
                 role: str = ROLE_GATEWAY):
        self.live = stream or vara_mode.StatusStream(port)
        self.tracker = SessionTracker(clock=clock, role=role)
        self._last = None
        self.started = False

    def start(self):
        if not self.started:
            self.live.start()
            self.started = True
        return self

    def stop(self):
        if self.started:
            self.live.stop()
            self.started = False

    def poll(self) -> tuple:
        """(log lines, the fresh status or None)."""
        out = []
        st = self.live.fresh()
        if st is not None:
            out += self.tracker.reachable(True)
            if st is not self._last:
                self._last = st
                out += self.tracker.feed(st)
        elif self.live.error or (self.tracker.up and not self.live.connected):
            out += self.tracker.reachable(False, self.live.error or "")
        return out, st

    @staticmethod
    def busy(st) -> bool:
        """VerityRF is linked or transmitting: its readings own the lamps and gauges."""
        if not st:
            return False
        v = vara_mode.live_view(st)
        return bool(v["linked"] or v["ptt"])


# ── v0.9.243: the always-on station's own VerityRF ───────────────────

class Keeper:
    """Keeps SARA FM's own VerityRF running on an always-on station, as BPQ32
    keeps its VerityRF on a gateway. make() -> a started VerityEngine, or
    raises with why. It starts (and starts again after VerityRF quits) only
    while the radio is idle: opening the RA-Board releases PTT, which would
    cut a SARA FM transmission on the air. A VerityRF that keeps quitting is
    left stopped after vara_mode.Restarts' limit, and the log says so."""

    RETRY_S = 10.0           # after a start that failed

    def __init__(self, make, clock=time.monotonic, restarts=None):
        self.make, self.clock = make, clock
        self.restarts = restarts or vara_mode.Restarts()
        self.engine = None
        self.gave_up = False
        self.starts = 0
        self._next_try = 0.0
        self.restart_wanted = False

    @property
    def running(self) -> bool:
        return self.engine is not None and self.engine.running

    def poll(self, idle: bool) -> list:
        """Call about once a second. -> log lines."""
        out = []
        e = self.engine
        if e is not None and not e.running:
            code = getattr(e, "exit_code", None)
            self.engine = None
            if self.restarts.allow():
                out.append(f"VARA FM: VerityRF quit (exit code {code}); starting it again.")
            else:
                self.gave_up = True
                out.append(f"VARA FM: VerityRF quit (exit code {code}) again -- left stopped after "
                           f"{self.restarts.limit} restarts in {self.restarts.window / 60:.0f} minutes. Winlink "
                           f"Express's VARA FM session can't connect until SARA FM is restarted.")
        if self.engine is not None and self.restart_wanted and idle:
            self.restart_wanted = False
            self.stop()
            out.append("VARA FM: VerityRF restarted for the new settings.")
        if self.engine is None and not self.gave_up and idle and self.clock() >= self._next_try:
            try:
                self.engine = self.make()
                self.starts += 1
            except Exception as ex:
                self._next_try = self.clock() + self.RETRY_S
                out.append(f"VARA FM: VerityRF could not start -- {ex}. Trying again in "
                           f"{self.RETRY_S:.0f} s.")
        return out

    def stop(self) -> str:
        e, self.engine = self.engine, None
        if e is None:
            return ""
        try:
            return e.stop() or ""
        except Exception as ex:
            return str(ex)


# ── v0.9.217: VARA Ping on a gateway ─────────────────────────────────

def ping_busy(sara_keyed: bool, verityrf_status, who: str = "BPQ32's VerityRF") -> str:
    """Why a gateway's VARA Ping must wait, or "". The ping's VerityRF opens the
    RA-Board, and opening it releases PTT -- that would cut a transmission
    already on the air -- so it starts only while both modems are idle."""
    if sara_keyed:
        return "SARA FM is transmitting"
    if verityrf_status:
        v = vara_mode.live_view(verityrf_status)
        if v["linked"]:
            return f"{who} is in a VARA FM session with {v['peer'] or '?'}"
        if v["ptt"]:
            return f"{who} is transmitting"
    return ""


def ping_args(args: list, port: int) -> list:
    """SARA FM's VerityRF options (vara_mode.sara_args) for the gateway's ping:
    its own port on this PC only, and no status port (8320 is BPQ32's)."""
    out = list(args)
    for flag, val in (("--port", str(int(port))), ("--bind", "127.0.0.1"), ("--status-port", "0")):
        if flag in out:
            out[out.index(flag) + 1] = val
        else:
            out += [flag, val]
    return out


VERITYRF_OWN_DRIVE = -5        # VerityRF's fm_drive when its file names none


def drive_warning(path: str = None, radio: int = 1):
    """v0.9.237 (DX1FLR): BPQ32's VerityRF takes its TX level only from its
    verityrf.toml. A file written before 0.9.236 has no fm_drive, so VerityRF
    sends at its own -5 dB, about 13 dB hotter than PAREDN interfaces want.
    DW1IRF heard DX1FLR-10 at S/N +1.7 dB that way, and at +26 with -18.
    -> a line for the log, or None (fine, or no file to judge)."""
    import verityrf_setup
    path = path or verityrf_setup.config_path(radio=radio)
    try:
        cfg = vara_mode._toml(open(path, encoding="utf-8").read()) or {}
    except (OSError, ValueError):
        return None
    drive = (cfg.get("modem") or {}).get("fm_drive")
    fix = (f"Close BPQ32, open Settings > Devices > Modem > Set up VARA FM and write it with the VARA drive "
           f"level ({vara_mode.DEFAULT_VARA_DRIVE} dB on PAREDN interfaces), or put  fm_drive = "
           f"{vara_mode.DEFAULT_VARA_DRIVE}  under [modem] in {path}; then start BPQ32 again. Leave the Windows "
           f"volume where SARA FM is right.")
    if drive is None:
        return (f"WARNING: BPQ32's VerityRF has no VARA drive level in its settings, so it transmits at "
                f"VerityRF's own {VERITYRF_OWN_DRIVE} dB -- too hot for PAREDN's interfaces (callers hear a "
                f"distorted signal: DX1FLR-10 gave S/N +1.7 dB that way, +26 dB at {vara_mode.DEFAULT_VARA_DRIVE}). "
                + fix)
    try:
        if int(drive) > -10:
            return (f"WARNING: BPQ32's VerityRF transmits at fm_drive {int(drive)} dB -- hotter than PAREDN's "
                    f"interfaces usually want (about {vara_mode.DEFAULT_VARA_DRIVE}). If callers report a low "
                    f"S/N from this gateway on VARA FM, lower it. " + fix)
    except (TypeError, ValueError):
        return None
    return None


def gateway_bandwidth(path: str = None) -> str:
    """BPQ32's VerityRF's bandwidth (its verityrf.toml), so the ping matches
    the gateway's channel. "wide" when it can't be read."""
    try:
        import verityrf_setup
        cfg = vara_mode._toml(open(path or verityrf_setup.config_path(), encoding="utf-8").read()) or {}
        bw = str((cfg.get("modem") or {}).get("fm_bandwidth") or "wide").lower()
        return bw if bw in ("wide", "narrow") else "wide"
    except (OSError, ValueError):
        return "wide"
