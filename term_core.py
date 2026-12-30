# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""SARA Terminal, without a window (v0.9.192).

Field (DW1IRF): "I had the chance to test our Terminal that is built-in on
our SARA FM. We need to add this also in the PI version."

The terminal was built as a Tk window, and a Pi gateway has no screen -- it
is worked from a phone. Worse, term_window.py subclasses tk.Toplevel, so
importing it at all needs tkinter, which a headless Raspberry Pi OS Lite
install does not have. The phone page could not have reached it even to ask.

So everything that is not a widget lives here: which station to connect to,
the terminal's own callsign, the settings file, and a controller that owns
an ax25_term.Session and keeps the text it has produced. term_window.py
imports these rather than keeping its own copies -- two copies of a rule
drift, as the photo-shrink ladder in the webmail did while both files
carried a comment claiming they were identical on purpose.

The AX.25 connection itself is still ax25_term.Session. This file is the
part a window used to do.
"""

from __future__ import annotations

import json
import os
import threading

import ax25_term

SETTINGS_FILE = "sara_pp_terminal.json"
DEFAULT_SSID = 7
MAX_TARGETS = 15

# What a phone poll may be handed at once. The buffer holds a whole session,
# and a phone that has been in someone's pocket for ten minutes should not be
# sent all of it at once over a slow link.
MAX_POLL_LINES = 400
# The whole buffer. A terminal left connected overnight would otherwise grow
# until the Pi noticed.
MAX_BUFFER_LINES = 2000


def default_call(station_call: str) -> str:
    base = ax25_term.split_call(station_call or "")[0] if station_call else ""
    return f"{base}-{DEFAULT_SSID}" if base else ""


def parse_target(text: str):
    """'DX1PRD-12' or 'DX1PRD-12 via DW1IRF[,DX1FLR]' -> (call, [digis]), or
    None when it is not something to connect to."""
    parts = (text or "").replace(",", " ").upper().split()
    if not parts:
        return None
    call, digis = parts[0], []
    if len(parts) > 1:
        if parts[1] not in ("VIA", "V"):
            return None
        digis = parts[2:]
        if not digis or len(digis) > 2:
            return None
    if not all(ax25_term.valid_call(c) for c in [call] + digis):
        return None
    return ax25_term.norm(call), [ax25_term.norm(d) for d in digis]


def load_settings(folder: str) -> dict:
    try:
        with open(os.path.join(folder, SETTINGS_FILE), encoding="utf-8") as fh:
            d = json.load(fh)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(folder: str, data: dict) -> None:
    # v0.9.261: merged into what is there -- the window's Mailbox settings
    # live in the same file and must survive the phone's terminal saving
    merged = load_settings(folder)
    merged.update(data)
    try:
        with open(os.path.join(folder, SETTINGS_FILE), "w", encoding="utf-8") as fh:
            json.dump(merged, fh, indent=2)
    except OSError:
        pass


class HeadlessTerminal:
    """A terminal session with its text kept in a list instead of a widget.

    The phone page polls: it asks for everything after the line it last saw,
    so two phones watching the same gateway each get the whole conversation
    rather than racing each other for it. That is why lines are numbered and
    nothing is consumed by reading.
    """

    def __init__(self, app, folder: str):
        self.app = app
        self.folder = folder
        self.session = None
        self._lock = threading.Lock()
        self._lines = []          # (seq, kind, text) -- kind: "them" | "me" | "sys"
        self._next = 1
        self._partial = ""        # text arriving without a newline yet
        st = load_settings(folder)
        # "my_call", not "mycall": that is the key term_window.py has always
        # written. Inventing a new one here would have silently ignored the
        # terminal callsign every existing station has already saved.
        self.mycall = st.get("my_call") or default_call(self._station_call())
        self.targets = [t for t in (st.get("targets") or []) if isinstance(t, str)]

    # ── state ────────────────────────────────────────────────────────
    def _station_call(self) -> str:
        try:
            return self.app.call_var.get()
        except Exception:
            return ""

    @property
    def state(self) -> str:
        return self.session.state if self.session else ax25_term.DISCONNECTED

    @property
    def connected(self) -> bool:
        return self.state == ax25_term.CONNECTED

    # ── the text ─────────────────────────────────────────────────────
    def _add(self, kind: str, text: str) -> None:
        with self._lock:
            for line in text.splitlines():
                self._lines.append((self._next, kind, line))
                self._next += 1
            if len(self._lines) > MAX_BUFFER_LINES:
                del self._lines[:len(self._lines) - MAX_BUFFER_LINES]

    def _on_text(self, s: str) -> None:
        """Text from the far station. It arrives in whatever chunks the
        frames bring, so a line split across two frames is held until its
        newline rather than shown as two lines."""
        with self._lock:
            self._partial += s
            parts = self._partial.split("\n")
            self._partial = parts.pop()
            ready = parts
        for line in ready:
            self._add("them", line)

    def _sys(self, msg: str) -> None:
        self._add("sys", msg)

    def poll(self, after: int = 0):
        """Lines numbered above `after`, oldest first, with the status."""
        with self._lock:
            lines = [l for l in self._lines if l[0] > after][-MAX_POLL_LINES:]
            last = self._lines[-1][0] if self._lines else 0
        return {
            "lines": [{"seq": s, "kind": k, "text": t} for s, k, t in lines],
            "last": last,
            "state": self.state,
            "connected": self.connected,
            "mycall": self.mycall,
            "targets": self.targets,
        }

    # ── actions ──────────────────────────────────────────────────────
    def connect(self, target: str, mycall: str | None = None) -> str | None:
        """Returns None on success, or why it cannot connect. Every refusal
        here is one a sysop can act on without reading the source."""
        if self.session and self.session.state != ax25_term.DISCONNECTED:
            return "Already connected -- disconnect first."
        if mycall:
            self.mycall = ax25_term.norm(mycall)
        my = ax25_term.norm(self.mycall or "")
        if not ax25_term.valid_call(my):
            suggest = default_call(self._station_call()) or "DW1IRF-7"
            return f"Enter a valid callsign for the terminal, e.g. {suggest}"
        station = ax25_term.norm(self._station_call())
        if station and my == station:
            # The terminal needs an SSID of its own: BPQ32 or Winlink Express
            # may be using the station's bare callsign, and two things
            # answering to one address on the air is a bad afternoon.
            return (f"Use an SSID for the terminal (e.g. {default_call(station)}): "
                    f"{station} is this station's own callsign, which BPQ32 / "
                    f"Winlink Express may be using")
        tgt = parse_target(target)
        if tgt is None:
            return ("Enter the station to connect to, e.g. DX1PRD-12  "
                    "(or DX1PRD-12 via DW1IRF)")
        if getattr(self.app, "engine", None) is None:
            return "SARA FM isn't running yet -- check Settings (sound card, PTT)"
        mux = getattr(self.app, "term", None)          # v0.9.260: the window's channels
        if isinstance(mux, ax25_term.TermMux) and \
                ax25_term.norm(tgt[0]) in mux.peers_in_use(except_session=self.session):
            return (f"{ax25_term.norm(tgt[0])} is already connected on a terminal channel -- one "
                    f"link per station")

        label = (target or "").strip().upper()
        self.targets = ([label] + [t for t in self.targets if t != label])[:MAX_TARGETS]
        self.save()
        old = self.session
        self.session = ax25_term.Session(my, self.app._term_send,
                                         on_text=self._on_text, on_status=self._sys)
        ax25_term.register(self.app, self.session, old)   # v0.9.260: beside the window's channels
        self.session.connect(tgt[0], tgt[1])
        return None

    def disconnect(self) -> None:
        if self.session:
            self.session.disconnect()

    def send(self, line: str) -> str | None:
        if not self.session or self.session.state != ax25_term.CONNECTED:
            return "Not connected -- press Connect first"
        if self.session.send_text(line):
            self._add("me", line)
            return None
        return "Could not send that line."

    def tick(self) -> None:
        """Drives retries and timeouts. Without this the session would
        connect and then sit there: T1 never fires, an unacknowledged frame
        is never resent, and a dead peer is never given up on. The Tk window
        called it every 250 ms; headless, the app's own timer does."""
        try:
            if self.session:
                self.session.tick()
        except Exception as e:
            self._sys(f"*** Terminal error: {e}")

    def save(self) -> None:
        save_settings(self.folder, {"my_call": self.mycall, "targets": self.targets})
