"""Small resumable PyTorch workload for a torch-enabled GCS worker."""

import os
from google.cloud import storage
from training import TrainingStore, fit

bucket = storage.Client().bucket(os.environ["GCOMPUTE_BUCKET"])
result = fit(
    lambda identity: TrainingStore(bucket, globals()["job_id"], identity),
    globals()["params"].get("interrupt_once") is True,
)
