"""One resident per slot. Each key includes the provider's batch and installed code."""

import sys, json, gc, time, contextlib


class Resident:
    def __init__(self):
        self.key = None
        self.model = None

    def clear(self):
        self.model = None
        self.key = None
        gc.collect()
        torch = sys.modules.get("torch")
        if torch is not None and torch.cuda.is_initialized():
            torch.cuda.empty_cache()

    def run(self, source, signature, params, job_id):
        stats = {}

        def get_model(identity, factory):
            key = (signature, identity)
            hit = self.key == key and self.model is not None
            begin = time.monotonic()
            if not hit:
                self.clear()
                self.model = factory()
                self.key = key
            stats.update(hit=hit, load_seconds=round(time.monotonic() - begin, 6))
            return self.model

        ctx = dict(params=params, job_id=job_id, get_model=get_model)
        try:
            exec(source, ctx)
            result = ctx["result"]
            if stats:
                if not isinstance(result, dict):
                    raise ValueError("resident result must be an object")
                result = {**result, "model_cache": stats}
            return result
        except Exception:
            self.clear()
            raise
        finally:
            ctx.clear()


def serve():
    from pathlib import Path
    import hashlib

    cache = Resident()
    for line in sys.stdin:
        try:
            item = json.loads(line)
            files = {
                p.stem: p for p in (Path(__file__).parent / "templates").glob("*.py")
            }
            src = files[item["template"]].read_text()
            if (
                not src.startswith("# gcompute: resident")
                or hashlib.sha256(json.dumps(src).encode()).hexdigest()
                != item["code_sha"]
            ):
                raise ValueError("unknown resident template")
            signature = (item["batch"], item["code_sha"], item["cache_key"])
            with contextlib.redirect_stdout(sys.stderr):
                result = cache.run(src, signature, item["params"], item["id"])
            msg = json.dumps(dict(result=result), allow_nan=False)
            if len(msg) > 60000:
                raise ValueError("result size")
        except Exception as e:
            cache.clear()
            msg = json.dumps(dict(error=type(e).__name__))
        print(msg, flush=True)


if __name__ == "__main__":
    serve()
