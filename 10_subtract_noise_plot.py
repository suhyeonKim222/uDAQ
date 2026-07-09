#!/usr/bin/env python
import os, glob, json, argparse, time
import numpy as np
import matplotlib.pyplot as plt
from udaq_decoder_recover import udaq_decode_recover

HERE = os.path.dirname(os.path.abspath(__file__))

# --- Auto Directory Resolution ---
def resolve_rundir(val, is_noise=False):
    if os.path.isdir(val): return val
    if val.isdigit():
        run_str = f"run_{int(val):07d}"
        
        if is_noise:
            known_bases = [
                os.path.join("Noise sub", "runs_dual_noise_with_SiPM"),
                os.path.join("Noise sub", "runs_dual_noise_without_SiPM")
            ]
        else:
            known_bases = [
                os.path.join("Noise sub", "runs_dual")
            ]
            
        for base in known_bases:
            cand = os.path.join(HERE, base, run_str)
            if os.path.isdir(cand):
                return cand
                
        default_base = "run_dual_noise_with_SiPM" if is_noise else "run_dual"
        return os.path.join(HERE, "Noise sub", default_base, run_str)
    return val

def get_duration(rundir):
    jsons = sorted(glob.glob(os.path.join(rundir, "*.json")))
    if jsons:
        with open(jsons[0]) as f:
            info = json.load(f)
        return info.get("runtime", 10)
    return 1.0

def board_bins(rundir):
    jsons = sorted(glob.glob(os.path.join(rundir, "*.json")))
    if jsons:
        with open(jsons[0]) as f: info = json.load(f)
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
    if gap <= 0 or len(t) == 0: return t, charges
    starts = np.concatenate(([0], np.nonzero(np.diff(t) > gap)[0] + 1))
    ct = t[starts]
    cc = {k: np.maximum.reduceat(a, starts) for k, a in charges.items()}
    return ct, cc

def process_run(rundir, args):
    print(f"INFO: Processing run = {rundir}")
    bins = board_bins(rundir)
    
    if args.panel:
        target = args.panel.upper()
        bins = [b for b in bins if b[0].upper() == target or b[0].upper().endswith(target)]
        if not bins:
            raise RuntimeError(f"Specified panel '{args.panel}' not found in {rundir}")
            
    if not bins:
        raise RuntimeError(f"No valid boards found in {rundir}")
        
    duration = get_duration(rundir)
    print(f"INFO: Duration = {duration}s")
    
    panels_data = []
    for tag, binf in bins:
        tg, cg = load_board(binf, args.adc)
        tg, cg = dedup_bursts(tg, cg, args.dedup_gap * 1e-6)
        panels_data.append({
            "tag": tag,
            "cg": cg
        })
        
    return {"duration": duration, "panels": panels_data}

def calculate_rate_hist(data_array, duration, edges):
    if len(data_array) == 0: return np.zeros(len(edges)-1)
    counts, _ = np.histogram(data_array, bins=edges)
    return counts / duration

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data", required=True, help="Directory or run number of the main data run (e.g., 4)")
    p.add_argument("--noise", required=True, help="Directory or run number of the noise run (e.g., 2)")
    p.add_argument("--adc", type=int, nargs="+", default=[1, 2])
    p.add_argument("--dedup-gap", type=float, default=1.0)
    # Panel selection argument added for filtering specific panels
    p.add_argument("-p", "--panel", type=str, default="", help="Specify panel identifier or suffix (e.g., M, Q, DU0EQPXM)")
    args = p.parse_args()

    args.data = resolve_rundir(args.data, is_noise=False)
    args.noise = resolve_rundir(args.noise, is_noise=True)

    if not os.path.isdir(args.data):
        print(f"ERROR: Data directory not found -> {args.data}")
        return
    if not os.path.isdir(args.noise):
        print(f"ERROR: Noise directory not found -> {args.noise}")
        return

    res_data = process_run(args.data, args)
    res_noise = process_run(args.noise, args)

    edges = np.linspace(0, 4096, 100)
    out_dir = args.data
    
    data_panels = {p["tag"]: p["cg"] for p in res_data["panels"]}
    noise_panels = {p["tag"]: p["cg"] for p in res_noise["panels"]}
    
    # Characterize common panels between data and noise runs
    common_tags = sorted(list(set(data_panels.keys()) & set(noise_panels.keys())))
    if not common_tags:
        print("ERROR: No matching panels found between data and noise runs.")
        return

    for a in args.adc:
        for scale in ["log", "linear"]:
            n_panels = len(common_tags)
            fig, axes = plt.subplots(1, n_panels, figsize=(7 * n_panels, 5), squeeze=False)
            axes = axes.flatten()
            
            fig.suptitle(f"ADC{a} Noise Subtracted Spectra ({scale.capitalize()})")
            
            for idx, tag in enumerate(common_tags):
                ax = axes[idx]
                arr_data = data_panels[tag][a]
                arr_noise = noise_panels[tag][a]
                dur_data = res_data["duration"]
                dur_noise = res_noise["duration"]
                
                r_d_all = calculate_rate_hist(arr_data, dur_data, edges)
                r_n_all = calculate_rate_hist(arr_noise, dur_noise, edges)
                r_sub_all = np.maximum(0, r_d_all - r_n_all)
                
                ax.hist(edges[:-1], bins=edges, weights=r_d_all, histtype="step", label="Main Data", color="blue", alpha=0.6)
                ax.hist(edges[:-1], bins=edges, weights=r_n_all, histtype="step", label="Noise Data", color="orange", alpha=0.6)
                ax.hist(edges[:-1], bins=edges, weights=r_sub_all, histtype="step", label="Subtracted (Main - Noise)", color="red", linewidth=1.5)
                
                ax.set(xlabel=f"ADC{a} charge", ylabel="Rate (Hz / bin)", title=f"Panel: {tag}")
                if scale == "log":
                    ax.set_yscale("log")
                    ax.set_ylim(1e-3, None) 
                else:
                    ax.set_ylim(0, None)
                ax.legend()
                
            fig.tight_layout()
            out_file = os.path.join(out_dir, f"subtracted_adc{a}_{scale}_panel_{'_'.join(common_tags)}.png")
            fig.savefig(out_file, dpi=150)
            plt.close(fig)
            print(f"Saved: {out_file}")

    print("SUCCESS: Noise subtraction completed.")

if __name__ == "__main__":
    main()