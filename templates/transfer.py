"""Validate and stage assets from the configured worker bucket."""

import os

params = globals().get("params", {})
from google.cloud import storage
from transfer import download
from pathlib import Path

folder = Path(os.environ.get("GCOMPUTE_CACHE", "/tmp/gcompute-cache"))
bucket = storage.Client().bucket(os.environ["GCOMPUTE_BUCKET"])
result = {"assets": []}
for item in params.get("assets", []):
    p = download(bucket, item, folder)
    result["assets"].append(dict(sha256=p.name, size=p.stat().st_size))
