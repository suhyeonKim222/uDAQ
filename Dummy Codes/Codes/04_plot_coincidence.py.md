#!/usr/bin/env python
"""Synchronize two simultaneously-acquired uDAQ hit datasets and plot coincidences.

The two boards are NO_PPS_INPUT, so they run on independent free-running clocks
with an unknown constant offset (plus slow drift). This script:
  1. decodes both boards' .bin files (recovery decoder -- essential for these boards),
  2. determines the constant time offset from the data via a delta-t peak,
  3. flags hits that are time-coincident within a window (default 100 ns),
and produces these figures:
  *_offset.png   : how the offset is determined (coarse + fine delta-t histograms)
  *_adc<N>.png   : ADC<N> spectra, one per requested ADC (default ADC1 and ADC2):
                   each board's full spectrum and its coincident-only spectrum
  *_time.png     : event time distribution since the start of the run (all + coincident)

Requires: numpy, matplotlib
"""
import os, glob, json, argparse, warnings
import numpy as np
import matplotlib.pyplot as plt

from udaq_decoder_recover import udaq_decode_recover

HERE = os.path.dirname(os.path.abspath(__file__))


# newest run_* directory under runs_dual/
def latest_rundir():
    base = os.path.join(HERE, "runs_dual")
    runs = sorted(d for d in glob.glob(os.path.join(base, "run_*")))
    if not runs:
        raise RuntimeError("no runs found under {0}".format(base))
    return runs[-1]


# (tag, bin_path) for each board, in json order
def board_bins(rundir):
    jsons = sorted(glob.glob(os.path.join(rundir, "*.json")))
    if jsons:
        with open(jsons[0]) as f:
            info = json.load(f)
        pairs = [(tag, os.path.join(rundir, b["bin_file"])) for tag, b in info["boards"].items()]
        return sorted(pairs, key=lambda p: p[0])
    # fallback: glob the bins, tag = the piece between the last '_' and '.bin'
    bins = sorted(glob.glob(os.path.join(rundir, "*.bin")))
    return [(os.path.splitext(os.path.basename(b))[0][-8:], b) for b in bins]


# decode one board once: sorted hit times + matching ADC charges for each
# requested ADC (non-cputrig hits only). Returns (times, dict(adc -> charges)).
def load_board(binf, adcs):
    # recover decoder: unwraps the free-running timer across its 1.49 s rollover
    # and keeps the absolute-second anchor continuous across subrun boundaries,
    # so the inter-board offset stays constant from subrun to subrun.
    hits, _ = udaq_decode_recover(binf)
    real = hits[hits[:, 4] == 0]
    t = real[:, 0]
    p = np.argsort(t)
    # column a holds adc a: 1=high, 2=med, 3=low
    charges = {a: real[:, a][p] for a in adcs}
    return t[p], charges


# Collapse same-board bursts: a uDAQ can fire a cluster of afterpulse hits (many
# at ~the same timestamp) for one real pulse, which would otherwise inflate (and
# desymmetrize) the coincidence count. Merge hits separated by <= `gap` into one
# event at the first hit's time, keeping the max charge (the afterpulses are
# charge-less; the real pulse carries the charge). `gap <= 0` disables.
def dedup_bursts(t, charges, gap=1e-6):
    if gap <= 0 or len(t) == 0:
        return t, charges
    # a new burst starts wherever the gap to the previous hit exceeds `gap`
    starts = np.concatenate(([0], np.nonzero(np.diff(t) > gap)[0] + 1))
    ct = t[starts]
    cc = {k: np.maximum.reduceat(a, starts) for k, a in charges.items()}
    return ct, cc


# Determine the constant clock offset (R - G) from the data, in one pass.
#
# Histogram every pair's dt = tr - tg in `bin`-wide bins (= the coincidence
# window) over [-maxoff, +maxoff]. Real coincidences pile into one bin at the
# true offset; accidentals are flat. The tallest bin is the offset.
# Returns (offset, bin_centers, counts).
def find_offset(tg, tr, maxoff=2.0, bin=100e-9):
    npairs = len(tg) * len(tr)
    if npairs > 5e8:
        warnings.warn("large pair count ({0}); offset scan may be slow".format(npairs))

    half = int(round(maxoff / bin))
    nb = 2 * half + 1
    counts = np.zeros(nb, dtype=np.int64)

    tr = np.asarray(tr)
    tg = np.asarray(tg)
    # chunk over tg so the pairwise (chunk x len(tr)) array stays bounded
    chunk = 4096
    for s in range(0, len(tg), chunk):
        x = tg[s:s + chunk][:, None]
        dt = tr[None, :] - x
        m = (dt >= -maxoff) & (dt <= maxoff)
        idx = np.rint(dt[m] / bin).astype(np.int64) + half
        np.add.at(counts, idx, 1)

    offset = (int(np.argmax(counts)) - half) * bin
    centers = (np.arange(nb) - half) * bin
    return offset, centers, counts


# Mask of hits in `a` (sorted) that have a partner in `b` (sorted) within `window`.
# `bshift` is subtracted from b before comparing (so both are on board-a's clock).
def coincident_mask(ta, tb, window, bshift=0.0):
    ta = np.asarray(ta)
    shifted = np.asarray(tb) - bshift   # still sorted (constant shift)
    lo = np.searchsorted(shifted, ta - window, side="left")
    hi = np.searchsorted(shifted, ta + window, side="right")
    return hi > lo


def main():
    p = argparse.ArgumentParser(description="Synchronize two uDAQs and plot time-coincident ADC spectra.")
    p.add_argument("rundir", nargs="?", default="",
                   help="run_* directory under runs_dual/ (default: newest)")
    p.add_argument("--window", type=float, default=100.0,
                   help="coincidence window in ns: events within this of each other are coincident (default 100)")
    p.add_argument("--max-offset", dest="max_offset", type=float, default=2.0,
                   help="max |clock offset| to scan, in seconds (default 2.0)")
    p.add_argument("--adc", type=int, nargs="+", default=[1, 2],
                   help="ADC channel(s) to histogram, one spectrum plot each: 1=high, 2=med, 3=low gain (default: 1 2)")
    p.add_argument("--dedup-gap", dest="dedup_gap", type=float, default=1.0,
                   help="collapse same-board bursts separated by < this many us into one event (0 disables; default 1.0)")
    p.add_argument("--offset-threshold", dest="offset_threshold", type=float, default=0.0,
                   help="only use events with ADC charge >= this value when determining the clock offset (default 0 = use all)")
    p.add_argument("-o", "--output", help="output path prefix (writes <prefix>_offset.png and <prefix>_adc.png)")
    args = p.parse_args()

    rundir = latest_rundir() if not args.rundir else args.rundir
    window = args.window * 1e-9
    adcs = args.adc
    print("INFO: run = {0}".format(rundir))

    bins = board_bins(rundir)
    if len(bins) != 2:
        raise RuntimeError("expected 2 boards, found {0}".format(len(bins)))
    (tagG, binG), (tagR, binR) = bins[0], bins[1]

    tg, cg = load_board(binG, adcs)
    tr, cr = load_board(binR, adcs)
    nraw_g, nraw_r = len(tg), len(tr)

    # collapse same-board afterpulse bursts before matching
    gap = args.dedup_gap * 1e-6
    tg, cg = dedup_bursts(tg, cg, gap=gap)
    tr, cr = dedup_bursts(tr, cr, gap=gap)
    print("INFO: {0}: {1} hits -> {2} events | {3}: {4} hits -> {5} events  (dedup gap {6} us)".format(
        tagG, nraw_g, len(tg), tagR, nraw_r, len(tr), args.dedup_gap))

    # the offset and coincidence are purely time-based (ADC-independent); the
    # optional offset threshold uses the first requested ADC's charge.
    # determine the offset using only events whose charge clears the threshold
    # (high-charge events give a cleaner delta-t peak); the coincidence masks and
    # spectra below still use the full event lists.
    adc_ref = adcs[0]
    ag_ref, ar_ref = cg[adc_ref], cr[adc_ref]
    othr = args.offset_threshold
    tg_off = tg[ag_ref >= othr] if othr > 0 else tg
    tr_off = tr[ar_ref >= othr] if othr > 0 else tr
    if othr > 0:
        print("INFO: offset uses ADC{0} >= {1}: {2}={3}/{4}, {5}={6}/{7} events".format(
            adc_ref, othr, tagG, len(tg_off), len(tg), tagR, len(tr_off), len(tr)))

    offset, dtc, dtv = find_offset(tg_off, tr_off, maxoff=args.max_offset, bin=window)
    print("INFO: time offset ({0} - {1}) = {2} s".format(tagR, tagG, round(offset, 9)))

    # coincidence masks (compare on G's clock: shift R by -offset)
    g_coinc = coincident_mask(tg, tr, window, bshift=offset)
    r_coinc = coincident_mask(tr, tg, window, bshift=-offset)
    print("INFO: coincident hits within +/-{0} ns: {1}={2}, {3}={4}".format(
        args.window, tagG, int(g_coinc.sum()), tagR, int(r_coinc.sum())))

    # ADC values of the coincident events going into the ADC spectrum histograms
    for a in adcs:
        print("INFO: {0} coincident ADC{1} values: {2}".format(tagG, a, cg[a][g_coinc]))
        print("INFO: {0} coincident ADC{1} values: {2}".format(tagR, a, cr[a][r_coinc]))

    # ---- Plot 1: how the offset is determined ----
    fig1, (ax1a, ax1b) = plt.subplots(1, 2, figsize=(11, 4.5))
    ax1a.set(xlabel="{0} - {1}  dt [s]".format(tagR, tagG), ylabel="pair counts",
             title="dt over full +/-{0} s scan".format(args.max_offset))
    ax1a.set_yscale("log")
    ax1a.step(dtc, np.maximum(dtv, 1), where="mid")
    ax1a.axvline(offset, color="red", linestyle="--")

    # zoom to +/-50 bins (+/-50 windows) around the peak
    nbin = len(dtv)
    pk = int(np.argmax(dtv))
    lo, hi = max(0, pk - 50), min(nbin - 1, pk + 50)
    sel = slice(lo, hi + 1)
    ax1b.set(xlabel="{0} - {1} - offset  [ns]".format(tagR, tagG), ylabel="pair counts",
             title="zoom - offset = {0} s".format(round(offset, 7)))
    ax1b.step((dtc[sel] - offset) * 1e9, dtv[sel], where="mid")
    ax1b.axvspan(-window * 1e9, window * 1e9, color="orange", alpha=0.25)
    ax1b.axvline(0.0, color="red", linestyle="--")
    fig1.tight_layout()

    # ---- Plot 2: ADC spectra, one figure per requested ADC ----
    # bin over the full 12-bit range but zoom x to where the data actually sits
    edges = np.linspace(0, 4096, 100)
    adc_figs = []
    for a in adcs:
        ag, ar = cg[a], cr[a]
        figA, axA = plt.subplots(figsize=(9, 5.5))
        axA.set(xlabel="ADC{0} charge".format(a), ylabel="Counts",
                title="ADC{0} spectra - all vs. time-coincident (+/-{1} ns)".format(a, args.window))
        axA.set_yscale("log")
        axA.hist(ag, bins=edges, histtype="step", label="{0} all".format(tagG))
        axA.hist(ag[g_coinc], bins=edges, histtype="step", label="{0} coincident".format(tagG))
        axA.hist(ar, bins=edges, histtype="step", label="{0} all".format(tagR))
        axA.hist(ar[r_coinc], bins=edges, histtype="step", label="{0} coincident".format(tagR))
        axA.set_ylim(0.9, None)
        xmax = float(np.concatenate([ag, ar]).max())
        axA.set_xlim(0, max(64, 1.05 * xmax))
        axA.legend()
        figA.tight_layout()
        adc_figs.append((a, figA))

    # ---- Plot 3: event time distribution since the start of the run ----
    # Put both boards on G's clock (shift R by -offset), then measure each event
    # relative to a common start t0 (the earliest event on either board).
    tg_sec = tg
    tr_sec = tr - offset
    t0 = min(tg_sec[0], tr_sec[0])
    tg_sec = tg_sec - t0
    tr_sec = tr_sec - t0

    fig3, ax3 = plt.subplots(figsize=(9, 5.5))
    ax3.set(xlabel="time since run start [s]", ylabel="events / bin",
            title="event time distribution - all vs. time-coincident (+/-{0} ns)".format(args.window))
    tmax = max(tg_sec.max(), tr_sec.max())
    tedges = np.linspace(0, max(tmax, np.finfo(float).eps), 149)
    ax3.hist(tg_sec, bins=tedges, histtype="step", label="{0} all".format(tagG))
    ax3.hist(tg_sec[g_coinc], bins=tedges, histtype="step", label="{0} coincident".format(tagG))
    ax3.hist(tr_sec, bins=tedges, histtype="step", label="{0} all".format(tagR))
    ax3.hist(tr_sec[r_coinc], bins=tedges, histtype="step", label="{0} coincident".format(tagR))
    ax3.legend()
    fig3.tight_layout()

    # ---- output ----
    prefix = args.output if args.output is not None else os.path.join(rundir, os.path.basename(rundir))
    outpaths = []
    f1 = prefix + "_offset.png"
    fig1.savefig(f1, dpi=150)
    outpaths.append(f1)
    for a, figA in adc_figs:
        fa = prefix + "_adc{0}.png".format(a)
        figA.savefig(fa, dpi=150)
        outpaths.append(fa)
    f3 = prefix + "_time.png"
    fig3.savefig(f3, dpi=150)
    outpaths.append(f3)
    for pth in outpaths:
        print("Saved {0}".format(pth))
    if args.output is None:
        plt.show()


if __name__ == "__main__":
    main()
