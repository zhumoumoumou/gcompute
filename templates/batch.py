"""Example generic batch adapter. Set workload limits in code, not in task input."""

import torch, time

params = globals().get("params", {})
if not torch.cuda.is_available():
    raise RuntimeError("GPU required")
count = max(1, min(128, int(params.get("count", 16))))
size = int(params.get("size", 1024))
if size not in (512, 1024, 2048):
    raise ValueError("size")
free, total = torch.cuda.mem_get_info()
width = max(1, min(16, int(free * 0.4 / (size * size * 12))))
started = time.monotonic()
torch.cuda.reset_peak_memory_stats()
records = []
weights = torch.eye(size, device="cuda", dtype=torch.float16)
while len(records) < count:
    n = min(width, count - len(records))
    try:
        inputs = torch.stack(
            [
                torch.randn(
                    (size, size),
                    device="cuda",
                    dtype=torch.float16,
                    generator=torch.Generator(device="cuda").manual_seed(i),
                )
                for i in range(len(records), len(records) + n)
            ]
        )
        values = (inputs @ weights).mean((1, 2)).tolist()
        records.extend(values)
        del inputs
    except torch.cuda.OutOfMemoryError:
        if n == 1:
            raise
        width = max(1, n // 2)
        if "inputs" in globals():
            del inputs
        torch.cuda.empty_cache()
result = dict(
    seconds=time.monotonic() - started,
    batch=width,
    samples=records,
    peak_bytes=torch.cuda.max_memory_allocated(),
)
