
import joblib
import pandas as pd

from pathlib import Path
from sklearn.ensemble import IsolationForest
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import classification_report, confusion_matrix

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_PATH = BASE_DIR / "data" / "training_data.csv"
MODEL_DIR = BASE_DIR / "models"

MODEL_DIR.mkdir(parents=True, exist_ok=True)

FEATURES = [
    "request_rate",
    "avg_response_time",
    "error_rate",
    "cpu_usage",
]

# Load labelled dataset
data = pd.read_csv(DATA_PATH)

# Separate normal and abnormal observations
normal_data = data[data["label"] == 0][FEATURES]
anomaly_data = data[data["label"] == 1][FEATURES]

# Split normal observations into training and testing
normal_train, normal_test = train_test_split(
    normal_data,
    test_size=0.20,
    random_state=42,
)

# Combine held-out normal observations and synthetic anomalies
X_test = pd.concat(
    [normal_test, anomaly_data],
    ignore_index=True,
)

y_test = [
    0
] * len(normal_test) + [
    1
] * len(anomaly_data)

# Scale using normal training observations only
scaler = StandardScaler()
X_train_scaled = scaler.fit_transform(normal_train)
X_test_scaled = scaler.transform(X_test)

# Train Isolation Forest using normal behaviour
model = IsolationForest(
    n_estimators=200,
    contamination=0.03,
    random_state=42,
)

model.fit(X_train_scaled)

# Evaluate on unseen normal and synthetic abnormal observations
predictions = model.predict(X_test_scaled)

# Isolation Forest: -1 = anomaly, +1 = normal
predicted_labels = [1 if value == -1 else 0 for value in predictions]

print("\nMODEL EVALUATION")
print("----------------")
print("Confusion matrix:")
print(confusion_matrix(y_test, predicted_labels))

print("\nClassification report:")
print(
    classification_report(
        y_test,
        predicted_labels,
        target_names=["Normal", "Anomaly"],
        zero_division=0,
    )
)

# Save model and scaler
joblib.dump(model, MODEL_DIR / "anomaly_model.joblib")
joblib.dump(scaler, MODEL_DIR / "scaler.joblib")

print("\nModel training completed!")
print(f"Training observations: {len(normal_train)}")
print(f"Testing observations: {len(X_test)}")
print(f"Model saved: {MODEL_DIR / 'anomaly_model.joblib'}")
print(f"Scaler saved: {MODEL_DIR / 'scaler.joblib'}")
