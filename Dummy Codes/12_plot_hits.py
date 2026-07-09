#!/usr/bin/env python
"""Plot microDAQ hits-mode data decoded from a .bin file.

Default: overlaid ADC1 (high gain) charge histogram, log-y.
--adc selects the gain: 1=high, 2=med, 3=low.
--vs-time: ADC charge vs time, useful for checking the subruntime
           (large gaps in time mean the buffer filled before the subrun
           was stopped, i.e. subruntime is too long).

Requires: numpy, matplotlib
"""
import os
import argparse

import numpy as np
import matplotlib.pyplot as plt

from udaq_decoder import udaq_chargestamps


def stem(path):
    return os.path.splitext(os.path.basename(path))[0]


def main():
    p = argparse.ArgumentParser(description="Plot microDAQ hits-mode ADC1 data.")
    p.add_argument("binfiles", nargs="+", help="One or more decoded hit .bin files (overlaid).")
    p.add_argument("--adc", type=int, default=1,
                   help="ADC channel to histogram: 1=high, 2=med, 3=low gain (default 1)")
    p.add_argument("--vs-time", dest="vs_time", action="store_true",
                   help="Plot ADC charge vs time instead of a histogram.")
    p.add_argument("--time-dist", dest="time_dist", action="store_true",
                   help="Plot the event time distribution (events vs time since run start).")
    p.add_argument("--cobs", action="store_true",
                   help="COBS-decode the .bin first (if not already decoded).")
    p.add_argument("-o", "--output", help="Save figure instead of showing it.")
    p.add_argument("--linear", action="store_true",
                   help="Use a linear y-axis (default is log, histogram only).")
    args = p.parse_args()
    log = not args.linear
    adc = args.adc   # column: 1=adc1(high), 2=adc2(med), 3=adc3(low)

    fig, ax = plt.subplots(figsize=(10, 5))

    if args.time_dist:
        ax.set(xlabel="time since run start [s]", ylabel="events / bin",
               title="hits — event time distribution")
        for binf in args.binfiles:
            hits = udaq_chargestamps(binf, cobs_dec=args.cobs)
            ts = hits[hits[:, 4] == 0][:, 0]
            if len(ts) == 0:
                continue
            ts = ts - ts.min()   # relative to this board's first hit
            tmax = max(ts.max(), np.finfo(float).eps)
            ax.hist(ts, bins=np.linspace(0, tmax, 101), histtype="step", label=stem(binf))
    elif args.vs_time:
        ax.set(xlabel="time [s]", ylabel="ADC{0} charge".format(adc), title="hits")
        for binf in args.binfiles:
            hits = udaq_chargestamps(binf, cobs_dec=args.cobs)
            real = hits[hits[:, 4] == 0]
            ax.scatter(real[:, 0], real[:, adc], s=4, label=stem(binf))
    else:
        ax.set(xlabel="ADC{0} charge".format(adc), ylabel="Counts", title="hits")
        if log:
            ax.set_yscale("log")
        for binf in args.binfiles:
            hits = udaq_chargestamps(binf, cobs_dec=args.cobs)
            charge = hits[hits[:, 4] == 0][:, adc]
            # 12-bit ADC range, unit-ish bins; stairstep keeps overlays readable
            ax.hist(charge, bins=np.linspace(0, 4096, 257), histtype="step", label=stem(binf))
        if log:
            ax.set_ylim(1, None)

    if len(args.binfiles) > 1:
        ax.legend()

    fig.tight_layout()
    if args.output is not None:
        fig.savefig(args.output, dpi=150)
        print("Saved {0}".format(args.output))
    else:
        plt.show()


if __name__ == "__main__":
    main()
