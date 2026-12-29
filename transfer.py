"""Worker-side content cache. Transfers never pass through the scheduler."""

import hashlib, time, fcntl, shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(bucket, asset, root, streams=4, block=16 * 1024**2):
    h = asset["sha256"]
    if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
        raise ValueError("digest")
    if not asset["object"].startswith("gcompute/inputs/"):
        raise ValueError("prefix")
    root = Path(root)
    root.mkdir(exist_ok=True, parents=True)
    if root.is_symlink():
        raise ValueError("symlink")
    dst = root / h
    with (root / (h + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if dst.exists():
            if dst.is_symlink() or sha(dst) != h:
                raise ValueError("cache corrupt")
            return dst
        b = bucket.blob(asset["object"])
        b.reload()
        if b.size != asset["size"]:
            raise ValueError("size")
        gen = b.generation
        parts = root / (h + "." + str(gen))
        parts.mkdir(exist_ok=True)
        if shutil.disk_usage(root).free < 2 * b.size + 64 * 1024**2:
            raise OSError("cache capacity")

        def part(off):
            path = parts / str(off)
            size = min(b.size - off, block)
            if path.exists() and path.stat().st_size == size:
                return path
            tmp = path.with_suffix(".part")
            b.download_to_filename(
                str(tmp),
                start=off,
                end=off + size - 1,
                if_generation_match=gen,
                raw_download=True,
                timeout=120,
            )
            if tmp.stat().st_size != size:
                raise IOError("short read")
            tmp.replace(path)
            return path

        scratch = parts / "merged.part"
        streams = max(1, min(8, streams))
        offsets = list(range(0, b.size, block))
        width = 1
        peak = 0
        with (
            ThreadPoolExecutor(max_workers=max(1, min(8, streams))) as pool,
            scratch.open("wb") as out,
        ):
            while offsets:
                chunk = offsets[:width]
                start = time.monotonic()
                try:
                    paths = list(pool.map(part, chunk))
                except Exception:
                    if width == 1:
                        raise
                    width = max(1, width // 2)
                    time.sleep(2)
                    continue
                elapsed = time.monotonic() - start
                rate = sum(p.stat().st_size for p in paths) / max(0.001, elapsed)
                if rate > peak * 1.08:
                    peak = rate
                    width = min(streams, 8, 2 * width)
                elif rate < peak * 0.8:
                    width = max(1, width // 2)
                for p in paths:
                    with p.open("rb") as f:
                        shutil.copyfileobj(f, out)
                offsets = offsets[len(chunk) :]
        if sha(scratch) != h:
            for p in parts.iterdir():
                p.unlink()
            raise IOError("checksum")
        scratch.replace(dst)
        for p in parts.iterdir():
            p.unlink()
        parts.rmdir()
        return dst


def upload(bucket, lease, path):
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ValueError("expected regular output")
    obj = bucket.blob("gcompute/results/" + lease + "/" + path.name)
    h = sha(path)
    obj.metadata = {"sha256": h}
    obj.upload_from_filename(
        str(path), if_generation_match=0, checksum="crc32c", timeout=180
    )
    obj.reload()
    if obj.size != path.stat().st_size:
        raise ValueError("remote size")
    return dict(
        name=path.name,
        object=obj.name,
        generation=obj.generation,
        size=obj.size,
        sha256=h,
    )
