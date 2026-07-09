import csv
import argparse
import matplotlib.pyplot as plt
from udaq_decoder import udaq_chargestamps

# 1. Set terminal arguments
parser = argparse.ArgumentParser(description="Process uDAQ run data.")
parser.add_argument('run_num', type=int, help="Enter the run number (e.g., 16)")
parser.add_argument('-m', '--mode', type=str, choices=['both', 'real', 'cpu'], default='both',
                    help="Select data to plot: 'both', 'real', or 'cpu' (default: both)")
parser.add_argument('-l', '--log', action='store_true',
                    help="Set y-axis to logarithmic scale")
args = parser.parse_args()

# 2. Zero-pad the run number to 7 digits
run_str = f"{args.run_num:07d}"

# 3. Generate dynamic file paths
bin_file = f'runs/run_{run_str}/run_{run_str}.bin'
csv_file = f'runs/run_{run_str}/run_{run_str}.csv'

# 플롯별 독립된 저장 경로 설정
plot_file_adc1 = f'runs/run_{run_str}/run_{run_str}_plot_adc1.png'
plot_file_adc2 = f'runs/run_{run_str}/run_{run_str}_plot_adc2.png'
plot_file_time = f'runs/run_{run_str}/run_{run_str}_plot_time.png'

print(f"Loading data from: {bin_file}")

try:
    raw_hits = udaq_chargestamps(bin_file)
except FileNotFoundError:
    print(f"Error: File not found -> {bin_file}")
    exit(1)

# --- Filter out corrupted data (Byte Drop anomalies) ---
hits = []
corrupted_count = 0
for hit in raw_hits:
    # Check for realistic time (< 100000s) and valid High/Med Gain (> 0)
    if hit[0] < 100000 and hit[1] > 0:
        hits.append(hit)
    else:
        corrupted_count += 1
        
print(f"Filtered out {corrupted_count} corrupted data frames.")

# --- Write to CSV ---
with open(csv_file, 'w', newline='') as f:
    writer = csv.writer(f)
    writer.writerow(['Time_s', 'ADC1_High', 'ADC2_Med', 'ADC3_Low', 'CPU_Trigger'])
    for hit in hits:
        writer.writerow(hit)

# --- Separate Real Hits (cpu==0) vs CPU Triggers (cpu==1) ---
real_high, real_med, real_time = [], [], []
cpu_high,  cpu_med,  cpu_time  = [], [], []

for hit in hits:
    if hit[4] == 0:
        real_high.append(hit[1])
        real_med.append(hit[2])
        real_time.append(hit[0])
    else:
        cpu_high.append(hit[1])
        cpu_med.append(hit[2])
        cpu_time.append(hit[0])

print(f"Real hits (cpu==0): {len(real_high)}")
print(f"CPU triggers (cpu==1): {len(cpu_high)}")
if cpu_med:
    s = sorted(cpu_med)
    print(f"Median pedestal ADC2_Med: {s[len(s)//2]}")


# --- Plotting 1: ADC1 (High Gain) ---
plt.figure(figsize=(8, 6))
if (args.mode in ['both', 'real']) and real_high: 
    plt.hist(real_high, bins=100, color='blue', alpha=0.7, label='Real Hit')
if (args.mode in ['both', 'cpu']) and cpu_high:  
    plt.hist(cpu_high, bins=100, color='orange', alpha=0.7, label='CPU Trigger')
plt.title('ADC1 (High Gain)')
plt.xlabel('ADC Channel')
plt.ylabel('Counts')
if args.log: plt.yscale('log')
plt.legend()
plt.tight_layout()
plt.savefig(plot_file_adc1, dpi=150)
plt.close()
print(f"Saved: {plot_file_adc1}")


# --- Plotting 2: ADC2 (Medium Gain) ---
plt.figure(figsize=(8, 6))
if (args.mode in ['both', 'real']) and real_med: 
    plt.hist(real_med, bins=100, color='blue', alpha=0.7, label='Real Hit')
if (args.mode in ['both', 'cpu']) and cpu_med:  
    plt.hist(cpu_med, bins=100, color='orange', alpha=0.7, label='CPU Trigger')
plt.title('ADC2 (Medium Gain)')
plt.xlabel('ADC Channel')
plt.ylabel('Counts')
if args.log: plt.yscale('log')
plt.legend()
plt.tight_layout()
plt.savefig(plot_file_adc2, dpi=150)
plt.close()
print(f"Saved: {plot_file_adc2}")


# --- Plotting 3: Event Rate over Time ---
plt.figure(figsize=(8, 6))
if (args.mode in ['both', 'real']) and real_time: 
    plt.hist(real_time, bins=100, color='blue', alpha=0.7, histtype='step', label='Real Hit')
if (args.mode in ['both', 'cpu']) and cpu_time:  
    plt.hist(cpu_time, bins=100, color='orange', alpha=0.7, histtype='step', label='CPU Trigger')
plt.title('Event Rate over Time')
plt.xlabel('Time (s)')
plt.ylabel('Events / Bin')
if args.log: plt.yscale('log')
plt.legend()
plt.tight_layout()
plt.savefig(plot_file_time, dpi=150)
plt.close()
print(f"Saved: {plot_file_time}")