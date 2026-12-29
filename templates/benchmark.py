"""Bounded CUDA throughput sample for a runtime with PyTorch already installed."""

import torch, time

params = globals().get("params", {})
if not torch.cuda.is_available():
    raise RuntimeError("CUDA required")
size = int(params.get("size", 2048))
if size not in (1024, 2048, 4096):
    raise ValueError("size")
n = max(2, min(200, int(params.get("steps", 50))))
torch.cuda.reset_peak_memory_stats()
a = torch.randn(size, size, device="cuda", dtype=torch.float16)
b = torch.randn_like(a)
c = a @ b
torch.cuda.synchronize()
start = time.monotonic()
for _ in range(n):
    c = a @ b
torch.cuda.synchronize()
elapsed = time.monotonic() - start
result = dict(
    gpu=torch.cuda.get_device_name(),
    size=size,
    steps=n,
    elapsed=elapsed,
    tflops=2 * size**3 * n / elapsed / 1e12,
    peak_bytes=torch.cuda.max_memory_allocated(),
)
del a, b, c
