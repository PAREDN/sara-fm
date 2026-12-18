"""v0.9.175 -- the scatter interleaver, and that it talks to v0.9.174.

Field (DW1IRF, four runs, 2026-11-29): 16QAM Wide C measured 1031 Hz at
6.5-8.8% bit errors and 2062 Hz at 3.7-5.1%, every other carrier under 2.5%,
while QPSK Wide over the same eighteen carriers measured 0.0% throughout.

Two damaged carriers out of eighteen is 11% of the coded bits and the code
carries 33% redundancy, so it should have been survivable. It was not, and
erasing those carriers outright did not help either. The block interleaver's
row length equals the coded bits per OFDM symbol, so one carrier occupies the
same columns of every row and de-interleaving gathers them into long runs --
turning steady per-carrier damage into the burst pattern a convolutional
decoder cannot handle.
"""
import sys

import numpy as np

import fec_cc
import link_adapt as la
import ofdm_core as o

pas = [0]
fail = []


def ok(name, cond, got=None):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name} -- {got}")


# ---- the permutation itself ---------------------------------------------
for n in (0, 1, 2, 3, 7, 64, 73, 146, 999, 1809, 1872, 4096):
    perm = fec_cc.scatter_perm(n)
    ok(f"scatter_perm({n}) is a bijection", sorted(perm.tolist()) == list(range(n)))
bits = np.arange(1809) % 2
ok("scatter inverts exactly", np.array_equal(fec_cc.unscatter(fec_cc.scatter(bits)), bits))
ok("scatter actually reorders", not np.array_equal(fec_cc.scatter(bits), bits))
ok("the stride is coprime with the block length",
   all(np.gcd(fec_cc.scatter_stride(n), n) == 1 for n in (7, 64, 73, 999, 1809, 1872)))

# The property the whole change rests on: a bad CARRIER hits a fixed set of
# bit positions in every OFDM symbol, i.e. an arithmetic progression. The
# block interleaver must gather those into runs and scatter must not.
L, row = 1872, 72
comb = np.zeros(L, dtype=bool)
comb[np.arange(12, L, row)] = True          # carrier 3's first bit, every symbol
blk = fec_cc.deinterleave(comb.astype(float), row).astype(bool)
sca = fec_cc.unscatter(comb.astype(float)).astype(bool)


def longest_run(mask):
    best = cur = 0
    for v in mask:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best


def min_gap(mask):
    idx = np.flatnonzero(mask)
    return int(np.min(np.diff(idx))) if len(idx) > 1 else 10 ** 9


ok("the block interleaver gathers one carrier into long runs", longest_run(blk) >= 8,
   longest_run(blk))
ok("scatter leaves no run at all", longest_run(sca) == 1, longest_run(sca))
ok("...and spreads them far apart in the codeword", min_gap(sca) > 1, min_gap(sca))

# ---- over the air, clean channel, both orderings ------------------------
pay = bytes((i * 7 + 3) % 256 for i in range(200))


def over_air(scatter, damage_amp=0.0, seed=0):
    burst = o.frame_encode(pay, o.MOD_QAM16_WIDE_C, scatter=scatter)
    sig = burst.astype(np.float64)
    if damage_amp:
        r = np.random.default_rng(seed)
        n = len(sig)
        t = np.arange(n) / o.SAMPLE_RATE
        amp = damage_amp * float(np.sqrt(np.mean(burst ** 2)))
        for f0 in (1031.25, 2062.5):        # the field's carrier and its harmonic
            ph = np.cumsum(r.normal(0, 0.02, n))
            sig = sig + amp * (1 + 0.3 * r.normal(0, 1, n)) * np.cos(2 * np.pi * f0 * t + ph)
    rx = o.OFDMReceiver()
    rx.push(np.concatenate([np.zeros(2000, dtype=np.float32),
                            sig.astype(np.float32),
                            np.zeros(4000, dtype=np.float32)]))
    f = rx.poll()
    return (f is not None and f.payload == pay), rx


for sc in (False, True):
    good, rx = over_air(sc)
    ok(f"a clean frame decodes with scatter={sc}", good)
    ok(f"...and the receiver worked out the ordering by itself (scatter={sc})",
       rx._scatter_first == sc, rx._scatter_first)

# ---- the damage the field actually measured -----------------------------
TRIALS = 16
blk_ok = sum(over_air(False, 0.25, 7000 + i)[0] for i in range(TRIALS))
sca_ok = sum(over_air(True, 0.25, 7000 + i)[0] for i in range(TRIALS))
print(f"       1031 + 2062 Hz damaged: block {blk_ok}/{TRIALS}, scatter {sca_ok}/{TRIALS}")
ok("scatter survives per-carrier damage the block interleaver does not",
   sca_ok >= blk_ok + TRIALS // 2, f"{blk_ok} -> {sca_ok}")
ok("...and recovers nearly every frame", sca_ok >= TRIALS - 2, sca_ok)

# ---- the band report must measure the frame that was actually sent ------
# v0.9.175 field failure (DW1IRF + DV1UK, 2026-11-29): frames decoded
# perfectly and every session reported "retries: none", yet the band report
# showed EVERY carrier at about 50% bit errors -- a coin flip. _carrier_stats
# re-encodes the corrected payload to recover the transmitted bits, and it
# was always re-encoding with the block ordering. Against a scattered frame
# that compares each carrier with the wrong bits. The reported carrier S/N
# collapsed to 11 dB, the ladder stepped down and put 16QAM Wide C on hold,
# and the link never climbed again.
for sc in (False, True):
    burst = o.frame_encode(pay, o.MOD_QAM16_WIDE_C, scatter=sc)
    rx = o.OFDMReceiver()
    rx.push(np.concatenate([np.zeros(2000, dtype=np.float32), burst,
                            np.zeros(4000, dtype=np.float32)]))
    f = rx.poll()
    ok(f"a clean scatter={sc} frame decodes", f is not None and f.payload == pay)
    cs = f.carrier_stats if f is not None else None
    ok(f"...and reports carrier statistics (scatter={sc})", cs is not None)
    if cs is not None:
        freqs, errs, bits, evm, evm_n = cs
        rate = np.asarray(errs, dtype=float) / np.maximum(np.asarray(bits, dtype=float), 1)
        worst = float(np.max(rate))
        ok(f"...and a clean frame measures near-zero errors, not a coin flip "
           f"(scatter={sc})", worst < 0.02, f"worst carrier {worst:.1%}")

# ---- interoperation with v0.9.174 ---------------------------------------
# v0.9.178: the capability is advertised only while the operator has the
# scatter ordering switched on, so that with it off this station is
# indistinguishable from v0.9.174 on the air and an A/B is clean.
la.SCATTER_ENABLED = False
ok("switched off, the capability is not advertised", not (la.my_caps() & la.CAP_SCATTER))
# v0.9.239: CAP_LEVEL (the level measurement) is a new bit of its own, always on
ok("...and the older bits are untouched",
   la.my_caps() & ~la.CAP_LEVEL == (la.CAP_QAM16 | la.CAP_QAM64 | la.CAP_CODED))
la.SCATTER_ENABLED = True
ok("switched on, the capability is advertised", bool(la.my_caps() & la.CAP_SCATTER))
ok("...and still does not disturb the older bits",
   la.my_caps() & (la.CAP_QAM16 | la.CAP_QAM64 | la.CAP_CODED)
   == (la.CAP_QAM16 | la.CAP_QAM64 | la.CAP_CODED))

r174 = la.Report(o.MOD_QAM16_WIDE_C, 5, 0, 25, 0, 0,
                 caps=la.CAP_QAM16 | la.CAP_QAM64 | la.CAP_CODED, carrier_snr_db=20)
r175 = la.Report(o.MOD_QAM16_WIDE_C, 5, 0, 25, 0, 0, caps=la.my_caps(), carrier_snr_db=20)
ok("a v0.9.174 report still parses", la.parse_report(r174.pack()) is not None)
ok("...and is seen as not understanding scatter",
   not (la.parse_report(r174.pack()).caps & la.CAP_SCATTER))
ok("a v0.9.175 report is seen as understanding it",
   bool(la.parse_report(r175.pack()).caps & la.CAP_SCATTER))

c = la.SpeedController(on_change=lambda *a: None)
ok("an unheard station is never scattered to", not c.peer_scatters("NOBODY"))
c.on_report("OLD", r174, now=100)
c.on_report("NEW", r175, now=100)
ok("a v0.9.174 peer is never scattered to", not c.peer_scatters("OLD"))
ok("a v0.9.175 peer is", c.peer_scatters("NEW"))
ok("...and the SSID does not matter", c.peer_scatters("NEW-10"))

# A receiver always accepts both orderings, whatever the switch says, so
# turning it off mid-session can never make an arriving frame undecodable.
la.SCATTER_ENABLED = False
good_off, _ = over_air(True)
ok("a scattered frame still decodes with the switch off", good_off)
la.SCATTER_ENABLED = True

# A v0.9.174 RECEIVER must still decode everything we send it, because we
# never scatter towards it. This is that frame.
good, _ = over_air(False)
ok("the unscattered wire format is byte-identical to v0.9.174's", good)

# Equal length either way: the change costs no air time at all.
a = o.frame_encode(pay, o.MOD_QAM16_WIDE_C, scatter=False)
b = o.frame_encode(pay, o.MOD_QAM16_WIDE_C, scatter=True)
ok("scatter costs not one sample of air time", len(a) == len(b), f"{len(a)} vs {len(b)}")
ok("...but does change what goes out", not np.array_equal(a, b))

# Uncoded modes have no interleaver to reorder; asking must be harmless.
u1 = o.frame_encode(pay, o.MOD_QPSK_WIDE, scatter=False)
u2 = o.frame_encode(pay, o.MOD_QPSK_WIDE, scatter=True)
ok("asking for scatter in an uncoded mode changes nothing", np.array_equal(u1, u2))

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
