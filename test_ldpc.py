"""v0.9.184-test -- the LDPC code, and that it beats the code it would replace.

The gain is the whole reason for the change, so it is asserted here rather
than left to a note: if a future edit makes the LDPC code no better than
fec_cc at the same rate, this test fails.
"""
import sys
import time

import numpy as np

import fec_cc
import fec_ldpc as L

pas = [0]
fail = []


def ok(name, cond, got=None):
    if cond:
        pas[0] += 1
        print("[PASS] " + name)
    else:
        fail.append(name)
        print("[FAIL] " + name + " -- " + str(got))


# ---- the matrix itself ---------------------------------------------------
for rate in ("2/3", "3/4"):
    rows, mask, m = L._build(rate)
    k, n = L.block_sizes(rate)
    ok("rate " + rate + " has the intended rate",
       abs((k / float(n)) - L.RATES[rate]) < 0.01, k / float(n))
    # Information columns must all have weight COL_WEIGHT.
    per_row = mask.shape[1] - 2
    cnt = np.bincount(rows[:, :per_row].ravel(), minlength=n)
    ok("every information bit is checked " + str(L.COL_WEIGHT) + " times (" + rate + ")",
       bool(np.all(cnt[:k] == L.COL_WEIGHT)),
       (int(cnt[:k].min()), int(cnt[:k].max())))
    ok("no check uses the same information bit twice (" + rate + ")",
       all(len(set(r.tolist())) == per_row for r in rows[:, :per_row]))

# Determinism: a fresh process must build the same matrix, or two stations
# disagree about the code and nothing decodes.
L._cache.clear()
r2, m2, _ = L._build("2/3")
L._cache.clear()
r3, m3, _ = L._build("2/3")
ok("the matrix is identical every time it is built",
   bool(np.array_equal(r2, r3)) and bool(np.array_equal(m2, m3)))


def parity_ok(cw, rate):
    rows, mask, m = L._build(rate)
    syn = np.zeros(m, dtype=np.uint8)
    for j in range(rows.shape[1]):
        syn ^= np.where(mask[:, j], cw[rows[:, j]], 0).astype(np.uint8)
    return not syn.any()


# ---- encoding ------------------------------------------------------------
rng = np.random.default_rng(4)
for rate in ("2/3", "3/4"):
    k, n = L.block_sizes(rate)
    info = rng.integers(0, 2, k).astype(np.uint8)
    cw = L._encode_block(info, rate)
    ok("a full block encodes to the right length (" + rate + ")", len(cw) == n, len(cw))
    ok("the code is systematic (" + rate + ")", bool(np.array_equal(cw[:k], info)))
    ok("every parity check is satisfied (" + rate + ")", parity_ok(cw, rate))


def roundtrip(nbits, rate, flip=0, seed=0):
    r = np.random.default_rng(seed)
    info = r.integers(0, 2, nbits).astype(np.uint8)
    coded = L.encode(info, rate)
    llr = np.where(coded == 0, 4.0, -4.0)
    if flip:
        idx = r.choice(len(llr), flip, replace=False)
        llr[idx] = -llr[idx]
    return info, L.decode(llr, nbits, rate)


# ---- round trip, including shortening and splitting ----------------------
for rate in ("2/3", "3/4"):
    for nbits in (8, 100, 1025, 1026, 1027, 2052, 3000):
        info, got = roundtrip(nbits, rate, seed=nbits)
        ok("round trip of " + str(nbits) + " bits at " + rate,
           bool(np.array_equal(info, got)))
    # coded_len must agree with what encode actually produces, or the
    # frame header's length and the air format disagree.
    for nbits in (8, 100, 1026, 1500, 3000):
        ok("coded_len is right for " + str(nbits) + " bits at " + rate,
           len(L.encode(np.zeros(nbits, dtype=np.uint8), rate)) == L.coded_len(nbits, rate))

# ---- it must actually correct errors -------------------------------------
for rate, flips in (("2/3", 60), ("3/4", 30)):
    info, got = roundtrip(1026, rate, flip=flips, seed=11)
    ok("corrects " + str(flips) + " hard bit errors at " + rate,
       bool(np.array_equal(info, got)))

# ---- the LLR convention must match fec_cc --------------------------------
# fec_cc: POSITIVE means bit 0. If this were inverted the modem would
# decode everything to its complement and the CRC would simply fail.
info = np.array([0, 1, 0, 1] * 8, dtype=np.uint8)
coded = L.encode(info, "2/3")
ok("positive LLR means bit 0, as in fec_cc",
   bool(np.array_equal(L.decode(np.where(coded == 0, 6.0, -6.0), len(info), "2/3"), info)))

# ---- speed ---------------------------------------------------------------
# It has to keep up with the fastest mode it could carry. 8100 bit/s is the
# ceiling of the whole modem, so clearing that clears everything.
for rate in ("2/3", "3/4"):
    k, n = L.block_sizes(rate)
    coded = L.encode(np.zeros(k, dtype=np.uint8), rate)
    llr = np.where(coded == 0, 3.0, -3.0)
    t0 = time.perf_counter()
    reps = 8
    for _ in range(reps):
        L.decode(llr, k, rate)
    per = (time.perf_counter() - t0) / reps
    bps = k / per
    ok("decoding keeps up with 8100 bit/s at " + rate + " (" + str(int(bps)) + " bit/s)",
       bps > 8100 * 3, int(bps))

# ---- the reason for the change: it must beat fec_cc ----------------------
def fer(which, rate, ebn0_db, trials, seed=3):
    r = np.random.default_rng(seed + int(ebn0_db * 31))
    rc = fec_cc.RATES[rate] if which == "cc" else L.RATES[rate]
    sigma = float(np.sqrt(0.5 / (10 ** (ebn0_db / 10.0) * rc)))
    if which == "cc":
        nc = len(fec_cc.encode(np.zeros(1026, dtype=np.uint8), rate))
    else:
        nc = L.coded_len(1026, rate)
    bad = 0
    for _ in range(trials):
        y = 1.0 + sigma * r.standard_normal(nc)
        llr = 2 * y / sigma ** 2
        if which == "cc":
            hat = fec_cc.decode(llr, 1026, rate)
        else:
            hat = L.decode(llr, 1026, rate)
        bad += int(hat.any())
    return bad / float(trials)


for rate, ebn0 in (("2/3", 3.0), ("3/4", 3.5)):
    f_cc = fer("cc", rate, ebn0, 60)
    f_l = fer("ldpc", rate, ebn0, 60)
    print("       rate " + rate + " at Eb/N0 " + str(ebn0) + " dB: "
          + "convolutional FER " + ("%.3f" % f_cc) + ", LDPC FER " + ("%.3f" % f_l))
    ok("LDPC beats the convolutional code at rate " + rate + ", Eb/N0 " + str(ebn0) + " dB",
       f_l < f_cc, (f_cc, f_l))

# ---- interoperation with v0.9.183 ---------------------------------------
# The capability is advertised only while the operator has LDPC switched on,
# so with it off this station is indistinguishable from v0.9.183 on the air
# and an A/B is clean. More importantly: a station without the decoder must
# never be sent an L-mode frame, because unlike scatter it cannot recover by
# trying the other interpretation.
import link_adapt as la
import ofdm_core as o

base = la.CAP_QAM16 | la.CAP_QAM64 | la.CAP_CODED
la.LDPC_ENABLED = False
la.SCATTER_ENABLED = False
ok("switched off, LDPC is not advertised", not (la.my_caps() & la.CAP_LDPC))
# v0.9.239: plus CAP_LEVEL (the level measurement), a bit of its own, always on
ok("switched off, the caps byte is exactly v0.9.183's", la.my_caps() & ~la.CAP_LEVEL == base,
   hex(la.my_caps()))
la.LDPC_ENABLED = True
ok("switched on, LDPC is advertised", bool(la.my_caps() & la.CAP_LDPC))
ok("...and it disturbs none of the older bits",
   (la.my_caps() & base) == base, hex(la.my_caps()))
ok("...and it does not collide with the scatter bit",
   la.CAP_LDPC != la.CAP_SCATTER and not (la.CAP_LDPC & base))
la.SCATTER_ENABLED = True
ok("both switches on, both bits set and the byte still fits",
   (la.my_caps() & (la.CAP_LDPC | la.CAP_SCATTER)) == (la.CAP_LDPC | la.CAP_SCATTER)
   and la.my_caps() == (la.my_caps() & 0xFF))
la.SCATTER_ENABLED = False

r183 = la.Report(o.MOD_QAM16_WIDE_C, 5, 0, 25, 0, 0, caps=base, carrier_snr_db=20)
r184 = la.Report(o.MOD_QAM16_WIDE_C, 5, 0, 25, 0, 0, caps=la.my_caps(), carrier_snr_db=20)
ok("a v0.9.183 report still parses", la.parse_report(r183.pack()) is not None)
ok("...and is seen as not understanding LDPC",
   not (la.parse_report(r183.pack()).caps & la.CAP_LDPC))
ok("a v0.9.184-test report is seen as understanding it",
   bool(la.parse_report(r184.pack()).caps & la.CAP_LDPC))

c = la.SpeedController(on_change=lambda *a: None)
ok("an unheard station is never sent LDPC", not c.peer_ldpc("NOBODY"))
ok("...and neither is an empty callsign", not c.peer_ldpc(""))
c.on_report("OLD", r183, now=100)
c.on_report("NEW", r184, now=100)
ok("a v0.9.183 peer is never sent LDPC", not c.peer_ldpc("OLD"))
ok("a v0.9.184-test peer is", c.peer_ldpc("NEW"))
ok("...and the SSID does not matter", c.peer_ldpc("NEW-10"))
ok("the scatter capability still reads independently",
   c.peer_scatters("NEW") is False and c.peer_ldpc("NEW") is True)
la.LDPC_ENABLED = False

print("")
print(str(pas[0]) + " passed, " + str(len(fail)) + " failed")
if fail:
    sys.exit(1)
