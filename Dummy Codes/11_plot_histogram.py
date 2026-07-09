#!/usr/bin/env python
"""Plot a microDAQ ADC histogram.

The input file has two whitespace-separated columns:
    <ADC bin>  <count>
spanning the full 12-bit range (0-4095).
"""
import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "histograms",
        nargs="*",
        default=[Path(__file__).with_name("high_gain_with_led.txt")],
        type=Path,
        help="One or more two-column histogram files (ADC bin, count). "
        "Multiple files are overlaid.",
    )
    parser.add_argument("-o", "--output", type=Path, help="Save figure instead of showing it.")
    parser.add_argument(
        "--linear",
        dest="log",
        action="store_false",
        help="Use a linear y-axis (default is log).",
    )
    parser.set_defaults(log=True)
    args = parser.parse_args()

    fig, ax = plt.subplots(figsize=(10, 5))

    xmin, xmax = np.inf, -np.inf
    for hist in args.histograms:
        bins, counts = np.loadtxt(hist, unpack=True)
        # Bins are unit-width; a step plot represents the histogram exactly and
        # keeps overlaid datasets readable.
        ax.step(bins, counts, where="mid", label=hist.stem)
        xmin, xmax = min(xmin, bins.min()), max(xmax, bins.max())

    ax.set_xlabel("ADC value")
    ax.set_ylabel("Counts")
    ax.set_title("high_gain")
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(1, 1000)
    if len(args.histograms) > 1:
        ax.legend()
    if args.log:
        ax.set_yscale("log")
    fig.tight_layout()

    if args.output:
        fig.savefig(args.output, dpi=150)
        print(f"Saved {args.output}")
    else:
        plt.show()


if __name__ == "__main__":
    main()
