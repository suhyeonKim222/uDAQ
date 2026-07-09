#!/usr/bin/env python
"""
Background-subtracted and Area-Normalized ADC spectra for Sr-90 light-collection.

  a = position 2  (FAR from SiPM)  -> expected LOWER ADC
  b = position 5  (NEAR the SiPM)  -> expected HIGHER ADC

Methodology:
1. Sideband Subtraction: Background is scaled to match the signal runs based on 
   the counts in a designated "sideband" region.
2. Negative Clipping: Any negative bins after subtraction are forced to 0.
3. Area Normalization: The subtracted pure signal spectra are normalized so their 
   total area equals 1, allowing direct shape/peak comparison.

To use:
python 08_sr90_bkg_subtract.py --adc-col ADC1_High --sb-min 3500 --sb-max 4096
"""
import os, glob, json, argparse
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

# --- Default directory names ---
DIR_FONDO = "run_0000001_fondo"
DIR_A     = "run_0000001_Sr90_position2"   # far  -> "a"
DIR_B     = "run_0000001_Sr90_position5"   # near -> "b"

ADC_CANDIDATES = ["adc", "charge", "q", "ADC", "Charge", "Q", "adc0", "adc1", "adc2"]

def load_csv(rundir, adc_col, no_header):
    csvs = glob.glob(os.path.join(rundir, "*.csv"))
    if not csvs:
        raise FileNotFoundError(f"No CSV in {rundir}")
    df = pd.read_csv(csvs[0], header=None if no_header else "infer")
    return df, csvs[0]

def resolve_adc_column(df, adc_col):
    cols = list(df.columns)
    if adc_col is not None:
        if adc_col in [str(c) for c in cols]:
            for c in cols:
                if str(c) == adc_col: return c
        try:
            idx = int(adc_col)
            return cols[idx]
        except (ValueError, IndexError):
            raise ValueError(f"--adc-col '{adc_col}' not found in columns {cols}")
    for cand in ADC_CANDIDATES:
        for c in cols:
            if str(c).lower() == cand.lower(): return c
    return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=".", help="Directory containing the run_* folders")
    ap.add_argument("--adc-col", default=None, help="Column name OR integer index holding the SiPM charge.")
    ap.add_argument("--no-header", action="store_true", help="Set if the CSV has NO header row.")
    ap.add_argument("--bins", type=int, default=200)
    
    # Sideband arguments
    ap.add_argument("--sb-min", type=float, default=3500.0, help="Minimum ADC value for the background sideband.")
    ap.add_argument("--sb-max", type=float, default=4096.0, help="Maximum ADC value for the background sideband.")
    
    ap.add_argument("--out", default="sr90_pos2_vs_pos5_shape_compare.png")
    args = ap.parse_args()

    dirs = {
        "fondo": os.path.join(args.base, DIR_FONDO),
        "a":     os.path.join(args.base, DIR_A),
        "b":     os.path.join(args.base, DIR_B),
    }
    for k, d in dirs.items():
        if not os.path.isdir(d):
            print(f"ERROR: directory for '{k}' not found: {d}")
            return

    # --- Load all three CSVs ---
    frames, paths = {}, {}
    for k, d in dirs.items():
        frames[k], paths[k] = load_csv(d, args.adc_col, args.no_header)

    ref = frames["a"]
    adc = resolve_adc_column(ref, args.adc_col)
    if adc is None:
        print("\nERROR: could not identify the ADC column automatically.")
        return
    print(f"Using ADC column: {adc!r}\n")

    # --- Extract ADC values ---
    def adc_vals(df):
        v = pd.to_numeric(df[adc], errors="coerce").dropna().to_numpy()
        return v[v >= 0]
    va, vb, vf = adc_vals(frames["a"]), adc_vals(frames["b"]), adc_vals(frames["fondo"])

    # --- Common binning ---
    all_v = np.concatenate([va, vb, vf])
    lo, hi = np.min(all_v), np.max(all_v)
    edges = np.linspace(lo, hi, args.bins + 1)
    centers = 0.5 * (edges[:-1] + edges[1:])

    # Use raw counts for sideband scaling
    ha, _ = np.histogram(va, bins=edges)
    hb, _ = np.histogram(vb, bins=edges)
    hf, _ = np.histogram(vf, bins=edges)

    # --- Step 1: Sideband Subtraction & Negative Clipping ---
    sb_mask = (centers >= args.sb_min) & (centers <= args.sb_max)
    hf_sb_sum = np.sum(hf[sb_mask])

    if hf_sb_sum <= 0:
        print(f"WARNING: Background sideband sum between {args.sb_min}-{args.sb_max} is 0. Check your --sb-min and --sb-max!")
        scale_a, scale_b = 1.0, 1.0
    else:
        scale_a = np.sum(ha[sb_mask]) / hf_sb_sum
        scale_b = np.sum(hb[sb_mask]) / hf_sb_sum

    print(f"Sideband region: [{args.sb_min}, {args.sb_max}] ADC")
    print(f"Sideband Scale Factors -> a (far): {scale_a:.3f}, b (near): {scale_b:.3f}")

    ha_sub = np.maximum(0, ha - (hf * scale_a))
    hb_sub = np.maximum(0, hb - (hf * scale_b))

    # --- Step 2: Area Normalization ---
    area_a = np.sum(ha_sub)
    area_b = np.sum(hb_sub)

    if area_a <= 0 or area_b <= 0:
        print("WARNING: Total area after subtraction is <= 0. Check data.")

    ha_norm = ha_sub / area_a if area_a > 0 else ha_sub
    hb_norm = hb_sub / area_b if area_b > 0 else hb_sub

    # --- Plot ---
    plt.figure(figsize=(9, 6))
    plt.step(centers, ha_norm, where="mid", label="a = pos 2 (far from SiPM)", color="blue")
    plt.step(centers, hb_norm, where="mid", label="b = pos 5 (near SiPM)", color="orange")
    
    plt.axhline(0, color="k", lw=0.8, alpha=0.6)
    plt.xlabel(f"ADC ({adc})")
    plt.ylabel("Normalized Intensity (Area = 1)")
    plt.title("Sr-90 Shape Comparison: pos2 vs pos5 (Sideband Subtracted & Area Normalized)")
    plt.grid(True, alpha=0.3)
    plt.legend()
    plt.tight_layout()
    
    out_path = os.path.join(args.base, args.out)
    plt.savefig(out_path, dpi=150)
    plt.close()

    # --- Quantitative Check (Shape shift) ---
    def weighted_mean(h_norm, c):
        return np.sum(c * h_norm) / np.sum(h_norm) if np.sum(h_norm) > 0 else float("nan")
        
    ma, mb = weighted_mean(ha_norm, centers), weighted_mean(hb_norm, centers)
    print(f"\nMean ADC (shape center)  a/pos2 (far):  {ma:.1f}")
    print(f"Mean ADC (shape center)  b/pos5 (near): {mb:.1f}")
    if not (np.isnan(ma) or np.isnan(mb)):
        if mb > ma:
            print("-> SUCCESS: b (near) sits at higher ADC than a (far). Consistent with light attenuation.")
        else:
            print("-> WARNING: b (near) is NOT higher than a (far).")
    print(f"\nSaved plot: {out_path}")

if __name__ == "__main__":
    main()