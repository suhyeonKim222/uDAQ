import argparse
import csv
import matplotlib.pyplot as plt

# ==========================================
# 1. Set Terminal Arguments
# ==========================================
parser = argparse.ArgumentParser(description="Plot and compare dual uDAQ panels.")
parser.add_argument('run_num', type=int, help="Enter the run number (e.g., 17)")
parser.add_argument('-c', '--channel', type=str, choices=['adc1', 'adc2', 'adc3'], default='adc1',
                    help="Select ADC channel to plot (default: adc1)")
parser.add_argument('-f', '--filter', type=str, choices=['all', 'coin', 'both'], default='both',
                    help="Data to plot: 'all' (raw hits), 'coin' (coincidences only), or 'both' (default: both)")
parser.add_argument('-w', '--window', type=float, default=100.0, 
                    help="Time window in nanoseconds for coincidence (default: 100 ns)")
parser.add_argument('-l', '--log', action='store_true', help="Set y-axis to logarithmic scale")
args = parser.parse_args()

# Channel index mapping (CSV format: Time_s, ADC1_High, ADC2_Med, ADC3_Low, CPU_Trigger)
ch_map = {'adc1': 1, 'adc2': 2, 'adc3': 3}
ch_idx = ch_map[args.channel]
ch_name = {'adc1': 'High Gain', 'adc2': 'Medium Gain', 'adc3': 'Low Gain'}[args.channel]

# ==========================================
# 2. File Loading & Parsing
# ==========================================
run_str = f"{args.run_num:07d}"
file1 = f'runs/Panel1/run_{run_str}/run_{run_str}.csv'
file2 = f'runs/Panel2/run_{run_str}/run_{run_str}.csv'

def load_real_hits(filepath):
    hits = []
    try:
        with open(filepath, 'r') as f:
            reader = csv.reader(f)
            next(reader)  # Skip header
            for row in reader:
                try:
                    # Keep only Real Hits (CPU_Trigger == 0) and filter anomalous timestamps (<100000s)
                    t_s, ch1, ch2, ch3, cpu = float(row[0]), int(row[1]), int(row[2]), int(row[3]), int(row[4])
                    if cpu == 0 and t_s < 100000:
                        hits.append([t_s, ch1, ch2, ch3, cpu])
                except ValueError:
                    continue
    except FileNotFoundError:
        print(f"ERROR: Could not find {filepath}")
        exit(1)
    return sorted(hits, key=lambda x: x[0])

print(f"Loading data from Panel 1 & Panel 2 (Run {run_str})...")
hits1 = load_real_hits(file1)
hits2 = load_real_hits(file2)

# ==========================================
# 3. Coincidence Matching (Two-Pointer)
# ==========================================
window_s = args.window * 1e-9
coin_p1, coin_p2 = [], []

if args.filter in ['coin', 'both']:
    j = 0
    for h1 in hits1:
        t1 = h1[0]
        while j < len(hits2) and hits2[j][0] < t1 - window_s:
            j += 1
        k = j
        while k < len(hits2) and hits2[k][0] <= t1 + window_s:
            coin_p1.append(h1)
            coin_p2.append(hits2[k])
            k += 1
            
print(f"Valid Real Hits - Panel 1: {len(hits1)}, Panel 2: {len(hits2)}")
if args.filter in ['coin', 'both']:
    print(f"Coincidence Matches found: {len(coin_p1)}")

# ==========================================
# 4. Data Extraction for Selected Channel
# ==========================================
val_p1_all = [h[ch_idx] for h in hits1]
val_p2_all = [h[ch_idx] for h in hits2]
val_p1_coin = [h[ch_idx] for h in coin_p1]
val_p2_coin = [h[ch_idx] for h in coin_p2]

# ==========================================
# 5. Plotting
# ==========================================
plt.figure(figsize=(10, 6))
bins = 100

# Plot "All" data with high transparency
if args.filter in ['all', 'both']:
    plt.hist(val_p1_all, bins=bins, color='blue', alpha=0.2, label='Panel 1 (All Hits)')
    plt.hist(val_p2_all, bins=bins, color='red', alpha=0.2, label='Panel 2 (All Hits)')

# Plot "Coincidence" data with solid colors and outlines
if args.filter in ['coin', 'both']:
    plt.hist(val_p1_coin, bins=bins, color='blue', alpha=0.8, histtype='stepfilled', edgecolor='darkblue', label='Panel 1 (Coincidences)')
    plt.hist(val_p2_coin, bins=bins, color='red', alpha=0.8, histtype='stepfilled', edgecolor='darkred', label='Panel 2 (Coincidences)')

plt.title(f'Dual Panel Comparison: {ch_name} ({args.channel.upper()})\nWindow: {args.window}ns | Filter: {args.filter.upper()}')
plt.xlabel('ADC Channel Value')
plt.ylabel('Counts')

if args.log:
    plt.yscale('log')

plt.grid(True, which="both", ls="--", alpha=0.4)
plt.legend()
plt.tight_layout()
plt.show()