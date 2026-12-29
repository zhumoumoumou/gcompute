"""Auditable USD ledger. Estimates, caps, CU and provider charges never offset one another."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
import re, io, csv
from engine import check, event, digest, now

CATEGORIES = ("cpu", "ram", "gpu", "network", "storage", "other")


def micros(v):
    try:
        d = Decimal(str(v))
        check(d.is_finite() and abs(d) < 10**9, "invalid USD amount")
        return int((d * 10**6).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("invalid USD amount") from None


def usd(v):
    return v / 10**6


def attempts(s):
    for j in s["jobs"].values():
        for n, a in enumerate(j["history"] + [j], 1):
            if a.get("started") is not None:
                yield j, n, a


def index(s):
    idx = {}
    for j, n, a in attempts(s):
        if j["provider"] not in ("run", "gce"):
            continue
        rid = a.get("resource")
        r = s["resources"].get(rid, {})
        ids = [rid, a.get("result", {}).get("execution")]
        if j["provider"] == "gce":
            ids.extend([r.get("remote"), r.get("boot_id")])
        for k in ids:
            if k:
                idx.setdefault(str(k), set()).add((j["batch"], j["id"], n, rid))
    return idx


def normalize(raw, idx, s):
    check(
        isinstance(raw, dict) and raw.get("currency", "USD") == "USD",
        "only normalized USD rows",
    )
    line = str(raw.get("line_id", "")).strip()
    check(re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", line), "missing or invalid line_id")
    category = raw.get("category") or "other"
    check(category in CATEGORIES, "invalid category")
    amount = micros(raw.get("cost_usd"))
    credit = micros(raw.get("credit_usd") or 0)
    check(credit >= 0, "credit_usd must be a positive discount")
    jid = str(raw.get("job_id") or "").strip()
    rid = str(raw.get("resource_id") or "").strip()
    check(
        len(rid) <= 260 and re.fullmatch("[A-Za-z0-9._:/-]*", rid),
        "invalid resource id",
    )
    check(str(raw.get("attempt") or "0").isdigit(), "invalid attempt")
    n = int(raw.get("attempt") or 0)
    check(n >= 0, "invalid attempt")
    matches = idx.get(rid, set()) if rid else set()
    if jid:
        check(
            jid in s["jobs"] and s["jobs"][jid]["provider"] in ("run", "gce"),
            "unknown Cloud job",
        )
        j = s["jobs"][jid]
        choices = [
            (j["batch"], jid, i, a["resource"])
            for i, a in enumerate(j["history"] + [j], 1)
            if a.get("started") and (not n or i == n)
        ]
        if rid:
            choices = [x for x in choices if x in matches]
        check(len(choices) == 1, "specify one matching attempt")
        matches = set(choices)
    else:
        check(not n, "attempt requires job_id")
    if len(matches) == 1:
        batch, jid, n, rid = next(iter(matches))
        level = "attempt"
    elif len(matches) > 1 and len({(x[0], x[3]) for x in matches}) == 1:
        batch, _, _, rid = next(iter(matches))
        level = "shared"
    else:
        batch = ""
        level = "unassigned"
    return dict(
        line_id=line,
        batch=batch,
        job_id=jid,
        attempt=n,
        resource_id=rid,
        scope=level,
        category=category,
        cost_micro=amount,
        credit_micro=credit,
    )


def ingest(s, payload, commit):
    rows = payload.get("rows")
    if isinstance(rows, str):
        check(len(rows) <= 512000, "input too large")
        rows = list(csv.DictReader(io.StringIO(rows.lstrip("\ufeff"))))
    check(isinstance(rows, list) and 0 < len(rows) <= 2000, "expect 1–2000 rows")
    idx = index(s)
    ledger = s.get("bill_lines", {})
    new = {}
    skipped = 0
    for raw in rows:
        line = normalize(raw, idx, s)
        k = line["line_id"]
        prior = new.get(k) or ledger.get(k)
        if prior:
            check(prior == line, "conflicting line_id")
            skipped += 1
        else:
            new[k] = line
    token = digest(new)
    if commit:
        check(token == payload.get("preview"), "preview changed, review again")
        if new:
            check(len(ledger) + len(new) <= 10000, "ledger size limit")
            s.setdefault("bill_lines", {}).update(new)
            event(s, "billing", "imported " + str(len(new)) + " USD rows")
    return dict(
        preview=token,
        added=len(new),
        duplicate=skipped,
        committed=commit,
        **charges(list(new.values())),
    )


def charges(lines):
    gross = sum(x["cost_micro"] for x in lines)
    credit = sum(x["credit_micro"] for x in lines)
    return dict(
        lines=len(lines),
        gross_usd=usd(gross) if lines else None,
        credit_usd=usd(credit) if lines else None,
        net_usd=usd(gross - credit) if lines else None,
        unassigned=sum(x["scope"] == "unassigned" for x in lines),
        shared=sum(x["scope"] == "shared" for x in lines),
        category_usd={
            c: usd(sum(x["cost_micro"] for x in lines if x["category"] == c))
            for c in CATEGORIES
            if any(x["category"] == c for x in lines)
        },
    )


def report(s, batch="", job_id="", resource_id="", include_demo=False):
    def match(b, j, r):
        return (
            (not batch or b == batch)
            and (not job_id or j == job_id)
            and (not resource_id or r == resource_id)
        )

    ledger = [
        x
        for x in s.get("bill_lines", {}).values()
        if match(x["batch"], x["job_id"], x["resource_id"])
    ]
    groups = {}
    batches = {}
    for x in ledger:
        groups.setdefault((x["job_id"], x["attempt"]), []).append(x)
        batches.setdefault(x["batch"], []).append(x)
    rows = []
    for j, n, a in attempts(s):
        rid = a["resource"]
        if not match(j["batch"], j["id"], rid) or (
            j["provider"] == "demo" and not include_demo
        ):
            continue
        batches.setdefault(j["batch"], [])
        account = charges(groups.get((j["id"], n), []))
        plan = a.get("cost_plan", {})
        estimate = plan.get("estimate_usd")
        ended = a.get("ended")
        row = dict(
            batch=j["batch"],
            job_id=j["id"],
            key=j["key"],
            provider=j["provider"],
            pool=j["pool"],
            attempt=n,
            resource_id=rid,
            device=a.get("device") or s["resources"].get(rid, {}).get("device"),
            state=a["state"],
            started=a["started"],
            elapsed_s=max(0, (ended or now()) - a["started"]),
            provision_s=a["running_at"] - a["started"] if a.get("running_at") else None,
            reserved_usd=plan.get(
                "reserved_usd",
                j["max_usd"] if j["provider"] in ("gce", "run") else None,
            ),
            estimate_usd=estimate,
            estimated_cu=a.get("estimated_cu"),
            reused=plan.get("reused"),
            gross_delta_usd=round(account["gross_usd"] - estimate, 6)
            if estimate is not None and account["lines"]
            else None,
            **account,
        )
        rows.append(row)
    return dict(
        currency="USD",
        source=s.get("ledger_source", "manual"),
        non_usd_excluded=s.get("non_usd", 0),
        as_of=now(),
        attempts=sorted(rows, key=lambda x: -x["started"]),
        totals=charges(ledger),
        batches=[dict(batch=b, **charges(ls)) for b, ls in sorted(batches.items())],
        reserved_usd=round(sum(x["reserved_usd"] or 0 for x in rows), 6),
        estimated_cu=round(sum(x["estimated_cu"] or 0 for x in rows), 6)
        if any(x["estimated_cu"] is not None for x in rows)
        else None,
        missing_cu=sum(
            x["provider"] == "colab" and x["estimated_cu"] is None for x in rows
        ),
        pending=[
            dict(
                line_id=x["line_id"],
                category=x["category"],
                scope=x["scope"],
                batch=x["batch"],
                resource_id=x["resource_id"],
                net_usd=usd(x["cost_micro"] - x["credit_micro"]),
            )
            for x in ledger
            if x["scope"] != "attempt"
        ],
        note="One source only. Missing is not zero. Shared resource charges are not duplicated across jobs. CU is an estimate.",
    )
