import argparse
import csv
import matplotlib.pyplot as plt

# 1. Set terminal arguments
parser = argparse.ArgumentParser(description="Find coincidence events between two DAQ panels.")
parser.add_argument('run_num1', type=int, help="Enter the run number for Panel 1 (e.g., 15)")
parser.add_argument('run_num2', type=int, help="Enter the run number for Panel 2 (e.g., 16)")
parser.add_argument('-w', '--window', type=float, default=100.0, help="Time window in nanoseconds (default: 100 ns)")
args = parser.parse_args()

# 2. Generate dynamic file paths to read from .csv directly
run_str1 = f"{args.run_num1:07d}"
run_str2 = f"{args.run_num2:07d}"
file1 = f'runs/Panel1/run_{run_str1}/run_{run_str1}.csv'
file2 = f'runs/Panel2/run_{run_str2}/run_{run_str2}.csv'

print(f"Loading CSV data from Panel 1: {file1}")
print(f"Loading CSV data from Panel 2: {file2}")
print(f"Time window set to: {args.window} ns")

# 3. Fast CSV Loader
def load_csv(filepath):
    hits = []
    with open(filepath, 'r') as f:
        reader = csv.reader(f)
        next(reader)  # Skip header
        for row in reader:
            try:
                # Format: Time_s, ADC1_High, ADC2_Med, ADC3_Low, CPU_Trigger
                hit = [float(row[0]), int(row[1]), int(row[2]), int(row[3]), int(row[4])]
                hits.append(hit)
            except ValueError:
                continue
    return hits

try:
    raw_hits1 = load_csv(file1)
    raw_hits2 = load_csv(file2)
except FileNotFoundError as e:
    print(f"Error: {e}")
    exit(1)

# 4. Filter only CPU triggers and Sort
# We keep corrupted timestamps and zero charges here to maintain structural integrity.
def get_real_hits_sorted(raw_hits):
    valid_hits = [h for h in raw_hits if h[4] == 0]
    return sorted(valid_hits, key=lambda x: x[0])

hits1 = get_real_hits_sorted(raw_hits1)
hits2 = get_real_hits_sorted(raw_hits2)

print(f"Real hits extracted in Panel 1: {len(hits1)}")
print(f"Real hits extracted in Panel 2: {len(hits2)}")

# Convert window from ns to seconds for comparison
window_s = args.window * 1e-9

# 5. Find Coincidences (Two-pointer approach)
raw_coincidences = []
j = 0

for i in range(len(hits1)):
    t1 = hits1[i][0]
    
    # Advance j until hits2[j] is within the left bound of the window
    while j < len(hits2) and hits2[j][0] < t1 - window_s:
        j += 1
        
    # Check elements in hits2 that fall within the time window
    k = j
    while k < len(hits2) and hits2[k][0] <= t1 + window_s:
        raw_coincidences.append({'hit1': hits1[i], 'hit2': hits2[k]})
        k += 1

# 6. Post-match Filtering (Exclude Anomalous Timestamps)
coincidences = []
corrupted_matches = 0

for coin in raw_coincidences:
    t1 = coin['hit1'][0]
    t2 = coin['hit2'][0]
    
    # Exclude pairs where the absolute timestamp is anomalous (e.g., > 100,000s byte drop error)
    # This safely drops false matches caused by identical garbage time values in both panels
    if t1 < 100000 and t2 < 100000:
        coincidences.append(coin)
    else:
        corrupted_matches += 1

print(f"\nFound {len(raw_coincidences)} raw matches. Excluded {corrupted_matches} anomalous matches.")
print(f"Final valid coincidence events: {len(coincidences)}")

p1_energies = []
p2_energies = []

for idx, coin in enumerate(coincidences):
    t_diff_ns = abs(coin['hit1'][0] - coin['hit2'][0]) * 1e9
    p1_energies.append(coin['hit1'][1])
    p2_energies.append(coin['hit2'][1])
    
    # Print the first 5 coincidences as an example
    if idx < 5:
        print(f"Match {idx+1}: Time Diff = {t_diff_ns:.1f} ns | P1_High = {coin['hit1'][1]}, P2_High = {coin['hit2'][1]}")

# 7. Scatter Plot for Energy Correlation
if coincidences:
    plt.figure(figsize=(8, 6))
    plt.scatter(p1_energies, p2_energies, alpha=0.5, color='teal')
    plt.title(f"Coincidence Events Energy Correlation (Window: {args.window} ns)")
    plt.xlabel("Panel 1 (ADC1_High)")
    plt.ylabel("Panel 2 (ADC1_High)")
    plt.grid(True, alpha=0.3)
    plt.tight_layout()
    plt.show()
else:
    print("No coincidences found. Plot will not be generated.")