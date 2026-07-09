#!/usr/bin/env python
import os, glob, subprocess

# Directories to process for batch plotting
TARGET_DIRS = [
    "runs_dual_noise_without_SiPM",
    "runs_dual_noise_with_SiPM"
]

def main():
    for base_dir in TARGET_DIRS:
        if not os.path.isdir(base_dir):
            print(f"WARNING: '{base_dir}' folder does not exist, skipping...")
            continue

        # Explore all run directories within the base directory
        run_dirs = sorted(glob.glob(os.path.join(base_dir, "run_*")))
        
        for rundir in run_dirs:
            if os.path.isdir(rundir):
                run_name = os.path.basename(rundir)
                # -o 옵션에 전달할 출력 접두사 (Example : runs_dual/run_0000001/run_0000001)
                out_prefix = os.path.join(rundir, run_name)
                
                print(f"\n========== Processing : {rundir} ==========")
                
                
                cmd = [
                    "python", "05_plot_coincidence_sample.py", rundir, "--sample-ratio", "0.1", "-o", out_prefix
                ]
                subprocess.run(cmd)
                
    print("\nSUCCESS: Completed batch plotting for all specified directories.")

if __name__ == "__main__":
    main()