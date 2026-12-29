"""Isolated CLI process. OAuth exists only in this process and anonymous tmpfs."""

import io, contextlib, json, os, sys
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials
from colab_cli import cli, common


def main(req):
    grant = json.loads(os.environ.pop("GOOGLE_GRANT"))
    common.get_credentials = lambda *a, **kw: AuthorizedSession(
        Credentials.from_authorized_user_info(grant)
    )
    client = common.state.client

    def invoke(args):
        buf = io.StringIO()
        common.state._sessions = None
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            try:
                cli.app(args, prog_name="colab", standalone_mode=False)
            except SystemExit as e:
                if e.code:
                    raise
        return buf.getvalue()

    op = req["op"]
    if op == "usage":
        v = client.get_consumption_user_info()
        return dict(
            balance=v.paid_compute_units_balance,
            rate=v.consumption_rate_hourly,
            active=v.assignments_count,
        )
    if op == "list":
        return [
            dict(
                remote=a.endpoint, device=a.accelerator.name, shape=a.machine_shape.name
            )
            for a in client.list_assignments()
        ]
    rid = req["id"]
    if op == "adopt":
        from colab_cli.state import SessionState

        a = next(a for a in client.list_assignments() if a.endpoint == req["remote"])
        info = a.runtime_proxy_info
        import requests

        response = requests.get(
            info.url.rstrip("/") + "/api/kernels",
            params={"authuser": "0", "colab-runtime-proxy-token": info.token},
            timeout=15,
        )
        response.raise_for_status()
        ks = response.json()
        if len(ks) != 1 or ks[0]["execution_state"] != "idle":
            raise ValueError("not idle")
        common.state.store.add(
            SessionState(
                name=rid,
                endpoint=a.endpoint,
                token=info.token,
                url=info.url,
                token_expires_at=info.expires_at(),
                variant=a.variant.name,
                accelerator=a.accelerator.name,
                machine_shape=a.machine_shape.name,
                kernel_id=ks[0]["id"],
            )
        )
        return True
    if op == "new":
        args = ["new", "-s", rid]
        if req["device"] != "CPU":
            args += ["--gpu", req["device"]]
        if req["high_ram"]:
            args += ["--high-mem"]
        invoke(args)
        return common.state.store.get(rid).endpoint
    session = common.state.store.get(rid)
    if op == "stop":
        if not any(a.endpoint == req["remote"] for a in client.list_assignments()):
            return True
        client.unassign(req["remote"])
        return not any(a.endpoint == req["remote"] for a in client.list_assignments())
    if session is None or session.endpoint != req["remote"]:
        raise RuntimeError("session mismatch")
    with open("payload.py", "w") as f:
        f.write(req["code"])
    out = invoke(
        ["exec", "-s", rid, "--timeout", str(req["seconds"]), "-f", "payload.py"]
    )
    for line in reversed(out.splitlines()):
        if line.startswith("GCOMPUTE_RESULT "):
            return json.loads(line[16:])
    raise RuntimeError("missing result")


if __name__ == "__main__":
    try:
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            result = main(json.load(sys.stdin))
        print(json.dumps(result))
    except BaseException as exc:
        print(type(exc).__name__)
        sys.exit(1)
