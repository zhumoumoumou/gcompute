"""Self-contained Linux sampler. No process names, command lines, IPs or credentials."""

import time, threading, subprocess, shutil
from pathlib import Path
from collections import deque


def read(p):
    try:
        return Path(p).read_text().strip()
    except OSError:
        return ""


def fields(p):
    return {
        x[0].rstrip(":"): int(x[1])
        for x in (line.split() for line in read(p).splitlines())
        if len(x) >= 2 and x[1].isdigit()
    }


def sample(slot=None, controller=False):
    point = {"time_ms": time.time_ns() // 1000000}

    def put(k, v):
        if isinstance(v, int) or (isinstance(v, str) and v.isdigit()):
            point[k] = int(v)

    put("cgroup_cpu_us", fields("/sys/fs/cgroup/cpu.stat").get("usage_usec"))
    put("cgroup_memory_bytes", read("/sys/fs/cgroup/memory.current"))
    put("cgroup_limit_bytes", read("/sys/fs/cgroup/memory.max"))
    put("cgroup_peak_bytes", read("/sys/fs/cgroup/memory.peak"))
    io = read("/sys/fs/cgroup/io.stat")
    for label, src in [
        ("cgroup_read_bytes", "rbytes="),
        ("cgroup_write_bytes", "wbytes="),
    ]:
        vals = [
            int(t[len(src) :])
            for t in io.split()
            if t.startswith(src) and t[len(src) :].isdigit()
        ]
        if vals:
            put(label, sum(vals))
    net = [
        line.split(":", 1)[1].split()
        for line in read("/proc/net/dev").splitlines()
        if ":" in line and line.split(":")[0].strip() != "lo"
    ]
    if net:
        put("net_rx_bytes", sum(int(v[0]) for v in net))
        put("net_tx_bytes", sum(int(v[8]) for v in net))
    if controller:
        return point
    mem = fields("/proc/meminfo")
    if "MemAvailable" in mem:
        put("host_ram_available_bytes", mem["MemAvailable"] * 1024)
        put("host_ram_total_bytes", mem["MemTotal"] * 1024)
    cpu = read("/proc/stat").splitlines()
    if cpu:
        parts = list(map(int, cpu[0].split()[1:9]))
        put("host_cpu_ticks", sum(parts))
        put("host_idle_ticks", parts[3] + parts[4])
    if shutil.which("nvidia-smi"):
        cmd = [
            "nvidia-smi",
            "--query-gpu=index,utilization.gpu,utilization.memory,memory.used,memory.total,power.draw,temperature.gpu",
            "--format=csv,noheader,nounits",
        ]
        if slot is not None:
            cmd += ["-i", str(slot)]
        try:
            lines = subprocess.check_output(
                cmd, text=True, timeout=3, stderr=subprocess.DEVNULL
            ).splitlines()
            for line in lines[:8]:
                index, *values = map(str.strip, line.split(","))
                if not index.isdigit():
                    continue
                for k, v in zip(
                    [
                        "busy_pct",
                        "memory_busy_pct",
                        "used_mib",
                        "total_mib",
                        "power_w",
                        "temperature_c",
                    ],
                    values,
                ):
                    try:
                        point["gpu" + index + "_" + k] = float(v)
                    except ValueError:
                        pass
        except (OSError, subprocess.SubprocessError):
            pass
    return point


class Sampler:
    def __init__(self, slot=None, interval=5, capacity=240, sink=None):
        self.slot = slot
        self.interval = interval
        self.buf = deque(maxlen=capacity)
        self.halt = threading.Event()
        self.sink = sink

    def flush(self):
        if self.sink and self.buf:
            try:
                self.sink(self.data())
                self.buf.clear()
            except Exception:
                pass

    def capture(self):
        try:
            self.buf.append(sample(self.slot))
        except Exception:
            pass

    def __enter__(self):
        self.capture()

        def run():
            while not self.halt.wait(self.interval):
                self.capture()
                if len(self.buf) >= 12:
                    self.flush()

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.halt.set()
        self.thread.join(timeout=12)
        self.capture()
        self.flush()

    def data(self):
        return list(self.buf)


def deltas(before, after):
    seconds = (after["time_ms"] - before["time_ms"]) / 1000
    if seconds <= 0:
        return {}
    out = {}
    for k in (
        "cgroup_read_bytes",
        "cgroup_write_bytes",
        "net_rx_bytes",
        "net_tx_bytes",
        "cgroup_cpu_us",
    ):
        if k in before and k in after and after[k] >= before[k]:
            v = (after[k] - before[k]) / seconds
            if k == "cgroup_cpu_us":
                out["cpu_cores"] = round(v / 1e6, 5)
            else:
                out[k + "_per_s"] = round(v, 2)
    if all(
        k in p for p in (before, after) for k in ("host_cpu_ticks", "host_idle_ticks")
    ):
        ticks = after["host_cpu_ticks"] - before["host_cpu_ticks"]
        idle = after["host_idle_ticks"] - before["host_idle_ticks"]
        if ticks > 0 and 0 <= idle <= ticks:
            out["host_busy_pct"] = round(100 * (1 - idle / ticks), 2)
    return out
