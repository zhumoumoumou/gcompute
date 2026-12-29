"""GCE image entrypoint / Cloud Run job command. Executes only matching local templates.
Requires Google ADC with access scoped to a dedicated gcompute bucket.
"""

import hashlib, os, json, subprocess, sys, time, shutil, signal
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import requests
from google.cloud import storage
from google.api_core.exceptions import PreconditionFailed

ROOT = Path(__file__).parent


def digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def execute(bucket, name, item, slot):
    obj = bucket.blob(name + ".claim")
    try:
        obj.upload_from_string(str(time.time()), if_generation_match=0)
    except PreconditionFailed:
        return
    receipt = {"lease": item["lease"], "code_sha": item["code_sha"]}
    proc = None
    try:
        src = {p.stem: p.read_text() for p in (ROOT / "templates").glob("*.py")}[
            item["template"]
        ]
        if digest(src) != item["code_sha"]:
            raise RuntimeError("template version")
        env = dict(os.environ)
        env["GCOMPUTE_LEASE"] = item["lease"]
        env["GCOMPUTE_SPEC_SHA"] = item["spec_sha"]
        if slot is not None:
            env["CUDA_VISIBLE_DEVICES"] = str(slot)
        if shutil.which("nvidia-smi"):
            sizes = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=memory.total",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
            ).split()
            receipt["vram"] = int(sizes[slot or 0]) / 1024
        if item["min_vram_gib"] > receipt.get("vram", 0):
            raise RuntimeError("insufficient memory")
        if time.time() >= item["expires"] or bucket.blob(name + ".cancel").exists():
            raise RuntimeError("expired or cancelled")
        wrapper = (
            "import sys,json\nparams,job_id=json.load(sys.stdin)\n"
            + src
            + "\nprint(json.dumps(result,allow_nan=False))"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", wrapper],
            env=env,
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        payload = json.dumps((item["params"], item["id"]))
        while True:
            try:
                out, _ = proc.communicate(payload, timeout=5)
                if proc.returncode or len(out) > 60000:
                    raise RuntimeError("template output")
                receipt["result"] = json.loads(out.splitlines()[-1])
                break
            except subprocess.TimeoutExpired:
                payload = None
                if (
                    time.time() >= item["expires"]
                    or bucket.blob(name + ".cancel").exists()
                ):
                    raise RuntimeError("cancelled")
    except Exception as exc:
        receipt["error"] = type(exc).__name__
    finally:
        if proc and proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    bucket.blob(name + ".receipt").upload_from_string(
        json.dumps(receipt), if_generation_match=0
    )


def main():
    bucket = storage.Client().bucket(os.environ["GCOMPUTE_BUCKET"])
    job = os.getenv("GCOMPUTE_JOB")
    if job:
        lane = "run"
    else:
        res = requests.get(
            "http://metadata.google.internal/computeMetadata/v1/instance/name",
            headers={"Metadata-Flavor": "Google"},
            timeout=3,
        )
        res.raise_for_status()
        lane = res.text.strip()
    slots = int(os.getenv("GCOMPUTE_SLOTS", "1"))
    inflight = {}
    seen = set()
    with ThreadPoolExecutor(slots) as pool:
        while True:
            for i, f in list(inflight.items()):
                if f.done():
                    f.result()
                    inflight.pop(i)
            if job and seen and not inflight:
                return
            if len(inflight) < slots:
                prefix = "gcompute/" + lane + "/" + (job or "")
                for b in bucket.list_blobs(prefix=prefix):
                    if not b.name.endswith(".request") or b.name in seen:
                        continue
                    if job and b.name != prefix + ".request":
                        continue
                    if b.size > 20000:
                        continue
                    data = json.loads(
                        b.download_as_bytes(if_generation_match=b.generation)
                    )
                    if b.name != (
                        "gcompute/" + lane + "/" + data["lease"] + ".request"
                    ):
                        continue
                    slot = next(i for i in range(slots) if i not in inflight)
                    inflight[slot] = pool.submit(
                        execute, bucket, b.name[:-8], data, slot if slots > 1 else None
                    )
                    seen.add(b.name)
                    if len(inflight) >= slots:
                        break
            time.sleep(3)


if __name__ == "__main__":
    main()
