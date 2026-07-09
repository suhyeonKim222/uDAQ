#!/usr/bin/env python
"""Synchronize two simultaneously-acquired uDAQ hit datasets and plot coincidences."""
import os
import glob
import json
import argparse
import warnings
import time

import numpy as np
import matplotlib.pyplot as plt

from udaq_decoder_recover import udaq_decode_recover

HERE = os.path.dirname(os.path.abspath(__file__))

def latest_rundir():
    base = os.path.join(HERE, "runs_dual")
    runs = sorted(d for d in glob.glob(os.path.join(base, "run_*")))
    if not runs:
        raise RuntimeError("no runs found under {0}".format(base))
    return runs[-1]

def board_bins(rundir):
    jsons = sorted(glob.glob(os.path.join(rundir, "*.json")))
    if jsons:
        with open(jsons[0]) as f:
            info = json.load(f)
        pairs = [(tag, os.path.join(rundir, b["bin_file"])) for tag, b in info["boards"].items()]
        return sorted(pairs, key=lambda p: p[0])
    bins = sorted(glob.glob(os.path.join(rundir, "*.bin")))
    return [(os.path.splitext(os.path.basename(b))[0][-8:], b) for b in bins]

def load_board(binf, adcs):
    hits, _ = udaq_decode_recover(binf)
    real = hits[hits[:, 4] == 0]
    t = real[:, 0]
    p = np.argsort(t)
    charges = {a: real[:, a][p] for a in adcs}
    return t[p], charges

def dedup_bursts(t, charges, gap=1e-6):
    if gap <= 0 or len(t) == 0:
        return t, charges
    starts = np.concatenate(([0], np.nonzero(np.diff(t) > gap)[0] + 1))
    ct = t[starts]
    cc = {k: np.maximum.reduceat(a, starts) for k, a in charges.items()}
    return ct, cc

def find_offset(tg, tr, maxoff=2.0, bin_w=100e-9):
    half = int(round(maxoff / bin_w))
    nb = 2 * half + 1
    counts = np.zeros(nb, dtype=np.int64)

    tr = np.asarray(tr)
    tg = np.asarray(tg)
    chunk = 4096
    
    for s in range(0, len(tg), chunk):
        x = tg[s:s + chunk][:, None]
        dt = tr[None, :] - x
        m = (dt >= -maxoff) & (dt <= maxoff)
        idx = np.rint(dt[m] / bin_w).astype(np.int64) + half
        np.add.at(counts, idx, 1)

    offset = (int(np.argmax(counts)) - half) * bin_w
    centers = (np.arange(nb) - half) * bin_w
    return offset, centers, counts

def coincident_mask(ta, tb, window, bshift=0.0):
    ta = np.asarray(ta)
    shifted = np.asarray(tb) - bshift 
    lo = np.searchsorted(shifted, ta - window, side="left")
    hi = np.searchsorted(shifted, ta + window, side="right")
    return hi > lo

def main():
    exec_times = {}
    t_total_start = time.time()

    p = argparse.ArgumentParser()
    p.add_argument("rundir", nargs="?", default="", help="run_* directory or just the run number (e.g., 5)")
    p.add_argument("--window", type=float, default=100.0)
    p.add_argument("--max-offset", dest="max_offset", type=float, default=2.0)
    p.add_argument("--adc", type=int, nargs="+", default=[1, 2])
    p.add_argument("--dedup-gap", dest="dedup_gap", type=float, default=1.0)
    p.add_argument("--offset-threshold", dest="offset_threshold", type=float, default=0.0)
    p.add_argument("--sample-ratio", dest="sample_ratio", type=float, default=0.1)
    p.add_argument("-o", "--output", help="output path prefix")
    args = p.parse_args()

    # Automatically resolve run directory if only a number is provided
    if not args.rundir:
        rundir = latest_rundir()
    elif args.rundir.isdigit():
        rundir = os.path.join(HERE, "runs_dual", f"run_{int(args.rundir):07d}")
    else:
        rundir = args.rundir

    window = args.window * 1e-9
    adcs = args.adc
    print("INFO: run = {0}".format(rundir))

    bins = board_bins(rundir)
    if len(bins) != 2:
        raise RuntimeError("expected 2 boards, found {0}".format(len(bins)))
    (tagG, binG), (tagR, binR) = bins[0], bins[1]

    t_step = time.time()
    tg, cg = load_board(binG, adcs)
    tr, cr = load_board(binR, adcs)
    print("INFO: {0}: {1} hits | {2}: {3} hits".format(tagR, len(tr), tagG, len(tg)))
    exec_times["Load Data"] = time.time() - t_step

    t_step = time.time()
    gap = args.dedup_gap * 1e-6
    tg, cg = dedup_bursts(tg, cg, gap=gap)
    tr, cr = dedup_bursts(tr, cr, gap=gap)
    exec_times["Dedup Bursts"] = time.time() - t_step

    t_step = time.time()
    adc_ref = adcs[0]
    ag_ref = cg[adc_ref] if adc_ref in cg else np.array([])
    ar_ref = cr[adc_ref] if adc_ref in cr else np.array([])
    othr = args.offset_threshold
    
    tg_off = tg[ag_ref >= othr] if othr > 0 and len(ag_ref) > 0 else tg
    tr_off = tr[ar_ref >= othr] if othr > 0 and len(ar_ref) > 0 else tr
    
    n_sample_g = max(1, int(len(tg_off) * args.sample_ratio))
    n_sample_r = max(1, int(len(tr_off) * args.sample_ratio))
    
    print(f"INFO: Calculating offset using {args.sample_ratio*100:.1f}% of data...")
    offset, dtc, dtv = find_offset(tg_off[:n_sample_g], tr_off[:n_sample_r], maxoff=args.max_offset, bin_w=window)
    print("INFO: time offset ({0} - {1}) = {2} s".format(tagG, tagR, offset))
    exec_times["Calc Offset"] = time.time() - t_step

    t_step = time.time()
    g_coinc = coincident_mask(tg, tr, window, bshift=offset)
    r_coinc = coincident_mask(tr, tg, window, bshift=-offset)
    exec_times["Coincident Mask"] = time.time() - t_step

    t_step = time.time()
    
    # 1. Offset Plot
    fig1, (ax1a, ax1b) = plt.subplots(1, 2, figsize=(11, 4.5))
    ax1a.set(xlabel="{0} - {1} dt [s]".format(tagR, tagG), ylabel="pair counts", title=f"dt scan (Sampled {args.sample_ratio*100:.1f}%)")
    ax1a.set_yscale("log")
    ax1a.step(dtc, np.maximum(dtv, 1), where="mid")
    ax1a.axvline(offset, color="red", linestyle="--")

    nbin = len(dtv)
    pk = int(np.argmax(dtv))
    lo, hi = max(0, pk - 50), min(nbin - 1, pk + 50)
    sel = slice(lo, hi + 1)
    ax1b.set(xlabel="{0} - {1} - offset [ns]".format(tagR, tagG), ylabel="pair counts", title="zoom - offset = {0} s".format(round(offset, 7)))
    ax1b.step((dtc[sel] - offset) * 1e9, dtv[sel], where="mid")
    ax1b.axvspan(-window * 1e9, window * 1e9, color="orange", alpha=0.25)
    ax1b.axvline(0.0, color="red", linestyle="--")
    fig1.tight_layout()

    outpaths = []
    prefix = args.output if args.output is not None else os.path.join(rundir, os.path.basename(rundir))

    # 2. Dual Scale ADC Plots (Linear & Log)
    edges = np.linspace(0, 4096, 100)
    for a in adcs:
        ag, ar = cg[a], cr[a]
        comb_arr = np.concatenate([ag, ar]) if len(ag) > 0 or len(ar) > 0 else np.array([])
        xmax = float(comb_arr.max()) if len(comb_arr) > 0 else 64.0
        
        for scale in ["log", "linear"]:
            figA, axA = plt.subplots(figsize=(9, 5.5))
            axA.set(xlabel=f"ADC{a} charge", ylabel=f"Counts ({scale})", title=f"ADC{a} spectra - all vs. coincident (+/-{args.window} ns)")
            
            if len(ag) > 0: axA.hist(ag, bins=edges, histtype="step", label=f"{tagG} all")
            if len(ag[g_coinc]) > 0: axA.hist(ag[g_coinc], bins=edges, histtype="step", label=f"{tagG} coincident")
            if len(ar) > 0: axA.hist(ar, bins=edges, histtype="step", label=f"{tagR} all")
            if len(ar[r_coinc]) > 0: axA.hist(ar[r_coinc], bins=edges, histtype="step", label=f"{tagR} coincident")
            
            if scale == "log":
                axA.set_yscale("log")
                axA.set_ylim(0.9, None)
            else:
                axA.set_ylim(0, None)
                
            axA.set_xlim(0, max(64, 1.05 * xmax))
            axA.legend()
            figA.tight_layout()
            
            fa = f"{prefix}_adc{a}_{scale}.png"
            figA.savefig(fa, dpi=150)
            outpaths.append(fa)
            plt.close(figA)

    # 3. Time Plot
    tg_sec = tg
    tr_sec = tr - offset
    if len(tg_sec) > 0 and len(tr_sec) > 0: t0 = min(tg_sec[0], tr_sec[0])
    elif len(tg_sec) > 0: t0 = tg_sec[0]
    elif len(tr_sec) > 0: t0 = tr_sec[0]
    else: t0 = 0.0

    if len(tg_sec) > 0: tg_sec = tg_sec - t0
    if len(tr_sec) > 0: tr_sec = tr_sec - t0

    fig3, ax3 = plt.subplots(figsize=(9, 5.5))
    ax3.set(xlabel="time since run start [s]", ylabel="events / bin", title="event time distribution (+/-{0} ns)".format(args.window))
    tmax_g = tg_sec.max() if len(tg_sec) > 0 else 0.0
    tmax_r = tr_sec.max() if len(tr_sec) > 0 else 0.0
    tmax = max(tmax_g, tmax_r)
    
    tedges = np.linspace(0, max(tmax, np.finfo(float).eps), 149)
    if len(tg_sec) > 0: ax3.hist(tg_sec, bins=tedges, histtype="step", label="{0} all".format(tagG))
    if len(tg_sec[g_coinc]) > 0: ax3.hist(tg_sec[g_coinc], bins=tedges, histtype="step", label="{0} coincident".format(tagG))
    if len(tr_sec) > 0: ax3.hist(tr_sec, bins=tedges, histtype="step", label="{0} all".format(tagR))
    if len(tr_sec[r_coinc]) > 0: ax3.hist(tr_sec[r_coinc], bins=tedges, histtype="step", label="{0} coincident".format(tagR))
    ax3.legend()
    fig3.tight_layout()
    exec_times["Plotting (Data)"] = time.time() - t_step

    # 4. Profile Plot
    fig4, ax4 = plt.subplots(figsize=(8, 5))
    steps = list(exec_times.keys())
    durations = list(exec_times.values())
    bars = ax4.bar(steps, durations, color='skyblue')
    ax4.set(ylabel="Time (seconds)", title="Execution Time Breakdown")
    ax4.set_ylim(0, max(durations) * 1.15 if durations else 1)
    
    for bar in bars:
        yval = bar.get_height()
        ax4.text(bar.get_x() + bar.get_width()/2, yval + (max(durations)*0.02), f'{yval:.2f}s', ha='center', va='bottom', fontsize=9)
    fig4.tight_layout()

    for fig_obj, suffix in [(fig1, "_offset.png"), (fig3, "_time.png"), (fig4, "_profile.png")]:
        f_path = prefix + suffix
        fig_obj.savefig(f_path, dpi=150)
        outpaths.append(f_path)
        plt.close(fig_obj)

    for pth in outpaths:
        print("Saved", pth)
    
    print(f"INFO: Total Execution Time = {time.time() - t_total_start:.2f} s")
    if args.output is None: plt.show()

if __name__ == "__main__":
    main()