#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""
SARA FM PTT Controller
=======================
Confirmed working on CM108B (PID=0x013c):
  GPIO3 (0x04), Format 1, Interface 3, Usage Page 0x000c
  ON:  [0, 0, 4, 4, 0, 0, 0, 0]
  OFF: [0, 0, 0, 4, 0, 0, 0, 0]
"""

import threading
import time

PTT_VOX    = "VOX"
PTT_RTS    = "RTS"
PTT_DTR    = "DTR"
PTT_CM108  = "CM108"
PTT_HAMLIB = "HAMLIB"
# v0.9.190: Icom CI-V keying, with no rigctld to install or keep running.
#
# Field (DU2UXH, IC-7100): the radio ignores RTS and DTR on its USB port --
# the USB SEND menu item that makes an IC-7300 watch a handshake line does
# not exist on the 7100 -- so it keys by CAT command only. UZ7HO keys it that
# way (PTT port = CAT, COM8 at 19200) and works; SARA FM set RTS, the radio
# ignored it, and the ping went out as audio with the transmitter never
# keyed. Nothing in a log could show that: from the software's side the
# transmission succeeded.
#
# HAMLIB (v0.9.189) solves it through rigctld, but that means installing
# Hamlib and keeping a second program running on every such station. The
# command itself is four bytes of payload, so SARA FM sends it directly.
PTT_CIV = "CI-V"

# FE FE <radio> <controller> 1C 00 <01 transmit | 00 receive> FD
CIV_PREAMBLE = b"\xFE\xFE"
CIV_CONTROLLER = 0xE0          # the usual address for a PC
CIV_CMD_TRANSMIT = b"\x1C\x00"
CIV_END = b"\xFD"

# Default CI-V addresses, as shipped by Icom. The operator can override, and
# must where they have changed it in the radio's menu or run two radios.
CIV_ADDRESSES = {
    "IC-7100": 0x88,
    "IC-7300": 0x94,
    "IC-9700": 0xA2,
    "IC-705":  0xA4,
    "IC-7610": 0x98,
    "IC-7851": 0x8E,
}


def civ_address_from(text) -> int | None:
    """The CI-V address from what the operator chose or typed: a model name
    from the list ("IC-7100"), the label as shown ("IC-7100 (88)"), or a bare
    hex address ("88", "0x88") for a radio not listed or one whose address
    has been changed in its menu. None when it cannot be read, so a wrong
    entry is refused rather than keying some other radio on the bus."""
    if text is None:
        return None
    t = str(text).strip()
    if not t:
        return None
    for name, addr in CIV_ADDRESSES.items():
        if t.upper().startswith(name.upper()):
            return addr
    if "(" in t and ")" in t:
        t = t[t.rfind("(") + 1:t.rfind(")")].strip()
    t = t.lower().removeprefix("0x")
    try:
        v = int(t, 16)
    except ValueError:
        return None
    return v if 0 < v < 0xFF else None


def civ_labels() -> list:
    return [f"{name} ({addr:02X})" for name, addr in CIV_ADDRESSES.items()]


def civ_frame(radio_addr: int, transmit: bool) -> bytes:
    """The CI-V frame that keys or releases a radio."""
    return (CIV_PREAMBLE
            + bytes([int(radio_addr) & 0xFF, CIV_CONTROLLER])
            + CIV_CMD_TRANSMIT
            + bytes([1 if transmit else 0])
            + CIV_END)
# v0.9.81: a Raspberry Pi GPIO pin keying the radio (through a transistor or
# opto-isolator), for go-kits with no USB interface PTT. BCM pin numbers.
PTT_PIGPIO = "Pi GPIO"
PI_GPIO_DEFAULT_PIN = 17

# Confirmed GPIO pin for CM108B PID=0x013c
CM108_GPIO_PIN = 0x04


# v0.9.69: how long Windows took over the RA-Board (seconds) -- the slow
# calls recorded here, newest last, for the program to report. Field (0.9.68,
# DV1UK, two RA-Boards): "Testing PTT" took ~10 s a board, Start took 20 s and
# one PING went out 10 s late; the window showed "Not Responding" each time.
# While Windows answers an HID call the whole program waits (the HID library
# holds Python's lock), so a slow RA-Board freezes the window and the audio.
SLOW_HID_S = 0.5
slow_hid_events: list = []          # (time, what, seconds)
_hidapi_ok = False


def _note_hid(what: str, t0: float):
    dt = time.time() - t0
    if dt >= SLOW_HID_S:
        slow_hid_events.append((time.time(), what, dt))
        del slow_hid_events[:-20]
    return dt


def take_slow_hid() -> list:
    out = list(slow_hid_events)
    slow_hid_events.clear()
    return out


ptt_notes = []          # v0.9.102: lines for the app's log, drained by take_ptt_notes


def take_ptt_notes() -> list:
    out = list(ptt_notes)
    ptt_notes.clear()
    return out


def _ensure_hidapi():
    """Make sure hidapi (with DLL) is installed, not the broken 'hid' package."""
    global _hidapi_ok
    if _hidapi_ok:
        return True            # v0.9.69: checked once -- each check was a full HID scan
    try:
        import hid
        # Quick test - if enumerate works, we're good
        t0 = time.time()
        hid.enumerate()
        _note_hid("scanning USB for RA-Boards", t0)
        _hidapi_ok = True
        return True
    except Exception:
        pass
    import sys
    if getattr(sys, "frozen", False):
        # Inside the standalone .exe, hidapi is bundled and sys.executable
        # is SARA-PP.exe itself -- running "sys.executable -m pip ..." would
        # LAUNCH MORE COPIES OF THE APP, not repair anything. Report failure.
        return False
    # Try to fix: uninstall 'hid', install 'hidapi'
    try:
        import subprocess
        subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", "hid"],
                       capture_output=True)
        subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", "hidapi"],
                       capture_output=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "hidapi"],
                       capture_output=True)
        # Force reimport
        import importlib
        if 'hid' in __import__('sys').modules:
            importlib.reload(__import__('sys').modules['hid'])
        import hid
        hid.enumerate()
        return True
    except Exception:
        return False


def _find_cm108_devices():
    """
    Find all CM108 HID devices.
    Returns list of (name, path) tuples.
    """
    _ensure_hidapi()
    import hid
    found = []
    # Enumerate ALL HID devices, filter for C-Media VID=0x0d8c
    # Do NOT filter by usage_page - cm108_diag worked without that filter
    t0 = time.time()
    all_hid = hid.enumerate()
    _note_hid("scanning USB for RA-Boards", t0)
    idx = 1
    seen = set()
    for d in all_hid:
        if d.get('vendor_id') != 0x0d8c:
            continue
        path = d.get('path', b'')
        if path in seen:
            continue
        seen.add(path)
        name = f"RA-Board-{idx}"
        found.append((name, path))
        idx += 1
    return found


def cm108_usb_ids():
    """v0.9.195: [(path, vendor_id, product_id)] of every CM108 on USB --
    for telling another program (VerityRF: --cm108 VID:PID) which board."""
    _ensure_hidapi()
    import hid
    out, seen = [], set()
    for d in hid.enumerate():
        if d.get('vendor_id') != 0x0d8c:
            continue
        path = d.get('path', b'')
        if path in seen:
            continue
        seen.add(path)
        out.append((path, int(d.get('vendor_id') or 0), int(d.get('product_id') or 0)))
    return out


def follow_renumbered(path, known, present):
    """v0.9.193: where a board is on USB now, or None if that can't be told.

    Field (DW1IRF, Windows, 0.9.188): the RA-Board dropped off USB and came
    back under a new name -- the sound card went from "7- USB Audio Device"
    to "3- USB Audio Device" -- and every PTT release for the next seven
    minutes failed with "not present on USB" while the radio stayed keyed.
    The board WAS present; only its path had changed, and the reopen looked
    for the old one.

    A board is followed to a new path only when nothing else can explain the
    change: exactly one known path vanished (ours) and exactly one new path
    appeared. Anything less clear-cut -- both boards of a two-board gateway
    renumbered at once -- returns None, because guessing could key, or cut
    off, the radio VARA FM is using on the other board."""
    present = list(present)
    if path in present:
        return path
    known = set(known)
    gone = known - set(present)
    new = [p for p in present if p not in known]
    if path in gone and len(gone) == 1 and len(new) == 1:
        return new[0]
    return None


def release_line(method: str, **kwargs) -> tuple:
    """v0.9.194: send a PTT release on a line SARA FM does not hold -- after
    ANOTHER program that keyed this radio has exited (VerityRF, in VARA
    mode). On Windows that program is usually terminated rather than asked
    to stop, so it cannot release the line itself, and a CM108 latches it.

    Never keys anything on the way: a CM108 is opened and closed (opening
    sends a release, see CM108PTT.open); RTS/DTR use the borrowed-port path
    of PTTController._write_off, with both lines set low BEFORE the port
    opens; a Pi GPIO pin opens LOW. VOX and HAMLIB have no line of ours.
    -> (released: bool, what was done or why not)"""
    if method in (PTT_VOX, PTT_HAMLIB):
        return False, f"nothing to release for {method}"
    if method == PTT_CM108:
        c = CM108PTT(path=kwargs.get("ra_board_path"), gpio_pin=kwargs.get("gpio_pin", CM108_GPIO_PIN))
        try:
            c.open()
        except Exception as e:
            return False, f"RA-Board could not be opened to release it: {e}"
        finally:
            try:
                c.close()
            except Exception:
                pass
        return True, "RA-Board PTT released"
    ctl = PTTController(method=method, **kwargs)
    if method == PTT_PIGPIO:
        try:
            ctl.open()
            ctl.close()
            return True, "Pi GPIO PTT released"
        except Exception as e:
            return False, f"Pi GPIO could not be opened to release it: {e}"
    # RTS / DTR / CI-V: the port is not ours; borrow it just to let go
    ctl._keyed = True
    ctl.release_failed = True
    if ctl.ensure_released():
        return True, f"{method} PTT released on {ctl.port}"
    return False, f"{method} on {ctl.port}: the port could not be opened to release it"


def enumerate_ra_boards():
    """Return list of (name, path, chip) for GUI display."""
    try:
        devices = _find_cm108_devices()
        return [(name, path, 'CM108') for name, path in devices]
    except Exception:
        return []


class CM108PTT:
    """
    Direct CM108 HID PTT.
    Uses exact method confirmed by ptt_test3: GPIO3 (0x04), format 1.
    """

    # v0.9.102: how many bytes of the report to send. Field (first Raspberry
    # Pi, DW1IRF): every key-up failed with "HID write returned -1" while the
    # interface opened and answered. hidapi built with the LIBUSB backend --
    # which is what "pip install hidapi" gives on Linux -- sends the report as
    # a control transfer of exactly the length given, and a CM108 stalls on
    # anything but its own 4-byte report (plus the report number). The hidraw
    # backend and Windows simply ignore the extra bytes, which is why eight
    # worked everywhere until now. Tried in this order, and the length that
    # the interface accepts is remembered.
    REPORT_LENGTHS = (8, 5, 4)

    def __init__(self, path=None, gpio_pin=CM108_GPIO_PIN):
        self._path     = path
        self._gpio_pin = gpio_pin
        self._dev      = None
        self._keyed    = False
        self._report_len = None      # learned on the first successful write

    def open(self):
        import hid

        devices = _find_cm108_devices()
        if not devices:
            raise RuntimeError(
                "No CM108/RA-Board found.\n"
                "Check USB and run: pip install hidapi")

        # If a specific path was given, use it; otherwise use first found
        target_path = self._path
        if not target_path:
            target_path = devices[0][1]

        # Try to open — exactly as cm108_diag did
        t0 = time.time()
        self._dev = hid.device()
        self._dev.open_path(target_path)
        self._dev.set_nonblocking(1)
        _note_hid("opening the RA-Board", t0)
        self._opened_path = target_path     # v0.8.9: reopen THIS board only
        self._known = {p for _, p in devices}   # v0.9.193: see follow_renumbered

        # Send PTT OFF immediately to verify device is responsive -- and, on
        # the way, learn the report length this interface accepts (v0.9.102).
        self._send_inner(False)
        return True

    def close(self):
        """Release and let go of the handle. v0.9.193: this used to write a
        fixed 8-byte report -- which the libusb-backed interfaces on the
        Raspberry Pis refuse (see REPORT_LENGTHS) -- and closed the handle in
        the same try, so a refused write left it open too. It now sends the
        length the interface accepted, and the handle is always closed. The
        object keeps its path, so a release that failed before this can
        still be retried later by reopening (PTTController.close)."""
        dev, self._dev = self._dev, None
        if dev is None:
            return
        pin = self._gpio_pin
        off = [0x00, 0x00, 0x00, pin, 0x00, 0x00, 0x00, 0x00]
        for n in ((self._report_len,) if self._report_len else self.REPORT_LENGTHS):
            try:
                r = dev.write(off[:n])
            except Exception:
                continue
            if r is None or r >= 0:
                self._keyed = False
                break
        try:
            dev.close()
        except Exception:
            pass

    # v0.8.9 -- field: the radio stayed keyed until SARA-PP was restarted.
    # A failed HID write (USB hiccup -- e.g. RF getting into the cabling)
    # raised out of ptt_off(), and keyed-state flags had already been
    # flipped, so later release attempts did nothing. Writes now check the
    # result, retry, and on a stale handle REOPEN the same board by its USB
    # path (never "the first board found": a station with two RA-Boards
    # must never key the other radio). ptt_off always sends OFF.
    WRITE_ATTEMPTS = 3

    def _reopen(self):
        import hid
        path = getattr(self, "_opened_path", None) or self._path
        if not path:
            raise RuntimeError("CM108 device path unknown -- can't reopen safely")
        present = [p for _, p in _find_cm108_devices()]
        known = getattr(self, "_known", None) or {path}
        target = follow_renumbered(path, known, present)
        if target is None:
            if not present:
                raise RuntimeError("RA-Board/CM108 not present on USB (unplugged or resetting)")
            raise RuntimeError(
                "RA-Board/CM108 not found at its USB address, and the boards now present "
                "can't be told apart safely -- unplug the other board(s) or restart SARA FM")
        dev = hid.device()
        dev.open_path(target)
        dev.set_nonblocking(1)
        self._dev = dev
        if target != path:
            self._opened_path = target
            self._known = set(present)
            ptt_notes.append("The RA-Board came back on USB under a new name (Windows or "
                             "Linux renumbered it); PTT follows it there.")
            del ptt_notes[:-5]

    def _send(self, on: bool):
        t0 = time.time()
        try:
            return self._send_inner(on)
        finally:
            _note_hid(f"PTT {'ON' if on else 'OFF'} on the RA-Board", t0)

    def _send_inner(self, on: bool):
        pin = self._gpio_pin
        report = [0x00, 0x00, pin if on else 0x00, pin, 0x00, 0x00, 0x00, 0x00]
        last = None
        for attempt in range(self.WRITE_ATTEMPTS):
            try:
                if self._dev is None:
                    self._reopen()
                lengths = (self._report_len,) if self._report_len else self.REPORT_LENGTHS
                for n in lengths:                       # v0.9.102
                    try:
                        r = self._dev.write(report[:n])
                    except Exception as e:
                        last = e
                        continue
                    if r is None or r >= 0:
                        if self._report_len is None:
                            self._report_len = n
                            if n != self.REPORT_LENGTHS[0]:
                                ptt_notes.append(
                                    f"This CM108 interface takes a {n}-byte PTT report, not the "
                                    f"usual {self.REPORT_LENGTHS[0]} (hidapi's libusb back end). "
                                    f"Using {n} bytes from now on.")
                                del ptt_notes[:-5]
                        return
                    last = OSError(f"HID write of {n} bytes returned {r}")
            except Exception as e:
                last = e
            try:
                if self._dev is not None:
                    self._dev.close()
            except Exception:
                pass
            self._dev = None
            time.sleep(0.05 * (attempt + 1))
        raise RuntimeError(f"CM108 PTT {'ON' if on else 'OFF'} failed after "
                           f"{self.WRITE_ATTEMPTS} tries: {last}")

    def ptt_on(self):
        self._send(True)           # always: after a USB reset the real state is unknown
        self._keyed = True

    def ptt_off(self):
        self._send(False)          # always: releasing is safe, and state may be stale
        self._keyed = False

    @property
    def is_keyed(self):
        return self._keyed


def open_pi_gpio(pin: int):
    """v0.9.81: a Raspberry Pi output pin, LOW (unkeyed) to start. Uses
    gpiozero, which ships with Raspberry Pi OS (sudo apt install
    python3-gpiozero elsewhere). Returns an object with on() / off() / close()."""
    try:
        from gpiozero import OutputDevice
    except ImportError:
        raise RuntimeError("Pi GPIO PTT needs gpiozero: sudo apt install python3-gpiozero")
    try:
        return OutputDevice(int(pin), active_high=True, initial_value=False)
    except Exception as e:
        raise RuntimeError(f"Cannot use GPIO {pin} for PTT: {e} "
                           f"(is this a Raspberry Pi, and is the user in the 'gpio' group?)")


class PTTController:
    """Universal PTT controller — VOX, RTS, DTR, CM108, CI-V, HAMLIB."""

    def __init__(self, method=PTT_VOX, port=None, baudrate=9600,
                 ra_board_path=None, gpio_pin=CM108_GPIO_PIN,
                 hamlib_host="127.0.0.1", hamlib_port=4532,
                 civ_address=0x88,
                 tx_delay_ms=0, tail_ms=0, pi_gpio_pin=PI_GPIO_DEFAULT_PIN,
                 radio_lock="", log=None):
        self.method       = method
        self.port         = port
        self.baudrate     = baudrate
        self.ra_path      = ra_board_path
        self.gpio_pin     = gpio_pin
        self.hamlib_host  = hamlib_host
        self.hamlib_port  = hamlib_port
        self.civ_address  = civ_address
        self.tx_delay_ms  = tx_delay_ms
        self.tail_ms      = tail_ms
        self._lock        = threading.Lock()
        self.release_failed = False      # v0.8.9: last PTT release didn't go through
        self._keyed       = False
        self._serial      = None
        self._hamlib      = None
        self._cm108       = None
        self.pi_gpio_pin  = pi_gpio_pin
        self._gpio        = None
        # v0.9.216: a radio shared with BPQ32's VerityRF (PAREDN gateway)
        from radio_lock import RadioLock
        self.radio = RadioLock(radio_lock, log=log)

    def open(self):
        if self.method == PTT_VOX:
            return True

        if self.method in (PTT_RTS, PTT_DTR, PTT_CIV):
            try:
                import serial
                self._serial = serial.Serial(
                    port=self.port, baudrate=self.baudrate, timeout=1)
                # CI-V keys by command, so the handshake lines are left alone
                # rather than driven: on some interfaces RTS or DTR is wired
                # to something, and dropping them here would be a side effect
                # the operator never asked for.
                if self.method in (PTT_RTS, PTT_DTR):
                    self._serial.rts = False
                    self._serial.dtr = False
                return True
            except ImportError:
                raise RuntimeError("Run: pip install pyserial")
            except Exception as e:
                raise RuntimeError(f"Cannot open {self.port}: {e}")

        if self.method == PTT_CM108:
            self._cm108 = CM108PTT(path=self.ra_path,
                                   gpio_pin=self.gpio_pin)
            self._cm108.open()
            return True

        if self.method == PTT_PIGPIO:
            self._gpio = open_pi_gpio(self.pi_gpio_pin)
            return True

        if self.method == PTT_HAMLIB:
            # v0.9.191, field (DU2UXH): selecting HAMLIB without rigctld
            # running stopped the station with "PTT (HAMLIB): timed out",
            # which says what happened and nothing about what to do. HAMLIB
            # talks to a SEPARATE program; if it is not there, nothing here
            # can key anything. Say so, and point at the option that needs
            # no second program, since an Icom is the common case.
            import socket
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(2.0)
            try:
                s.connect((self.hamlib_host, self.hamlib_port))
            except (OSError, socket.timeout) as e:
                try: s.close()
                except Exception: pass
                raise RuntimeError(
                    f"No rigctld at {self.hamlib_host}:{self.hamlib_port} ({e}). "
                    f"HAMLIB keys the radio through rigctld, a separate program "
                    f"from the Hamlib package, which has to be installed and "
                    f"running first. For an Icom you do not need it: choose "
                    f"PTT = {PTT_CIV} instead, set the radio's CAT port as the "
                    f"serial port, pick the radio, and SARA FM keys it itself."
                ) from e
            self._hamlib = s
            return True

        return False

    def close(self):
        """v0.9.193, field (DW3IRF, DW1IRF): "the TX is red and would stay red
        even if I Stopped the app". Stop closed the controller after its
        release had failed, and the only retry -- the app's PTT watchdog --
        watched the running modem's controller, which no longer existed. A
        CM108 latches its PTT line, so nothing else would ever clear it.

        Now, if the release fails here, release_failed STAYS set and the
        controller can still be retried with ensure_released():
        - a CM108 keeps its board (the handle is closed; a retry reopens it
          by path, following a renumbered board -- see follow_renumbered);
        - a serial port is closed all the same, since a Windows COM port is
          exclusive and holding it would stop the restarted modem from
          opening it; a retry reopens it just long enough to release;
        - a Pi GPIO pin is closed, which hands it back as an input -- that
          lets the line go by itself."""
        try: self.ptt_off()
        except Exception: pass
        stuck = self.release_failed
        if self._serial:
            try: self._serial.close()
            except Exception: pass
            self._serial = None
        if self._cm108:
            try: self._cm108.close()      # the handle only; it can reopen by path
            except Exception: pass
            if not stuck:
                self._cm108 = None
        if self._hamlib:
            try: self._hamlib.close()
            except Exception: pass
            self._hamlib = None
        if self._gpio:
            try: self._gpio.close()
            except Exception: pass
            self._gpio = None
            if self.method == PTT_PIGPIO:
                self.release_failed = False
                self._keyed = False

    def device_id(self):
        """v0.9.193: which PTT line this drives -- two controllers with the
        same id key the same radio. None for VOX and HAMLIB."""
        if self.method == PTT_CM108:
            c = self._cm108
            path = getattr(c, "_opened_path", None) or self.ra_path
            return ("CM108", path, self.gpio_pin) if path else None
        if self.method in (PTT_RTS, PTT_DTR, PTT_CIV):
            return ("serial", self.method, self.port)
        if self.method == PTT_PIGPIO:
            return ("gpio", self.pi_gpio_pin)
        return None

    def ptt_on(self):
        with self._lock:
            if self._keyed and not self.release_failed:
                return
            if not self.release_failed:
                self.radio.hold()     # v0.9.216: wait while the other modem transmits
            self._keyed = True
            if self.method == PTT_VOX:
                return
            if self.method == PTT_RTS and self._serial:
                self._serial.rts = True
            elif self.method == PTT_DTR and self._serial:
                self._serial.dtr = True
            elif self.method == PTT_CIV and self._serial:
                self._serial.write(civ_frame(self.civ_address, True))
                self._serial.flush()
            elif self.method == PTT_CM108 and self._cm108:
                self._cm108.ptt_on()
            elif self.method == PTT_PIGPIO and self._gpio:
                self._gpio.on()
            elif self.method == PTT_HAMLIB and self._hamlib:
                try: self._hamlib.sendall(b"T 1\n")
                except Exception: pass

    def _write_off(self):
        """Send the release on the hardware. Raises if it doesn't go out."""
        m = self.method
        if m in (PTT_RTS, PTT_DTR, PTT_CIV):
            if self._serial is not None:
                s, borrowed = self._serial, False
            elif self.release_failed and self.port:
                # v0.9.193: closed after a failed release (see close()) --
                # reopen just to let go, without asserting the lines first.
                import serial
                s = serial.Serial()
                s.port, s.baudrate, s.timeout = self.port, self.baudrate, 1
                if m in (PTT_RTS, PTT_DTR):
                    s.rts = False
                    s.dtr = False
                s.open()
                borrowed = True
            else:
                return
            try:
                if m == PTT_RTS:
                    s.rts = False
                elif m == PTT_DTR:
                    s.dtr = False
                else:
                    # A release that does not arrive leaves the radio
                    # transmitting into a dead channel, so flush and let any
                    # failure reach the caller, which marks release_failed.
                    s.write(civ_frame(self.civ_address, False))
                    s.flush()
            finally:
                if borrowed:
                    try: s.close()
                    except Exception: pass
        elif m == PTT_CM108 and self._cm108:
            self._cm108.ptt_off()
        elif m == PTT_PIGPIO and self._gpio:
            self._gpio.off()
        elif m == PTT_HAMLIB and self._hamlib:
            try: self._hamlib.sendall(b"T 0\n")
            except Exception: pass

    def ptt_off(self):
        """Release PTT. If the release fails, the state stays 'keyed' and
        release_failed is set, so the next ptt_off() / ensure_released()
        really tries again (v0.8.9: previously the state was cleared BEFORE
        the hardware write, so one failed write left the radio keyed with
        every later release skipped)."""
        with self._lock:
            if not self._keyed and not self.release_failed:
                return
            try:
                self._write_off()
            except Exception:
                self.release_failed = True
                raise
            self._keyed = False
            self.release_failed = False
            self.radio.release()

    def force_release(self) -> bool:
        """v0.9.193: send a release even though this controller believes it
        is not keyed -- for a stuck PTT line left behind by ANOTHER
        controller (a stopped modem, a PTT test) on the same radio, which
        this one now holds. Never while this one is transmitting. True if
        the release went out."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self._keyed or self.method == PTT_VOX:
                return False
            try:
                self._write_off()
            except Exception:
                return False
            return True
        finally:
            self._lock.release()

    def ensure_released(self) -> bool:
        """Watchdog hook: if a previous release failed, try again. Returns
        True if PTT is (now) released."""
        if not self.release_failed:
            return True
        try:
            self.ptt_off()
        except Exception:
            return False
        return True

    @property
    def is_keyed(self):
        return self._keyed

    @staticmethod
    def list_serial_ports():
        try:
            import serial.tools.list_ports
            return [p.device for p in serial.tools.list_ports.comports()]
        except ImportError:
            return []

    @staticmethod
    def list_ra_boards():
        return [name for name, path, chip in enumerate_ra_boards()]
