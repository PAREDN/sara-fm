"""v0.9.260: SARA Terminal -- BPQ32 Chat Server colours, and channels.

Run: python test_terminal.py   (the window part needs a display: xvfb-run)"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ax25_term as A

passed = failed = 0


def check(name, ok, info=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"[PASS] {name}")
    else:
        failed += 1
        print(f"[FAIL] {name}  {info}")


print("== Chat Server colours ==")
c = A.ChatColours()
segs = c.feed("\x1b4DW1IRF : Lot *** Joined Chat, Topic General\r")
check("ESC + colour byte is taken out (the odd characters before the callsign)",
      "".join(t for t, _ in segs) == "DW1IRF : Lot *** Joined Chat, Topic General\n", repr(segs))
check("...and the line gets BPQChat's colour 42, made readable", segs[0][1] == A.readable(A.BPQ_COLOURS[42]))
segs = c.feed("\x1b\nDW3IRF : hello\r")
check("colour 0 (its byte is a line feed) doesn't break the line in two",
      "".join(t for t, _ in segs) == "DW3IRF : hello\n", repr(segs))
c2 = A.ChatColours()
a = c2.feed("ok\r\x1b")
b = c2.feed("5DU3FS : split across two frames\r\n")
check("an ESC at the end of one frame, its colour byte in the next",
      "".join(t for t, _ in a + b) == "ok\nDU3FS : split across two frames\n", repr(a + b))
check("the colour ends with the line", A.ChatColours().feed("\x1b5a\rb\r")[-1][1] is None)
check("plain text is untouched (CR -> new line, CRLF once)",
      A.strip_colours("one\r\ntwo\rthree") == "one\ntwo\nthree")
check("dark BPQ colours are lifted for the dark terminal", A.readable((0, 0, 128)) != "#000080")
check("the table is BPQChat's: 1 black, 100 white, 24 blue", A.BPQ_COLOURS[1] == (0, 0, 0)
      and A.BPQ_COLOURS[100] == (255, 255, 255) and A.BPQ_COLOURS[24] == (0, 0, 255))

print("== a session hands out clean text ==")
sent = []
got, segs_got = [], []
s = A.Session("DW1IRF-7", sent.extend, on_text=got.append, on_segments=segs_got.append)
s.connect("DX1PRD-12")
s.receive(A.build("DW1IRF-7", "DX1PRD-12", A.UA | A.PF, False))
s.receive(A.build("DW1IRF-7", "DX1PRD-12", 0, True, b"\x1b4DW1IRF : Lot hi\r"))
check("text callback: no colour codes", got == ["DW1IRF : Lot hi\n"], repr(got))
check("segments callback: the colour", segs_got and segs_got[0][0][1] is not None)

print("== channels ==")
sent = []
s1 = A.Session("DW1IRF-7", sent.extend)
s2 = A.Session("DW1IRF-7", sent.extend)
app = type("App", (), {})()
app.term = None
m = A.register(app, s1)
A.register(app, s2)
check("both channels are in the app's receive path", app.term is m and m.sessions == [s1, s2])
s1.connect("DX1PRD-12")
s2.connect("DW3IRF-7")
m.receive(A.build("DW1IRF-7", "DW3IRF-7", A.UA | A.PF, False))
check("a UA from DW3IRF-7 connects channel 2 only", s2.state == A.CONNECTED and s1.state == A.CONNECTING)
m.receive(A.build("DW1IRF-7", "DX1PRD-12", A.UA | A.PF, False))
check("...and DX1PRD-12's connects channel 1", s1.state == A.CONNECTED)
t1, t2 = [], []
s1.on_text, s2.on_text = t1.append, t2.append
m.receive(A.build("DW1IRF-7", "DX1PRD-12", 0, True, b"chat line\r"))
m.receive(A.build("DW1IRF-7", "DW3IRF-7", 0, True, b"direct line\r"))
check("each station's text lands on its own channel", t1 == ["chat line\n"] and t2 == ["direct line\n"],
      f"{t1} {t2}")
sent.clear()
m.receive(A.build("DW1IRF-7", "DX1AAA", A.SABM | A.PF, True))
check("a stranger calling in gets one DM, not one per channel", len(sent) == 1, len(sent))
check("the app knows the terminal's frames", m.is_mine("DW1IRF-7") and not m.is_mine("DW1IRF"))
check("peers in use", m.peers_in_use() == {"DX1PRD-12", "DW3IRF-7"})

print("== Monitor and MHeard ==")
import term_monitor as TM
mon = TM.Monitor()
mon.add("RX", [A.build("DX1PRD-10", "DW1IRF", 0, True, b"[WL2K-5.0-B2FWIHJM$]\r", ["DW3IRF"])], 21.0, "QPSK")
lines = [t for _, t, _ in mon.since(0)]
check("monitor line: from, to, via, I frame", "Fm DW1IRF To DX1PRD-10 Via DW3IRF <I S0 R0>" in lines[0], lines[0])
check("...and its text on the next line", lines[1].strip() == "[WL2K-5.0-B2FWIHJM$]", lines)
fr = bytearray(A.build("DX1PRD-10", "DW1IRF", A.UA | A.PF, False, None, ["DW3IRF"]))
fr[20] |= 0x80
mon.add("RX", [bytes(fr)], 25.0, "QPSK Wide")
h = {e["call"]: e for e in mon.mheard()}
check("MHeard: the station, its frames, best S/N, mode", h["DW1IRF"]["frames"] == 2 and h["DW1IRF"]["best"] == 25.0
      and h["DW1IRF"]["mode"] == "QPSK Wide", h["DW1IRF"])
check("MHeard: the digipeater that repeated it", h.get("DW3IRF", {}).get("digi") is True)
check("a repeated hop shows *", "Via DW3IRF*" in mon.since(0)[-1][1])
check("TX frames show but don't count as heard",
      (mon.add("TX", [A.build("DW1IRF", "DX1PRD-10", A.UA, False)]) or True) and "DX1PRD-10" not in
      {e["call"] for e in mon.mheard()})
check("controls: RR, DISC, UI", TM.control_text(0x21, False) == "RR R1" and TM.control_text(A.DISC | A.PF, True)
      == "DISC P" and TM.control_text(A.UI, True) == "UI")

print("== the Mailbox ==")
import term_mailbox as MB
d = tempfile.mkdtemp()
out = []
box = MB.Mailbox(d, "DW1IRF")
changes = []
srv = MB.MailboxServer(box, "DW1IRF-1", out.extend, on_change=lambda: changes.append(1))
mux = A.TermMux()
mux.mailbox = srv
check("the mux takes frames for the Mailbox call", mux.wants(A.build("DW1IRF-1", "DU3FS", A.SABM | A.PF, True))
      and mux.is_mine("DW1IRF-1"))
mux.receive(A.build("DW1IRF-1", "DU3FS", A.SABM | A.PF, True))
ua = A.parse(out[0])
check("a visitor's connect is answered with UA", ua["control"] & ~A.PF == A.UA and ua["dest"] == "DU3FS")
welcome = b"".join(A.parse(f)["info"] for f in out[1:] if A.parse(f)["info"])
check("...and a welcome with the commands", b"DW1IRF's mailbox" in welcome and b"MBX>" in welcome, welcome)
vs = srv.visits[0].s


def visitor(text, ns):
    out.clear()
    mux.receive(A.build("DW1IRF-1", "DU3FS", (ns << 1) | (vs.vs << 5) | A.PF, True, text.encode() + b"\r"))
    return b"".join(A.parse(f)["info"] for f in out if A.parse(f)["info"]).decode()
visitor("S", 0)
visitor("Hello Lot", 1)
visitor("Testing the mailbox", 2)
r = visitor("/EX", 3)
check("S, subject, text, /EX: saved", "saved" in r and len(box.msgs) == 1 and box.msgs[0]["from"] == "DU3FS"
      and box.msgs[0]["subject"] == "Hello Lot", r)
check("the operator is told (unread count)", box.unread_for_owner() == 1 and changes)
box.add("DW1IRF", "DU3FS", "Reply", "Got it, 73")
r = visitor("L", 4)
check("L lists the visitor's messages", "Hello Lot" in r and "Reply" in r, r)
mid = box.msgs[-1]["id"]
r = visitor(f"R {mid}", 5)
check("R n reads one left for them", "Got it, 73" in r and box.get(mid)["read"], r)
box.add("DV1UK", "DW1IRF", "private", "not for DU3FS")
r = visitor(f"R {box.msgs[-1]['id']}", 6)
check("...but not someone else's", "No message" in r, r)
r = visitor("SB", 7)
visitor("Net tonight", 8)
visitor("Voice net at 8pm on 145.220", 9)
r = visitor("/EX", 10)
check("SB: a bulletin to ALL", "Bulletin" in r and box.msgs[-1]["type"] == "B" and box.msgs[-1]["to"] == "ALL", r)
visitor("ST", 11)
visitor("PTS 20", 12)
visitor("Family of 4 needs evacuation, Brgy 5", 13)
r = visitor("/EX", 14)
check("ST: PTS traffic to PTSCENTRAL", box.msgs[-1]["type"] == "T" and box.msgs[-1]["to"] == "PTSCENTRAL", r)
box.add("DV1UK", "PTSCENTRAL", "PTS 11", "someone else's address", "T")
check("a bulletin is for everyone, PTS only for its sender",
      any(m["type"] == "B" for m in box.for_visitor("DX1CW")) and
      not any(m["type"] == "T" for m in box.for_visitor("DX1CW")) and
      sum(1 for m in box.for_visitor("DU3FS") if m["type"] == "T") == 1)
r = visitor("LB", 15)
check("LB lists the bulletins", "Net tonight" in r and "PTS 20" not in r, r)
check("folders: Bulletins, PTS, Mine", len(box.folder("Bulletins")) == 1 and len(box.folder("PTS")) == 2
      and all(m["to"] == "DW1IRF" for m in box.folder("Mine")))
r = visitor("SP DX1CW", 16)
check("SP CALL: a personal message for another station, held here", "Personal to DX1CW" in r, r)
visitor("For you", 17)
visitor("/EX", 18)
check("...which DX1CW will see when it connects", any(m["to"] == "DX1CW" for m in box.for_visitor("DX1CW")))
visitor("B", 19)
check("B: the visitor is disconnected", any(A.parse(f)["control"] & ~A.PF == A.DISC for f in out))
box2 = MB.Mailbox(d)
check("messages are kept on disk", len(box2.msgs) == len(box.msgs) and len(box2.msgs) >= 6)
srv.set_call("")
check("Mailbox off: its frames aren't taken", not mux.wants(A.build("DW1IRF-1", "DU3FS", A.SABM | A.PF, True)))

print("== the window ==")
try:
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
except Exception as e:
    root = None
    print("(no display: the window checks are skipped)", e)
if root is not None:
    import term_window
    import bpq_bridge
    queued = []

    class Var:
        def __init__(self, v):
            self.v = v

        def get(self):
            return self.v

    class FakeApp(tk.Frame):
        pass
    fa = FakeApp(root)
    fa.call_var = Var("DW1IRF")
    fa.engine = object()
    fa.term = None
    fa._log = lambda m: None
    fa._term_send = lambda frames: queued.append(frames)
    w = term_window.TerminalWindow(fa, tempfile.mkdtemp())
    w.mycall_var.set("DW1IRF-7")
    w.target_var.set("DX1PRD-12")
    w.connect()
    check("channel 1 calls DX1PRD-12", w.channels[0].session is not None
          and A.parse(queued[-1][0])["dest"] == "DX1PRD-12")
    w.select(1)
    root.update()
    w.target_var.set("DX1PRD-12")
    w.connect()
    check("channel 2 can't call the same station", w.channels[1].session is None
          and "already connected" in w.channels[1].text.get("1.0", "end"))
    w.target_var.set("DW3IRF-7")
    w.connect()
    check("channel 2 calls DW3IRF-7 at the same time", w.channels[1].session is not None
          and A.parse(queued[-1][0])["dest"] == "DW3IRF-7")
    fa.term.receive(A.build("DW1IRF-7", "DX1PRD-12", A.UA | A.PF, False))
    fa.term.receive(A.build("DW1IRF-7", "DW3IRF-7", A.UA | A.PF, False))
    fa.term.receive(A.build("DW1IRF-7", "DX1PRD-12", 0, True, b"\x1b4DW1IRF : Lot *** Joined Chat\r"))
    root.update()
    t1 = w.channels[0].text.get("1.0", "end")
    check("chat text on channel 1, with no odd characters", "DW1IRF : Lot *** Joined Chat" in t1
          and "\x1b" not in t1, repr(t1[-80:]))
    check("...in its colour", any(n.startswith("c") for n in w.channels[0].text.tag_names()))
    check("channel 1's tab is marked unread while channel 2 is on screen",
          "*" in w.channel_buttons[0].cget("text"), w.channel_buttons[0].cget("text"))
    w.line_var.set("hello direct")
    w.send_line()
    check("typing goes to the channel on screen (DW3IRF-7)",
          A.parse(queued[-1][0])["dest"] == "DW3IRF-7" and A.parse(queued[-1][0])["info"] == b"hello direct\r")
    w.select(0)
    root.update()
    check("back on channel 1: unread cleared, state shows its station",
          "*" not in w.channel_buttons[0].cget("text") and "DX1PRD-12" in w.state_var.get(), w.state_var.get())
    w.mycall_var.set("DW1IRF-8")
    root.update()
    check("the terminal callsign is locked while any channel is connected",
          str(w.mycall_entry.cget("state")) == "disabled")
    check("8 channels and a Monitor, like EasyTerm", len(w.channel_buttons) == 9
          and "Monitor" in w.channel_buttons[8].cget("text"))
    check("a connected channel's button is green", w.channel_buttons[0].cget("bg") == term_window.BTN["connected"][0])
    import term_monitor
    fa.monitor = term_monitor.Monitor()
    fa.monitor.add("RX", [A.build("DX1PRD-10", "DW1IRF", A.SABM | A.PF, True)], 24.0, "QPSK")
    w.select(8)
    w._mon_pull()
    root.update()
    mt = w.mon_text.get("1.0", "end")
    check("the Monitor shows the frame", "Fm DW1IRF To DX1PRD-10 <SABM P>" in mt and "S/N +24" in mt, mt[-120:])
    check("Connect is off on the Monitor", str(w.connect_btn.cget("state")) == "disabled")
    import term_mailbox
    fa.mailbox_srv = term_mailbox.MailboxServer(term_mailbox.Mailbox(tempfile.mkdtemp(), "DW1IRF"), "DW1IRF-1",
                                                lambda f: None)
    fa.mailbox_srv.mailbox.add("DU3FS", "DW1IRF", "hi", "text")
    w.mailbox_changed()
    check("the Mailbox button shows new mail", "1 new" in w.mbx_btn.cget("text"))
    mw = term_window.MailboxWindow(w)
    root.update()
    check("the Mailbox window lists it", len(mw.tv.get_children()) == 1)
    check("EasyTerm's folders with counts", mw.folder_list.size() == 5 and "(1)" in mw.folder_list.get(0))
    # v0.9.262: a call to the terminal's own callsign lands on a free channel
    queued.clear()
    fa.term.receive(A.build("DW1IRF-7", "DX1PRD-7", A.SABM | A.PF, True))
    root.update()
    ch3 = w.channels[2]
    check("an incoming call to the terminal goes on the first free channel (3)",
          ch3.session is not None and ch3.session.peer == "DX1PRD-7" and ch3.session.state == A.CONNECTED
          and A.parse(queued[-1][0])["control"] & ~A.PF == A.UA, [A.parse(q[0]) for q in queued])
    check("...and says so there", "connected to you on channel 3" in ch3.text.get("1.0", "end"))
    check("the channel with new text flashes", (w._tick() or True) and ch3.unread)
    c1 = w.channel_buttons[2].cget("bg")
    w._blink = not w._blink
    w._paint()
    check("...between two colours", w.channel_buttons[2].cget("bg") != c1)
    check("right-click copy on the screens", bool(w.channels[0].text.bind("<Button-3>"))
          and bool(w.mon_text.bind("<Button-3>")) and bool(w.line_entry.bind("<Button-3>")))
    w.select(0)
    w.channels[0].text.tag_add("sel", "1.0", "1.end")
    w.channels[0].text.focus_force()
    root.update()
    w.channels[0].text.event_generate("<Control-c>")
    root.update()
    try:
        clip = root.clipboard_get()
    except Exception:
        clip = ""
    check("Ctrl+C / Copy puts the text on the clipboard", clip.startswith("***"), clip)
    root.destroy()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
