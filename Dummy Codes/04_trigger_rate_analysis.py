#!/usr/bin/env python
"""
trigger_rate_analysis.py

Post-processes runs already taken with 01_udaq_hitbuffer.py to:
  (1) compute the TOTAL (global) trigger rate of each run
  (2) extract and plot trigger rate vs. discriminator threshold

It does NOT talk to the uDAQ: it only reads the .bin and .json files in
the runs/ folder. That makes it safe -- it never touches the SiPM bias.

Usage:
    python trigger_rate_analysis.py                # scan ./runs and plot
    python trigger_rate_analysis.py -r runs        # different folder
    python trigger_rate_analysis.py --run 5        # detail of a single run
    python trigger_rate_analysis.py --plot total   # plot total rate (default: real)

IMPORTANT: for "rate vs. threshold" to be meaningful, take several runs
varying ONLY the -d (threshold) and keeping -v (bias) fixed.
"""

import os
import glob
import json
import argparse
import matplotlib.pyplot as plt
from udaq_decoder import udaqChargestamps


def compute_run_rates(run_dir):
    """Return a dict with counts and rates for a single run, or None on failure."""
    run_name = os.path.basename(run_dir.rstrip('/'))
    bin_file = os.path.join(run_dir, run_name + '.bin')
    json_file = os.path.join(run_dir, run_name + '.json')

    if not os.path.exists(bin_file):
        print('WARNING: no .bin in {0}, skipping'.format(run_dir))
        return None

    # --- run info (threshold, voltage, livetime) from the json ---
    info = {}
    if os.path.exists(json_file):
        with open(json_file) as f:
            info = json.load(f)

    # livetime = sum of the active subrun times.
    # HONEST estimate: it ignores the stop/dump/restart downtime (which is
    # NOT livetime) and any early stops due to a full buffer. The firmware
    # tracks its own, more exact "duration", but 01_udaq_hitbuffer.py only
    # saves the LAST subrun's value (an overwrite bug), so we estimate here.
    # For comparing the SHAPE of rate-vs-threshold it does not matter,
    # because livetime is ~constant across runs.
    subruntime = info.get('subruntime')
    subruns = info.get('subruns')
    if subruntime and subruns:
        livetime = float(subruntime) * float(subruns)
    else:
        livetime = float(info.get('runtime', 0)) or None

    # --- decode the binary and count hits ---
    try:
        hits = udaqChargestamps(bin_file)
    except Exception as e:
        print('ERROR decoding {0}: {1}'.format(bin_file, e))
        return None

    n_total = len(hits)
    n_cpu = sum(1 for h in hits if h[4] == 1)   # hit[4]==1 -> cpu trigger (pedestal)
    n_real = n_total - n_cpu                     # hit[4]==0 -> real discriminator hit

    if not livetime or livetime <= 0:
        print('WARNING: unknown livetime in {0}, rate = N/A'.format(run_name))
        rate_total = rate_real = rate_cpu = None
    else:
        rate_total = n_total / livetime
        rate_real = n_real / livetime
        rate_cpu = n_cpu / livetime

    return {
        'run': run_name,
        'threshold': info.get('threshold'),
        'voltage': info.get('voltage'),
        'livetime': livetime,
        'n_total': n_total,
        'n_real': n_real,
        'n_cpu': n_cpu,
        'rate_total': rate_total,
        'rate_real': rate_real,
        'rate_cpu': rate_cpu,
    }


def print_run(r):
    print('\n=== {0} ==='.format(r['run']))
    print('  threshold (dac): {0}'.format(r['threshold']))
    print('  bias (auxdac)  : {0}'.format(r['voltage']))
    print('  livetime (s)   : {0}'.format(r['livetime']))
    print('  total hits     : {0}'.format(r['n_total']))
    print('  real hits      : {0}'.format(r['n_real']))
    print('  cpu triggers   : {0}'.format(r['n_cpu']))
    if r['rate_total'] is not None:
        print('  --> TOTAL RATE : {0:.2f} Hz'.format(r['rate_total']))
        print('  --> real rate  : {0:.2f} Hz'.format(r['rate_real']))
        print('  --> cpu rate   : {0:.2f} Hz  (should be ~constant across runs)'.format(r['rate_cpu']))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('-r', '--runsdir', default='runs',
                    help='folder holding the run_XXXXXXX subfolders (default: runs)')
    ap.add_argument('--run', type=int, default=None,
                    help='number of a single run to show its detail')
    ap.add_argument('--plot', choices=['real', 'total'], default='real',
                    help="which rate to plot vs. threshold (default: real)")
    args = ap.parse_args()

    # --- single-run detail mode (answers question 1) ---
    if args.run is not None:
        run_name = 'run_{0:07d}'.format(args.run)
        res = compute_run_rates(os.path.join(args.runsdir, run_name))
        if res:
            print_run(res)
        return

    # --- scan all runs ---
    run_dirs = sorted(glob.glob(os.path.join(args.runsdir, 'run_*')))
    if not run_dirs:
        print('No runs found in {0}/'.format(args.runsdir))
        return

    results = []
    for d in run_dirs:
        res = compute_run_rates(d)
        if res:
            results.append(res)

    # --- summary table ---
    print('\n{0:<14} {1:>10} {2:>8} {3:>10} {4:>12} {5:>12}'.format(
        'run', 'threshold', 'bias', 'livetime', 'rate_total', 'rate_real'))
    print('-' * 72)
    for r in results:
        print('{0:<14} {1:>10} {2:>8} {3:>10} {4:>12} {5:>12}'.format(
            r['run'],
            str(r['threshold']) if r['threshold'] is not None else '?',
            str(r['voltage']) if r['voltage'] is not None else '?',
            '{0:.1f}'.format(r['livetime']) if r['livetime'] else '?',
            '{0:.1f}'.format(r['rate_total']) if r['rate_total'] is not None else 'N/A',
            '{0:.1f}'.format(r['rate_real']) if r['rate_real'] is not None else 'N/A',
        ))

    # warn if bias was not constant (it confounds the curve)
    biases = set(r['voltage'] for r in results if r['voltage'] is not None)
    if len(biases) > 1:
        print('\n!! NOTE: more than one bias value in these runs {0}.'.format(sorted(biases)))
        print('   Rate vs. threshold is only valid at FIXED bias. Filter by bias.')

    # --- rate vs. threshold (answers question 2) ---
    key = 'rate_' + args.plot
    pts = [(r['threshold'], r[key]) for r in results
           if r['threshold'] is not None and r[key] is not None]
    if len(pts) < 2:
        print('\nYou need >=2 runs with different thresholds to plot rate vs. threshold.')
        return

    pts.sort()  # sort by threshold
    thr = [p[0] for p in pts]
    rate = [p[1] for p in pts]

    plt.figure(figsize=(8, 5))
    plt.plot(thr, rate, 'o-')
    # plt.yscale('log')              # noise/dark rate climbs exponentially -> log makes it readable
    plt.gca().invert_xaxis()       # lower threshold = more sensitive, on the right
    plt.xlabel('Discriminator threshold (dac counts)')
    plt.ylabel('Trigger rate {0} (Hz)'.format(args.plot))
    plt.title('Rate vs. Threshold -- operate on the plateau, before the blow-up')
    plt.grid(True, which='both', alpha=0.3)
    plt.tight_layout()
    plt.show()


if __name__ == '__main__':
    main()
