import argparse
import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
from udaq_decoder import udaqChargestamps

# 1. Set terminal arguments
parser = argparse.ArgumentParser(description="Investigate High vs Medium gain correlation using a 2D histogram.")
parser.add_argument('run_num', type=int, help="Enter the run number (e.g., 16)")
args = parser.parse_args()

# 2. Generate dynamic file paths
run_str = f"{args.run_num:07d}"
bin_file = f'runs/run_{run_str}/run_{run_str}.bin'

print(f"Loading data from: {bin_file}")

try:
    hits = udaqChargestamps(bin_file)
except FileNotFoundError:
    print(f"Error: File not found -> {bin_file}")
    exit(1)

# 3. Extract Real Hits (cpu==0)
real_high = []
real_med = []

for hit in hits:
    if hit[4] == 0:
        real_high.append(hit[1])
        real_med.append(hit[2])

print(f"Total real hits processed: {len(real_high)}")

# 4. 2D Histogram (Colormap) Plot
plt.figure(figsize=(10, 8))

# Use hist2d with logarithmic color scale to visualize dense cores and sparse tails
h = plt.hist2d(real_med, real_high, bins=200, cmap='viridis', norm=mcolors.LogNorm())
plt.colorbar(h[3], label='Counts (Log Scale)')

# Add a vertical reference line at the specific step (~1300)
plt.axvline(x=1300, color='red', linestyle='--', alpha=0.7, label='Step at ~1300 (Medium Gain)')

plt.title('Correlation: High Gain vs Medium Gain (2D Histogram)')
plt.xlabel('ADC2 (Medium Gain)')
plt.ylabel('ADC1 (High Gain)')
plt.grid(True, alpha=0.3)
plt.legend()
plt.tight_layout()

print("Check the colormap to identify distinct populations and their densities.")
plt.show()