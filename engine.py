"""Small single-operator scheduler. Mutations run under a PostgreSQL row lock."""

import json, hashlib, time, uuid, re
from pathlib import Path
from contextlib import contextmanager
import os, psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal

ROOT = Path(__file__).parent
TEMPLATES = {p.stem: p.read_text() for p in (ROOT / "templates").glob("*.py")}
ACTIVE = {"starting", "running", "cancel_pending", "cancel_unconfirmed", "unknown"}
FINAL = {"succeeded", "failed", "cancelled"}


def now():
    return int(time.time())


def ident():
    return uuid.uuid4().hex


def digest(v):
    return hashlib.sha256(
        json.dumps(v, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


def check(value, why):
    if not value:
        raise ValueError(why)


def initial():
    return dict(
        jobs={},
        resources={},
        events=[],
        serial=0,
        closed=[],
        inventory=[],
        credits={},
        vault={},
        pools={},
        policy={
            "max_parallel": 2,
            "max_colab": 1,
            "idle_seconds": 180,
            "reserve_cu": 10,
            "allow_create": False,
            "cloud_enabled": False,
            "paused": False,
            "background_floor": 50,
            "allow_background": False,
        },
    )


def db():
    return psycopg.connect(
        host="db",
        user="postgres",
        dbname="gcompute",
        password=os.environ["DB_PASSWORD"],
        connect_timeout=5,
    )


def init():
    with db() as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS scheduler (id integer PRIMARY KEY, data jsonb NOT NULL)"
        )
        c.execute(
            "INSERT INTO scheduler VALUES (1,%s) ON CONFLICT DO NOTHING",
            (Jsonb(initial()),),
        )


@contextmanager
def tx(read=False):
    with db() as c:
        s = c.execute(
            "SELECT data FROM scheduler WHERE id=1" + ("" if read else " FOR UPDATE")
        ).fetchone()[0]
        yield s
        if not read:
            c.execute("UPDATE scheduler SET data=%s WHERE id=1", (Jsonb(s),))


def event(s, subject, msg):
    s["serial"] += 1
    s["events"].append(dict(seq=s["serial"], at=now(), subject=subject, message=msg))
    s["events"] = s["events"][-2000:]


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    max_parallel: int = Field(ge=1, le=12)
    max_colab: int = Field(ge=1, le=4)
    idle_seconds: int = Field(ge=0, le=1800)
    reserve_cu: float = Field(ge=0)
    allow_create: bool
    cloud_enabled: bool
    paused: bool
    background_floor: float = Field(ge=0)
    allow_background: bool


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    key: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    batch: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    template: str = "health"
    params: dict = Field(default_factory=dict)
    provider: Literal["demo", "colab", "gce", "run"] = "demo"
    pool: str = Field(default="", pattern=r"^[a-z0-9-]{0,40}$")
    devices: list[str] = Field(
        default_factory=lambda: ["T4"], min_length=1, max_length=8
    )
    high_ram: bool = False
    min_vram_gib: float = Field(default=0, ge=0, le=1024)
    max_minutes: int = Field(default=10, ge=1, le=720)
    max_cu: float = Field(default=0, ge=0, le=10000)
    max_usd: float = Field(default=0, ge=0, le=10000)
    priority: int = Field(default=5, ge=0, le=9)
    mode: Literal["reuse_only", "reuse_or_create"] = "reuse_only"
    optimize: Literal["listed"] = "listed"
    resource_id: str = Field(default="", pattern=r"^(gc-[a-f0-9]{16})?$")
    background: bool = False
    depends: list[str] = Field(default_factory=list, max_length=100)
    cache_key: str = Field(default="", max_length=100)
    deadline: int = Field(default=0, ge=0)


def spec(raw):
    check(
        raw.get("optimize", "listed") == "listed",
        "specify device order, not an optimization mode",
    )
    v = Spec(**raw).model_dump()
    if not v["resource_id"]:
        v.pop("resource_id")  # retain the existing idempotency digest
    else:
        check(
            v["mode"] == "reuse_only" and v["provider"] != "run",
            "pinned resources require reuse_only",
        )
    check(v["template"] in TEMPLATES, "unknown template")
    check(len(json.dumps(v["params"], allow_nan=False)) < 8192, "params too large")
    check(
        all(k in {"T4", "L4", "A100", "H100", "G4", "CPU"} for k in v["devices"]),
        "unknown device",
    )
    check(
        not re.search(
            r"(?i)(token|credential|password|secret|api.key|authorization|signature|private.key)",
            json.dumps(v["params"]),
        ),
        "no credentials in params",
    )
    v["code_sha"] = digest(TEMPLATES[v["template"]])
    return v


def submit(s, raw):
    v = spec(raw)
    for j in s["jobs"].values():
        if (j["batch"], j["key"]) == (v["batch"], v["key"]):
            check(
                j["spec_sha"] == digest(v), "key already bound to a different request"
            )
            return j
    check(v["batch"] not in s["closed"], "batch closed")
    if v.get("resource_id"):
        target = s["resources"].get(v["resource_id"])
        check(
            target
            and target["state"] not in ("released", "stopping")
            and not target.get("drain")
            and all(target[k] == v[k] for k in ("provider", "pool", "batch")),
            "pinned resource unavailable",
        )
    check(
        all(
            i in s["jobs"] and s["jobs"][i]["batch"] == v["batch"] for i in v["depends"]
        ),
        "invalid dependency",
    )
    j = dict(
        v,
        id=ident(),
        spec_sha=digest(v),
        state="queued",
        created=now(),
        attempt=0,
        history=[],
    )
    s["jobs"][j["id"]] = j
    event(s, j["id"], "queued")
    return j


def refs(s, rid):
    return [
        j
        for j in s["jobs"].values()
        if j.get("resource") == rid and j["state"] in ACTIVE
    ]


def plan(s, v):
    p = s["policy"]
    kind = v["provider"]
    t = now()

    def wait(reason):
        return dict(ready=False, reason=reason)

    import limits

    denied = limits.blocked(s, v)
    if denied:
        return wait(denied)

    if v.get("deadline") and t >= v["deadline"]:
        return wait("deadline expired")
    if v["batch"] in s["closed"]:
        return wait("batch closed")
    if p["paused"]:
        return wait("paused")
    window = s.get("test_window")
    if window and (
        window["batch"] != v["batch"]
        or v.get("id") not in window["ids"]
        or t >= window["until"]
    ):
        return wait("exclusive check")
    if s.get("updating", 0) > t:
        return wait("updating")
    if v["code_sha"] != digest(TEMPLATES.get(v["template"])):
        return wait("template changed")
    if any(s["jobs"].get(i, {}).get("state") != "succeeded" for i in v["depends"]):
        return wait("dependency")
    busy = [j for j in s["jobs"].values() if j["state"] in ACTIVE]
    if len(busy) >= p["max_parallel"]:
        return wait("parallel limit")
    if v["background"] and not p["allow_background"]:
        return wait("background disabled")
    candidates = [
        r
        for r in s["resources"].values()
        if r["provider"] == kind
        and r["batch"] == v["batch"]
        and r["pool"] == v["pool"]
        and r["state"] == "ready"
        and not r.get("protected")
        and not r.get("drain")
        and len(refs(s, r["id"])) < r["slots"]
        and (kind != "gce" or r.get("expires", 0) > t + v["max_minutes"] * 60 + 30)
        and now() < r.get("until", 2**40)
    ]
    target = v.get("resource_id")
    if target:
        candidates = [r for r in candidates if r["id"] == target]
        if not candidates:
            return wait("pinned resource unavailable")
    device = "CPU"
    cost = 0
    if kind == "colab":
        if v["template"] in ("transfer", "checkpoint", "train"):
            return wait("GCS worker required")
        if "colab" not in s["vault"]:
            return wait("connect Google first")
        c = s["credits"].get("cu", {})
        if t - c.get("at", 0) > 150:
            return wait("CU snapshot stale")
        if not v["max_cu"]:
            return wait("set max_cu")
        unspent = sum(j["max_cu"] for j in busy if j["provider"] == kind)
        if c["balance"] - unspent - v["max_cu"] < max(
            p["reserve_cu"], p["background_floor"] if v["background"] else 0
        ):
            return wait("CU reserve")
        devices = [d for d in v["devices"] if s.get("cooldown", {}).get(d, 0) <= t]
        if not devices:
            return wait("device cooldown")
        if any(x["provider"] == "colab" and x["state"] == "starting" for x in busy):
            return wait("refreshing account rate")
        candidates = [
            r
            for r in candidates
            if r["device"] in devices
            and r["high_ram"] == v["high_ram"]
            and r.get("vram", 0) >= v["min_vram_gib"]
        ]
        candidates.sort(key=lambda r: devices.index(r["device"]))
        if target and not candidates:
            return wait("pinned hardware mismatch")
        device = devices[0]
        if (
            not candidates
            and max(
                c["active"],
                sum(
                    r["provider"] == kind and r["state"] != "released"
                    for r in s["resources"].values()
                ),
            )
            >= p["max_colab"]
        ):
            return wait("Colab account limit")
        if (
            candidates
            and c["rate"] * (v["max_minutes"] * 60 + p["idle_seconds"]) / 3600
            > v["max_cu"]
        ):
            return wait("CU limit too low for current rate")
    if kind in ("gce", "run"):
        if not p["cloud_enabled"]:
            return wait("Cloud disabled")
        pool = s["pools"].get(v["pool"])
        if not pool or pool["provider"] != kind:
            return wait("approved pool required")
        device = pool["device"]
        if pool["vram"] < v["min_vram_gib"]:
            return wait("insufficient VRAM")
        if kind == "run":
            candidates = []
        c = s["credits"].get("usd", {})
        if not s.get("budget") and (
            c.get("expires", 0) < t + v["max_minutes"] * 60 or t - c.get("at", 0) > 3600
        ):
            return wait("refresh confirmed credit")
        if (
            not s.get("executor")
            and s.get("gcp_until", 0) < t + v["max_minutes"] * 60 + 180
        ):
            return wait("Cloud token too short")
        cost = (
            pool["hourly"]
            * (
                v["max_minutes"] * 60
                + (max(p["idle_seconds"] + 180, 300) if kind == "gce" else 0)
            )
            / 3600
            + pool["overhead"]
        )
        if (
            cost > v["max_usd"]
            or (not s.get("budget") and v["max_usd"] > c["balance"])
            or not v["max_usd"]
        ):
            return wait("Cloud budget")
    if (
        not candidates
        and kind != "demo"
        and (v["mode"] == "reuse_only" or not p["allow_create"])
    ):
        return wait("reuse only or creation disabled")
    if candidates:
        device = candidates[0]["device"]
    return dict(
        ready=True,
        device=device,
        reuse=candidates[0]["id"] if candidates else None,
        usd_estimate=round(cost, 4),
    )


def reserve(s):
    for j in sorted(
        (j for j in s["jobs"].values() if j["state"] == "queued"),
        key=lambda j: (j["background"], -j["priority"], j["created"], j["id"]),
    ):
        a = plan(s, j)
        if not a["ready"]:
            continue
        rid = a["reuse"] or "gc-" + ident()[:16]
        if not a["reuse"]:
            pool = s["pools"].get(j["pool"], {})
            s["resources"][rid] = dict(
                config={
                    k: pool[k]
                    for k in (
                        "project",
                        "zone",
                        "device",
                        "vram",
                        "spot",
                        "hourly",
                        "overhead",
                        "machine_type",
                        "vcpu",
                        "ram_gib",
                        "priced_at",
                    )
                    if k in pool
                }
                if j["provider"] in ("gce", "run")
                else {},
                id=rid,
                batch=j["batch"],
                provider=j["provider"],
                pool=j["pool"],
                device=a["device"],
                high_ram=j["high_ram"],
                state="starting",
                slots=2
                if j["provider"] == "demo"
                else (pool["slots"] if j["provider"] == "gce" else 1),
                created=now(),
                protected=False,
                drain=False,
            )
        if j["provider"] in ("gce", "run"):
            import limits

            limits.charge(s, j)
            if not s.get("budget"):
                s["credits"]["usd"]["balance"] -= j["max_usd"]
            j["artifact_bucket"] = s["pools"][j["pool"]]["bucket"]
        occupied = {x.get("slot", 0) for x in refs(s, rid)}
        available = [
            i for i in range(s["resources"][rid]["slots"]) if i not in occupied
        ]
        warm = s["resources"][rid].get("warm_slots", {})
        selected = min(
            available, key=lambda i: warm.get(str(i)) != [j["code_sha"], j["cache_key"]]
        )
        j.update(
            cost_plan=dict(
                estimate_usd=a["usd_estimate"]
                if j["provider"] in ("gce", "run")
                else None,
                reserved_usd=j["max_usd"] if j["provider"] in ("gce", "run") else None,
                reserved_cu=j["max_cu"] if j["provider"] == "colab" else None,
                reused=bool(a["reuse"]),
            ),
            slot=selected,
            resource=rid,
            device=a["device"],
            lease=ident(),
            attempt=j["attempt"] + 1,
            state="starting",
            started=now(),
            heartbeat=now(),
        )
        event(s, j["id"], "reserved " + rid)
        return dict(j)


def complete(s, j, state, receipt=None):
    r = s["resources"][j["resource"]]
    if state in FINAL:
        j["ended"] = now()
        if receipt is not None:
            j["result"] = receipt
            j["result_sha"] = digest(receipt)
        if not r.get("remote") or j["provider"] == "run":
            r["state"] = "released"
            r["released_at"] = now()
        if state != "succeeded":
            r["drain"] = True
        r["idle_since"] = now()
    else:
        r["state"] = "unknown"
    j["state"] = state
    event(s, j["id"], state)


def forecast(s):
    cu = s["credits"].get("cu")
    if not cu:
        return {"available": False}
    held = sum(
        j["max_cu"]
        for j in s["jobs"].values()
        if j["provider"] == "colab" and j["state"] in ACTIVE
    )
    spare = max(0, cu["balance"] - held - s["policy"]["reserve_cu"])
    days = (s.get("next_grant", 0) - now()) / 86400
    return dict(
        available=True,
        at=cu["at"],
        stale=now() - cu["at"] > 150,
        held=held,
        spare=spare,
        days_to_grant=round(days, 2) if days > 0 else None,
        daily_cu=round(spare / days, 2) if days > 0 else None,
        runtime_hours=round(spare / cu["rate"], 2) if cu["rate"] > 0 else None,
    )


def summary(s):
    import limits

    jobs = [
        dict(j, plan=plan(s, j)) if j["state"] == "queued" else j
        for j in s["jobs"].values()
    ]
    return dict(
        policy=s["policy"],
        credits=s["credits"],
        quota_project=s.get("quota_project"),
        drive=s.get("archive", {}),
        forecast=forecast(s),
        inventory=s["inventory"],
        pools=s["pools"],
        closed=s["closed"],
        colab_connected="colab" in s["vault"],
        gcp_until=s.get("gcp_until", 0),
        renewable=bool(s.get("executor")),
        budget=s.get("budget"),
        reserved=limits.stats(s),
        halt_paid=s.get("halt_paid", False),
        templates=list(TEMPLATES),
        resources=[
            dict(r, refs=len(refs(s, r["id"]))) for r in s["resources"].values()
        ],
        jobs=sorted(jobs, key=lambda j: -j["created"]),
        events=s["events"][-100:],
    )
