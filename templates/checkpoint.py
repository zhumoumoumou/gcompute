"""Test interrupted-work recovery, then publish a small, verifiable artifact."""

import json, os, tempfile
from pathlib import Path
from google.cloud import storage
from checkpoints import Checkpoints
from transfer import upload

bucket = storage.Client().bucket(os.environ["GCOMPUTE_BUCKET"])
store = Checkpoints(bucket, globals()["job_id"])
old = store.restore()
start = old["step"] if old else 0
total = old["progress"]["sum"] if old else 0
for i in range(start + 1, 5):
    total += sum(range((i - 1) * 2500, i * 2500))
    if i == 2:
        store.save(i, {"sum": total})
        if globals()["params"].get("interrupt_once") is True:
            raise RuntimeError("requested interruption after checkpoint")
if total != sum(range(10000)):
    raise ValueError("invalid resumed state")
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "proof.json"
    path.write_text(
        json.dumps({"start_step": start, "end_step": 4, "sum": total}, sort_keys=True)
    )
    result = {
        "restored_step": start,
        "sum": total,
        "artifacts": [upload(bucket, os.environ["GCOMPUTE_LEASE"], path)],
    }
