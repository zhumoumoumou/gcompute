"""stdio bridge. Run only inside the app container via SSH."""

import sys, json, requests
from pathlib import Path


def rpc(op, args=None):
    route = "/ticket" if op == "ticket" else "/api/" + op
    r = requests.post(
        "http://127.0.0.1:8080" + route,
        json=args or {},
        headers={"X-Internal": Path("/tmp/gcompute/internal").read_text()},
        timeout=150,
    )
    if not r.ok:
        raise ValueError(r.json().get("error", "request failed"))
    return r.json()


if __name__ == "__main__" and len(sys.argv) > 1:
    a = sys.argv[1]
    if a == "ticket":
        print(rpc(a)["ticket"])
    else:
        print(json.dumps(rpc(a, json.load(sys.stdin))))
    sys.exit()
from mcp.server.fastmcp import FastMCP

m = FastMCP("gcompute")


@m.tool(name="jobs.templates")
def templates() -> dict:
    """Installed operator-reviewed templates, digests and submission schema. No inline code or secrets."""
    return rpc("templates")


@m.tool(name="jobs.plan")
def plan(spec: dict) -> dict:
    """Preview placement without allocation. Use jobs.templates for schema."""
    return rpc("plan", spec)


@m.tool(name="jobs.submit")
def submit(spec: dict) -> dict:
    """Enqueue approved workload. Idempotent by batch and key. Defaults to demo. Never send credentials."""
    return rpc("submit", spec)


@m.tool(name="jobs.get")
def get(id: str) -> dict:
    """Read status and receipts."""
    return rpc("job", {"id": id})


@m.tool(name="jobs.explain")
def explain(id: str) -> dict:
    """Explain why a queued job is waiting."""
    j = get(id)
    return j.get("plan") or {"state": j["state"]}


@m.tool(name="jobs.events")
def events(after: int = 0, id: str = "") -> list:
    """Incremental events, optionally scoped to a subject."""
    return rpc("events", {"after": after, "id": id})


@m.tool(name="jobs.cancel")
def cancel(id: str) -> dict:
    """Request cancellation. A pending or unknown cancellation still holds the lease."""
    return rpc("cancel", {"id": id})


@m.tool(name="jobs.resume")
def resume(id: str) -> dict:
    """Retry a confirmed failed or cancelled task, rechecking all budgets."""
    return rpc("resume", {"id": id})


@m.tool(name="jobs.priority")
def priority(id: str, value: int) -> dict:
    """Change priority from 0 to 9, highest first."""
    return rpc("priority", {"id": id, "value": value})


@m.tool(name="credits.status")
def credits(refresh_colab: bool = False) -> dict:
    """Read confirmed credits, optionally refresh Colab account usage."""
    if refresh_colab:
        rpc("refresh")
    return rpc("credits")


@m.tool(name="resources.list")
def resources(refresh_cloud: bool = False) -> dict:
    """Managed leases and observed sessions. Optionally refresh configured GCE zones."""
    if refresh_cloud:
        rpc("cloud_inventory")
    return rpc("resources")


@m.tool(name="resources.inspect")
def inspect_resource(id: str) -> dict:
    """Return one managed resource and its active reference count."""
    return next(r for r in resources()["resources"] if r["id"] == id)


@m.tool(name="resources.protect")
def protect(id: str) -> dict:
    """Block further dispatch and idle release until admin unprotects."""
    return rpc("protect", {"id": id, "enabled": True})


@m.tool(name="resources.drain")
def drain(id: str) -> dict:
    """Refuse new work and retire after last lease."""
    return rpc("drain", {"id": id})


@m.tool(name="artifacts.verify")
def verify(id: str) -> dict:
    """Verify the stored result digest, not external delivery."""
    return rpc("verify", {"id": id})


@m.tool(name="batches.close")
def close(batch: str) -> dict:
    """Seal terminal batch and arrange release of unprotected owned compute."""
    return rpc("close", {"batch": batch})


@m.tool(name="batches.verify_archive")
def check_archive(batch: str) -> dict:
    """Read and verify the Drive receipt and any declared result files."""
    return rpc("check_archive", {"batch": batch})


@m.tool(name="usage.summary")
def usage(batch: str = "") -> dict:
    """Per batch counters and runtime estimates."""
    return rpc("usage", {"batch": batch})


@m.tool(name="usage.profiles")
def profiles() -> dict:
    """Historical provider and accelerator profiles."""
    return rpc("profile")


if __name__ == "__main__":
    m.run()
