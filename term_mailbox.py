# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""SARA Terminal's own Mailbox (v0.9.261), like UZ7HO EasyTerm's MBX.

Field (DW1IRF): "Mheard and it's own Mailbox."

Other stations connect to the mailbox callsign (e.g. DW1IRF-1) over SARA FM
and leave messages for the operator, or read the ones the operator left for
them. The operator reads, answers and deletes them in the terminal's Mailbox
window. A small store-and-forward box for one person -- not a BBS: nothing is
forwarded anywhere.

Visitor commands: L list, R n read, S send a message, K n delete one of
yours, H help, B bye. Messages are kept in sara_pp_mailbox.json in SARA FM's
folder. No tkinter here, so the Pi's phone page can use it later.

v0.9.262 (DW1IRF): "let's add Bulletins and PTS so in case a Volunteer needs
to setup a user station as a Last Mile Gateway, others can use it to leave
messages as Bulletins, PTS or personal messages." Message types as on a BBS:
P personal (to any station -- held until it connects and reads it), B
bulletin (everyone can read), T PTS traffic (seen by the sender and the
operator, who passes it on). BPQ-style commands: SP / SB / ST to send,
L / LM / LB / LT to list.
"""
from __future__ import annotations

import json
import os
import threading
import time

import ax25_term

STORE_FILE = "sara_pp_mailbox.json"
MAX_MESSAGES = 200
MAX_TEXT = 4000           # characters a message may hold
MAX_SUBJECT = 60
TYPES = {"P": "Personal", "B": "Bulletin", "T": "PTS"}
PTS_TO = "PTSCENTRAL"     # where PAREDN's PTS traffic is addressed
IDLE_S = 600              # a visitor who says nothing for 10 minutes is let go


class Mailbox:
    """The messages, kept on disk."""

    def __init__(self, folder: str, owner: str = ""):
        self.path = os.path.join(folder, STORE_FILE)
        self.owner = ax25_term.norm(owner)
        self._lock = threading.Lock()
        self.msgs = []
        self.next_id = 1
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
            self.msgs = [m for m in d.get("msgs", []) if isinstance(m, dict)]
            self.next_id = int(d.get("next_id", 1))
        except (OSError, ValueError, TypeError):
            pass

    def save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"next_id": self.next_id, "msgs": self.msgs}, fh, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def add(self, frm: str, to: str, subject: str, text: str, mtype: str = "P") -> dict:
        with self._lock:
            m = {"id": self.next_id, "type": mtype if mtype in TYPES else "P",
                 "from": ax25_term.norm(frm), "to": (to or "").strip().upper()[:20],
                 "subject": (subject or "(no subject)")[:MAX_SUBJECT], "text": text[:MAX_TEXT],
                 "time": time.strftime("%Y-%m-%d %H:%M", time.gmtime()), "read": False}
            self.next_id += 1
            self.msgs.append(m)
            del self.msgs[:-MAX_MESSAGES]
            self.save()
            return m

    def delete(self, mid: int) -> bool:
        with self._lock:
            n = len(self.msgs)
            self.msgs = [m for m in self.msgs if m["id"] != mid]
            if len(self.msgs) != n:
                self.save()
                return True
            return False

    def mark_read(self, mid: int):
        with self._lock:
            for m in self.msgs:
                if m["id"] == mid and not m["read"]:
                    m["read"] = True
                    self.save()

    def get(self, mid: int):
        return next((m for m in self.msgs if m["id"] == mid), None)

    @staticmethod
    def mtype(m) -> str:
        return m.get("type") or "P"

    @staticmethod
    def _base(call: str) -> str:
        try:
            return ax25_term.split_call(call)[0]
        except ValueError:
            return call

    def for_visitor(self, call: str):
        """What a visitor may see: bulletins; personal messages to them or
        from them; PTS traffic they sent (it may hold someone's address)."""
        c = ax25_term.norm(call)
        base = self._base(c)
        out = []
        for m in self.msgs:
            t = self.mtype(m)
            if t == "B":
                out.append(m)
            elif m["from"] == c or (t == "P" and (m["to"] == c or self._base(m["to"]) == base)):
                out.append(m)
        return out

    def is_new_for(self, m, call: str) -> bool:
        return not m["read"] and self.mtype(m) == "P" and \
            (m["to"] == call or self._base(m["to"]) == self._base(call))

    def unread_for_owner(self) -> int:
        """New messages the operator hasn't opened: everything left by
        visitors (personal, bulletins and PTS alike -- he is the gateway)."""
        return sum(1 for m in self.msgs if not m["read"] and m["from"] != self.owner)

    def folder(self, name: str):
        """EasyTerm's folders: All, Mine, Personal, Bulletins, PTS."""
        if name == "Mine":
            return [m for m in self.msgs if self.mtype(m) == "P" and self.owner and
                    (m["to"] == self.owner or self._base(m["to"]) == self._base(self.owner))]
        key = {"Personal": "P", "Bulletins": "B", "PTS": "T"}.get(name)
        return [m for m in self.msgs if key is None or self.mtype(m) == key]


class _Visit:
    """One visitor's connection: reads their lines, answers."""

    def __init__(self, server, session):
        self.server, self.s = server, session
        self.mode = "cmd"         # cmd | subject | text
        self.subject = ""
        self.mtype, self.to = "P", ""
        self.lines = []
        self.partial = ""
        self.last = time.monotonic()

    @property
    def mb(self) -> Mailbox:
        return self.server.mailbox

    def say(self, text: str):
        self.s.send_text(text)

    def prompt(self):
        self.say(f"{self.server.call} MBX>")

    def welcome(self):
        n = len([m for m in self.mb.for_visitor(self.s.peer) if self.mb.is_new_for(m, self.s.peer)])
        owner = self.mb.owner or self.server.call
        nb = len([m for m in self.mb.msgs if Mailbox.mtype(m) == "B"])
        self.say(f"[SARA-MBX-1.1]\r{owner}'s mailbox (SARA FM). Welcome {self.s.peer}!\r"
                 + (f"You have {n} new message(s) here.\r" if n else "")
                 + (f"{nb} bulletin(s) -- LB to list.\r" if nb else "")
                 + "Commands: L list, R n read, SP personal, SB bulletin, ST PTS, K n delete, H help, B bye")
        self.prompt()

    def on_text(self, text: str):
        self.last = time.monotonic()
        self.partial += text
        while "\n" in self.partial:
            line, self.partial = self.partial.split("\n", 1)
            self.line(line.rstrip())

    def line(self, line: str):
        if self.mode == "subject":
            self.subject = line.strip() or "(no subject)"
            self.mode, self.lines = "text", []
            self.say("Enter your message. End with /EX on a line by itself (/ABORT to cancel):")
            return
        if self.mode == "text":
            if line.strip().upper() == "/EX":
                m = self.mb.add(self.s.peer, self.to, self.subject, "\n".join(self.lines), self.mtype)
                self.mode = "cmd"
                what = {"B": "Bulletin", "T": "PTS message"}.get(self.mtype, "Message")
                self.say(f"{what} {m['id']} to {m['to']} saved. Thank you!")
                self.server.notify(m)
                self.prompt()
            elif line.strip().upper() == "/ABORT":
                self.mode = "cmd"
                self.say("Message cancelled.")
                self.prompt()
            else:
                if sum(len(x) + 1 for x in self.lines) + len(line) > MAX_TEXT:
                    self.say(f"(the message is full -- {MAX_TEXT} characters; send /EX)")
                else:
                    self.lines.append(line)
            return
        words = line.strip().split()
        if not words:
            self.prompt()
            return
        cmd, args = words[0].upper(), words[1:]
        if cmd in ("B", "BYE", "Q", "QUIT"):
            self.say("73! Bye.")
            self.s.disconnect()
            return
        owner = self.mb.owner or self.server.call
        if cmd in ("H", "HELP", "?"):
            self.say("L        list messages for you and bulletins\rLM       your personal messages\r"
                     "LB       bulletins\rLT       PTS traffic you sent\rR n      read message n\r"
                     f"SP call  personal message (SP alone: to {owner})\r"
                     "SB [to]  bulletin for everyone (to ALL if not given)\r"
                     f"ST [to]  PTS traffic (to {PTS_TO} if not given) -- {owner} passes it on\r"
                     "K n      delete message n (one you sent, or one to you)\rB        bye")
        elif cmd in ("L", "LIST", "LM", "LB", "LT", "LL"):
            seen = self.mb.for_visitor(self.s.peer)
            if cmd == "LM":
                seen = [m for m in seen if Mailbox.mtype(m) == "P"]
            elif cmd == "LB":
                seen = [m for m in seen if Mailbox.mtype(m) == "B"]
            elif cmd == "LT":
                seen = [m for m in seen if Mailbox.mtype(m) == "T"]
            seen = seen[-20:]
            if not seen:
                self.say("Nothing to list.")
            else:
                self.say("Msg#  T  Date (UTC)        From      To        Subject\r" + "\r".join(
                    f"{m['id']:>4}{'N' if self.mb.is_new_for(m, self.s.peer) else ' '} {Mailbox.mtype(m)}  "
                    f"{m['time']}  {m['from']:<9} {m['to']:<9} {m['subject']}" for m in reversed(seen)))
        elif cmd in ("R", "READ"):
            m = self._pick(args)
            if m:
                self.say(f"{TYPES[Mailbox.mtype(m)]} {m['id']}  From: {m['from']}  To: {m['to']}  {m['time']} UTC\r"
                         f"Subject: {m['subject']}\r\r" + m["text"].replace("\n", "\r") + "\r[End of message]")
                if self.mb.is_new_for(m, self.s.peer):
                    self.mb.mark_read(m["id"])
        elif cmd in ("S", "SEND", "SP", "SB", "ST"):
            self.mtype = {"SB": "B", "ST": "T"}.get(cmd, "P")
            to = args[0].upper() if args else {"B": "ALL", "T": PTS_TO}.get(self.mtype, owner)
            if self.mtype == "P" and not ax25_term.valid_call(to.split("@")[0]):
                self.say(f"SP needs a callsign, e.g. SP {owner}")
                self.prompt()
                return
            self.to = to[:20]
            self.mode = "subject"
            self.say(f"{TYPES[self.mtype]} to {self.to}. Subject:")
            return
        elif cmd in ("K", "KILL", "D", "DELETE"):
            m = self._pick(args)
            if m and m["from"] != self.s.peer and Mailbox.mtype(m) != "P":
                self.say(f"Only {m['from']} or {owner} can delete that one.")
            elif m:
                self.mb.delete(m["id"])
                self.say(f"Message {m['id']} deleted.")
                self.server.changed()
        else:
            self.say(f"Unknown command {cmd} -- H for help.")
        self.prompt()

    def _pick(self, args):
        try:
            mid = int(args[0])
        except (IndexError, ValueError):
            self.say("Which message? e.g. R 3")
            return None
        m = self.mb.get(mid)
        if m is None or m not in self.mb.for_visitor(self.s.peer):
            self.say(f"No message {mid} for you.")
            return None
        return m


class MailboxServer:
    """Answers connections to the mailbox callsign (TermMux hands them here)."""

    MAX_VISITORS = 2

    def __init__(self, mailbox: Mailbox, call: str, send, log=None, on_change=None):
        self.mailbox = mailbox
        self.call = ax25_term.norm(call) if call else ""
        self.send = send
        self.log = log or (lambda m: None)
        self.on_change = on_change or (lambda: None)
        self.visits = []
        self._mux = None

    def set_call(self, call: str):
        new = ax25_term.norm(call) if call and ax25_term.valid_call(call) else ""
        if new != self.call:
            # switched off or moved: the old callsign's visitors are let go
            for v in self.visits:
                try:
                    v.s.disconnect()
                except Exception:
                    pass
                if self._mux is not None:
                    self._mux.remove(v.s)
            self.visits = []
        self.call = new

    def incoming(self, frame: bytes, mux):
        p = ax25_term.parse(frame)
        if not p:
            return
        base = p["control"] & ~ax25_term.PF & 0xFF
        self.visits = [v for v in self.visits if v.s.state != ax25_term.DISCONNECTED]
        if base != ax25_term.SABM or not p["command"]:
            # not connected to us: answer a poll / anything else with DM
            if p["command"] and (p["control"] & ax25_term.PF or base == ax25_term.DISC):
                self.send([ax25_term.build(p["src"], self.call, ax25_term.DM | (p["control"] & ax25_term.PF),
                                           False, None, list(reversed(p["digis"])))])
            return
        if len(self.visits) >= self.MAX_VISITORS:
            self.send([ax25_term.build(p["src"], self.call, ax25_term.DM | (p["control"] & ax25_term.PF),
                                       False, None, list(reversed(p["digis"])))])
            self.log(f"Mailbox: {p['src']} called while {len(self.visits)} visitors are on -- busy (DM)")
            return
        self._mux = mux
        s = ax25_term.Session(self.call, self.send)
        v = _Visit(self, s)
        s.on_text = v.on_text
        s.on_status = lambda m, v=v: self._status(v, m)
        old = [x for x in mux.sessions if x.my_call == self.call and x.state == ax25_term.DISCONNECTED]
        for x in old:
            mux.remove(x)
        mux.add(s)
        self.visits.append(v)
        s.accept(frame, f"*** Mailbox: {p['src']} connected")
        v.welcome()

    def _status(self, v, msg):
        self.log(msg.strip("* ").strip())
        if v.s.state == ax25_term.DISCONNECTED:
            self.visits = [x for x in self.visits if x is not v]
        self.on_change()

    def notify(self, m):
        what = {"B": "bulletin", "T": "PTS message"}.get(Mailbox.mtype(m), "message")
        self.log(f"Mailbox: new {what} {m['id']} from {m['from']} to {m['to']}: {m['subject']}")
        self.on_change()

    def changed(self):
        self.on_change()

    def tick(self):
        now = time.monotonic()
        for v in list(self.visits):
            try:
                v.s.tick()
                if v.s.state == ax25_term.CONNECTED and now - v.last > IDLE_S:
                    v.say("No activity for 10 minutes -- bye.")
                    v.s.disconnect()
                    v.last = now
            except Exception as e:
                self.log(f"Mailbox error: {e}")
