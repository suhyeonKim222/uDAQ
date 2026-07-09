import glob
import json
import matplotlib.pyplot as plt

# 1. Target biases to investigate
target_biases = [1320, 1380]
data = {bias: {'thresholds': [], 'rates': []} for bias in target_biases}

print("Scanning run directories for JSON files...")
json_files = glob.glob('runs/run_*/run_*.json')

# 2. Extract data from JSON files
for f in json_files:
    with open(f, 'r') as file:
        try:
            info = json.load(file)
            bias = info.get('voltage')
            threshold = info.get('threshold')
            rate = info.get('trigrate')

            if bias in target_biases and threshold is not None and rate is not None:
                data[bias]['thresholds'].append(threshold)
                data[bias]['rates'].append(rate)
        except Exception as e:
            pass

# 3. Plotting
plt.figure(figsize=(10, 6))

for bias in target_biases:
    if data[bias]['thresholds']:
        # Sort values by threshold in ascending order
        sorted_pairs = sorted(zip(data[bias]['thresholds'], data[bias]['rates']))
        sorted_thresh = [p[0] for p in sorted_pairs]
        sorted_rates = [p[1] for p in sorted_pairs]

        plt.plot(sorted_thresh, sorted_rates, marker='o', linestyle='-', label=f'Bias = {bias}')

plt.title('Trigger Rate vs. Discriminator Threshold')
plt.xlabel('Discriminator Threshold (DAC units)')
plt.ylabel('Trigger Rate (Hz)')

# Use log scale for Y-axis as rate drops exponentially before the plateau
plt.yscale('log') 
plt.grid(True, which="both", ls="--", alpha=0.5)
plt.legend()

print("Check the plot to find the intersection point where rate ceases to depend on bias.")
plt.show()