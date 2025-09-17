import pandas as pd
import numpy as np

# --- CONFIG ---
input_file = "../logs_available/failed_runs_with_logs.csv"      # input CSV path
output_file = "../data/taxonomy/selected_sample.csv"   # output CSV path
total_sample_size = 375          # total builds to sample
# ---------------

# Read CSV
df = pd.read_csv(input_file)

# Basic checks
if "repository" not in df.columns or "run_link" not in df.columns:
    raise ValueError("CSV must contain 'repository' and 'run_link' columns.")

# If the total rows are fewer than desired, just shuffle and output all
if len(df) <= total_sample_size:
    df.sample(frac=1).to_csv(output_file, index=False)
    print(f"Dataset smaller than target; saved all {len(df)} rows to {output_file}")
    exit()

# Count builds per repo
counts = df["repository"].value_counts()
total_builds = len(df)

# Proportional allocation (Hamilton method)
proportions = (counts / total_builds) * total_sample_size
allocations = np.floor(proportions).astype(int)

# Distribute leftover slots to repos with largest fractional remainders
remaining = total_sample_size - allocations.sum()
remainders = proportions - allocations
for repo in remainders.sort_values(ascending=False).index:
    if remaining <= 0:
        break
    if allocations[repo] < counts[repo]:
        allocations[repo] += 1
        remaining -= 1

# Sample rows
samples = []
for repo, n in allocations.items():
    if n > 0:
        samples.append(df[df["repository"] == repo].sample(n=n))

# Combine, shuffle, save
sampled_df = pd.concat(samples).sample(frac=1)
sampled_df.to_csv(output_file, index=False)

print(f"Sampled {len(sampled_df)} rows across {len(counts)} repositories.")
print(f"Saved to {output_file}")
