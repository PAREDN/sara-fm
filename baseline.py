#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""
baseline.py -- what a station settled on after a tune, written down.

WHY (v0.9.187). A gateway's audio is only ever as good as the last time
somebody AT that gateway ran Auto-Tune. A user tuning to it tunes their own
station and leaves the gateway untouched, which is the right way round -- the
gateway is the fixed reference. But nothing recorded what the reference was
set to. So if a gateway's own levels drift, from a connector going
high-resistance, a nudged trimmer, a replaced radio, every user who tunes
against it dutifully matches a reference that is wrong, and the whole network
stays self-consistent while being off. Nothing in any log says so.

A record fixes that, and it needs no new transmissions: the numbers already
pass through the end of every tune. Writing them down turns a single reading
into a history, and a history is what makes drift visible.

What this is NOT: a controller. Nothing here changes a setting. A station
that quietly re-tuned itself and did not say so would be far harder to trust
than one that did not change at all -- and on a mountaintop site nobody can
reach, an automatic change that goes wrong is a station off the air.

Pure: no GUI, no audio, no clock of its own, no file IO except the one
append_record helper. Testable on its own, like tuning.py.
"""

from __future__ import annotations

# Keys in the order they are written. Fixed, because the file is read by eye
# down an RF terminal as often as by a program, and a stable order means a
# sysop can compare two records by looking at them.
FIELDS = (
    "when",                 # ISO 8601, with offset
    "callsign",
    "version",
    "gateway",              # yes/no -- is this station a gateway
    "peer",                 # who it was tuned against
    "status",               # ok | no_reply | stopped
    "rx_level_dbfs",        # the level arriving frames landed at
    "rx_gain_db",           # the gain it took to get there
    "rx_in_target",         # yes/no, against tuning.TARGET_LEVEL_DBFS
    "tx_pct",               # TX level chosen
    "data_carrier_db",      # measured AT THE PEER, the figure speed follows
    "data_flat",            # yes/no -- TX level made no difference
    "their_snr_db",         # what the peer reported hearing
    "their_raw_dbfs",       # the peer's input level before its own RX gain
    "my_input_clipping",    # yes/no
)

RECORD_SEPARATOR = "---"

# How much change is worth mentioning. Below these, a difference is
# measurement noise or an ordinary day-to-day wobble, and crying about it
# would train people to ignore the file.
NOTABLE_RX_GAIN_DB = 6.0        # same peer suddenly needs much more/less gain
NOTABLE_TX_PCT = 10.0           # TX level moved a lot
NOTABLE_CARRIER_DROP_DB = 4.0   # the figure speed follows got worse
NOTABLE_SNR_DROP_DB = 6.0       # the peer hears us worse than it did


def _fmt(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        # Whole numbers throughout: these are dB and percent, and a reading
        # to two decimal places implies a precision the measurement does not
        # have. It also makes two records hard to compare by eye.
        return f"{value:+.0f}" if value < 0 or value > 0 else "0"
    return str(value)


def make_record(**kw) -> dict:
    """A record with every field present, so the file's shape never varies.
    Unknown values are written empty rather than left out: 'we did not
    measure this' and 'this key did not exist in that version' look the same
    to a reader otherwise."""
    rec = {}
    for f in FIELDS:
        rec[f] = _fmt(kw.get(f))
    # dB values read better with an explicit sign, percent without one.
    for f in ("rx_level_dbfs", "their_raw_dbfs"):
        v = kw.get(f)
        if isinstance(v, (int, float)):
            rec[f] = f"{v:.0f}"
    for f in ("tx_pct",):
        v = kw.get(f)
        if isinstance(v, (int, float)):
            rec[f] = f"{v:.0f}"
    for f in ("rx_gain_db", "data_carrier_db", "their_snr_db"):
        v = kw.get(f)
        if isinstance(v, (int, float)):
            rec[f] = f"{v:+.0f}"
    return rec


def format_record(rec: dict) -> list[str]:
    return [f"{f}={rec.get(f, '')}" for f in FIELDS]


def format_file(records: list[dict], header: bool = True) -> list[str]:
    out = []
    if header:
        out += [
            "# PAREDN station baseline -- written by SARA FM after a tune.",
            "# Newest record LAST. Nothing here changes any setting; it is a",
            "# record of what this station settled on, so that drift shows up.",
        ]
    for i, rec in enumerate(records):
        if i or header:
            out.append(RECORD_SEPARATOR)
        out += format_record(rec)
    return out


def parse_file(text: str) -> list[dict]:
    """Records out of the file, oldest first. Unknown keys are kept, so a
    file written by a newer version is not silently truncated by an older
    one -- and a key this version does not know is better preserved than
    dropped."""
    records, cur = [], {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == RECORD_SEPARATOR:
            if cur:
                records.append(cur)
            cur = {}
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            cur[k.strip()] = v.strip()
    if cur:
        records.append(cur)
    return records


def _num(rec: dict, key: str):
    v = (rec or {}).get(key, "")
    if v in ("", None):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def last_for_peer(records: list[dict], peer: str) -> dict | None:
    """The newest earlier record against the same peer. Comparing against a
    DIFFERENT peer would be meaningless: the gain a station needs depends on
    the path, so DW1IRF needing +12 dB and 4I1JKA needing +34 dB is two
    different distances, not drift."""
    want = (peer or "").upper()
    for rec in reversed(records):
        if (rec.get("peer") or "").upper() == want and rec.get("status") == "ok":
            return rec
    return None


def drift_notes(current: dict, previous: dict | None) -> list[str]:
    """Plain lines about what changed against the same peer, or [] when
    nothing did. Deliberately quiet: a file that comments on every 1 dB
    wobble teaches people to stop reading it."""
    if not previous:
        return []
    out = []
    peer = current.get("peer") or "that station"

    cur_g, old_g = _num(current, "rx_gain_db"), _num(previous, "rx_gain_db")
    if cur_g is not None and old_g is not None:
        d = cur_g - old_g
        if abs(d) >= NOTABLE_RX_GAIN_DB:
            if d > 0:
                out.append(f"RX gain for {peer} has risen {d:+.0f} dB "
                           f"({old_g:+.0f} -> {cur_g:+.0f}). The same path needs more gain than it "
                           f"did: check the audio lead and both plugs, and the radio's volume, "
                           f"before accepting it.")
            else:
                out.append(f"RX gain for {peer} has fallen {d:+.0f} dB "
                           f"({old_g:+.0f} -> {cur_g:+.0f}). Something in the path got louder -- "
                           f"worth knowing what, in case it was not deliberate.")

    cur_t, old_t = _num(current, "tx_pct"), _num(previous, "tx_pct")
    if cur_t is not None and old_t is not None and abs(cur_t - old_t) >= NOTABLE_TX_PCT:
        out.append(f"TX level moved {old_t:.0f}% -> {cur_t:.0f}% for {peer}.")

    cur_c, old_c = _num(current, "data_carrier_db"), _num(previous, "data_carrier_db")
    if cur_c is not None and old_c is not None and (old_c - cur_c) >= NOTABLE_CARRIER_DROP_DB:
        out.append(f"Data carriers at {peer} are {old_c - cur_c:.0f} dB worse than last time "
                   f"({old_c:+.0f} -> {cur_c:+.0f} dB), so this path will run slower. "
                   f"That figure is measured at {peer}, so their receive side counts as much "
                   f"as our transmit side.")

    cur_s, old_s = _num(current, "their_snr_db"), _num(previous, "their_snr_db")
    if cur_s is not None and old_s is not None and (old_s - cur_s) >= NOTABLE_SNR_DROP_DB:
        out.append(f"{peer} hears us {old_s - cur_s:.0f} dB worse than last time "
                   f"({old_s:+.0f} -> {cur_s:+.0f} dB). No level setting changes S/N -- "
                   f"that is antenna, feeder, or interference.")

    return out


def summary_line(rec: dict) -> str:
    """One line for the log, so a tune's record is visible without opening
    the file."""
    bits = []
    if rec.get("rx_level_dbfs"):
        bits.append(f"RX {rec['rx_level_dbfs']} dBFS at gain {rec.get('rx_gain_db') or '?'} dB")
    if rec.get("tx_pct"):
        bits.append(f"TX {rec['tx_pct']}%")
    if rec.get("data_carrier_db"):
        bits.append(f"data carriers {rec['data_carrier_db']} dB")
    where = f" against {rec.get('peer')}" if rec.get("peer") else ""
    if not bits:
        return f"Baseline recorded{where} (status {rec.get('status') or 'unknown'})."
    return f"Baseline recorded{where}: " + ", ".join(bits) + "."


def trim(records: list[dict], max_records: int) -> list[dict]:
    if max_records <= 0 or len(records) <= max_records:
        return records
    return records[-max_records:]


def append_record(path, rec: dict, max_records: int = 60) -> list[str]:
    """Add one record to the file, keeping the newest max_records. Returns
    the drift notes, so the caller can log them.

    Failure here must never interrupt a tune: a station that would not
    finish tuning because a log file was read-only would be a bad trade.
    """
    import os
    records = []
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                records = parse_file(fh.read())
    except OSError:
        records = []

    notes = drift_notes(rec, last_for_peer(records, rec.get("peer", "")))
    records = trim(records + [rec], max_records)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(format_file(records)) + "\n")
    except OSError:
        pass
    return notes
