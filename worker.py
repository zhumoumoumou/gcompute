"""GCE image entrypoint / Cloud Run job command. Executes only matching local templates.
Requires Google ADC with access scoped to a dedicated gcompute bucket.
"""

import hashlib, os, json, subprocess, sys, time, shutil, signal
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import requests
from sampling import Sampler
from google.cloud import storage
from google.api_core.exceptions import PreconditionFailed

ROOT = Path(__file__).parent


def digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class WarmProcess:
    def __init__(self):
        self.proc = None

    def close(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
            self.proc.stdin.close()
            self.proc.stdout.close()
            self.proc = None

    def run(self, item, env, cancelled):
        import select

        if self.proc is None or self.proc.poll() is not None:
            self.close()
            self.proc = subprocess.Popen(
                [sys.executable, "-Bu", str(ROOT / "resident.py")],
                text=True,
                env={
                    k: v
                    for k, v in env.items()
                    if k not in ("GCOMPUTE_LEASE", "GCOMPUTE_SPEC_SHA")
                },
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                start_new_session=True,
            )
        try:
            p = self.proc
            p.stdin.write(json.dumps(item) + "\n")
            p.stdin.flush()
            while not select.select([p.stdout], [], [], 2)[0]:
                if cancelled():
                    raise RuntimeError("cancelled")
            msg = json.loads(p.stdout.readline(65000))
            if "error" in msg:
                self.close()
            return msg
        except Exception:
            self.close()
            raise


def execute(bucket, name, item, slot, warm=None):
    obj = bucket.blob(name + ".claim")
    try:
        obj.upload_from_string(str(time.time()), if_generation_match=0)
    except PreconditionFailed:
        return
    receipt = {"lease": item["lease"], "code_sha": item["code_sha"]}

    def publish(rows):
        if not rows:
            return
        bucket.blob(name + ".samples-" + str(rows[-1]["time_ms"])).upload_from_string(
            json.dumps(dict(lease=item["lease"], rows=rows)),
            if_generation_match=0,
            timeout=5,
            retry=None,
        )

    with Sampler(slot, sink=publish):
        compute(item, slot, warm, bucket, name, receipt)
    bucket.blob(name + ".receipt").upload_from_string(
        json.dumps(receipt), if_generation_match=0
    )


def compute(item, slot, warm, bucket, name, receipt):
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
        if warm and src.startswith("# gcompute: resident"):
            receipt.update(
                warm.run(
                    item,
                    env,
                    lambda: (
                        time.time() >= item["expires"]
                        or bucket.blob(name + ".cancel").exists()
                    ),
                )
            )
            return
        if warm:
            warm.close()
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
    slots_cache = [WarmProcess() for _ in range(slots)]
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
                    if int(data.get("slot", 0)) not in range(slots):
                        continue
                    slot = int(data.get("slot", 0))
                    if slot in inflight:
                        continue
                    inflight[slot] = pool.submit(
                        execute,
                        bucket,
                        b.name[:-8],
                        data,
                        slot if slots > 1 else None,
                        slots_cache[slot],
                    )
                    seen.add(b.name)
                    if len(inflight) >= slots:
                        break
            time.sleep(3)


if __name__ == "__main__":
    main()
