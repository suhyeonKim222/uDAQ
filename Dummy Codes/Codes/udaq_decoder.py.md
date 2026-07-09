#!/usr/bin/env python
"""Decode uDAQ-Lite hit-buffer binary dumps into chargestamps.

Returns hits as a NumPy array with columns (t, high, med, low, cputrig).

Requires: numpy
"""
import argparse

import numpy as np


# object type codes
OBJECT_CODE_PPS_SECOND  = 0xe0
OBJECT_CODE_PPS_YEAR    = 0xe4
OBJECT_CODE_TRIG_CONFIG = 0xe5
OBJECT_CODE_DATA_FORMAT = 0xe6
OBJECT_CODE_PAGE_END    = 0xe7
OBJECT_CODE_HEADER      = 0xe8
OBJECT_CODE_GENERIC     = 0xf0

OBJECT_MASK_PPS_SECOND  = 0xfc
OBJECT_MASK_GENERIC     = 0xf0

STATUS_CPUTRIG_ACTIVE   = 1 << 5

DATA_FORMAT_TIMESTAMP              = 1
DATA_FORMAT_TIMESTAMP_TOT_ADCS     = 2
DATA_FORMAT_TIMESTAMP_TOT_ALL_CCRS = 3

N_ADCS = 3  # number of adcs to expect

# Physical gain of each ADC index (uDAQ-Lite). Hits store a 4-bit index per
# recorded value; map it to a gain rather than assuming recorded order.
ADC_INDEX_HIGH = 0
ADC_INDEX_MED  = 2
ADC_INDEX_LOW  = 12


# map a recorded (adc_index, value) onto the (high, med, low) gains
def assign_gain(idx, val, high, med, low):
    if idx == ADC_INDEX_HIGH:
        high = float(val)
    elif idx == ADC_INDEX_MED:
        med = float(val)
    elif idx == ADC_INDEX_LOW:
        low = float(val)
    return high, med, low


# pretty print a word as hex bytes (matches the python phex)
def phex(word):
    h = format(word, "08x")
    return "{0} {1} {2} {3}".format(h[0:2], h[2:4], h[4:6], h[6:8])


# Decode a single COBS frame (delimiter not present in input).
def cobs_decode_frame(cdata):
    out = bytearray()
    n = len(cdata)
    idx = 0
    if n > 0:
        while True:
            length = cdata[idx]
            idx += 1
            for _ in range(length - 1):
                if idx >= n:
                    break
                out.append(cdata[idx])
                idx += 1
            if length < 0xff and idx < n:
                out.append(0x00)
            if idx >= n:
                break
    return bytes(out)


# De-frame and COBS-decode a binary dump (matches the python cobsDecode).
def cobsDecode(binary, debug=0):
    binary = bytes(binary)
    markers = [i for i, b in enumerate(binary) if b == 0x00]
    if debug > 0:
        print("COBS: found", len(markers) / 2, "frames")

    alldata = bytearray()
    for i in range(0, len(markers) - 1, 2):
        fstart = markers[i]
        fstop = markers[i + 1]

        cdata = binary[fstart + 1:fstop]
        data = cobs_decode_frame(cdata)

        # skip "number of messages" frame
        if len(data) == 5:
            if debug > 0:
                print("COBS: skipping message frame -->", list(data))
            continue

        # skip "OK" frame
        if b"OK" in data:
            if debug > 0:
                print('COBS: skipping "OK" frame -->', list(data))
            continue

        # strip the BusID (first byte) and checksum (trailing 2 bytes)
        alldata += data[1:-2]
    return bytes(alldata)


# Decode one binary file into an (N, 5) array of (t, high, med, low, cputrig).
def udaq_decode(infile, skip_bytes=0, debug=0, no_pps=False, cobs_dec=False):
    with open(infile, "rb") as f:
        binout = f.read()

    if cobs_dec:
        binout = cobsDecode(binout, debug=1)

    # remove "OK" bytes if they still exist
    if len(binout) >= 4 and b"OK" in binout[-4:]:
        print('INFO: cutting out "OK" bytes -->', list(binout[-4:]))
        binout = binout[:-4]

    if skip_bytes > 0:
        print("INFO: skipping first {0} bytes".format(skip_bytes))
        binout = binout[skip_bytes:]

    nwords = len(binout) / 4
    if nwords != np.floor(nwords):
        extra = int((nwords - np.floor(nwords)) * 4)
        if debug > 0:
            print("WARNING: Number of bytes not a factor of 4. {0} extra bytes".format(extra))
    nwords = int(np.floor(nwords))

    # little-endian uint32 words; truncate any trailing partial word
    words = np.frombuffer(binout[:nwords * 4], dtype="<u4")

    def getword(i):
        return int(words[i])

    data = []

    year = 0
    prev_year = 0
    pps = 0
    prev_pps = 0
    format_subtype = 0
    cputrig = 0
    t0 = 0.0
    t1 = 0.0

    time_errors = 0
    type_errors = 0
    nadc_errors = 0
    miss_errors = 0
    vals_errors = 0
    lbmo_errors = 0

    # skip first TIMESTAMP_TOT_ADCS because it always has
    # wrong values, probably a firmware initialization bug
    skip_first_hit = True

    index = 0
    while index < nwords:
        word = getword(index)
        type_bits = (word >> 24) & 0xff

        # clock ticks sometimes roll into generic space
        if type_bits < 0xe0 or (type_bits & OBJECT_MASK_GENERIC) == OBJECT_CODE_GENERIC:

            t = ((float(word) * 25.0) / 72.0) / 1.0e9
            t1 = t + pps
            if t0 > t1:
                if debug > 0:
                    print("WARNING: non-linear time t1-t0 =", t1 - t0)
                time_errors += 1
            t0 = t1

            if format_subtype == DATA_FORMAT_TIMESTAMP:
                if debug > 0:
                    print("{0} [{1}] TIMESTAMP - should never see these".format(phex(word), index))

            elif format_subtype == DATA_FORMAT_TIMESTAMP_TOT_ADCS:
                # charges are assigned by ADC index (see assign_gain); -1 = not recorded
                tot = -1
                high = -1.0
                med = -1.0
                low = -1.0
                n_adcs = 0
                valid = True

                if debug > 2:
                    print("{0} [{1}] TIMESTAMP_TOT_ADCS : {2}".format(phex(word), index, t1))

                # word_2: n_adcs, ToT, and the first (index, value)
                if index + 1 < nwords:
                    index += 1
                    word = getword(index)
                    n_adcs = (word >> 28) & 0xf
                    tot = (word >> 16) & 0xfff
                    high, med, low = assign_gain((word >> 12) & 0xf, word & 0xfff,
                                                 high, med, low)
                else:
                    miss_errors += 1
                    valid = False

                # word_3: up to two more (index, value) pairs (ascending-index order)
                if n_adcs > 1 and index + 1 < nwords:
                    index += 1
                    word = getword(index)
                    high, med, low = assign_gain((word >> 28) & 0xf, (word >> 16) & 0xfff,
                                                 high, med, low)
                    if n_adcs > 2:
                        high, med, low = assign_gain((word >> 12) & 0xf, word & 0xfff,
                                                     high, med, low)

                # this board has N_ADCS channels; anything else is buffer corruption
                if n_adcs < 1 or n_adcs > N_ADCS:
                    nadc_errors += 1
                    if debug > 0:
                        print("WARNING: n_adcs =", n_adcs)
                    valid = False

                if skip_first_hit:
                    skip_first_hit = False
                elif valid:
                    # tuple: (time, high-gain, med-gain, low-gain, cputrig)
                    data.append((t1, high, med, low, float(cputrig)))

            elif format_subtype == DATA_FORMAT_TIMESTAMP_TOT_ALL_CCRS:
                if debug > 0:
                    print("{0} [{1}] TIMESTAMP_TOT_ALL_CCRS - should never see these".format(phex(word), index))
                index += 17

            else:
                if debug > 0:
                    print("{0} [{1}] unknown format_subtype {2}".format(phex(word), index, format_subtype))
                type_errors += 1

        elif type_bits == OBJECT_CODE_PPS_YEAR:
            year = word & 0xffff
            if abs(year - prev_year) > 1 and prev_year != 0:
                if debug > 0:
                    print("WARNING: year changed by", year - prev_year, "years")
            prev_year = year
            if debug > 1:
                print("{0} [{1}] PPS_YEAR : {2}".format(phex(word), index, year))

        elif (type_bits & OBJECT_MASK_PPS_SECOND) == OBJECT_CODE_PPS_SECOND:
            if no_pps:
                pps += 1
            else:
                pps = word & 0x03ffffff
            if abs(pps - prev_pps) > 1 and prev_pps != 0:
                if debug > 0:
                    print("WARNING: pps changed by", pps - prev_pps, "seconds")
            prev_pps = pps
            if debug > 1:
                print("{0} [{1}] PPS_SECOND : {2}".format(phex(word), index, pps))

        elif type_bits == OBJECT_CODE_DATA_FORMAT:
            format_subtype = (word & 0x00ff0000) >> 16
            detail = word & 0xffff
            if debug > 1:
                print("{0} [{1}] DATA_FORMAT : subtype={2} detail={3}".format(phex(word), index, format_subtype, detail))

        elif type_bits == OBJECT_CODE_TRIG_CONFIG:
            cputrig = 1 if (word & STATUS_CPUTRIG_ACTIVE) != 0 else 0
            if debug > 1:
                print("{0} [{1}] CPUTRIG : {2}".format(phex(word), index, cputrig))
            # skip the following word
            index += 1
            word = getword(index)
            if debug > 1:
                print("{0} [{1}] skipped word after cpu trig".format(phex(word), index))

        elif type_bits == OBJECT_CODE_HEADER:
            num_words = (word >> 10) & 0x3fff
            status = (word >> 8) & 0x3
            sid = word & 0xff
            if debug > 1:
                print("{0} [{1}] HEADER : nwords={2} status={3} sid={4}".format(phex(word), index, num_words, status, sid))
            if status == 0:
                if debug > 0:
                    print("INFO: Start of Stream flagged")
            elif status == 2:
                lbmo_errors += 1
                if debug > 1:
                    print("WARNING: buffer overflow")
            elif status == 3:
                if debug > 0:
                    print("INFO: End of Stream flagged")

        elif (type_bits & OBJECT_MASK_GENERIC) == OBJECT_CODE_GENERIC:
            # these look like clock-tick rollovers from 0xe0
            if debug > 0:
                print("{0} [{1}] OBJECT_CODE_GENERIC - skipping".format(phex(word), index))
            type_errors += 1

        else:
            if debug > 0:
                print("{0} [{1}] unknown object type - skipping".format(phex(word), index))
            type_errors += 1

        index += 1

    if debug > 0:
        if time_errors > 0:
            print("WARNING: non-linear time errors =", time_errors)
        if nadc_errors > 0:
            print("WARNING: n adcs > 3 errors =", nadc_errors)
        if miss_errors > 0:
            print("WARNING: missing adc errors =", miss_errors)
        if type_errors > 0:
            print("WARNING: object type errors =", type_errors)
        if vals_errors > 0:
            print("WARNING: -1 charge errors =", vals_errors)
        if lbmo_errors > 0:
            print("WARNING: buffer overflows =", lbmo_errors)

    if data:
        return np.array(data, dtype=float)
    return np.empty((0, 5), dtype=float)


# Decode one or more files into a single time-ordered array of chargestamps.
def udaq_chargestamps(infiles, skip_bytes=0, debug=0, no_pps=False, cobs_dec=False):
    if isinstance(infiles, str):
        infiles = [infiles]
    parts = [udaq_decode(infile, skip_bytes=skip_bytes, debug=debug,
                         no_pps=no_pps, cobs_dec=cobs_dec) for infile in infiles]
    if parts:
        return np.vstack(parts)
    return np.empty((0, 5), dtype=float)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("infiles", nargs="+", help="file name(s)")
    p.add_argument("--skip", type=int, default=0, help="skip X bytes at beginning")
    p.add_argument("--debug", type=int, default=0, help="debug output level [0-3]")
    p.add_argument("--nopps", action="store_true", help="if no PPS to udaq")
    p.add_argument("--cobs", action="store_true", help="cobs decode the data")
    args = p.parse_args()

    data = udaq_chargestamps(args.infiles,
                             skip_bytes=args.skip,
                             debug=args.debug,
                             no_pps=args.nopps,
                             cobs_dec=args.cobs)

    events = len(data)
    if events > 0:
        duration = round(float(data[-1][0] - data[0][0]), 1)
        if duration > 0:
            rate = round(events / duration, 1)
            print("{0} events in {1} seconds = {2} Hz".format(events, duration, rate))
        else:
            print("{0} events in {1} seconds".format(events, duration))
    else:
        print("0 events")


if __name__ == "__main__":
    main()
