#!/usr/bin/env python
import os, glob, json, argparse
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
from matplotlib.ticker import LogLocator
from udaq_decoder_recover import udaq_decode_recover

def load_board(binf):
    hits, _ = udaq_decode_recover(binf)
    real = hits[hits[:, 4] == 0]
    t = real[:, 0]
    return t[np.argsort(t)]

def dedup_bursts(t, gap=1e-6):
    if gap <= 0 or len(t) == 0: return t
    starts = np.concatenate(([0], np.nonzero(np.diff(t) > gap)[0] + 1))
    return t[starts]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-s", "--scan", type=int, required=True, help="Scan number to analyze")
    ap.add_argument("--gap", type=float, default=1000.0, help="Burst dedup gap in ns (<=0 disables). Default: 1000")
    ap.add_argument("--scale", type=str, choices=["log", "linear", "both"], default="both", help="Plot scale (default: both)")
    ap.add_argument("--no-smooth", action="store_true", help="Disable smoothing (removes lines in 1D, uses discrete points in 2D)")
    args = ap.parse_args()

    # --- 변경된 폴더 구조 참조 ---
    target_dir = f"run_scan_1pan_{args.scan}"
    
    if not os.path.isdir(target_dir):
        print(f"ERROR: Directory [{target_dir}] not found.")
        return

    data_records = []
    run_dirs = sorted(glob.glob(os.path.join(target_dir, "run_*")))
    print(f"INFO: Loading data from [{target_dir}]... This might take a while.")

    for rundir in run_dirs:
        jsons = glob.glob(os.path.join(rundir, "*.json"))
        if not jsons: continue
        with open(jsons[0]) as f: info = json.load(f)
        if "voltage" not in info or "disc" not in info: continue

        vol = info["voltage"]
        disc = info["disc"]
        runtime = info.get("time", 10.0)

        bins = sorted(glob.glob(os.path.join(rundir, "*.bin")))
        if len(bins) != 1: continue

        t = dedup_bursts(load_board(bins[0]), gap=args.gap * 1e-9)
        if len(t) == 0: continue

        single_rate = len(t) / runtime
        data_records.append((vol, disc, single_rate))

    if not data_records:
        print("ERROR: No valid data found to plot.")
        return

    V = np.array([r[0] for r in data_records])
    D = np.array([r[1] for r in data_records])
    R = np.array([r[2] for r in data_records])

    unique_v = sorted(list(set(V)))
    unique_d = sorted(list(set(D)))

    scales_to_plot = ["log", "linear"] if args.scale == "both" else [args.scale]
    ls = 'none' if args.no_smooth else '-'

    for current_scale in scales_to_plot:
        print(f"INFO: Generating plots for scale: {current_scale.upper()}")

        # Plot 1: Rate vs Discriminator
        plt.figure(figsize=(8, 6))
        for v in unique_v:
            mask = (V == v)
            d_vals = D[mask]
            r_vals = R[mask]
            sort_idx = np.argsort(d_vals)
            plt.plot(d_vals[sort_idx], r_vals[sort_idx], marker='o', linestyle=ls, label=f"{v} V")
        plt.title(f"Singles Rate vs Discriminator (Scan {args.scan} - {current_scale.capitalize()})")
        plt.xlabel("Discriminator (DAC)")
        plt.ylabel("Singles Rate (Hz)")
        if current_scale == "log": plt.yscale("log")
        plt.grid(True)
        plt.legend()
        plt.tight_layout()
        plt.savefig(os.path.join(target_dir, f"plot_1_rate_vs_disc_{current_scale}.png"), dpi=150)
        plt.close()

        # Plot 2: Rate vs Voltage
        plt.figure(figsize=(8, 6))
        for d in unique_d:
            mask = (D == d)
            v_vals = V[mask]
            r_vals = R[mask]
            sort_idx = np.argsort(v_vals)
            plt.plot(v_vals[sort_idx], r_vals[sort_idx], marker='s', linestyle=ls, label=f"Disc {d}")
        plt.title(f"Singles Rate vs Voltage (Scan {args.scan} - {current_scale.capitalize()})")
        plt.xlabel("Bias Voltage (V)")
        plt.ylabel("Singles Rate (Hz)")
        if current_scale == "log": plt.yscale("log")
        plt.grid(True)
        plt.legend()
        plt.tight_layout()
        plt.savefig(os.path.join(target_dir, f"plot_2_rate_vs_volt_{current_scale}.png"), dpi=150)
        plt.close()

        # Plot 3: Smooth 2D Heatmap (only meaningful with >1 voltage)
        if len(unique_v) > 1:
            plt.figure(figsize=(9, 7))

            if current_scale == "log":
                R_plot = np.clip(R, 1e-3, None)
                if args.no_smooth:
                    cntr = plt.scatter(V, D, c=R_plot, cmap='viridis', s=150, marker='s', norm=mcolors.LogNorm(vmin=min(R_plot), vmax=max(R_plot)))
                else:
                    cntr = plt.tricontourf(V, D, R_plot, levels=100, cmap='viridis', locator=LogLocator())
                cbar_label = "Singles Rate (Hz) - Log Scale"
            else:
                R_plot = R
                if args.no_smooth:
                    cntr = plt.scatter(V, D, c=R_plot, cmap='viridis', s=150, marker='s')
                else:
                    cntr = plt.tricontourf(V, D, R_plot, levels=100, cmap='viridis')
                cbar_label = "Singles Rate (Hz) - Linear Scale"

            if not args.no_smooth:
                plt.scatter(V, D, color='white', s=150, alpha=0.5, marker='.')

            cbar = plt.colorbar(cntr)
            cbar.set_label(cbar_label)
            title_prefix = "Discrete" if args.no_smooth else "Smooth"
            plt.title(f"{title_prefix} 2D Parameter Heatmap (Scan {args.scan} - {current_scale.capitalize()})")
            plt.xlabel("Bias Voltage (V)")
            plt.ylabel("Discriminator (DAC)")
            plt.tight_layout()
            plt.savefig(os.path.join(target_dir, f"plot_3_heatmap_{'discrete' if args.no_smooth else 'smooth'}_{current_scale}.png"), dpi=150)
            plt.close()

    print(f"\nSUCCESS: All requested plot variants have been saved to [{target_dir}].")

if __name__ == "__main__":
    main()