"""Operator-installed, unprivileged release poller. No unattended host script updates."""

import fcntl, hashlib, json, os, re, subprocess, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
STATE = ROOT / ".state"
REPO = "zhumoumoumou/gcompute"
BASE = "https://api.github.com/repos/" + REPO
HEALTH = "http://127.0.0.1:18792/health"


def request(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "gcompute-installer/1",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def run(*args, env=None, timeout=120):
    return subprocess.check_output(args, text=True, timeout=timeout, env=env).strip()


def gate(mode):
    run("sh", "service", "exec", "-T", "app", "python", "deploy_gate.py", mode)


def deploy(tag, revision):
    run(
        "sh",
        "service",
        "up",
        "-d",
        "--no-deps",
        "--no-build",
        "--pull",
        "never",
        "app",
        env=dict(os.environ, GCOMPUTE_IMAGE=tag),
    )
    for _ in range(30):
        try:
            health = request(HEALTH)
            if health.get("ok") and (
                not revision or health.get("revision") == revision
            ):
                run("sh", "service", "exec", "-T", "app", "python", "check.py")
                return
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError("app did not become healthy")


def write(name, text):
    p = STATE / (name + ".tmp")
    p.write_text(text + "\n")
    p.replace(STATE / name)


def read(name, default=""):
    p = STATE / name
    return p.read_text().strip() if p.is_file() else default


def main():
    require(not STATE.is_symlink() and STATE.is_dir(), "missing state")
    if (STATE / "hold").exists():
        return
    lock = (STATE / "update.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    rel = request(BASE + "/releases/latest")
    require(
        rel["author"]["login"] == "github-actions[bot]"
        and not rel["draft"]
        and not rel["prerelease"],
        "publisher",
    )
    tag = rel["tag_name"]
    require(re.fullmatch("build-[0-9a-f]{40}", tag), "tag format")
    rev = tag[6:]
    target = "gcompute:" + rev
    current = read("current", "gcompute-app:latest")
    if target == current or read("failed") == rev:
        return
    require(rel["target_commitish"] == rev, "target mismatch")
    runs = request(
        BASE
        + "/actions/workflows/build.yml/runs?branch=main&head_sha="
        + rev
        + "&status=success&per_page=5"
    )
    require(
        any(
            r["head_sha"] == rev
            and r["head_branch"] == "main"
            and r["event"] in ("push", "workflow_dispatch")
            and r["conclusion"] == "success"
            and r["head_repository"]["full_name"] == REPO
            and r["repository"]["id"] == 1516060984
            for r in runs["workflow_runs"]
        ),
        "missing successful workflow",
    )
    require(request(BASE + "/commits/main")["sha"] == rev, "not current main")
    asset = next(a for a in rel["assets"] if a["name"] == "gcompute-amd64.tar.gz")
    url = (
        "https://github.com/" + REPO + "/releases/download/" + tag + "/" + asset["name"]
    )
    require(
        url == asset["browser_download_url"]
        and 0 < asset["size"] < 550 * 1024**2
        and asset["uploader"]["login"] == "github-actions[bot]",
        "unexpected asset",
    )
    if (
        read("staged") != rev
        or subprocess.run(
            ["sudo", "-n", "docker", "image", "inspect", target],
            stdout=subprocess.DEVNULL,
        ).returncode
    ):
        bundle = STATE / "image.tar.gz"
        run(
            "curl",
            "-fsSL",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--max-filesize",
            str(asset["size"]),
            "--retry",
            "2",
            "-o",
            str(bundle),
            url,
            timeout=300,
        )
        with bundle.open("rb") as stream:
            require(
                "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
                == asset["digest"],
                "digest mismatch",
            )
        print("validated", rev, flush=True)
        run("sudo", "-n", "docker", "load", "-i", str(bundle), timeout=180)
        bundle.unlink()
        write("staged", rev)
    label = run(
        "sudo",
        "-n",
        "docker",
        "image",
        "inspect",
        "--format",
        '{{ index .Config.Labels "org.opencontainers.image.revision" }}',
        target,
    )
    require(label == rev, "image mismatch")
    try:
        gate("lock")
    except subprocess.CalledProcessError as e:
        if e.returncode == 75:
            print("busy, retry later")
            return
        raise
    try:
        try:
            deploy(target, rev)
        except Exception:
            write("failed", rev)
            deploy(current, None)
            raise RuntimeError("rolled back " + rev)
        previous = read("previous")
        write("previous", current)
        write("current", target)
        print("running", rev)
        if re.fullmatch("gcompute:[0-9a-f]{40}", previous) and previous not in (
            current,
            target,
        ):
            subprocess.run(
                ["sudo", "-n", "docker", "image", "rm", previous], check=False
            )
    finally:
        gate("unlock")


if __name__ == "__main__":
    main()
