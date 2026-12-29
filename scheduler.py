import time, threading, logging, queue
from engine import *
import providers as api

log = logging.getLogger("gcompute")


def launch(fn, *args):
    t = threading.Thread(target=fn, args=args, daemon=True)
    t.start()
    return t


def finish(j, state, receipt=None):
    if receipt and "_samples" in receipt:
        import feeds

        feeds.ingest_samples(j, receipt)
    with tx() as s:
        live = s["jobs"][j["id"]]
        if live["lease"] != j["lease"] or live["state"] in FINAL:
            return
        if receipt is not None:
            check(len(json.dumps(receipt, allow_nan=False)) <= 65536, "oversize result")
            if "vram" in receipt:
                s["resources"][live["resource"]]["vram"] = receipt["vram"]
        if live["state"] == "cancel_pending" and state == "succeeded":
            state = "cancelled"
        complete(s, live, state, receipt)


def execute(j):
    rid = j["resource"]
    kind = j["provider"]
    with tx(True) as s:
        r = s["resources"][rid]
        pool = s["pools"].get(r["pool"], {})
    try:
        if kind in ("run", "gce") and s.get("halt_paid"):
            finish(j, "cancelled")
            return
        if not r.get("remote"):
            remote = api.provision(j, r, pool)
            with tx() as s:
                r = s["resources"][rid]
                r.update(
                    remote=remote,
                    state="ready",
                    expires=j["started"] + (j["max_minutes"] + 5) * 60,
                )
                event(s, rid, "allocated")
        with tx() as s:
            live = s["jobs"][j["id"]]
            if live["state"] == "cancel_pending":
                if kind == "run":
                    r.update(emergency=True, drain=True)
                    complete(s, live, "cancel_unconfirmed")
                    return
                complete(s, live, "cancelled")
                return
            live["state"] = "running"
            live["running_at"] = now()
            if kind in ("gce", "run"):
                live["cloud_location"] = pool["zone"]
                live["cloud_name"] = pool["name"]
                live["cloud_project"] = pool["project"]
            event(s, j["id"], "running")
        seconds = j["max_minutes"] * 60
        end = min(j["started"] + seconds, j["deadline"] or 2**40)
        if kind == "colab":
            c = api.refresh()
            if (
                c["rate"] * (end - now() + s["policy"]["idle_seconds"]) / 3600
                > j["max_cu"]
                or c["balance"] < j["max_cu"]
            ):
                finish(j, "failed")
                return
        q = queue.Queue()

        def worker():
            try:
                if kind == "demo":
                    time.sleep(min(15, max(1, int(j["params"].get("duration", 3)))))
                    q.put(
                        dict(
                            result={"simulated": True, "input_sha": digest(j["params"])}
                        )
                    )
                elif kind == "colab":
                    q.put(api.colab("exec", r, code=api.colab_code(j), seconds=seconds))
                else:
                    stem = api.remote_request(j, r, pool)
                    done = threading.Event()

                    def sample_worker():
                        attempt = dict(j)
                        while not done.wait(45):
                            api.collect_worker(attempt, pool, stem)
                        api.collect_worker(attempt, pool, stem)

                    launch(sample_worker)
                    try:
                        while now() < end:
                            result = api.poll(j, r, pool, stem)
                            if result is not None:
                                q.put(result)
                                return
                            time.sleep(6)
                    finally:
                        done.set()
            except Exception:
                q.put(None)

        launch(worker)
        while True:
            with tx() as s:
                live = s["jobs"][j["id"]]
                if live["lease"] != j["lease"] or live["state"] in FINAL:
                    return
                live["heartbeat"] = now()
                if kind == "colab":
                    c = s["credits"]["cu"]
                    upper_cu = round(c["rate"] * (now() - j["started"]) / 3600, 5)
                    if c["active"] == 1 and not live.get("cu_shared"):
                        live["estimated_cu"] = upper_cu
                    else:
                        live["cu_shared"] = True
                        live.pop("estimated_cu", None)
                    if (
                        upper_cu >= j["max_cu"]
                        or c["balance"] <= s["policy"]["reserve_cu"]
                        or now() - c["at"] > 180
                    ):
                        live["state"] = "cancel_pending"
                abort = live["state"] == "cancel_pending" or now() >= end
                protected = s["resources"][rid].get("protected")
            if abort:
                if kind == "demo":
                    ok = True
                elif kind == "colab" and not protected and not r.get("borrowed"):
                    ok = api.stop(r, pool)
                    if ok:
                        with tx() as s:
                            s["resources"][rid]["state"] = "released"
                elif kind in ("run", "gce"):
                    lane = "run" if kind == "run" else rid
                    api.storage(pool).blob(
                        "gcompute/" + lane + "/" + j["lease"] + ".cancel"
                    ).upload_from_string("cancel")
                    ok = False
                else:
                    ok = False
                finish(j, "cancelled" if ok else "cancel_unconfirmed")
                return
            try:
                receipt = q.get(timeout=1)
            except queue.Empty:
                continue
            if receipt is None:
                raise RuntimeError("provider result unavailable")
            with tx() as s:
                s["resources"][rid]["cache_key"] = j["cache_key"]
                warm = s["resources"][rid].setdefault("warm_slots", {})
                slot = str(j.get("slot", 0))
                if TEMPLATES[j["template"]].startswith(
                    "# gcompute: resident"
                ) and not receipt.get("error"):
                    warm[slot] = [j["code_sha"], j["cache_key"]]
                else:
                    warm.pop(slot, None)
            finish(j, "failed" if receipt.get("error") else "succeeded", receipt)
            return
    except api.Rejected as e:
        with tx() as s:
            s["jobs"][j["id"]]["error"] = str(e)
            event(s, j["id"], "provision rejected: " + str(e))
        finish(j, "failed")
    except Exception as e:
        with tx() as s:
            event(s, j["id"], "provider uncertainty: " + type(e).__name__)
            if kind == "colab":
                s.setdefault("cooldown", {})[j["device"]] = now() + 180
        finish(j, "unknown")


def release(r, pool):
    try:
        ok = api.stop(r, pool)
    except Exception:
        ok = False
    with tx() as s:
        s["resources"][r["id"]]["state"] = "released" if ok else "unknown"
        if ok:
            s["resources"][r["id"]]["released_at"] = now()
        event(s, r["id"], "released" if ok else "release unconfirmed")


def expire_windows(s):
    window = s.get("test_window")
    if window and (
        window["until"] <= now()
        or all(s["jobs"][i]["state"] in FINAL for i in window["ids"])
    ):
        s.pop("test_window")
        s["policy"].update(window["previous"])
        if s.get("halt_paid"):
            s["policy"]["cloud_enabled"] = False
        for i in window["ids"]:
            j = s["jobs"][i]
            if j["state"] == "queued":
                j.update(state="cancelled", ended=now())
            r = s["resources"].get(j.get("resource"))
            if r:
                r["drain"] = True
        event(s, window["batch"], "test policy restored")


def emergency_stop(r, pool):
    try:
        if r["provider"] == "gce":
            ok = api.stop(r, pool)
        else:
            ok = api.cancel_run(r, pool)
    except Exception:
        ok = False
    with tx() as s:
        live = s["resources"][r["id"]]
        if live.get("remote") != r.get("remote") or live["state"] == "released":
            return
        if ok:
            for j in refs(s, r["id"]):
                complete(s, j, "cancelled")
            live.update(state="released", released_at=now())
        else:
            live.update(state="unknown", retry_stop=now() + 45)
        event(
            s,
            r["id"],
            "emergency release confirmed" if ok else "emergency stop pending",
        )


def tick():
    todo = []
    with tx() as s:
        if s.get("gcp_until", 0) <= now():
            s["vault"].pop("gcp", None)
        expire_windows(s)
        for j in s["jobs"].values():
            if j["state"] == "queued" and j.get("resource_id"):
                target = s["resources"].get(j["resource_id"])
                if (
                    not target
                    or target["state"] in ("stopping", "released")
                    or target.get("drain")
                ):
                    j.update(
                        state="cancelled", ended=now(), error="pinned resource retired"
                    )
                    event(s, j["id"], "target retired, no reassignment")
                    continue
            if j["state"] == "queued" and j["deadline"] and now() >= j["deadline"]:
                j.update(state="cancelled", ended=now())
                event(s, j["id"], "deadline expired")
            if (
                j["state"] in {"starting", "running", "cancel_pending"}
                and now() - j["heartbeat"] > 240
            ):
                complete(s, j, "unknown")
        for r in s["resources"].values():
            if (
                r.get("emergency")
                and r["state"] != "released"
                and not r.get("borrowed")
                and not r.get("protected")
                and r.get("remote")
            ):
                if r.get("retry_stop", 0) <= now():
                    r.update(state="stopping", retry_stop=now() + 150)
                    todo.append((r, s["pools"][r["pool"]]))
                continue
            if r["state"] != "ready" or refs(s, r["id"]) or r["protected"]:
                continue
            if (
                r["drain"]
                or now() >= r.get("until", 2**40)
                or now() - r.get("idle_since", now()) >= s["policy"]["idle_seconds"]
                or r["batch"] in s["closed"]
            ):
                r["state"] = "stopping"
                todo.append((r, s["pools"].get(r["pool"], {})))
        pending = reserve(s)
    for pair in todo:
        launch(emergency_stop if pair[0].get("emergency") else release, *pair)
    if pending:
        launch(execute, pending)


def watch():
    while True:
        try:
            with tx(True) as s:
                connected = "colab" in s["vault"]
                has_work = any(
                    j["provider"] == "colab" and j["state"] not in FINAL
                    for j in s["jobs"].values()
                )
            if connected and has_work:
                api.refresh()
        except Exception:
            with tx() as s:
                event(s, "colab", "usage unavailable")
        time.sleep(60)


def loop():
    with tx() as s:
        for j in s["jobs"].values():
            if j["state"] in ACTIVE:
                complete(s, j, "unknown")
        for r in s["resources"].values():
            if r["state"] == "stopping":
                r["state"] = "unknown"
            if r["provider"] == "colab" and r["state"] == "ready":
                r["drain"] = True
    launch(watch)
    while True:
        try:
            tick()
        except Exception as e:
            log.error("tick %s", type(e).__name__)
        time.sleep(2)
