"""Read-only views. Observed allocations, catalogue entries and reusable leases are distinct."""

import re
from engine import check, now, refs
import providers

# Public reference, not stock, a budget rate, or an ordering policy.
SOURCE = "https://cloud.google.com/products/compute/pricing/accelerator-optimized"
SPECS = "https://docs.cloud.google.com/compute/docs/accelerator-optimized-machines"
SNAPSHOT = "2026-12-29"
REFERENCE = {
    "g2-standard-4": (4, 16, "L4", 1, 24, 0.706832276, 0.423016),
    "g2-standard-8": (8, 32, "L4", 1, 24, 0.853624312, 0.510832),
    "g4-standard-6": (6, 22, "RTX PRO 6000", 0.125, 12, 0.64688, 0.2657),
    "g4-standard-12": (12, 45, "RTX PRO 6000", 0.25, 24, 1.29376, 0.5314),
    "g4-standard-24": (24, 90, "RTX PRO 6000", 0.5, 48, 2.58752, 1.0628),
    "g4-standard-48": (48, 180, "RTX PRO 6000", 1, 96, 4.49993, 1.84806),
}


def reference(name, zone):
    if name not in REFERENCE:
        return {}
    cpu, ram, gpu, count, mem, demand, spot = REFERENCE[name]
    row = dict(
        machine_type=name,
        vcpu=cpu,
        ram_gib=ram,
        gpu=gpu,
        gpu_share=count,
        vram_per_device_gb=mem,
    )
    if zone == "us-central1" or zone.startswith("us-central1-"):
        row.update(
            on_demand_usd_h=demand,
            spot_usd_h=spot,
            price_date=SNAPSHOT,
            price_source=SOURCE,
        )
    return row


def used(s, provider="", batch="", state="", resource_id="", include_demo=False):
    rows = []
    jobs = {}
    for j in s["jobs"].values():
        for index, a in enumerate(j["history"] + [j], 1):
            if not a.get("resource"):
                continue
            jobs.setdefault(a["resource"], []).append(
                dict(
                    job_id=j["id"],
                    key=j["key"],
                    attempt=index,
                    state=a["state"],
                    started=a.get("started"),
                    ended=a.get("ended"),
                    estimated_cu=a.get("estimated_cu"),
                    slot=a.get("slot"),
                )
            )
    for r in s["resources"].values():
        if (
            provider
            and r["provider"] != provider
            or batch
            and r["batch"] != batch
            or resource_id
            and r["id"] != resource_id
        ):
            continue
        if r["provider"] == "demo" and not include_demo and provider != "demo":
            continue
        if state and r["state"] != state:
            continue
        rid = r["id"]
        leases = refs(s, rid)
        available = (
            r["state"] == "ready"
            and len(leases) < r["slots"]
            and not r.get("drain")
            and not r.get("protected")
            and r["batch"] not in s["closed"]
            and min(
                r.get("expires", 2**40) if r["provider"] == "gce" else 2**40,
                r.get("until", 2**40),
            )
            > now()
            and r["provider"] != "run"
        )
        items = jobs.get(rid, [])
        row = {
            k: r.get(k)
            for k in (
                "id",
                "batch",
                "provider",
                "state",
                "device",
                "pool",
                "high_ram",
                "created",
                "released_at",
                "expires",
                "until",
                "protected",
                "drain",
                "slots",
                "cache_key",
                "boot_id",
                "zone",
                "machine_type",
                "project",
                "vram",
            )
            if r.get(k) is not None
        }
        if r.get("config"):
            row["config"] = r["config"]
        if r["provider"] == "gce" and r.get("remote"):
            row["instance_id"] = r["remote"]
        if r["provider"] == "run":
            row.pop("expires", None)
        if r["provider"] == "colab":
            row.pop("expires", None)
        row.update(
            ownership="borrowed" if r.get("borrowed") else "managed",
            confirmed=bool(r.get("remote")),
            refs=len(leases),
            active_jobs=[j["id"] for j in leases],
            accepting=available,
            attempts=items,
            attempt_seconds=sum(
                max(0, (a["ended"] or now()) - a["started"])
                for a in items
                if a["started"]
            ),
        )
        rows.append(row)
    return sorted(rows, key=lambda r: -r.get("created", 0))


def pages(url, **params):
    seen = set()
    while True:
        page = providers.gcp("GET", url, params=dict(params))
        check(page is not None, "cloud location not found")
        yield page
        token = page.get("nextPageToken")
        if not token:
            break
        check(token not in seen and len(seen) < 50, "invalid provider pagination")
        seen.add(token)
        params["pageToken"] = token


def location(value, zone=False):
    check(
        isinstance(value, str)
        and re.fullmatch(
            r"[a-z]+(?:-[a-z]+)+[0-9]+" + ("-[a-z]" if zone else ""), value
        ),
        "invalid cloud location",
    )
    return value


def gpu_info(items):
    return [
        dict(
            type=(x.get("guestAcceleratorType") or x.get("acceleratorType", "")).split(
                "/"
            )[-1],
            count=x.get("guestAcceleratorCount", x.get("acceleratorCount")),
        )
        for x in items
    ]


def query(s, op, a):
    stamp = now()
    q = a.get("q", "").lower().strip()
    check(len(q) <= 80, "search too long")
    limit = int(a.get("limit", 100))
    offset = int(a.get("offset", 0))
    check(1 <= limit <= 500 and offset >= 0, "invalid page")

    def result(rows, source, **kw):
        matches = [
            x
            for x in rows
            if not q
            or q
            in " ".join(str(v) for k, v in x.items() if k != "price_source").lower()
        ]
        return dict(
            source=source,
            observed_at=stamp,
            total=len(matches),
            rows=matches[offset : offset + limit],
            next_offset=offset + limit if offset + limit < len(matches) else None,
            **kw,
        )

    if op == "machines":
        view = a.get("view", "used")
        if view == "used":
            return result(
                used(
                    s,
                    **{
                        k: a[k]
                        for k in (
                            "provider",
                            "batch",
                            "state",
                            "resource_id",
                            "include_demo",
                        )
                        if k in a
                    },
                ),
                "scheduler",
                note="Local records; accepting still requires jobs.plan.",
            )
        if view == "pools":
            return result(
                [
                    dict(pool=k, **{f: v for f, v in p.items() if f not in ("bucket",)})
                    for k, p in sorted(s["pools"].items())
                ],
                "registered",
            )
        if view == "reference":
            return result(
                [
                    dict(zone="us-central1", **reference(k, "us-central1"))
                    for k in REFERENCE
                ],
                "reference",
                as_of=SNAPSHOT,
                note="US Iowa USD hourly reference only. No stock, quota or approval implied.",
                specs=SPECS,
            )
        if view == "discovered":
            return result(
                s["inventory"],
                "cached",
                note="Read individual at timestamps. Unmanaged by default.",
            )
        raise ValueError("unknown machine view")
    if op == "machine_live" and a.get("provider") == "colab":
        check("colab" in s["vault"], "connect Google first")
        return result(
            [dict(provider="colab", **x) for x in providers.colab("list")], "colab"
        )
    # Only connected and explicitly enrolled projects. Never accept arbitrary URLs or API methods.
    project = (
        a.get("project")
        or s.get("executor", {}).get("project")
        or s.get("cloud_project")
    )
    check(s.get("executor") or s.get("gcp_until", 0) > stamp, "Cloud grant expired")
    check(
        project
        and project
        in {
            s.get("executor", {}).get("project"),
            s.get("cloud_project"),
            *(p["project"] for p in s["pools"].values()),
        }
        and re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project),
        "select a connected project",
    )
    base = "https://compute.googleapis.com/compute/v1/projects/" + project
    zone = a.get("zone", "")
    rows = []
    if op == "machine_accelerators":
        zone = location(zone, True)
        for p in pages(base + "/zones/" + zone + "/acceleratorTypes", maxResults=500):
            for x in p.get("items", []):
                rows.append(
                    dict(
                        zone=zone,
                        accelerator=x["name"],
                        description=x.get("description"),
                        maximum_cards=x.get("maximumCardsPerInstance"),
                    )
                )
    elif op == "machine_zones":
        for p in pages(base + "/zones", maxResults=500):
            rows.extend(
                dict(
                    zone=x["name"],
                    region=x["region"].split("/")[-1],
                    status=x.get("status"),
                )
                for x in p.get("items", [])
            )
    elif op == "machine_quotas":
        region = location(a.get("region", ""))
        p = providers.gcp("GET", base + "/regions/" + region)
        check(p, "region not found")
        for x in p.get("quotas", []):
            rows.append(
                dict(
                    region=region,
                    metric=x["metric"],
                    usage=x.get("usage"),
                    limit=x.get("limit"),
                )
            )
    elif op == "machine_types":
        zone = location(zone, True)
        for p in pages(base + "/zones/" + zone + "/machineTypes", maxResults=500):
            for x in p.get("items", []):
                record = reference(x["name"], zone)
                record.update(
                    zone=zone,
                    machine_type=x["name"],
                    vcpu=x.get("guestCpus"),
                    ram_gib=x["memoryMb"] / 1024,
                    accelerators=gpu_info(x.get("accelerators", [])),
                    deprecated=x.get("deprecated", {}).get("state"),
                )
                rows.append(record)
        return result(
            sorted(rows, key=lambda x: x["machine_type"]),
            "compute",
            project=project,
            note="Zonal catalogue, not available capacity. Prices when present are dated references.",
        )
    elif op == "machine_live":
        check(a.get("provider", "gce") == "gce", "only gce or colab")
        endpoint = (
            "/zones/" + location(zone, True) + "/instances"
            if zone
            else "/aggregated/instances"
        )
        warnings = []
        for p in pages(base + endpoint, maxResults=500, returnPartialSuccess="true"):
            groups = (
                {zone: {"instances": p.get("items", [])}}
                if zone
                else p.get("items", {})
            )
            for scope, group in groups.items():
                code = group.get("warning", {}).get("code")
                if code and code != "NO_RESULTS_ON_PAGE":
                    warnings.append([scope, code])
                for x in group.get("instances", []):
                    rows.append(
                        dict(
                            provider="gce",
                            zone=x["zone"].split("/")[-1],
                            name=x["name"],
                            instance_id=x["id"],
                            machine_type=x["machineType"].split("/")[-1],
                            status=x["status"],
                            accelerators=gpu_info(x.get("guestAccelerators", [])),
                            provisioning=x.get("scheduling", {}).get(
                                "provisioningModel"
                            ),
                            started=x.get("lastStartTimestamp"),
                        )
                    )
        return result(rows, "compute", project=project, warnings=warnings)
    else:
        raise ValueError("unsupported read")
    return result(
        rows,
        "compute",
        project=project,
        note="Quota and listings do not guarantee available machines.",
    )
