"""Install the per-user gcompute relay and pair one OS device with its owner."""

import argparse, hashlib, json, os, re, secrets, shutil, socket, subprocess, sys, tempfile, time, tomllib, webbrowser, zipfile, io, shlex
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen, Request
from urllib.error import HTTPError, URLError
from device_store import vault, protect_backup
from cloud_client import Client

HOME = Path.home()
ROOT = HOME / ".local" / "share" / "gcompute"
APP = ROOT / "gcompute.pyz"
BIN = HOME / ".local" / "bin" / ("gcompute.cmd" if os.name == "nt" else "gcompute")
CONFIG = {
    "codex": Path(os.environ.get("CODEX_HOME") or HOME / ".codex") / "config.toml",
    "antigravity": HOME / ".gemini" / "config" / "mcp_config.json",
    "kimi": Path(os.environ.get("KIMI_CODE_HOME") or HOME / ".kimi-code") / "mcp.json",
}
REPO = "zhumoumoumou/gcompute"
MARKER = "gcompute-device-v1"


def ensure(ok, msg):
    if not ok:
        raise ValueError(msg)


def safe(p):
    ensure(
        p.is_absolute() and ".." not in p.parts and p.resolve() == p,
        "unsafe configuration path",
    )
    for node in [p, *p.parents]:
        ensure(
            not node.is_symlink() and not getattr(node, "is_junction", lambda: False)(),
            "linked configuration path",
        )
    if p.exists():
        ensure(p.is_file() and p.stat().st_nlink == 1, "unsafe file")
    return p


def write(path, raw, mode=0o600):
    safe(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        except Exception:
            f.close()
            tmp.unlink()
            raise
    try:
        tmp.chmod(mode)
        os.replace(tmp, safe(path))
    finally:
        tmp.unlink(missing_ok=True)


def original(path):
    return safe(path).read_bytes() if path.exists() else None


def parse(agent, raw):
    s = (raw or b"").decode("utf-8-sig")
    if not s.strip():
        return {}
    if agent == "codex":
        return tomllib.loads(s)

    def pairs(items):
        result = dict(items)
        ensure(len(result) == len(items), "duplicate JSON keys, refusing to edit")
        return result

    return json.loads(s, object_pairs_hook=pairs)


def config(agent):
    data = dict(
        command=sys.executable, args=["-I", "-B", str(APP), "mcp", "--agent", agent]
    )
    if agent in ("antigravity", "kimi"):
        data["args"].insert(4, "--portable")
    if agent == "codex":
        data.update(startup_timeout_sec=60, tool_timeout_sec=180)
    return data


def section(agent):
    return "mcp_servers" if agent == "codex" else "mcpServers"


def change(agent, raw, remove=False):
    doc = parse(agent, raw)
    key = section(agent)
    servers = doc.setdefault(key, {})
    old = servers.get("gcompute")
    target = config(agent)
    if old is None and remove:
        return raw
    if old is not None:
        ensure(
            isinstance(old, dict)
            and old.get("args")
            in (target["args"], [a for a in target["args"] if a != "--portable"])
            and set(old) == set(target),
            "existing unmanaged gcompute entry in " + agent,
        )
        if not remove and old == target:
            return raw
    if remove:
        del servers["gcompute"]
    else:
        servers["gcompute"] = target
    if agent == "codex":
        s = (raw or b"").decode("utf-8-sig")
        nl = "\r\n" if "\r\n" in s else "\n"
        start = "# BEGIN " + MARKER
        end = "# END " + MARKER
        if old is not None:
            ensure(s.count(start) == s.count(end) == 1, "missing managed TOML markers")
            i = s.index(start)
            j = s.index(end, i) + len(end)
            s = s[:i] + s[j:].removeprefix(nl)
        else:
            ensure(start not in s and end not in s, "unexpected managed markers")
        if not remove:
            if s and not s.endswith("\n"):
                s += nl
            s += nl.join(
                [
                    start,
                    "[mcp_servers.gcompute]",
                    *[
                        k + " = " + json.dumps(v, ensure_ascii=False)
                        for k, v in target.items()
                    ],
                    end,
                    "",
                ]
            )
    else:
        s = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    out = (
        b"\xef\xbb\xbf" if raw and raw.startswith(b"\xef\xbb\xbf") else b""
    ) + s.encode()
    ensure(parse(agent, out) == doc, "merged configuration mismatch")
    return out


def detect():
    return [
        a
        for a, f in CONFIG.items()
        if f.parent.exists()
        or shutil.which(a)
        or (a == "antigravity" and shutil.which("agy"))
    ]


def shim():
    if os.name == "nt":
        return (
            "@echo off\r\nrem "
            + MARKER
            + '\r\n"'
            + sys.executable
            + '" -I -B "'
            + str(APP)
            + '" %*\r\n'
        ).encode()
    return (
        "#!/bin/sh\n# "
        + MARKER
        + "\nexec "
        + shlex.quote(sys.executable)
        + " -I -B "
        + shlex.quote(str(APP))
        + ' "$@"\n'
    ).encode()


def check_archive(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        ensure(
            set(z.namelist())
            == {"__main__.py", "device_cli.py", "device_store.py", "cloud_client.py"}
            and not z.testzip(),
            "unexpected bundle",
        )
        return z.read("__main__.py")


def apply(agents, remove=False, archive=None):
    changes = []
    for a in agents:
        p = CONFIG[a]
        old = original(p)
        new = change(a, old, remove)
        if old != new:
            changes.append((p, old, new, a))
    oldshim = original(BIN)
    ensure(
        oldshim is None or MARKER.encode() in oldshim,
        "unmanaged command already exists",
    )
    oldapp = original(APP)
    if oldapp:
        check_archive(oldapp)
    if not remove:
        if archive is None:
            archive = Path(sys.argv[0]).read_bytes()
        check_archive(archive)
        if archive != oldapp:
            changes.insert(0, (APP, oldapp, archive, "runtime"))
        if oldshim != shim():
            changes.insert(0, (BIN, oldshim, shim(), "launcher"))
    elif set(agents) == set(CONFIG):
        if oldshim is not None:
            changes.append((BIN, oldshim, None, "launcher"))
        if oldapp is not None:
            changes.append((APP, oldapp, None, "runtime"))
    backup = (
        ROOT / "backups" / (time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3))
    )
    done = []
    try:
        for path, old, new, name in changes:
            if old is not None and name in CONFIG:
                write(
                    backup / (name + (".dpapi" if os.name == "nt" else ".bak")),
                    protect_backup(old),
                )
            ensure(original(path) == old, "config changed during install")
            if new is None:
                safe(path).unlink()
            else:
                write(path, new, 0o700 if path == BIN else 0o600)
            done.append((path, old))
    except Exception:
        for path, old in reversed(done):
            if old is None:
                safe(path).unlink(missing_ok=True)
            else:
                write(path, old, 0o700 if path == BIN else 0o600)
        raise
    print(
        "unregistered" if remove else "registered",
        ", ".join(agents),
        "changed",
        len(changes),
    )
    if backup.exists():
        print("backups", backup)
    if not remove:
        print("launcher", BIN)


def update():
    with urlopen(
        "https://api.github.com/repos/" + REPO + "/releases/latest", timeout=20
    ) as res:
        d = json.load(res)
    tag = d["tag_name"]
    ensure(
        re.fullmatch("build-[0-9a-f]{40}", tag)
        and d["author"]["login"] == "github-actions[bot]"
        and d["target_commitish"] == tag[6:]
        and not d["draft"]
        and not d["prerelease"],
        "unexpected release",
    )
    asset = next((x for x in d["assets"] if x["name"] == "gcompute.pyz"), None)
    ensure(
        asset
        and 0 < asset["size"] <= 2000000
        and asset["uploader"]["login"] == "github-actions[bot]",
        "no device installer found",
    )
    url = "https://github.com/" + REPO + "/releases/download/" + tag + "/gcompute.pyz"
    ensure(url == asset["browser_download_url"], "unexpected download source")
    with urlopen(url, timeout=45) as res:
        ensure(res.geturl().startswith("https://"), "HTTPS required")
        raw = res.read(2000001)
    ensure(
        asset["digest"] == "sha256:" + hashlib.sha256(raw).hexdigest()
        and tag[6:].encode() in check_archive(raw),
        "bundle checksum mismatch",
    )
    ensure(original(APP), "install first")
    write(APP, raw)
    print("updated", tag)


class Relay(Client):
    def __init__(self, info, agent=None):
        super().__init__(info["url"])
        self.key = info.get("token")
        if agent:
            self.opener.addheaders = [("User-Agent", "gcompute-device/" + agent)]

    def token(self):
        ensure(self.key, "use gcompute login")
        return self.key

    def device(self, path, **data):
        headers = {"Content-Type": "application/json"}
        if path == "revoke":
            headers["Authorization"] = "Bearer " + self.token()
        req = Request(
            self.url[:-4] + "/device/" + path,
            data=json.dumps(data).encode(),
            headers=headers,
        )
        with self.opener.open(req, timeout=20) as r:
            return json.load(r)


def endpoint(value):
    value = value.rstrip("/")
    p = urlsplit(value)
    ensure(
        p.path in ("", "/mcp")
        and p.hostname
        and value == "https://" + p.netloc + p.path
        and not p.query
        and not p.fragment,
        "expected https://host/mcp",
    )
    return "https://" + p.netloc + "/mcp"


def login(url, name, no_browser):
    target = endpoint(url)
    old = vault()
    if old:
        ensure(old["url"] == target, "logout from the previous host first")
        try:
            probe(old)
            print("already connected", old["url"])
            return
        except HTTPError as e:
            if e.code != 401:
                raise
    c = Relay({"url": target})
    d = c.device("start", label=name)
    code = d["user_code"]
    verify = target[:-4] + "/#pair"
    print("Open", verify, "and confirm the device and permissions.")
    print("Pairing code", code, "(10 minutes)", flush=True)
    if not no_browser:
        webbrowser.open(verify + "=" + code)
    until = time.monotonic() + min(600, d["expires_in"])
    while time.monotonic() < until:
        time.sleep(max(5, d["interval"]))
        try:
            r = c.device("poll", device_code=d["device_code"])
        except HTTPError:
            raise
        except (URLError, TimeoutError):
            continue
        if r.get("error") == "authorization_pending":
            continue
        ensure(r.get("token"), "pairing denied or expired")
        info = dict(url=target, token=r["token"], id=r["id"])
        try:
            vault("set", info)
            ensure(vault() == info, "credential verification failed")
        except Exception:
            Relay(info).device("revoke")
            raise
        print("paired", name, r["role"], "GCP paid:", r["paid"])
        return
    raise ValueError("pairing timed out")


def logout():
    info = vault()
    if info:
        try:
            Relay(info).device("revoke")
        except HTTPError as e:
            if e.code != 401:
                raise
        vault("delete")
    print("logged out")


def messages(agent=None):
    return [
        dict(
            jsonrpc="2.0",
            id=1,
            method="initialize",
            params=dict(
                protocolVersion="2025-06-18",
                clientInfo=dict(name="gcompute-doctor", version="1"),
                capabilities={},
            ),
        ),
        dict(jsonrpc="2.0", method="notifications/initialized"),
        dict(jsonrpc="2.0", id=2, method="tools/list", params={}),
        dict(
            jsonrpc="2.0",
            id=3,
            method="tools/call",
            params=dict(
                name="credits_status"
                if agent in ("antigravity", "kimi")
                else "credits.status",
                arguments={},
            ),
        ),
    ]


def probe(info):
    r = Relay(info).rpc(messages()[0])
    ensure(r["result"]["serverInfo"]["name"] == "gcompute", "server mismatch")


def doctor(agents):
    failed = []
    for a in agents:
        try:
            rec = parse(a, original(CONFIG[a]))[section(a)]["gcompute"]
            ensure(rec == config(a), "unmanaged registration")
            p = subprocess.run(
                [rec["command"], *rec["args"]],
                input="".join(json.dumps(x) + "\n" for x in messages(a)),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=75,
            )
            ensure(p.returncode == 0, "relay failed")
            init, tools, credits = [
                json.loads(s)["result"] for s in p.stdout.splitlines()
            ]
            ensure(
                init["serverInfo"]["name"] == "gcompute" and not credits.get("isError"),
                "health check failed",
            )
            names = [t["name"] for t in tools["tools"]]
            expected = messages(a)[-1]["params"]["name"]
            ensure(
                expected in names and len(names) == len(set(names)),
                "tool discovery failed",
            )
            if a in ("kimi", "antigravity"):
                ensure(
                    all(
                        re.fullmatch("[a-zA-Z0-9_-]{1,64}", "mcp_gcompute_" + n)
                        for n in names
                    ),
                    "invalid tool name",
                )
            print(a, "OK", len(names), "tools;", expected, "OK")
        except Exception as e:
            print(a, "failed", type(e).__name__, file=sys.stderr)
            failed.append(a)
    ensure(not failed, "run login and sync to repair")


def portable_result(answer, aliases):
    for tool in answer.get("result", {}).get("tools", []):
        original = tool["name"]
        name = original.replace(".", "_")
        ensure(
            re.fullmatch("[a-zA-Z0-9_-]{1,64}", "mcp_gcompute_" + name)
            and aliases.get(name, original) == original,
            "incompatible MCP tool name",
        )
        aliases[name] = original
        tool["name"] = name
    return answer


def route_call(client, msg, portable, aliases):
    method = msg.get("method", "")
    if portable and method == "tools/call":
        args = msg["params"]
        name = args["name"]
        # Some hosts persist a tool list across process restarts.
        if name not in aliases:
            portable_result(client.rpc(messages()[2]), aliases)
        ensure(name in aliases, "unknown tool")
        msg = dict(msg, params=dict(args, name=aliases[name]))
    answer = client.rpc(msg)
    if portable and method == "tools/list" and answer is not None:
        return portable_result(answer, aliases)
    return answer


def relay(agent, portable=False):
    portable = portable or agent in ("antigravity", "kimi")
    aliases = {}

    ensure(vault(), "Device not paired. Run gcompute login.")
    for line in sys.stdin.buffer:
        msg = json.loads(line)
        try:
            info = vault()
            ensure(info, "signed out")
            answer = route_call(Relay(info, agent), msg, portable, aliases)
        except Exception as e:
            status = getattr(e, "code", None)
            why = (
                "Device authorization expired or revoked"
                if status == 401
                else "gcompute transport failed"
            )
            answer = dict(
                jsonrpc="2.0", id=msg.get("id"), error=dict(code=-32001, message=why)
            )
        if answer is not None and "id" in msg:
            print(json.dumps(answer, ensure_ascii=True), flush=True)


def main(revision):
    ap = argparse.ArgumentParser(prog="gcompute")
    ap.add_argument("--version", action="version", version=revision)
    commands = ap.add_subparsers(dest="cmd", required=True)
    for cmd in (
        "login",
        "install",
        "sync",
        "doctor",
        "update",
        "logout",
        "uninstall",
        "mcp",
    ):
        p = commands.add_parser(cmd)
        if cmd in ("install", "sync", "doctor", "uninstall"):
            p.add_argument(
                "agents", nargs="*", metavar="AGENT", help="codex, antigravity, kimi"
            )
        if cmd in ("login", "install"):
            p.add_argument("--url", default=os.getenv("GCOMPUTE_URL"))
            p.add_argument("--name", default=socket.gethostname()[:64])
            p.add_argument("--no-browser", action="store_true")
        if cmd == "mcp":
            p.add_argument("--agent", choices=CONFIG)
            p.add_argument(
                "--portable",
                action="store_true",
                help="Use underscore-only MCP tool names",
            )
    a = ap.parse_args()
    if a.cmd == "mcp":
        return relay(a.agent, a.portable)
    if a.cmd == "logout":
        return logout()
    if a.cmd == "update":
        return update()
    if a.cmd == "login":
        u = a.url or (vault() or {}).get("url") or input("MCP URL: ").strip()
        return login(u, a.name, a.no_browser)
    agents = list(
        dict.fromkeys(a.agents or (list(CONFIG) if a.cmd == "uninstall" else detect()))
    )
    ensure(
        agents and all(x in CONFIG for x in agents), "select codex, antigravity, kimi"
    )
    if a.cmd == "doctor":
        return doctor(agents)
    if a.cmd == "uninstall":
        if set(agents) == set(CONFIG):
            logout()
        return apply(agents, True)
    apply(agents)
    if a.cmd == "install" and a.url:
        login(a.url, a.name, a.no_browser)


def run(revision):
    try:
        main(revision)
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile) as e:
        reason = str(e) if type(e) is ValueError else type(e).__name__
        if isinstance(e, HTTPError):
            reason = "HTTP " + str(e.code)
        raise SystemExit("gcompute: " + reason) from None
