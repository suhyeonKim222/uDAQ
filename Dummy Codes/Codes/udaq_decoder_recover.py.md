#!/usr/bin/env python
"""Recovery decoder for NO_PPS_INPUT uDAQ-Lite boards.

Problem (see udaq_decoder.py for the normal path): the hit timestamp is a
32-bit counter at 1/(16*sysclk) = 2.88 GHz, which wraps every 2^32/2.88e9 =
1.491 s. On a board with a real 1 Hz PPS the firmware resets that counter
every second, so hit-time words stay below ~0xAB000000 and never collide with
the >=0xe0000000 object-type codes. These boards have NO real PPS: the counter
free-runs all the way to rollover, so once per ~1.49 s cycle a band of hits
(timer in [0xe0000000, 0xffffffff], i.e. t in [1.305, 1.491] s) lands in the
object-code range. The stock decoder then (a) drops those hits, mis-reading
them as PPS/HEADER/etc. markers, and (b) desyncs the variable-length hit
framing, so the following word_2/word_3 of each rolled hit get re-read as
brand-new timestamps -- injecting phantom hits and corrupting the time base.
The visible result is a periodic ~1.49 s gap in the timing plot.

This decoder recovers the stream by:
  1. Treating the 32-bit timer as the master clock and UNWRAPPING it across
     rollovers (ignore PPS-second values entirely -- they are meaningless on a
     free-running board anyway).
  2. Validating object markers before trusting them: a PPS_SECOND is only
     honored if its second-of-year is ~monotonic; a marker that fails
     validation is re-interpreted as a rolled hit-start. This keeps real
     structural markers (DATA_FORMAT, real PPS) while recovering stolen hits.

Returns the same (t, high, med, low, cputrig) array as udaq_decode, plus an
optional diagnostics dict.

Requires: numpy
"""
import sys

import numpy as np

from udaq_decoder import (
    cobsDecode, assign_gain,
    N_ADCS, OBJECT_MASK_PPS_SECOND, OBJECT_CODE_PPS_SECOND,
    OBJECT_CODE_PPS_YEAR, OBJECT_CODE_TRIG_CONFIG, OBJECT_CODE_DATA_FORMAT,
    STATUS_CPUTRIG_ACTIVE, DATA_FORMAT_TIMESTAMP_TOT_ADCS,
)

# ticks -> seconds for the 2.88 GHz (1/(16*sysclk)) hit timer
TICKS_PER_S = 72.0e9 / 25.0          # = 2.88e9
ROLLOVER_S  = 2.0 ** 32 / TICKS_PER_S  # = 1.4913 s


def ticks_to_s(raw):
    return (float(raw) * 25.0 / 72.0) / 1.0e9


# Largest forward second-of-year step accepted as a genuine inter-subrun readout
# gap (rather than a rolled hit carrying a bogus second). Second-of-year is
# monotonic, normal steps are 1-2 s, and observed subrun-boundary gaps are a few
# seconds; this stays far below the 0..~67e6 range a rolled hit's low-26-bit
# "second" would land in, so widening to it does not re-admit rolled hits.
MAX_PPS_GAP_S = 60


# A word is a "hit start" if its top byte is below the object-code floor (the
# normal case), OR it is in the object-code range but is really a rolled-over
# hit. We decide the latter by structure: the next word must look like a valid
# format-2 word_2 (n_adcs in 1..N_ADCS in its top nibble).
def looks_like_word2(w):
    return 1 <= ((w >> 28) & 0xf) <= N_ADCS


# Decode one already-cobs-decoded binary file with timer-unwrap recovery.
# (The dual-board script writes .bin files that are already cobs-decoded, so the
#  default cobs_dec=False matches those; pass cobs_dec=True for raw dumps.)
def udaq_decode_recover(infile, cobs_dec=False, debug=0):
    with open(infile, "rb") as f:
        binout = f.read()
    if cobs_dec:
        binout = cobsDecode(binout)
    nwords = len(binout) // 4
    words = np.frombuffer(binout[:nwords * 4], dtype="<u4")

    def getword(i):
        return int(words[i])

    data = []

    state = {
        "format_subtype": 0,
        "cputrig": 0,
        "prev_soy": -1,    # last accepted PPS second-of-year (monotonic check)
        "pps_count": 0,    # genuine seconds elapsed since the first PPS marker
        "saw_year": False, # a PPS_YEAR just preceded us -> subrun-boundary resync
        # counters for the diagnostics report
        "n_hits": 0, "n_rolled": 0, "n_real_pps": 0, "n_fake_pps": 0,
        "skip_first": True,
    }

    # `raw` is the hit timer measured from the most recent soft-PPS marker
    # (0 .. ~1.49 s), and `pps_count` is that marker's second, so the hit time is
    # simply the two added -- exactly the firmware's data model and the same as
    # the real-PPS path in udaq_decoder.py.
    def emit_hit(raw, high, med, low):
        t = state["pps_count"] + ticks_to_s(raw)
        if state["skip_first"]:
            state["skip_first"] = False
        else:
            data.append((t, high, med, low, float(state["cputrig"])))
            state["n_hits"] += 1

    # parse a format-2 hit body starting at word index `idx` (word_1 = raw timer).
    # returns the index of the last word consumed.
    def parse_hit(idx, raw):
        high = -1.0
        med = -1.0
        low = -1.0
        n_adcs = 0
        if idx + 1 < nwords:
            idx += 1
            w2 = getword(idx)
            n_adcs = (w2 >> 28) & 0xf
            high, med, low = assign_gain((w2 >> 12) & 0xf, w2 & 0xfff, high, med, low)
            if n_adcs > 1 and idx + 1 < nwords:
                idx += 1
                w3 = getword(idx)
                high, med, low = assign_gain((w3 >> 28) & 0xf, (w3 >> 16) & 0xfff, high, med, low)
                if n_adcs > 2:
                    high, med, low = assign_gain((w3 >> 12) & 0xf, w3 & 0xfff, high, med, low)
        emit_hit(raw, high, med, low)
        return idx

    index = 0
    while index < nwords:
        word = getword(index)
        type_bits = (word >> 24) & 0xff

        if type_bits < 0xe0:
            # ordinary hit-start (timer below the object-code floor)
            state["saw_year"] = False  # year/second resync markers are written back-to-back
            index = parse_hit(index, word)

        elif type_bits == OBJECT_CODE_DATA_FORMAT:
            state["format_subtype"] = (word & 0x00ff0000) >> 16

        elif type_bits == OBJECT_CODE_TRIG_CONFIG:
            state["cputrig"] = 1 if (word & STATUS_CPUTRIG_ACTIVE) != 0 else 0
            index += 1  # skip the trailing timestamp word

        elif type_bits == OBJECT_CODE_PPS_YEAR:
            # The firmware always emits a PPS_YEAR immediately before the genuine
            # PPS_SECOND at a subrun boundary (hit_buf_reset -> hit_buf_save_pps(1)
            # forces write_year=1). Flag it so the next PPS_SECOND is trusted as a
            # resync even though it jumps by the (multi-second) inter-subrun gap.
            state["saw_year"] = True

        elif (type_bits & OBJECT_MASK_PPS_SECOND) == OBJECT_CODE_PPS_SECOND:
            soy = word & 0x03ffffff
            # second-of-year is monotonic across the whole power-on lifetime
            # (including across subruns), so accept it when it steps forward by a
            # normal ~1 Hz amount, by a bounded multi-second inter-subrun readout
            # gap (the firmware may flush these boundary PPS_SECOND markers BEFORE
            # the PPS_YEAR, so we cannot rely on saw_year), OR by any positive
            # amount right after a PPS_YEAR. Anything else is a rolled hit whose
            # timer landed in 0xe0-0xe3 and carries a bogus second value.
            prev_soy = state["prev_soy"]
            if (prev_soy < 0 or
                    (state["saw_year"] and soy >= prev_soy) or
                    (1 <= soy - prev_soy <= MAX_PPS_GAP_S)):
                state["pps_count"] += (1 if prev_soy < 0 else soy - prev_soy)
                state["prev_soy"] = soy
                state["saw_year"] = False
                state["n_real_pps"] += 1
            else:
                # bogus "PPS": really a hit whose timer rolled into 0xe0-0xe3
                state["n_fake_pps"] += 1
                if (state["format_subtype"] == DATA_FORMAT_TIMESTAMP_TOT_ADCS and
                        index + 1 < nwords and looks_like_word2(getword(index + 1))):
                    state["n_rolled"] += 1
                    index = parse_hit(index, word)

        else:
            # any other object code (HEADER 0xe8, generic 0xf0, unknowns 0xe9..):
            # on these boards almost all are rolled hits, identified by a valid
            # word_2 following. Honor as a hit if so; otherwise ignore the word.
            if (state["format_subtype"] == DATA_FORMAT_TIMESTAMP_TOT_ADCS and
                    index + 1 < nwords and looks_like_word2(getword(index + 1))):
                state["n_rolled"] += 1
                index = parse_hit(index, word)

        index += 1

    arr = np.array(data, dtype=float) if data else np.empty((0, 5), dtype=float)
    span = 0.0 if len(arr) == 0 else float(arr[-1][0] - arr[0][0])
    diag = {
        "n_hits": state["n_hits"],
        "n_rolled": state["n_rolled"],
        "n_real_pps": state["n_real_pps"],
        "n_fake_pps": state["n_fake_pps"],
        "span_s": span,
    }
    if debug > 0:
        print("RECOVER[{0}]: {1}".format(infile, diag))
    return arr, diag


def main():
    args = sys.argv[1:]
    if not args:
        print("usage: python udaq_decoder_recover.py FILE.bin [--cobs]")
        return
    cobs = "--cobs" in args
    for f in [a for a in args if a != "--cobs"]:
        udaq_decode_recover(f, cobs_dec=cobs, debug=1)


if __name__ == "__main__":
    main()
