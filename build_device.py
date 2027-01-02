"""Build a self-contained Python zipapp with just the device relay modules."""

from pathlib import Path
import re, sys, zipfile


def build(dest, revision):
    if not re.fullmatch("[a-f0-9]{40}|local", revision):
        raise ValueError("invalid revision")
    root = Path(__file__).resolve().parent
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for f in ("device_store.py", "device_cli.py", "cloud_client.py"):
            z.writestr(f, (root / f).read_bytes())
        z.writestr("__main__.py", f"from device_cli import run\nrun({revision!r})\n")


if __name__ == "__main__":
    build(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "local")
