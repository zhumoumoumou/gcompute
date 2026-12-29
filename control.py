from engine import *
import providers as api
import limits


class Pool(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    provider: Literal["gce", "run"]
    project: str = Field(pattern=r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
    zone: str = Field(pattern=r"^[a-z0-9-]{4,40}$")
    name: str = Field(pattern=r"^[a-z0-9-]{1,63}$")
    bucket: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{2,61}[a-z0-9]$")
    device: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    vram: float = Field(ge=0, le=1024)
    hourly: float = Field(gt=0)
    overhead: float = Field(gt=0)
    slots: int = Field(default=1, ge=1, le=8)
    spot: bool = True
    machine_type: str = Field(default="", pattern=r"^[a-z0-9-]{0,64}$")
    vcpu: int | None = Field(default=None, ge=1, le=4096)
    ram_gib: float | None = Field(default=None, gt=0, le=100000)


def start_check(s, provider, pool=""):
    check(provider in ("colab", "run"), "test provider")
    check(
        not s.get("test_window")
        and not s["policy"]["paused"]
        and not any(j["state"] not in FINAL for j in s["jobs"].values()),
        "queue is busy",
    )
    check(
        not any(r["state"] != "released" for r in s["resources"].values()),
        "managed resources still active",
    )
    if provider == "colab":
        c = s["credits"].get("cu", {})
        check(
            c.get("active") == 0 and now() - c.get("at", 0) < 90,
            "refresh Colab or wait until idle",
        )
    else:
        check(
            pool in s["pools"] and s["pools"][pool]["provider"] == "run",
            "configure a Run pool",
        )
    batch = "check-" + ident()[:12]
    s["test_window"] = dict(
        batch=batch, until=now() + 300, previous=s["policy"].copy(), ids=[]
    )
    s["policy"].update(
        allow_create=True, idle_seconds=0, cloud_enabled=provider == "run"
    )
    j = submit(
        s,
        dict(
            batch=batch,
            key="probe",
            provider=provider,
            pool=pool if provider == "run" else "",
            mode="reuse_or_create",
            template="health",
            max_cu=0.25,
            max_usd=0.015,
            max_minutes=3,
            deadline=now() + 240,
        ),
    )
    s["test_window"]["ids"].append(j["id"])
    check(plan(s, j)["ready"], plan(s, j).get("reason", "test unavailable"))
    event(s, batch, "bounded check")
    return dict(batch=batch, id=j["id"])


def action(op, a, admin=False, actor=None):
    if op in (
        "access",
        "issue",
        "revoke",
        "rotate",
        "set_budget",
        "halt",
        "clear_halt",
        "set_client",
        "login_ticket",
    ):
        check(admin, "admin required")
        import access

        return access.manage(op, a)
    if op == "billing_pause":
        check(admin and type(a.get("paused")) is bool, "dashboard admin required")
        with tx() as s:
            s["billing_paused"] = a["paused"]
            event(
                s,
                "admin",
                "billing sync paused" if a["paused"] else "billing sync resumed",
            )
            return dict(paused=a["paused"])
    if op in (
        "feed_status",
        "price_rows",
        "price_live",
        "billing_rows",
        "metric_rows",
        "feed_refresh",
        "metrics_cloud",
        "metric_jobs",
        "price_components",
    ):
        import feeds

        return feeds.route(op, a, admin)
    if op in (
        "machines",
        "machine_types",
        "machine_live",
        "machine_zones",
        "machine_quotas",
        "machine_accelerators",
    ):
        from machines import query

        with tx(True) as s:
            snapshot = s
        return query(snapshot, op, a)
    if op in ("costs", "bill_preview", "bill_import"):
        from costs import report, ingest

        with tx(op != "bill_import") as s:
            if op == "costs":
                from feeds import ledger_state

                return report(
                    ledger_state(s, a.get("source", "auto")),
                    **{k: v for k, v in a.items() if k != "source"},
                )
            check(admin, "dashboard admin required")
            return ingest(s, a, op == "bill_import")
    if op in ("pool_check", "pool_remove"):
        check(admin, "dashboard admin required")
        key = a["id"]
        with tx(op == "pool_check") as s:
            cfg = s["pools"][key]
            if op == "pool_remove":
                check(
                    not any(
                        j["pool"] == key and j["state"] not in FINAL
                        for j in s["jobs"].values()
                    ),
                    "pool busy",
                )
                check(
                    not any(
                        r["pool"] == key and r["state"] != "released"
                        for r in s["resources"].values()
                    ),
                    "pool busy",
                )
                s["pools"].pop(key)
                event(s, key, "pool registration removed")
                return {"ok": True}
        return api.preflight(cfg)
    if op in ("archive", "check_archive"):
        check(admin or op == "check_archive", "dashboard confirmation required")
        from archive import run

        return run(a["batch"], op == "archive")
    if op == "refresh":
        return api.refresh()
    if op == "cloud_inventory":
        return api.inventory()
    if op == "adopt":
        check(admin, "only via dashboard")
        check(
            a.get("confirmed") is True
            and re.fullmatch("[A-Za-z0-9_-]{1,64}", a["batch"]),
            "confirm exclusive use",
        )
        with tx() as s:
            check(a["batch"] not in s["closed"], "closed")
            x = next(
                (
                    x
                    for x in s["inventory"]
                    if x["remote"] == a["remote"] and x["provider"] == "colab"
                ),
                None,
            )
            check(x and now() - x["at"] < 120, "refresh inventory")
            check(
                not any(
                    r.get("remote") == x["remote"] and r["state"] != "released"
                    for r in s["resources"].values()
                ),
                "already bound",
            )
            r = dict(
                id="gc-" + ident()[:16],
                remote=x["remote"],
                provider="colab",
                batch=a["batch"],
                pool="",
                slots=1,
                device=x["device"],
                high_ram=x["shape"] != "STANDARD",
                state="ready",
                borrowed=True,
                idle_since=now(),
                created=now(),
                protected=False,
                drain=False,
                until=now() + 3600,
            )
            api.bind_colab(r, s["vault"]["colab"])
            s["resources"][r["id"]] = r
            event(s, r["id"], "borrowed for " + a["batch"])
            return r
    if op == "reconcile":
        check(admin, "admin required")
        return reconcile(a["id"])
    with tx(
        op
        in [
            "snapshot",
            "events",
            "plan",
            "job",
            "verify",
            "credits",
            "usage",
            "resources",
            "profile",
            "templates",
        ]
    ) as s:
        if op == "snapshot":
            return summary(s)
        if op == "events":
            return [
                e
                for e in s["events"]
                if e["seq"] > a.get("after", 0)
                and (not a.get("id") or e["subject"] == a["id"])
            ][:100]
        if op == "templates":
            return dict(
                templates={k: digest(v) for k, v in TEMPLATES.items()},
                schema=Spec.model_json_schema(),
            )
        if op == "credits":
            return dict(
                credits=s["credits"],
                forecast=forecast(s),
                connected="colab" in s["vault"],
                cloud_until=s.get("gcp_until", 0),
                renewable=bool(s.get("executor")),
                budget=s.get("budget"),
                reserved=limits.stats(s),
                halted=s.get("halt_paid", False),
                client_budget=s.get("clients", {}).get(actor, {}).get("budget"),
                client_reserved=limits.stats(s, actor) if actor else None,
            )
        if op == "resources":
            return dict(resources=summary(s)["resources"], discovered=s["inventory"])
        if op == "plan":
            view_only = actor and s["clients"][actor]["role"] == "read"
            result = plan(s, dict(spec(a), owner=None if view_only else actor))
            if view_only:
                result["query_only"] = True
            return result
        if op == "submit":
            if actor:
                grant = s["clients"][actor]
                check(
                    not grant.get("revoked") and grant["role"] in ("execute", "admin"),
                    "client disabled",
                )
                if a.get("provider") in limits.PAID:
                    check(
                        grant.get("paid") and not s.get("halt_paid"),
                        "paid access denied",
                    )
                check(
                    all(
                        x.get("owner") == actor
                        for x in s["jobs"].values()
                        if x["batch"] == a.get("batch")
                    ),
                    "batch belongs to another client",
                )
            j = submit(s, a)
            if actor:
                j["owner"] = actor
            return j
        if op in ("usage", "profile"):
            out = {}
            for j in s["jobs"].values():
                if a.get("batch") and a["batch"] != j["batch"]:
                    continue
                k = (
                    "/".join(
                        [
                            j["provider"],
                            j.get("device", "-"),
                            j["template"],
                            str(j["high_ram"]),
                        ]
                    )
                    if op == "profile"
                    else j["batch"]
                )
                v = out.setdefault(
                    k,
                    dict(
                        attempts=0,
                        success=0,
                        runtime_seconds=0,
                        cu_estimate=0,
                        usd_reserved=0,
                    ),
                )
                for row in j["history"] + [j]:
                    if not row.get("started"):
                        continue
                    v["attempts"] += 1
                    v["success"] += int(row["state"] == "succeeded")
                    v["runtime_seconds"] += row.get("ended", now()) - row["started"]
                    v["cu_estimate"] += row.get("estimated_cu", 0)
                    if j["provider"] in ("gce", "run"):
                        v["usd_reserved"] += j["max_usd"]
            return out
        if op in ("job", "cancel", "resume", "priority", "verify"):
            j = s["jobs"][a["id"]]
            if actor:
                check(j.get("owner") == actor, "not your job")
            if op == "job":
                return dict(j, plan=plan(s, j) if j["state"] == "queued" else None)
            if op == "verify":
                return dict(
                    id=j["id"],
                    verified=j["state"] == "succeeded"
                    and "result" in j
                    and digest(j["result"]) == j.get("result_sha"),
                    scope="stored result only",
                    sha256=j.get("result_sha"),
                )
            if op == "cancel":
                if j["state"] == "queued":
                    j.update(state="cancelled", ended=now())
                elif j["state"] in ("starting", "running"):
                    j["state"] = "cancel_pending"
            if op == "priority":
                check(
                    j["state"] == "queued"
                    and type(a["value"]) is int
                    and 0 <= a["value"] <= 9,
                    "queued priority 0-9 required",
                )
                j["priority"] = a["value"]
            if op == "resume":
                check(
                    j["state"] in ("failed", "cancelled")
                    and j["batch"] not in s["closed"],
                    "not retryable",
                )
                j["history"].append(
                    {
                        k: j.pop(k)
                        for k in [
                            "started",
                            "ended",
                            "resource",
                            "lease",
                            "state",
                            "heartbeat",
                            "result",
                            "result_sha",
                            "estimated_cu",
                            "cu_shared",
                            "device",
                            "cost_plan",
                            "running_at",
                            "slot",
                            "error",
                        ]
                        if k in j
                    }
                )
                j["state"] = "queued"
            event(s, j["id"], op + " " + j["state"])
            return j
        if op == "close":
            group = [j for j in s["jobs"].values() if j["batch"] == a["batch"]]
            check(
                group and all(j["state"] in FINAL for j in group),
                "active or empty batch",
            )
            check(
                all(
                    j["state"] != "succeeded" or digest(j["result"]) == j["result_sha"]
                    for j in group
                ),
                "receipt mismatch",
            )
            if a["batch"] not in s["closed"]:
                s["closed"].append(a["batch"])
            event(s, a["batch"], "closed, drain scheduled")
            return {"closed": True}
        if op in ("protect", "drain"):
            r = s["resources"][a["id"]]
            check(r["state"] in ("ready", "unknown"), "resource unavailable")
            if op == "protect":
                if not a["enabled"]:
                    check(admin, "admin required to unprotect")
                r["protected"] = bool(a["enabled"])
            else:
                r["drain"] = True
            event(s, r["id"], op)
            return r
        check(admin, "dashboard admin required")
        if op == "selfcheck":
            return start_check(s, a["provider"], a.get("pool", ""))
        if op == "policy":
            check(not s.get("test_window"), "test in progress")
            s["policy"] = Policy(**a).model_dump()
        elif op == "next_grant":
            check(int(a["at"]) > now(), "invalid date")
            s["next_grant"] = int(a["at"])
        elif op == "pool":
            check(re.fullmatch("[a-z0-9-]{1,40}", a["id"]), "bad name")
            check(
                not any(
                    r["pool"] == a["id"] and r["state"] != "released"
                    for r in s["resources"].values()
                ),
                "pool busy",
            )
            cfg = Pool(**a["config"]).model_dump()
            if s.get("executor"):
                check(
                    cfg["project"] == s["executor"]["project"],
                    "executor project mismatch",
                )
            s["pools"][a["id"]] = dict(cfg, priced_at=now())
        elif op == "credit":
            balance = float(a["balance"])
            expires = int(a["expires"])
            check(
                0 < balance < 100000 and expires > now(),
                "credit value or expiry invalid",
            )
            check(
                not any(
                    j["state"] in ACTIVE and j["provider"] in ("gce", "run")
                    for j in s["jobs"].values()
                ),
                "Cloud active",
            )
            s["credits"]["usd"] = dict(
                balance=balance, expires=expires, at=now(), source="operator confirmed"
            )
        elif op in ("cloud_login", "quota_project"):
            if a.get("project"):
                check(
                    re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", a["project"]),
                    "invalid project",
                )
                s["quota_project"] = a["project"]
            if op == "quota_project":
                event(s, "admin", op)
                return {"ok": True}
            s["vault"]["gcp"] = api.seal(a["token"])
            s["cloud_project"] = a.get("project")
            s["gcp_until"] = int(a["expires"])
        elif op == "disconnect":
            s.pop("cloud_project", None)
            check(
                all(
                    r["state"] == "released"
                    for r in s["resources"].values()
                    if r["provider"] != "demo"
                ),
                "release resources first",
            )
            s.update(
                vault={
                    k: v
                    for k, v in s["vault"].items()
                    if k in ("meter_identity", "executor_identity")
                },
                credits={},
                inventory=[],
                gcp_until=0,
            )
            s.pop("uploads", None)
            s.pop("quota_project", None)
            s.pop("next_grant", None)
        elif op == "cloud_logout":
            s.pop("cloud_project", None)
            check(
                not any(
                    r["provider"] in ("gce", "run") and r["state"] != "released"
                    for r in s["resources"].values()
                ),
                "Cloud resources active",
            )
            s["vault"].pop("gcp", None)
            s["gcp_until"] = 0
        else:
            raise ValueError("unknown operation")
        event(s, "admin", op)
        return {"ok": True}


def reconcile(jid):
    with tx(True) as s:
        j = s["jobs"][jid]
        r = s["resources"][j["resource"]]
        check(j["state"] in ("unknown", "cancel_unconfirmed"), "not uncertain")
        pool = s["pools"].get(r["pool"])
    receipt = None
    if j["provider"] == "colab":
        api.refresh()
        with tx(True) as s:
            check(
                r.get("remote")
                and not any(x["remote"] == r["remote"] for x in s["inventory"]),
                "session may still exist",
            )
    if j["provider"] in ("gce", "run"):
        lane = "run" if j["provider"] == "run" else r["id"]
        receipt = api.poll(j, r, pool, "gcompute/" + lane + "/" + j["lease"])
        check(receipt is not None, "no verified receipt yet")
    with tx() as s:
        live = s["jobs"][jid]
        check(live["lease"] == j["lease"] and live["state"] == j["state"], "changed")
        complete(
            s,
            live,
            "succeeded" if receipt and not receipt.get("error") else "failed",
            receipt,
        )
        res = s["resources"][r["id"]]
        if not refs(s, r["id"]):
            res.update(
                state="ready" if j["provider"] == "gce" else "released", drain=True
            )
        return live
