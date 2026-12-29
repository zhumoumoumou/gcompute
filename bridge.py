"""stdio bridge. Run only inside the app container via SSH."""

import sys, json, requests
from pathlib import Path


def rpc(op, args=None):
    if __name__ != "__main__":
        from access import caller
        from control import action

        c = caller.get()
        if not c:
            raise ValueError("missing caller")
        return action(op, args or {}, actor=c["id"])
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


QUERY_ONLY = __name__ == "__main__" and sys.argv[1:] == ["--query-only"]
if __name__ == "__main__" and len(sys.argv) > 1 and not QUERY_ONLY:
    a = sys.argv[1]
    if a == "ticket":
        print(rpc(a)["ticket"])
    else:
        print(json.dumps(rpc(a, json.load(sys.stdin))))
    sys.exit()
from mcp.server.fastmcp import FastMCP

m = FastMCP("gcompute-query" if QUERY_ONLY else "gcompute")


READ = set()
REGISTRY = {}


def expose(name):
    public = {
        "feeds.status",
        "prices.skus",
        "prices.calculate",
        "prices.get",
        "costs.lines",
        "metrics.samples",
        "metrics.attempts",
        "metrics.cloud",
        "machines.used",
        "machines.search",
        "machines.live",
        "costs.report",
        "jobs.plan",
        "jobs.templates",
        "credits.status",
    }
    if QUERY_ONLY and name not in public:
        return lambda function: function
    if name in public:
        READ.add(name)

    def register(fn):
        from pydantic import validate_call

        REGISTRY[name] = validate_call(fn)
        return m.tool(name=name)(fn)

    return register


@expose(name="machines.used")
def used_machines(
    provider: str = "",
    batch: str = "",
    state: str = "",
    resource_id: str = "",
    include_demo: bool = False,
    offset: int = 0,
    limit: int = 100,
) -> dict:
    """Read local allocations, including retired and unconfirmed attempts. Filter by batch/provider/state/id. Pin a managed id in jobs.plan with resource_id and reuse_only. No ranking."""
    return rpc(
        "machines",
        dict(
            view="used",
            provider=provider,
            batch=batch,
            state=state,
            resource_id=resource_id,
            include_demo=include_demo,
            offset=offset,
            limit=limit,
        ),
    )


@expose(name="machines.search")
def search_machines(
    view: str = "pools",
    q: str = "",
    zone: str = "",
    region: str = "",
    project: str = "",
    offset: int = 0,
    limit: int = 100,
) -> dict:
    """Read pools, reference (dated Iowa prices), discovered (cache), zones, types or accelerators (supply zone), or quotas (supply region). Cloud calls require a connected project. Neither quota nor listings establish stock."""
    op = {
        "pools": "machines",
        "reference": "machines",
        "discovered": "machines",
        "zones": "machine_zones",
        "types": "machine_types",
        "accelerators": "machine_accelerators",
        "quotas": "machine_quotas",
    }.get(view)
    if not op:
        raise ValueError("unknown machine view")
    return rpc(
        op,
        dict(
            view=view,
            q=q,
            project=project,
            zone=zone,
            region=region,
            offset=offset,
            limit=limit,
        ),
    )


@expose(name="machines.live")
def live_machines(
    provider: str,
    project: str = "",
    zone: str = "",
    q: str = "",
    offset: int = 0,
    limit: int = 100,
) -> dict:
    """List Colab assignments or GCE instances now, independent of pools. GET only. Discovery does not adopt, start or stop machines."""
    return rpc(
        "machine_live",
        dict(
            provider=provider,
            project=project,
            zone=zone,
            q=q,
            offset=offset,
            limit=limit,
        ),
    )


@expose(name="feeds.status")
def feed_status() -> dict:
    """Data freshness, last success, latest BigQuery export, reader status and sample counts. No refresh or billable query."""
    return rpc("feed_status")


@expose(name="prices.skus")
def sku_rows(
    service: str = "compute",
    q: str = "",
    region: str = "",
    usage_type: str = "",
    sku_id: str = "",
    offset: int = 0,
    limit: int = 20,
) -> dict:
    """Raw Google Cloud Catalog v1 list rows including all tiers/units. service: compute, run, storage, network, bigquery. Exact region and usage_type (OnDemand/Preemptible). q is AND terms. Refreshes every 6h. Pages 1–100."""
    return rpc("price_rows", locals())


@expose(name="prices.get")
def price_get(sku_id: str) -> dict:
    """Live Google public SKU price by ID, USD. Returns provider response, not a machine total."""
    return rpc("price_live", locals())


@expose(name="prices.calculate")
def component_cost(parts: list[dict], region: str = "") -> dict:
    """Multiply explicit flat catalog rates by usage. Supply [{sku_id,quantity,unit}], e.g. unit h or GiBy.h. Includes only supplied quantities. No ranking."""
    return rpc("price_components", locals())


@expose(name="costs.lines")
def billing_rows(
    since: int = 0,
    until: int = 0,
    invoice_month: str = "",
    sku_id: str = "",
    service_id: str = "",
    region: str = "",
    resource: str = "",
    currency: str = "",
    offset: int = 0,
    limit: int = 25,
) -> dict:
    """Raw project billing rows from the authorized BigQuery view. Usage start [since,until) in Unix seconds. Signed credits, corrections, original currency and units. No CSV or estimates."""
    return rpc("billing_rows", locals())


@expose(name="metrics.samples")
def metric_rows(
    source: str = "",
    resource_id: str = "",
    job_id: str = "",
    attempt: int = 0,
    since_ms: int = 0,
    until_ms: int = 0,
    offset: int = 0,
    limit: int = 30,
) -> dict:
    """Raw samples + interval deltas since/until in Unix milliseconds. Sources: controller, colab_account, colab, gce, run. Empty means no sample. Counters may be shared."""
    return rpc("metric_rows", locals())


@expose(name="metrics.attempts")
def metric_jobs(
    provider: str = "",
    batch: str = "",
    job_id: str = "",
    resource_id: str = "",
    attempt: int = 0,
    offset: int = 0,
    limit: int = 50,
) -> dict:
    """Raw lifecycle timestamps per attempt, runtime, memory and task counters from existing receipts, without parameters or output content."""
    return rpc("metric_jobs", locals())


@expose(name="metrics.cloud")
def cloud_metrics(
    resource_id: str,
    metric: str = "",
    since: int = 0,
    until: int = 0,
    cursor: str = "",
    limit: int = 50,
) -> dict:
    """Raw Google Monitoring points for managed GCE or Run resource. Blank metric lists supported names. Use Unix seconds, up to 24h; reuse the same interval with nextPageToken as cursor."""
    return rpc("metrics_cloud", locals())


@expose(name="costs.report")
def cost_report(
    batch: str = "",
    job_id: str = "",
    resource_id: str = "",
    include_demo: bool = False,
    source: str = "auto",
) -> dict:
    """Read CU estimates and USD attribution. source=auto prefers synced USD rows over manual. Select bigquery/manual explicitly to avoid double counting."""
    return rpc(
        "costs",
        dict(
            source=source,
            batch=batch,
            job_id=job_id,
            resource_id=resource_id,
            include_demo=include_demo,
        ),
    )


@expose(name="jobs.templates")
def templates() -> dict:
    """Installed operator-reviewed templates, digests and submission schema. No inline code or secrets."""
    return rpc("templates")


@expose(name="jobs.plan")
def plan(spec: dict) -> dict:
    """Preview placement without allocation. Use jobs.templates for schema."""
    return rpc("plan", spec)


@expose(name="jobs.submit")
def submit(spec: dict) -> dict:
    """Enqueue approved workload. Idempotent by batch and key. Defaults to demo. Never send credentials."""
    return rpc("submit", spec)


@expose(name="jobs.get")
def get(id: str) -> dict:
    """Read status and receipts."""
    return rpc("job", {"id": id})


@expose(name="jobs.explain")
def explain(id: str) -> dict:
    """Explain why a queued job is waiting."""
    j = get(id)
    return j.get("plan") or {"state": j["state"]}


@expose(name="jobs.events")
def events(after: int = 0, id: str = "") -> list:
    """Incremental events, optionally scoped to a subject."""
    return rpc("events", {"after": after, "id": id})


@expose(name="jobs.cancel")
def cancel(id: str) -> dict:
    """Request cancellation. A pending or unknown cancellation still holds the lease."""
    return rpc("cancel", {"id": id})


@expose(name="jobs.resume")
def resume(id: str) -> dict:
    """Retry a confirmed failed or cancelled task, rechecking all budgets."""
    return rpc("resume", {"id": id})


@expose(name="jobs.priority")
def priority(id: str, value: int) -> dict:
    """Change priority from 0 to 9, highest first."""
    return rpc("priority", {"id": id, "value": value})


@expose(name="credits.status")
def credits(refresh_colab: bool = False) -> dict:
    """Read confirmed credits, optionally refresh Colab account usage."""
    if refresh_colab:
        rpc("refresh")
    return rpc("credits")


@expose(name="resources.list")
def resources(refresh_cloud: bool = False) -> dict:
    """Managed leases and observed sessions. Optionally refresh configured GCE zones."""
    if refresh_cloud:
        rpc("cloud_inventory")
    return rpc("resources")


@expose(name="resources.inspect")
def inspect_resource(id: str) -> dict:
    """Return one managed resource and its active reference count."""
    return next(r for r in resources()["resources"] if r["id"] == id)


@expose(name="resources.protect")
def protect(id: str) -> dict:
    """Block further dispatch and idle release until admin unprotects."""
    return rpc("protect", {"id": id, "enabled": True})


@expose(name="resources.drain")
def drain(id: str) -> dict:
    """Refuse new work and retire after last lease."""
    return rpc("drain", {"id": id})


@expose(name="artifacts.verify")
def verify(id: str) -> dict:
    """Verify the stored result digest, not external delivery."""
    return rpc("verify", {"id": id})


@expose(name="batches.close")
def close(batch: str) -> dict:
    """Seal terminal batch and arrange release of unprotected owned compute."""
    return rpc("close", {"batch": batch})


@expose(name="batches.verify_archive")
def check_archive(batch: str) -> dict:
    """Read and verify the Drive receipt and any declared result files."""
    return rpc("check_archive", {"batch": batch})


@expose(name="usage.summary")
def usage(batch: str = "") -> dict:
    """Per batch counters and runtime estimates."""
    return rpc("usage", {"batch": batch})


@expose(name="usage.profiles")
def profiles() -> dict:
    """Historical provider and accelerator profiles."""
    return rpc("profile")


if __name__ == "__main__":
    m.run()
