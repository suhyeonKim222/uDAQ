```
#!/usr/bin/env python
import os, glob, json, argparse
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.tri as tri
from matplotlib.colors import LogNorm, Normalize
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

def find_offset(tg, tr, maxoff=2.0, bin_w=100e-9):
    half = int(round(maxoff / bin_w))
    nb = 2 * half + 1
    counts = np.zeros(nb, dtype=np.int64)
    chunk = 4096
    for s in range(0, len(tg), chunk):
        x = tg[s:s + chunk][:, None]
        dt = tr[None, :] - x
        m = (dt >= -maxoff) & (dt <= maxoff)
        idx = np.rint(dt[m] / bin_w).astype(np.int64) + half
        np.add.at(counts, idx, 1)
    return (int(np.argmax(counts)) - half) * bin_w

def coincident_mask(ta, tb, window, bshift=0.0):
    shifted = np.asarray(tb) - bshift
    lo = np.searchsorted(shifted, ta - window, side="left")
    hi = np.searchsorted(shifted, ta + window, side="right")
    return hi > lo

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-s", "--scan", type=int, required=True, help="Scan number to analyze")
    ap.add_argument("--window", type=float, default=100.0, help="Coincidence window in ns")
    ap.add_argument("--scale", type=str, choices=["log", "linear", "both"], default="both", help="Plot scale (default: both)")
    args = ap.parse_args()

    target_dir = f"run_dual_scan_{args.scan}"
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
        if len(bins) != 2: continue
        
        tg = dedup_bursts(load_board(bins[0]))
        tr = dedup_bursts(load_board(bins[1]))
        if len(tg) == 0 or len(tr) == 0: continue
            
        offset = find_offset(tg, tr, maxoff=2.0, bin_w=args.window * 1e-9)
        g_coinc = coincident_mask(tg, tr, args.window * 1e-9, bshift=offset)
        coinc_rate = int(g_coinc.sum()) / runtime
        
        data_records.append((vol, disc, coinc_rate))

    if not data_records:
        print("ERROR: No valid data found to plot.")
        return

    V = np.array([r[0] for r in data_records])
    D = np.array([r[1] for r in data_records])
    R = np.array([r[2] for r in data_records])

    unique_v = sorted(list(set(V)))
    unique_d = sorted(list(set(D)))

    scales_to_plot = ["log", "linear"] if args.scale == "both" else [args.scale]

    for current_scale in scales_to_plot:
        print(f"INFO: Generating plots for scale: {current_scale.upper()}")
        
        # Plot 1: Rate vs Discriminator
        plt.figure(figsize=(8, 6))
        for v in unique_v:
            mask = (V == v)
            d_vals = D[mask]
            r_vals = R[mask]
            sort_idx = np.argsort(d_vals)
            plt.plot(d_vals[sort_idx], r_vals[sort_idx], marker='o', label=f"{v} V")
        plt.title(f"Rate vs Discriminator (Scan {args.scan} - {current_scale.capitalize()})")
        plt.xlabel("Discriminator (DAC)")
        plt.ylabel("Coincidence Rate (Hz)")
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
            plt.plot(v_vals[sort_idx], r_vals[sort_idx], marker='s', label=f"Disc {d}")
        plt.title(f"Rate vs Voltage (Scan {args.scan} - {current_scale.capitalize()})")
        plt.xlabel("Bias Voltage (V)")
        plt.ylabel("Coincidence Rate (Hz)")
        if current_scale == "log": plt.yscale("log")
        plt.grid(True)
        plt.legend()
        plt.tight_layout()
        plt.savefig(os.path.join(target_dir, f"plot_2_rate_vs_volt_{current_scale}.png"), dpi=150)
        plt.close()

        # Plot 3: Smooth 2D Heatmap
        if len(unique_v) > 1:
            plt.figure(figsize=(9, 7))
            
            if current_scale == "log":
                R_plot = np.clip(R, 1e-3, None)
                cntr = plt.tricontourf(V, D, R_plot, levels=100, cmap='viridis', locator=LogLocator())
                cbar_label = "Coincidence Rate (Hz) - Log Scale"
            else:
                R_plot = R
                cntr = plt.tricontourf(V, D, R_plot, levels=100, cmap='viridis')
                cbar_label = "Coincidence Rate (Hz) - Linear Scale"
            
            plt.scatter(V, D, color='white', s=10, alpha=0.5, marker='.') 

            cbar = plt.colorbar(cntr)
            cbar.set_label(cbar_label)
            plt.title(f"Smooth 2D Parameter Heatmap (Scan {args.scan} - {current_scale.capitalize()})")
            plt.xlabel("Bias Voltage (V)")
            plt.ylabel("Discriminator (DAC)")
            plt.tight_layout()
            plt.savefig(os.path.join(target_dir, f"plot_3_heatmap_smooth_{current_scale}.png"), dpi=150)
            plt.close()
            
    print(f"\nSUCCESS: All requested plot variants have been saved to [{target_dir}].")

if __name__ == "__main__":
    main()
```