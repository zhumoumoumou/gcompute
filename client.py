"""Local launcher. Requires only Python and OpenSSH."""

import argparse, sys, subprocess, time, webbrowser, socket, json, shutil, os
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument(
    "--query-only",
    action="store_true",
    help="Expose only discovery, plans, prices, credits, billing and metrics in MCP",
)
p.add_argument(
    "action", choices=["console", "mcp", "cloud", "check"], nargs="?", default="console"
)
alias = Path(__file__).parent / ".state" / "ssh-host"
p.add_argument(
    "--host",
    default=os.getenv(
        "GCOMPUTE_HOST", alias.read_text().strip() if alias.exists() else "gcompute"
    ),
)
sdk = alias.parent / "gcloud-path"
p.add_argument(
    "--gcloud", default=sdk.read_text().strip() if sdk.exists() else "gcloud"
)
a = p.parse_args()
if a.host.startswith("-"):
    p.error("invalid SSH host")
ssh = [
    "ssh",
    "-T",
    "-o",
    "ConnectTimeout=15",
    "-o",
    "ServerAliveInterval=10",
    "-o",
    "ServerAliveCountMax=3",
    "-o",
    "ExitOnForwardFailure=yes",
]
base = "cd ~/gcompute && { sh follow >/dev/null 2>&1 || true; } && sh service exec -T app python bridge.py"


def remote(args, **kw):
    return subprocess.run(ssh + [a.host, base + " " + args], **kw)


if a.action == "mcp":
    sys.exit(remote("--query-only" if a.query_only else "").returncode)
if a.action == "cloud":
    binary = shutil.which(a.gcloud) or str(Path(a.gcloud).resolve(strict=True))
    token = subprocess.check_output(
        [binary, "auth", "print-access-token"], text=True
    ).strip()
    if not token or "\n" in token:
        raise SystemExit("No Google Cloud session")
    project = subprocess.check_output(
        [binary, "config", "get-value", "project"], text=True
    ).strip()
    data = json.dumps(
        dict(token=token, expires=int(time.time()) + 3000, project=project)
    )
    sys.exit(remote("cloud_login", input=data, text=True).returncode)
if a.action == "check":
    sys.exit(remote("credits", input="{}", text=True).returncode)
port = 18792


def free():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", port))


free()
tunnel = subprocess.Popen(ssh + ["-N", "-L", "127.0.0.1:18792:127.0.0.1:18792", a.host])
try:
    ticket = remote("ticket", capture_output=True, text=True, check=True).stdout.strip()
    for _ in range(120):
        if tunnel.poll() is not None:
            raise SystemExit("Tunnel unavailable")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                break
        except OSError:
            time.sleep(0.25)
    else:
        raise SystemExit("SSH timeout")
    if tunnel.poll() is not None:
        raise SystemExit("SSH failed")
    webbrowser.open("http://127.0.0.1:18792/#ticket=" + ticket)
    print(
        "Console connected. Leave this window open. Ctrl+C to disconnect.", flush=True
    )
    failures = 0
    while True:
        started = time.monotonic()
        tunnel.wait()
        failures = 1 if time.monotonic() - started > 60 else failures + 1
        if failures > 6:
            raise SystemExit("SSH unavailable, restart the client")
        time.sleep(min(15, 2**failures))
        print("Restoring SSH tunnel", flush=True)
        tunnel = subprocess.Popen(
            ssh + ["-N", "-L", "127.0.0.1:18792:127.0.0.1:18792", a.host]
        )
except KeyboardInterrupt:
    pass
finally:
    tunnel.terminate()
