# Dropping the link must actually END the session.
#
# Field (DW1IRF-5), testing v0.9.150: "I clicked on Drop the Link... a few
# connection exchanges will still continue until it finishes the actual
# connection." Closing the socket for an instant was not enough -- BPQ32
# dials the KISS port straight back in and carries on where it left off.
# The port has to stay shut long enough for its link layer to give up.
import socket, time, sys
sys.path.insert(0,'.')
import bpq_bridge
bpq_bridge.BpqBridge.DROP_HOLD_S = 2.0
br = bpq_bridge.BpqBridge(on_air_frame=lambda f: None, on_status=lambda m: None)
br.start(port=0, host='127.0.0.1')
port = br._server_sock.getsockname()[1]
def connects():
    try:
        c = socket.create_connection(('127.0.0.1', port), timeout=2); c.settimeout(1.0)
        try:
            return c.recv(16) != b''
        except socket.timeout:
            return True
    except OSError:
        return False
ok = []
ok.append(("a client connects normally", connects(), True))
br.drop_client()
ok.append(("an immediate reconnect is refused", connects(), False))
time.sleep(2.4)
ok.append(("and allowed again after the hold", connects(), True))
br2 = bpq_bridge.BpqBridge(on_air_frame=lambda f: None, on_status=lambda m: None)
br2.start(port=0, host='127.0.0.1')
ok.append(("dropping with nothing connected still holds the port",
           br2.drop_client(), False))
br.stop(); br2.stop()
bad = [t for t in ok if t[1] != t[2]]
for name, got, want in ok:
    print(("  ok  " if got == want else "  FAIL") + "  " + name)
print(f"{len(ok)-len(bad)} passed, {len(bad)} failed")
sys.exit(1 if bad else 0)
