"""Worker opt-in, immutable GCS progress. Keep large weights in verified object manifests."""

import hashlib, json, os, re
from google.api_core.exceptions import PreconditionFailed


def encoded(data):
    return json.dumps(
        data, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode()


class Checkpoints:
    def __init__(self, bucket, job_id, signature=None):
        self.bucket = bucket
        self.signature = signature or os.environ["GCOMPUTE_SPEC_SHA"]
        if not re.fullmatch("[a-f0-9]{32}", job_id) or not re.fullmatch(
            "[a-f0-9]{64}", self.signature
        ):
            raise ValueError("invalid checkpoint identity")
        self.prefix = f"gcompute/checkpoints/{job_id}/{self.signature}/"

    def save(self, step, progress):
        if type(step) != int or not 0 <= step < 10**12:
            raise ValueError("bad step")
        raw = encoded(dict(step=step, progress=progress, signature=self.signature))
        if len(raw) > 1024**2:
            raise ValueError("use a manifest for large checkpoints")
        data = encoded(
            dict(data=json.loads(raw), sha256=hashlib.sha256(raw).hexdigest())
        )
        blob = self.bucket.blob(self.prefix + f"{step:012d}.json")
        try:
            blob.upload_from_string(data, if_generation_match=0)
        except PreconditionFailed:
            if blob.download_as_bytes() != data:
                raise ValueError("divergent checkpoint")

    def restore(self):
        last = max(
            (
                b
                for b in self.bucket.list_blobs(prefix=self.prefix)
                if re.fullmatch("[0-9]{12}\\.json", b.name[len(self.prefix) :])
            ),
            key=lambda b: b.name,
            default=None,
        )
        if not last:
            return None
        if last.size > 2 * 1024**2:
            raise ValueError("oversize checkpoint")
        x = json.loads(last.download_as_bytes(if_generation_match=last.generation))
        data = x["data"]
        if (
            hashlib.sha256(encoded(data)).hexdigest() != x["sha256"]
            or data["signature"] != self.signature
            or data["step"] != int(last.name.split("/")[-1][:12])
        ):
            raise ValueError("checkpoint integrity")
        return data
