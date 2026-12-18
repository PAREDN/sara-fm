"""LDPC coding for the experimental Wide L modes (v0.9.184-test).

Why this exists. SARA FM's coded modes use a K=7 convolutional code
(fec_cc.py) inside Reed-Solomon. Measured head to head against that code at
SARA FM's own block sizes, BPSK over AWGN, 1026 information bits:

    rate 2/3, frame error 4%:   convolutional 4.0 dB, LDPC 2.5 dB
    rate 3/4, frame error 3%:   convolutional 4.5 dB, LDPC 3.0 dB

So about 1.5 dB, roughly half a ladder step. That alone would not justify
the change. The reason to want it is the SHAPE of the curve: the
convolutional code at rate 3/4 takes about 2 dB to fall from 66% frame loss
to 3%, and this code covers the same ground in about half that. That band
-- where frames sometimes decode and sometimes do not -- is exactly where
the ladder flaps, which is what v0.9.182 and v0.9.183 were both fighting. A
sharper threshold makes the ladder's decision easier structurally rather
than by tuning another constant.

Construction. Irregular-repeat-accumulate style: the parity part of H is
dual diagonal, so encoding is a single accumulation pass with no matrix
inversion and nothing to precompute at start-up. The information part has
column weight 3, placed by a seeded generator, so both ends build an
identical matrix from the rate alone -- there is no table on the air and no
table in the repository to get out of step.

Shortening. Frames are not all one length. A payload shorter than the
block is padded at the front with zeros that are NOT transmitted; the
decoder knows they are zero and reinserts them as certainties. A payload
longer than one block is split. Both ends derive the split from the
payload length, which the frame header already carries.

Nothing here is reachable unless both stations advertise CAP_LDPC, so a
v0.9.183 station never receives an LDPC frame. See link_adapt.LDPC_ENABLED.
"""
from __future__ import annotations

import numpy as np

# Information bits per full block, per rate. 1026 is a little under a
# kilobit: long enough for the code to work well, short enough that a short
# frame does not pay for a mostly-empty block.
K_INFO = 1026

# Information-bit column weight. 3 is the standard choice for this style;
# 2 performs poorly and 4 costs decoding time for little gain here.
COL_WEIGHT = 3

# Checks per rate: m = K_INFO * (1 - r) / r.
RATES = {"2/3": 2 / 3, "3/4": 0.75}
_M = {"2/3": 513, "3/4": 342}

# Decoder settings. 30 iterations is well past the point of diminishing
# returns at these block lengths; normalised min-sum with alpha 0.75 is
# within about 0.1 dB of full belief propagation and far cheaper.
ITERS = 30
ALPHA = 0.75

_cache: dict = {}


def _build(rate: str):
    """(rows, mask, m) for a rate. rows: (m, dcmax) variable indices.

    Deterministic: seeded only by the rate, so every station builds the
    same matrix. Row degrees are equal except the first, which has one
    fewer parity entry; mask marks the real entries.
    """
    if rate in _cache:
        return _cache[rate]
    if rate not in _M:
        raise ValueError("unknown LDPC rate " + repr(rate))
    m = _M[rate]
    k = K_INFO
    per_row = COL_WEIGHT * k // m          # information entries per check
    if per_row * m != COL_WEIGHT * k:
        raise ValueError("rate " + rate + " does not divide evenly")

    # Information edges: COL_WEIGHT copies of every information column,
    # spread over the checks so that each check takes exactly per_row of
    # them and no check takes the same column twice.
    # Shuffling until no check happens to draw the same column twice never
    # terminates at these sizes -- with three copies of every column spread
    # over 513 checks of six, a clash is all but certain. Place once, then
    # repair each clash by swapping it with a socket in another check,
    # which converges in a few passes and stays deterministic.
    rng = np.random.default_rng(0x5A5A0000 + m)
    sockets = np.repeat(np.arange(k), COL_WEIGHT)
    rng.shuffle(sockets)
    rows_i = sockets.reshape(m, per_row).copy()
    for _ in range(400):
        clashes = []
        for i in range(m):
            seen = {}
            for j in range(per_row):
                v = int(rows_i[i, j])
                if v in seen:
                    clashes.append((i, j))
                else:
                    seen[v] = j
        if not clashes:
            break
        for (i, j) in clashes:
            for _try in range(40):
                a = int(rng.integers(0, m))
                b = int(rng.integers(0, per_row))
                if a == i:
                    continue
                vi, va = int(rows_i[i, j]), int(rows_i[a, b])
                if vi == va:
                    continue
                # Swap only if neither check ends up with a repeat.
                if va in rows_i[i].tolist() or vi in rows_i[a].tolist():
                    continue
                rows_i[i, j], rows_i[a, b] = va, vi
                break
    else:                                   # pragma: no cover - not seen
        raise RuntimeError("could not place LDPC information edges")

    # Parity edges: dual diagonal. Check i touches parity bits i and i-1,
    # which makes encoding an accumulation and keeps the parity columns at
    # weight 2.
    dcmax = per_row + 2
    rows = np.zeros((m, dcmax), dtype=np.int64)
    mask = np.zeros((m, dcmax), dtype=bool)
    rows[:, :per_row] = rows_i
    mask[:, :per_row] = True
    idx = np.arange(m)
    rows[:, per_row] = k + idx              # p_i
    mask[:, per_row] = True
    rows[1:, per_row + 1] = k + idx[:-1]    # p_{i-1}, except for check 0
    mask[1:, per_row + 1] = True
    # Unused slot in row 0 points at a real variable but is masked off.
    rows[0, per_row + 1] = k

    _cache[rate] = (rows, mask, m)
    return _cache[rate]


def block_sizes(rate: str):
    """(k, n) for one full block at this rate."""
    _, _, m = _build(rate)
    return K_INFO, K_INFO + m


def _blocks(n_bits: int, rate: str):
    """How a payload of n_bits splits: list of information lengths."""
    if n_bits <= 0:
        return []
    full, rest = divmod(n_bits, K_INFO)
    out = [K_INFO] * full
    if rest:
        out.append(rest)
    return out


def coded_len(n_bits: int, rate: str) -> int:
    """Coded bits on the air for an n_bits payload, after shortening."""
    _, _, m = _build(rate)
    return sum(kk + m for kk in _blocks(n_bits, rate))


def _encode_block(info: np.ndarray, rate: str) -> np.ndarray:
    """One full block: K_INFO information bits -> K_INFO + m coded bits."""
    rows, mask, m = _build(rate)
    per_row = mask.shape[1] - 2
    # s_i = parity of the information bits in check i
    s = np.bitwise_xor.reduce(info[rows[:, :per_row]], axis=1)
    # Dual diagonal: p_0 = s_0, p_i = p_{i-1} XOR s_i -> running XOR
    p = np.bitwise_xor.accumulate(s)
    return np.concatenate([info, p]).astype(np.uint8)


def encode(bits, rate: str = "2/3") -> np.ndarray:
    """Information bits -> coded bits, systematic, shortened to fit."""
    bits = np.asarray(bits, dtype=np.uint8).ravel()
    out = []
    pos = 0
    for kk in _blocks(len(bits), rate):
        chunk = bits[pos:pos + kk]
        pos += kk
        if kk == K_INFO:
            full = chunk
        else:                               # shorten: pad at the front
            full = np.concatenate([np.zeros(K_INFO - kk, dtype=np.uint8), chunk])
        cw = _encode_block(full, rate)
        # Drop the padding, which the far end knows is zero.
        out.append(cw[K_INFO - kk:])
    if not out:
        return np.zeros(0, dtype=np.uint8)
    return np.concatenate(out)


def _decode_block(llr: np.ndarray, rate: str) -> np.ndarray:
    """Normalised min-sum. llr: POSITIVE = bit 0 (as fec_cc). -> all bits."""
    rows, mask, m = _build(rate)
    n = K_INFO + m
    dc = rows.shape[1]
    msg = np.zeros((m, dc))
    big = 1e9
    for _ in range(ITERS):
        tot = np.zeros(n)
        np.add.at(tot, rows[mask], msg[mask])
        v2c = (llr[rows] + tot[rows]) - msg
        v2c = np.where(mask, v2c, big)      # masked slots: certain, sign +1
        sgn = np.sign(v2c)
        sgn[sgn == 0] = 1.0
        prod = np.prod(sgn, axis=1, keepdims=True)
        a = np.abs(v2c)
        r = np.arange(m)
        i1 = np.argmin(a, axis=1)
        min1 = a[r, i1]
        a2 = a.copy()
        a2[r, i1] = np.inf
        min2 = np.min(a2, axis=1)
        mag = np.where(np.arange(dc)[None, :] == i1[:, None],
                       min2[:, None], min1[:, None])
        msg = np.where(mask, ALPHA * (prod / sgn) * mag, 0.0)
    tot = np.zeros(n)
    np.add.at(tot, rows[mask], msg[mask])
    return ((llr + tot) < 0).astype(np.uint8)


def decode(llr, n_bits: int, rate: str = "2/3") -> np.ndarray:
    """Coded-bit LLRs -> the n_bits information bits.

    llr follows fec_cc's convention: POSITIVE means bit 0 is more likely,
    larger means surer.
    """
    llr = np.asarray(llr, dtype=np.float64).ravel()
    _, _, m = _build(rate)
    big = 1e9
    out = []
    pos = 0
    for kk in _blocks(n_bits, rate):
        take = kk + m
        chunk = llr[pos:pos + take]
        pos += take
        if len(chunk) < take:               # short input: treat as erased
            chunk = np.concatenate([chunk, np.zeros(take - len(chunk))])
        if kk < K_INFO:                     # reinsert the known zero padding
            chunk = np.concatenate([np.full(K_INFO - kk, big), chunk])
        bits = _decode_block(chunk, rate)
        out.append(bits[K_INFO - kk:K_INFO])
    if not out:
        return np.zeros(0, dtype=np.uint8)
    return np.concatenate(out)
