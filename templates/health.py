import os, platform, subprocess, shutil

result = dict(
    python=platform.python_version(),
    cpu=os.cpu_count(),
    free_gib=shutil.disk_usage(".").free // 2**30,
)
if shutil.which("nvidia-smi"):
    result["gpu"] = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,memory.free",
            "--format=csv,noheader",
        ],
        text=True,
    ).splitlines()
