"""Dispatch-time reservations. Stored atomically with scheduler leases."""

import math, time
from engine import check, now, FINAL, event

PAID = ("gce", "run")


def limits(a):
    result = {}
    for name in ("job", "day", "month"):
        x = float(a[name])
        check(
            math.isfinite(x) and 0 <= x <= 100000 and x == round(x, 6), "invalid limit"
        )
        result[name] = x
    check(
        result["job"] <= result["day"] <= result["month"], "require job <= day <= month"
    )
    n = a.get("concurrent", 1)
    check(type(n) == int and 1 <= n <= 12, "concurrency 1-12")
    return dict(result, concurrent=n)


def stats(s, owner=None):
    d = time.strftime("%Y-%m-%d", time.gmtime(now()))
    month = d[:7]
    rows = s.get("reservations", [])
    total = today = 0
    for x in rows:
        if owner is not None and x["owner"] != owner:
            continue
        if x["date"][:7] == month:
            total += x["micro"]
        if x["date"] == d:
            today += x["micro"]
    live = sum(
        j["provider"] in PAID
        and j["state"] not in FINAL | {"queued"}
        and (owner is None or j.get("owner") == owner)
        for j in s["jobs"].values()
    )
    return dict(day=today / 1e6, month=total / 1e6, concurrent=live, utc=d)


def blocked(s, v):
    owner = v.get("owner")
    p = s.get("clients", {}).get(owner) if owner else None
    if owner and (
        not p
        or p.get("revoked")
        or p.get("expires", 2**40) <= now()
        or p["role"] not in ("execute", "admin")
    ):
        return "client disabled"
    if v["provider"] not in PAID:
        return
    if s.get("halt_paid"):
        return "paid dispatch stopped"
    if owner and not p.get("paid"):
        return "paid access denied"
    for budget, who in [(s.get("budget"), None), ((p or {}).get("budget"), owner)]:
        if not budget:
            continue
        usage = stats(s, who)
        cost = micros(v["max_usd"]) / 1e6
        if cost > budget["job"] or any(
            round(usage[k] + cost, 6) > budget[k] for k in ("day", "month")
        ):
            return "reservation limit"
        if usage["concurrent"] >= budget["concurrent"]:
            return "paid concurrency"
    if owner and not s.get("budget"):
        return "set persistent budget"


def micros(x):
    import decimal

    return int(
        (decimal.Decimal(str(x)) * 1000000).to_integral_value(
            rounding=decimal.ROUND_CEILING
        )
    )


def charge(s, j):
    cost = micros(j["max_usd"])
    s.setdefault("reservations", []).append(
        dict(
            date=time.strftime("%Y-%m-%d", time.gmtime(now())),
            owner=j.get("owner", "operator"),
            job=j["id"],
            attempt=j["attempt"] + 1,
            micro=cost,
        )
    )


def halt(s):
    s["halt_paid"] = True
    s["policy"]["cloud_enabled"] = False
    for j in s["jobs"].values():
        if j["provider"] not in PAID:
            continue
        if j["state"] == "queued":
            j.update(state="cancelled", ended=now())
        elif j["state"] in ("running", "starting") and not any(
            s["resources"].get(j.get("resource"), {}).get(k)
            for k in ("protected", "borrowed")
        ):
            j["state"] = "cancel_pending"
    for r in s["resources"].values():
        if (
            r["provider"] in PAID
            and r["state"] != "released"
            and not r.get("borrowed")
            and not r.get("protected")
        ):
            r["drain"] = True
            r["emergency"] = True
    event(s, "admin", "paid dispatch stopped, requested shutdown of owned resources")
    return {
        "halted": True,
        "retained": [
            r["id"]
            for r in s["resources"].values()
            if r["provider"] in PAID
            and r["state"] != "released"
            and not r.get("emergency")
        ],
    }
