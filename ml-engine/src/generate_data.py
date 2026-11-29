
import numpy as np
import pandas as pd
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent.parent / "data" / "training_data.csv"
OUTPUT.parent.mkdir(parents=True, exist_ok=True)

np.random.seed(42)

# 1. Normal application behaviour
normal = pd.DataFrame({
    "request_rate": np.random.normal(0.4, 0.2, 1000).clip(0.05, 1.5),
    "avg_response_time": np.random.normal(0.004, 0.002, 1000).clip(0.001, 0.02),
    "error_rate": np.random.normal(0.003, 0.002, 1000).clip(0, 0.015),
    "cpu_usage": np.random.normal(2.5, 2, 1000).clip(0.1, 15),
})

# 2. Moderate error spikes
moderate_errors = pd.DataFrame({
    "request_rate": np.random.uniform(0.2, 1.5, 100),
    "avg_response_time": np.random.uniform(0.01, 0.2, 100),
    "error_rate": np.random.uniform(0.03, 0.12, 100),
    "cpu_usage": np.random.uniform(2, 25, 100),
})

# 3. Severe error spikes
error_spike = pd.DataFrame({
    "request_rate": np.random.uniform(0.1, 1.5, 100),
    "avg_response_time": np.random.uniform(0.05, 0.5, 100),
    "error_rate": np.random.uniform(0.12, 0.5, 100),
    "cpu_usage": np.random.uniform(1, 30, 100),
})

# 4. Moderate latency increases
moderate_latency = pd.DataFrame({
    "request_rate": np.random.uniform(0.1, 1.5, 100),
    "avg_response_time": np.random.uniform(0.05, 0.5, 100),
    "error_rate": np.random.uniform(0, 0.03, 100),
    "cpu_usage": np.random.uniform(2, 40, 100),
})

# 5. Severe slow responses
slow_response = pd.DataFrame({
    "request_rate": np.random.uniform(0.1, 1.5, 100),
    "avg_response_time": np.random.uniform(0.5, 5, 100),
    "error_rate": np.random.uniform(0.01, 0.1, 100),
    "cpu_usage": np.random.uniform(5, 40, 100),
})

# 6. High application load
high_load = pd.DataFrame({
    "request_rate": np.random.uniform(5, 20, 100),
    "avg_response_time": np.random.uniform(0.05, 0.5, 100),
    "error_rate": np.random.uniform(0.01, 0.1, 100),
    "cpu_usage": np.random.uniform(40, 95, 100),
})

# 7. CPU pressure
cpu_spike = pd.DataFrame({
    "request_rate": np.random.uniform(0.1, 1.5, 100),
    "avg_response_time": np.random.uniform(0.005, 0.1, 100),
    "error_rate": np.random.uniform(0, 0.02, 100),
    "cpu_usage": np.random.uniform(50, 100, 100),
})

# Label normal and abnormal observations
normal["label"] = 0

anomalies = pd.concat(
    [
        moderate_errors,
        error_spike,
        moderate_latency,
        slow_response,
        high_load,
        cpu_spike,
    ],
    ignore_index=True,
)

anomalies["label"] = 1

# Combine and shuffle
data = pd.concat(
    [normal, anomalies],
    ignore_index=True,
)

data = data.sample(frac=1, random_state=42).reset_index(drop=True)

data.to_csv(OUTPUT, index=False)

print(f"Updated dataset: {OUTPUT}")
print(f"Total observations: {len(data)}")
print(f"Normal observations: {(data['label'] == 0).sum()}")
print(f"Synthetic anomaly observations: {(data['label'] == 1).sum()}")
