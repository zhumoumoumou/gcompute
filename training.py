"""Checkpoint at optimizer-step boundaries. Only load trusted worker-created objects."""

import hashlib, random, tempfile
from pathlib import Path


def fingerprint(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024**2), b""):
            h.update(chunk)
    return h.hexdigest()


def capture(
    path, model, optimizer, step, *, identity, scheduler=None, scaler=None, sampler=None
):
    import torch

    if type(step) != int or step < 0 or not identity:
        raise ValueError("checkpoint identity")
    state = dict(
        version=1,
        identity=identity,
        step=step,
        model=model.state_dict(),
        optimizer=optimizer.state_dict(),
        optimizer_type=type(optimizer).__qualname__,
        cpu_rng=torch.get_rng_state(),
        python_rng=random.getstate(),
        training=model.training,
        cuda_rng=torch.cuda.get_rng_state_all() if torch.cuda.is_initialized() else [],
    )
    for key, obj in [
        ("scheduler", scheduler),
        ("scaler", scaler),
        ("sampler", sampler),
    ]:
        if obj is not None:
            state[key] = [type(obj).__qualname__, obj.state_dict()]
    try:
        import numpy as np

        name, keys, pos, gauss, cache = np.random.get_state()
        state["numpy_rng"] = (name, keys.tolist(), pos, gauss, cache)
    except ImportError:
        pass
    path = Path(path)
    tmp = path.with_suffix(".partial")
    torch.save(state, tmp)
    tmp.replace(path)
    return fingerprint(path)


def restore(
    path,
    sha256,
    model,
    optimizer,
    *,
    identity,
    scheduler=None,
    scaler=None,
    sampler=None,
):
    import torch

    if fingerprint(path) != sha256:
        raise ValueError("checkpoint checksum")
    x = torch.load(path, map_location="cpu", weights_only=True)
    if (
        x["identity"] != identity
        or x["version"] != 1
        or type(optimizer).__qualname__ != x["optimizer_type"]
    ):
        raise ValueError("incompatible training input, model or optimizer")
    if len(x["cuda_rng"]) != (
        torch.cuda.device_count() if torch.cuda.is_initialized() else 0
    ):
        raise ValueError("CUDA topology changed")
    optional = [("scheduler", scheduler), ("scaler", scaler), ("sampler", sampler)]
    for key, obj in optional:
        if (key in x) != (obj is not None) or (
            obj is not None and type(obj).__qualname__ != x[key][0]
        ):
            raise ValueError("incompatible " + key)
    model.load_state_dict(x["model"], strict=True)
    model.train(x["training"])
    optimizer.load_state_dict(x["optimizer"])
    for key, obj in optional:
        if obj is not None:
            obj.load_state_dict(x[key][1])
    if "numpy_rng" in x:
        import numpy as np

        np.random.set_state(tuple(x["numpy_rng"]))
    random.setstate(x["python_rng"])
    torch.set_rng_state(x["cpu_rng"])
    if x["cuda_rng"]:
        torch.cuda.set_rng_state_all(x["cuda_rng"])
    return x["step"]


class TrainingStore:
    def __init__(self, bucket, job_id, identity):
        from checkpoints import Checkpoints

        self.manifest = Checkpoints(bucket, job_id)
        self.bucket = bucket
        self.identity = identity

    def save(self, model, optimizer, step, **kw):
        from google.api_core.exceptions import PreconditionFailed

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.pt"
            h = capture(p, model, optimizer, step, identity=self.identity, **kw)
            obj = self.bucket.blob(self.manifest.prefix + h + ".pt")
            try:
                obj.upload_from_filename(
                    str(p), if_generation_match=0, checksum="crc32c", timeout=300
                )
            except PreconditionFailed:
                obj.download_to_filename(str(p), timeout=300)
                if fingerprint(p) != h:
                    raise ValueError("state object conflict")
            obj.reload()
            if obj.size != p.stat().st_size:
                raise ValueError("checkpoint size mismatch")
            self.manifest.save(
                step,
                dict(
                    sha256=h,
                    size=obj.size,
                    generation=obj.generation,
                    identity=self.identity,
                ),
            )

    def resume(self, model, optimizer, **kw):
        entry = self.manifest.restore()
        if entry is None:
            return 0
        x = entry["progress"]
        if x["identity"] != self.identity:
            raise ValueError("different training data")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.pt"
            obj = self.bucket.blob(
                self.manifest.prefix + x["sha256"] + ".pt",
                generation=int(x["generation"]),
            )
            obj.download_to_filename(
                str(p), if_generation_match=int(x["generation"]), timeout=300
            )
            if p.stat().st_size != x["size"]:
                raise ValueError("checkpoint size mismatch")
            step = restore(
                p, x["sha256"], model, optimizer, identity=self.identity, **kw
            )
            if step != entry["step"]:
                raise ValueError("checkpoint step mismatch")
            return step


def fit(store_factory=None, interrupt=False):
    """Bounded reproducibility example with dropout, AdamW, scheduling and a shuffled stream."""
    import torch

    torch.set_num_threads(1)
    torch.manual_seed(712)
    random.seed(712)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    x = torch.randn(128, 16)
    y = x[:, :1] * 2 - x[:, 1:2]
    model = torch.nn.Sequential(
        torch.nn.Linear(16, 32),
        torch.nn.ReLU(),
        torch.nn.Dropout(0.25),
        torch.nn.Linear(32, 1),
    ).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=0.01)
    sched = torch.optim.lr_scheduler.StepLR(opt, step_size=5, gamma=0.8)
    scaler = torch.amp.GradScaler(device, enabled=device == "cuda")
    identity = dict(
        data=hashlib.sha256(x.numpy().tobytes() + y.numpy().tobytes()).hexdigest(),
        device=device,
        recipe=1,
        torch=str(torch.__version__),
    )
    store = store_factory(identity) if store_factory else None
    options = dict(scheduler=sched, scaler=scaler)
    start = store.resume(model, opt, **options) if store else 0
    losses = []
    for step in range(start + 1, 17):
        ids = random.sample(range(128), 16)
        opt.zero_grad(set_to_none=True)
        with torch.autocast(device, enabled=device == "cuda"):
            loss = torch.nn.functional.mse_loss(
                model(x[ids].to(device)), y[ids].to(device)
            )
        scaler.scale(loss).backward()
        scaler.step(opt)
        scaler.update()
        sched.step()
        losses.append(loss.item())
        if store and step == 8:
            store.save(model, opt, step, **options)
            if interrupt:
                raise InterruptedError("intentional step-8 interruption")
    h = hashlib.sha256()
    for w in model.parameters():
        h.update(w.detach().cpu().numpy().tobytes())
    return dict(
        device=device,
        resumed_from=start,
        steps=16,
        weights_sha256=h.hexdigest(),
        loss=losses[-1],
        lr=sched.get_last_lr()[0],
    )
