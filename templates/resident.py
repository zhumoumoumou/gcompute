# gcompute: resident
"""Single-device hot-model example with bounded, deterministic weights."""

import time, torch

params = globals()["params"]
device = "cuda" if torch.cuda.is_available() else "cpu"
width = int(params.get("width", 1024))
if width not in (256, 512, 1024, 2048, 4096):
    raise ValueError("width")


def load():
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(123)
        return (
            torch.nn.Sequential(
                torch.nn.Linear(width, width),
                torch.nn.GELU(),
                torch.nn.Linear(width, width),
            )
            .to(device)
            .eval()
        )


model = globals()["get_model"](("dense-v1", width, device), load)
tic = time.monotonic()
with torch.inference_mode():
    value = model(torch.ones(8, width, device=device)).mean().item()
result = dict(
    device=device,
    width=width,
    forward_seconds=round(time.monotonic() - tic, 6),
    value=value,
    bytes=sum(p.numel() * p.element_size() for p in model.parameters()),
)
