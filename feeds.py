"""Independent PostgreSQL feeds. No updates to lease or spending policy."""

import json, time, datetime as dt, re, threading, logging, math
from psycopg.types.json import Jsonb
from engine import db, tx, check, now, digest
from reader import request, identity
from sampling import sample, deltas

SERVICES = {
    "compute": "6F81-5844-456A",
    "run": "152E-C115-5142",
    "storage": "95FF-2EF5-5EA1",
    "network": "E505-1604-58F8",
    "bigquery": "24E6-581D-38E5",
}
INTERVALS = {"prices." + k: 6 * 3600 for k in SERVICES}
INTERVALS["billing"] = 3600
log = logging.getLogger("feeds")


def init():
    with db() as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS feeds(name text primary key, state jsonb not null)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS sku(service text, id text, updated bigint, raw jsonb, primary key(service,id))"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS cloud_lines(id text primary key, exported timestamptz, raw jsonb not null)"
        )
        c.execute("CREATE INDEX IF NOT EXISTS cloud_export ON cloud_lines(exported,id)")
        c.execute(
            "CREATE TABLE IF NOT EXISTS samples(job text, attempt integer, resource text, source text, ms bigint, raw jsonb, primary key(job,attempt,source,ms))"
        )
        c.execute("CREATE INDEX IF NOT EXISTS sample_time ON samples(ms)")


def status():
    with db() as c:
        states = dict(c.execute("SELECT name,state FROM feeds").fetchall())
        latest = c.execute(
            "SELECT max(exported)::text, count(*) FROM cloud_lines"
        ).fetchone()
        samples = c.execute("SELECT max(ms),COUNT(*) FROM samples").fetchone()
    with tx(True) as s:
        cfg = s.get("reader", {})
        connection = (
            "dedicated"
            if cfg
            else "temporary"
            if s.get("gcp_until", 0) > now()
            else "disconnected"
        )
    return dict(
        feeds=states,
        mode=connection,
        project=cfg.get("project"),
        billing_rows=latest[1],
        latest_export=latest[0],
        billing_paused=s.get("billing_paused", False),
        billing_configured=bool(cfg.get("view")),
        max_bytes_per_sync=cfg.get("cap"),
        billing_data="received" if latest[1] else "no_rows_observed",
        last_sample_ms=samples[0],
        samples=samples[1],
        as_of=now(),
        interval_seconds=INTERVALS,
    )


def catalog(service):
    url = (
        "https://cloudbilling.googleapis.com/v1/services/" + SERVICES[service] + "/skus"
    )
    token = None
    seen = set()
    with db() as c:
        c.execute("CREATE TEMP TABLE price_load (LIKE sku) ON COMMIT DROP")
        while True:
            p = dict(pageSize=5000, currencyCode="USD")
            if token:
                p["pageToken"] = token
            d = request("GET", url, params=p)
            with c.cursor().copy(
                "COPY price_load(service,id,updated,raw) FROM STDIN"
            ) as copy:
                for row in d["skus"]:
                    copy.write_row((service, row["skuId"], now(), Jsonb(row)))
            token = d.get("nextPageToken")
            if not token:
                break
            check(token not in seen and len(seen) < 80, "bad pricing page")
            seen.add(token)
        count = c.execute("SELECT count(*) FROM price_load").fetchone()[0]
        check(count > 0, "empty price feed")
        c.execute("DELETE FROM sku WHERE service=%s", (service,))
        c.execute("INSERT INTO sku SELECT * FROM price_load")
    return count


def page(a):
    offset = int(a.get("offset", 0))
    limit = int(a.get("limit", 25))
    check(1 <= limit <= 100 and 0 <= offset <= 10000000, "bad page")
    return offset, limit


def response(rows, offset, limit, **data):
    return dict(
        **data,
        rows=rows[:limit],
        next_offset=offset + limit if len(rows) > limit else None,
    )


def prices(a):
    service = a.get("service", "compute")
    check(service in SERVICES, "unknown service")
    offset, limit = page(a)
    q = a.get("q", "").strip().lower()
    sql = ["service=%s"]
    args = [service]
    for term in q.split()[:8]:
        sql.append("strpos(lower(raw->>'description'),%s)>0")
        args.append(term)
    if a.get("region"):
        sql.append("raw->'serviceRegions' ? %s")
        args.append(a["region"])
    if a.get("usage_type"):
        sql.append("raw#>>'{category,usageType}'=%s")
        args.append(a["usage_type"])
    if a.get("sku_id"):
        sql.append("id=%s")
        args.append(a["sku_id"].upper())
    with db() as c:
        state = c.execute(
            "SELECT state FROM feeds WHERE name=%s", ("prices." + service,)
        ).fetchone()
        rows = [
            x[0]
            for x in c.execute(
                "SELECT raw FROM sku WHERE "
                + " AND ".join(sql)
                + " ORDER BY id LIMIT %s OFFSET %s",
                args + [limit + 1, offset],
            )
        ]
    info = state[0] if state else {}
    return response(
        rows,
        offset,
        limit,
        source="Cloud Billing Catalog v1",
        service=service,
        service_id=SERVICES[service],
        currency="USD",
        feed=info,
        stale=now() - info.get("success_at", 0) > INTERVALS["prices." + service],
        note="Public list prices. Use pricingInfo.effectiveTime, usageUnit and all tieredRates. Not a VM total or invoice.",
    )


def table_name(cfg):
    parts = [cfg[k] for k in ("project", "dataset", "view")]
    check(
        all(re.fullmatch(r"[a-zA-Z0-9_-]+", k) for k in parts), "invalid billing view"
    )
    return ".".join(parts)


def bq_rows(cfg, after):
    # One column avoids lossy flattening of nested credit and usage records.
    view = table_name(cfg)
    sql = (
        "SELECT TO_JSON_STRING(t) AS raw FROM `"
        + view
        + "` AS t WHERE project_id=@project AND export_time > @after ORDER BY export_time"
    )
    parameters = [
        dict(name=n, parameterType=dict(type=t), parameterValue=dict(value=v))
        for n, t, v in [
            ("project", "STRING", cfg["project"]),
            ("after", "TIMESTAMP", after),
        ]
    ]
    url = (
        "https://bigquery.googleapis.com/bigquery/v2/projects/"
        + cfg["project"]
        + "/queries"
    )
    opts = dict(
        query=sql,
        location=cfg["location"],
        useLegacySql=False,
        parameterMode="NAMED",
        queryParameters=parameters,
        maximumBytesBilled=str(cfg["cap"]),
        maxResults=1000,
        timeoutMs=15000,
    )
    d = request("POST", url, json=opts)
    seen = set()
    loops = 0
    total = 0
    while True:
        if d.get("jobComplete"):
            for record in d.get("rows", []):
                x = json.loads(record["f"][0]["v"])
                check(x["project_id"] == cfg["project"], "project boundary")
                yield x
                total += 1
            token = d.get("pageToken")
            if not token:
                check(total == int(d["totalRows"]), "incomplete billing result")
                return
            check(token not in seen, "bad query page")
            seen.add(token)
        else:
            token = None
            loops += 1
            check(loops <= 12, "query timeout")
        p = dict(location=cfg["location"], maxResults=1000, timeoutMs=15000)
        if token:
            p["pageToken"] = token
        d = request("GET", url + "/" + d["jobReference"]["jobId"], params=p)


def bill_sync():
    cfg, _ = identity()
    check("view" in cfg, "billing view not configured")
    with db() as c:
        last = c.execute("SELECT max(exported) FROM cloud_lines").fetchone()[0]
        after = (
            (last - dt.timedelta(hours=6)).isoformat()
            if last
            else "1970-01-01T00:00:00Z"
        )
        copies = {}
        loaded = 0
        with c.pipeline():
            for row in bq_rows(cfg, after):
                key = digest(row)
                copies[key] = copies.get(key, 0) + 1
                # Repeated identical bill rows are legitimate. Overlap is idempotent.
                c.execute(
                    "INSERT INTO cloud_lines VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
                    (key + "-" + str(copies[key]), row["export_time"], Jsonb(row)),
                )
                loaded += 1
        return loaded


def utc(t):
    return (
        dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat().replace("+00:00", "Z")
    )


def raw_bills(a):
    offset, limit = page(a)
    where = ["true"]
    args = []
    for k in ("currency", "sku_id", "region", "invoice_month", "service_id"):
        if a.get(k):
            where.append("raw->>'" + k + "'=%s")
            args.append(a[k])
    for k, op in [("since", ">="), ("until", "<")]:
        if a.get(k):
            where.append(
                "(raw->>'usage_start_time')::timestamptz " + op + " to_timestamp(%s)"
            )
            args.append(int(a[k]))
    if a.get("resource"):
        where.append(
            "raw->>'resource_name'=%s OR raw->>'resource_global_name'=%s OR raw->>'resource_label'=%s"
        )
        args += [a["resource"]] * 3
    with db() as c:
        sql = (
            "SELECT id,raw FROM cloud_lines WHERE ("
            + ") AND (".join(where)
            + ") ORDER BY exported DESC,id LIMIT %s OFFSET %s"
        )
        rows = [
            dict(line_id=k, **r) for k, r in c.execute(sql, args + [limit + 1, offset])
        ]
    return response(
        rows,
        offset,
        limit,
        source="BigQuery authorized view",
        note="Signed native-currency credits. Export lag applies. An empty page does not indicate zero spend.",
    )


def store_samples(source, rows, j=None):
    if not rows:
        return
    j = j or {}
    with db() as c:
        with c.pipeline():
            for row in rows:
                ms = int(row["time_ms"])
                if abs(ms - now() * 1000) > 86400000:
                    continue
                values = {
                    k: v
                    for k, v in row.items()
                    if re.fullmatch("[a-z0-9_]{1,56}", k)
                    and isinstance(v, (int, float))
                    and math.isfinite(v)
                }
                c.execute(
                    "INSERT INTO samples VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (
                        j.get("id", ""),
                        j.get("attempt", 0),
                        j.get("resource", ""),
                        source,
                        ms,
                        Jsonb(values),
                    ),
                )


def ingest_samples(j, receipt):
    rows = receipt.pop("_samples", None)
    if not rows:
        return
    try:
        store_samples(j["provider"], rows, j)
    except Exception as e:
        log.warning("sampling %s", type(e).__name__)


def samples(a):
    offset, limit = page(a)
    conditions = ["ms>=%s", "ms<%s"]
    params = [int(a.get("since_ms", 0)), int(a.get("until_ms") or (now() + 2) * 1000)]
    for key, col in [
        ("job_id", "job"),
        ("resource_id", "resource"),
        ("attempt", "attempt"),
        ("source", "source"),
    ]:
        if a.get(key):
            conditions.append(col + "=%s")
            params.append(a[key])
    with db() as c:
        data = c.execute(
            "SELECT job,attempt,resource,source,raw FROM samples WHERE "
            + " AND ".join(conditions)
            + " ORDER BY ms DESC,job,attempt,source LIMIT %s OFFSET %s",
            params + [limit + 1, offset],
        ).fetchall()
    rows = []
    prev = {}
    for job, attempt, resource, src, raw in reversed(data):
        k = (job, attempt, src)
        rates = deltas(prev[k], raw) if k in prev else {}
        prev[k] = raw
        rows.append(
            dict(
                job_id=job,
                attempt=attempt,
                resource_id=resource,
                source=src,
                raw=raw,
                rates=rates,
            )
        )
    return response(
        rows[::-1],
        offset,
        limit,
        scope="Linux cgroup, host, network namespace and GPU device counters, not exclusive per process. Colab CU is account-level.",
        retention_days=30,
    )


def run_sync(name, force=False):
    check(name in INTERVALS, "invalid feed")
    with db() as c:
        c.autocommit = True
        if not c.execute(
            "SELECT pg_try_advisory_lock(hashtext(%s))", ("gc-feed-" + name,)
        ).fetchone()[0]:
            return
        row = c.execute("SELECT state FROM feeds WHERE name=%s", (name,)).fetchone()
        state = row[0] if row else {}
        if now() < state.get("next_at", 0) and not force:
            return

        def save():
            c.execute(
                "INSERT INTO feeds VALUES(%s,%s) ON CONFLICT(name) DO UPDATE SET state=EXCLUDED.state",
                (name, Jsonb(state)),
            )

        state.update(status="running", attempt_at=now(), next_at=now() + 300)
        save()
        try:
            count = bill_sync() if name == "billing" else catalog(name.split(".")[1])
            state.update(
                status="ok",
                rows_read=count,
                success_at=now(),
                next_at=now() + INTERVALS[name],
                error=None,
            )
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            state.update(
                status="error",
                error=(
                    str(e)[:90]
                    if type(e) is ValueError
                    else type(e).__name__ + ((" " + str(code)) if code else "")
                ),
                next_at=now() + 900,
            )
        save()


def periodic():
    while True:
        try:
            with tx(True) as s:
                can_run = bool(s.get("reader") or s.get("gcp_until", 0) > now())
            if can_run:
                for name in INTERVALS:
                    if name == "billing":
                        with tx(True) as state:
                            if state.get("billing_paused") or not state.get(
                                "reader", {}
                            ).get("view"):
                                continue
                    run_sync(name)
            with db() as c:
                c.execute(
                    "DELETE FROM samples WHERE ms<%s", ((now() - 30 * 86400) * 1000,)
                )
        except Exception as e:
            log.warning("refresh %s", type(e).__name__)
        time.sleep(60)


def collect():
    while True:
        try:
            store_samples("controller", [sample(controller=True)])
        except Exception as e:
            log.warning("controller sample %s", type(e).__name__)
        time.sleep(30)


def route(op, a, admin):
    if op == "price_live":
        sku = a["sku_id"].upper()
        check(
            re.fullmatch("[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}", sku), "invalid SKU id"
        )
        url = "https://cloudbilling.googleapis.com/v2beta/skus/" + sku + "/price"
        data = request("GET", url, params={"currencyCode": "USD"})
        return dict(raw=data, fetched_at=now(), source=url)
    if op == "metrics_cloud":
        return cloud_metrics(a)
    if op == "metric_jobs":
        return job_metrics(a)
    if op == "price_components":
        return components(a)
    if op == "feed_status":
        return status()
    if op == "price_rows":
        return prices(a)
    if op == "billing_rows":
        return raw_bills(a)
    if op == "metric_rows":
        return samples(a)
    if op == "feed_refresh":
        name = a.get("feed")
        check(admin and name in INTERVALS, "admin and valid feed required")
        check(
            now() - status()["feeds"].get(name, {}).get("attempt_at", 0) > 60,
            "refresh cooldown",
        )
        threading.Thread(target=run_sync, args=(name, True), daemon=True).start()
        return dict(requested=name)
    raise ValueError("unknown feed")


def money(price):
    from decimal import Decimal

    return Decimal(price.get("units", "0")) + Decimal(price.get("nanos", 0)) / 10**9


def components(a):
    """Explicit caller quantities. Never silently select between different or tiered SKUs."""
    from decimal import Decimal

    parts = a.get("parts", [])
    check(
        isinstance(parts, list) and 1 <= len(parts) <= 32, "provide 1-32 SKU quantities"
    )
    out = []
    total = Decimal("0")
    with db() as c:
        for term in parts:
            sku_id = term["sku_id"].upper()
            from decimal import InvalidOperation

            try:
                quantity = Decimal(str(term["quantity"]))
            except InvalidOperation:
                raise ValueError("invalid quantity") from None
            check(quantity.is_finite() and 0 <= quantity <= 10**10, "invalid quantity")
            res = c.execute(
                "SELECT service,updated,raw FROM sku WHERE id=%s", (sku_id,)
            ).fetchall()
            check(len(res) == 1, "missing or ambiguous SKU")
            svc, stamp, x = res[0]
            if a.get("region"):
                check(a["region"] in x["serviceRegions"], "region mismatch")
            info = max(x["pricingInfo"], key=lambda i: i.get("effectiveTime", ""))
            expr = info["pricingExpression"]
            check(term["unit"] == expr["usageUnit"], "unit mismatch")
            tiers = expr["tieredRates"]
            check(
                len(tiers) == 1 and not float(tiers[0].get("startUsageAmount", 0)),
                "tiered price: read raw tiers",
            )
            rate = tiers[0]["unitPrice"]
            check(rate["currencyCode"] == "USD", "not USD")
            value = quantity * money(rate)
            total += value
            out.append(
                dict(
                    sku_id=sku_id,
                    service=svc,
                    description=x["description"],
                    quantity=str(quantity),
                    unit=expr["usageUnit"],
                    unit_usd=str(money(rate)),
                    amount_usd=str(value),
                    effective=info.get("effectiveTime"),
                    fetched=stamp,
                    stale=now() - stamp > INTERVALS["prices." + svc],
                )
            )
    return dict(
        parts=out,
        total_usd=str(total),
        scope="List cost of supplied quantities only. No fees, credits or minimums added.",
    )


def mapped(x, idx, key):
    from costs import micros

    candidates = set()
    for name in ("resource_label", "resource_name", "resource_global_name"):
        item = x.get(name)
        if item:
            for alias in (
                item,
                item.rsplit("/", 1)[-1],
                item.removeprefix("//run.googleapis.com/"),
            ):
                candidates.update(idx.get(alias, ()))
    b = j = rid = ""
    n = 0
    scope = "unassigned"
    if len(candidates) == 1:
        b, j, n, rid = next(iter(candidates))
        scope = "attempt"
    elif len({(z[0], z[3]) for z in candidates}) == 1:
        b, _, _, rid = next(iter(candidates))
        scope = "shared"
    description = (x.get("sku_name") or "").lower()
    category = next(
        (
            k
            for k, pattern in [
                ("network", "network|transfer|egress|ingress|bandwidth"),
                ("storage", "disk|ssd|storage"),
                ("gpu", "gpu|nvidia|rtx"),
                ("ram", "ram|memory"),
                ("cpu", "cpu|core"),
            ]
            if re.search(pattern, description)
        ),
        "other",
    )
    return dict(
        line_id=key,
        batch=b,
        job_id=j,
        resource_id=rid,
        attempt=n,
        scope=scope,
        category=category,
        cost_micro=micros(x["cost"]),
        credit_micro=-sum(micros(v["amount"]) for v in x.get("credits") or []),
    )


def ledger_state(s, source):
    from costs import index

    check(source in ("auto", "manual", "bigquery"), "unknown source")
    if source == "manual":
        return s
    idx = index(s)
    lines = {}
    excluded = 0
    with db() as c:
        with c.cursor(name="read_bill") as cur:
            cur.execute("SELECT id,raw FROM cloud_lines")
            for key, x in cur:
                if x["currency"] != "USD":
                    excluded += 1
                    continue
                lines[key] = mapped(x, idx, key)
    if not lines and not excluded and source == "auto":
        return s
    return dict(s, bill_lines=lines, non_usd=excluded, ledger_source="bigquery")


def job_metrics(a):
    from costs import attempts

    offset, limit = page(a)
    with tx(True) as s:
        rows = []
        for j, n, attempt in attempts(s):
            if any(
                a.get(k) and a[k] != v
                for k, v in [
                    ("job_id", j["id"]),
                    ("attempt", n),
                    ("batch", j["batch"]),
                    ("resource_id", attempt["resource"]),
                    ("provider", j["provider"]),
                ]
            ):
                continue
            record = attempt.get("result", {})
            raw = record.get("result", {})
            fields = (
                {
                    k: v
                    for k, v in raw.items()
                    if k
                    in (
                        "elapsed",
                        "cpu",
                        "steps",
                        "seconds",
                        "tflops",
                        "bytes",
                        "resumed_from",
                        "restored_step",
                        "peak_bytes",
                        "forward_seconds",
                        "free_gib",
                        "batch",
                    )
                    and type(v) in (float, int)
                }
                if isinstance(raw, dict)
                else {}
            )
            if isinstance(raw, dict) and isinstance(raw.get("model_cache"), dict):
                fields["model_cache"] = {
                    k: v
                    for k, v in raw["model_cache"].items()
                    if k in ("hit", "load_seconds") and type(v) in (float, int, bool)
                }
            rows.append(
                dict(
                    job_id=j["id"],
                    attempt=n,
                    batch=j["batch"],
                    provider=j["provider"],
                    resource_id=attempt["resource"],
                    device=attempt.get(
                        "device",
                        s["resources"].get(attempt["resource"], {}).get("device"),
                    ),
                    state=attempt["state"],
                    created=j["created"],
                    started=attempt["started"],
                    running_at=attempt.get("running_at"),
                    ended=attempt.get("ended"),
                    heartbeat=attempt.get("heartbeat"),
                    vram_gib=record.get("vram"),
                    estimated_cu=attempt.get("estimated_cu"),
                    meters=fields,
                )
            )
    rows.sort(key=lambda r: -r["started"])
    return response(
        rows,
        offset,
        limit,
        source="scheduler and task receipts",
        time_unit="Unix seconds",
    )


CLOUD_TYPES = {
    "gce": (
        "instance/cpu/utilization",
        "instance/disk/read_bytes_count",
        "instance/disk/write_bytes_count",
        "instance/network/received_bytes_count",
        "instance/network/sent_bytes_count",
        "instance/accelerator/utilization",
        "instance/accelerator/memory_used",
        "instance/accelerator/memory_total",
    ),
    "run": (
        "container/cpu/utilizations",
        "container/memory/utilizations",
        "container/startup_latencies",
        "container/billable_instance_time",
        "container/network/received_bytes_count",
        "container/network/sent_bytes_count",
        "job/completed_execution_count",
    ),
}


def cloud_metrics(a):
    cfg, _ = identity()
    with tx(True) as s:
        r = s["resources"][a["resource_id"]]
        kind = r["provider"]
        check(kind in CLOUD_TYPES, "expected GCE or Run resource")
        job = next(
            (
                j
                for j in s["jobs"].values()
                if any(t.get("resource") == r["id"] for t in j["history"] + [j])
            ),
            None,
        )
        check(job, "unknown allocation")
        attempt = next(
            t for t in job["history"] + [job] if t.get("resource") == r["id"]
        )
    if not a.get("metric"):
        return dict(provider=kind, metrics=CLOUD_TYPES[kind])
    metric = a["metric"]
    check(metric in CLOUD_TYPES[kind], "unknown metric")
    start = int(a.get("since") or r["created"] - 60)
    end = int(
        a.get("until")
        or min(now(), (r.get("released_at") or attempt.get("ended") or now()) + 300)
    )
    check(0 < end - start <= 86400, "maximum 24 hours per request")
    project = cfg["project"]
    if kind == "gce":
        check(
            r.get("project") == project and str(r.get("remote", "")).isdigit(),
            "resource outside reader scope",
        )
        f = f'metric.type="compute.googleapis.com/{metric}" AND resource.type="gce_instance" AND resource.labels.instance_id="{r["remote"]}"'
    else:
        execution = attempt.get("result", {}).get("execution", "")
        if not execution and r.get("remote"):
            execution = (
                r["remote"].split("/operations/")[0]
                + "/jobs/"
                + attempt.get("cloud_name", "")
            )
        parts = execution.split("/")
        check(
            len(parts) >= 6
            and parts[1] == project
            and re.fullmatch("[a-z0-9-]+", parts[5])
            and re.fullmatch("[a-z0-9-]+", parts[3]),
            "job identity unavailable",
        )
        f = f'metric.type="run.googleapis.com/{metric}" AND resource.type="cloud_run_job" AND resource.labels.job_name="{parts[5]}" AND resource.labels.location="{parts[3]}"'
    p = {
        "filter": f + f' AND resource.labels.project_id="{project}"',
        "interval.startTime": utc(start),
        "interval.endTime": utc(end),
        "pageSize": max(1, min(int(a.get("limit", 50)), 200)),
    }
    if a.get("cursor"):
        p["pageToken"] = a["cursor"]
    d = request(
        "GET",
        "https://monitoring.googleapis.com/v3/projects/" + project + "/timeSeries",
        params=p,
    )
    for series in d.get("timeSeries", []):
        series.pop("metadata", None)
    return dict(
        source="Cloud Monitoring",
        scope="instance"
        if kind == "gce"
        else "Cloud Run Job (concurrent executions may overlap)",
        start=start,
        end=end,
        observed_at=now(),
        **d,
    )
