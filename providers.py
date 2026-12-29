import os, json, time, subprocess, sys, uuid
from pathlib import Path
import requests
from cryptography.fernet import Fernet
from engine import tx, now, ROOT, TEMPLATES, check


def seal(v):
    return Fernet(os.environ["MASTER_KEY"]).encrypt(json.dumps(v).encode()).decode()


def unseal(v):
    return json.loads(Fernet(os.environ["MASTER_KEY"]).decrypt(v.encode()))


def bind_colab(r, sealed):
    return colab("adopt", r, sealed=sealed)


def colab(op, r=None, sealed=None, **extra):
    if sealed:
        grant = unseal(sealed)
    else:
        with tx(True) as s:
            grant = unseal(s["vault"]["colab"])
    rid = (r or {}).get("id", "status")
    home = Path("/tmp/gcompute") / rid
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = dict(
        HOME=str(home),
        PATH=os.environ["PATH"],
        GOOGLE_GRANT=json.dumps(grant),
        NO_COLOR="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    req = dict(op=op, **(r or {}), **extra)
    p = subprocess.run(
        [sys.executable, str(ROOT / "colab.py")],
        cwd=home,
        env=env,
        input=json.dumps(req),
        text=True,
        capture_output=True,
        timeout=extra.get("seconds", 60) + 45,
    )
    if p.returncode:
        raise RuntimeError("Colab request unconfirmed")
    return json.loads(p.stdout)


def refresh():
    c = colab("usage")
    rows = colab("list")
    with tx() as s:
        c.update(at=now())
        s["credits"]["cu"] = c
        s["inventory"] = [dict(x, provider="colab", at=now()) for x in rows] + [
            x for x in s["inventory"] if x["provider"] != "colab"
        ]
        s.pop("usage_error", None)
    try:
        from feeds import store_samples

        store_samples(
            "colab_account",
            [
                dict(
                    time_ms=now() * 1000,
                    balance_cu=c["balance"],
                    cu_per_hour=c["rate"],
                    active=c["active"],
                )
            ],
        )
    except Exception:
        pass
    return c


def gcp(method, url, **kw):
    from reader import identity

    cfg, token = identity(execution=True)
    if cfg.get("audience"):
        check(
            url.startswith(
                (
                    "https://run.googleapis.com/v2/projects/" + cfg["project"] + "/",
                    "https://compute.googleapis.com/compute/v1/projects/"
                    + cfg["project"]
                    + "/",
                )
            ),
            "executor project mismatch",
        )
    res = requests.request(
        method,
        url,
        headers={"Authorization": "Bearer " + token},
        timeout=30,
        allow_redirects=False,
        **kw,
    )
    if res.status_code == 404 and method == "GET":
        return None
    res.raise_for_status()
    return res.json()


def base(pool):
    return (
        "https://compute.googleapis.com/compute/v1/projects/"
        + pool["project"]
        + "/zones/"
        + pool["zone"]
        + "/instances"
    )


def storage(pool):
    from google.cloud import storage
    from google.oauth2.credentials import Credentials

    from reader import identity

    cfg, token = identity(execution=True)
    if cfg.get("audience"):
        check(pool["project"] == cfg["project"], "executor project mismatch")
    return storage.Client(
        project=pool["project"], credentials=Credentials(token)
    ).bucket(pool["bucket"])


def preflight(pool):
    """No allocation. This checks the current identity, not the runtime's service account."""
    run = pool["provider"] == "run"
    url = (
        "https://run.googleapis.com/v2/projects/{project}/locations/{zone}/jobs/{name}"
        if run
        else "https://compute.googleapis.com/compute/v1/projects/{project}/global/instanceTemplates/{name}"
    ).format(**pool)
    item = gcp("GET", url)
    check(item, "configured template or job not found")
    if run:
        check(
            item.get("terminalCondition", {}).get("state") == "CONDITION_SUCCEEDED",
            "Cloud Run job not ready",
        )
        check(
            len(item["template"]["template"]["containers"]) == 1,
            "one worker container required",
        )
    else:
        disks = item["properties"]["disks"]
        check(
            len(disks) == 1
            and disks[0].get("boot")
            and disks[0].get("autoDelete")
            and "initializeParams" in disks[0],
            "requires disposable boot-only template",
        )
    required = ["storage.objects.create", "storage.objects.get", "storage.objects.list"]
    missing = set(required) - set(storage(pool).test_iam_permissions(required))
    return dict(
        template_ready=True,
        missing_permissions=sorted(missing),
        scope="controller",
        read_only=True,
    )


def inventory():
    with tx(True) as s:
        pools = s["pools"]
    records = []
    for name, p in pools.items():
        if p["provider"] != "gce":
            continue
        page = {}
        while True:
            data = gcp("GET", base(p), params=page)
            for row in data.get("items", []):
                records.append(
                    dict(
                        pool=name,
                        provider="gce",
                        remote=row["id"],
                        name=row["name"],
                        status=row["status"],
                        at=now(),
                        disks=[
                            dict(
                                source=d["source"].split("/")[-1],
                                auto_delete=d["autoDelete"],
                            )
                            for d in row["disks"]
                        ],
                    )
                )
            if not data.get("nextPageToken"):
                break
            page = {"pageToken": data["nextPageToken"]}
    with tx() as s:
        s["inventory"] = [x for x in s["inventory"] if x["provider"] != "gce"] + records
    return records


class Rejected(RuntimeError):
    """Provider authoritatively declined the request before allocation."""


def maintenance(props, spot):
    machine = props.get("machineType", "").split("/")[-1]
    if (
        spot
        or props.get("guestAccelerators")
        or machine.startswith(("a2-", "a3-", "a4-", "g2-", "g4-"))
    ):
        return "TERMINATE"
    return (
        "MIGRATE"
        if machine.startswith("e2-")
        else props.get("scheduling", {}).get("onHostMaintenance", "MIGRATE")
    )


def provision(j, r, pool):
    try:
        return _provision(j, r, pool)
    except requests.HTTPError as e:
        if e.response.status_code in (400, 401, 403, 404, 412, 422, 429):
            data = e.response.json().get("error", {})
            reason = str(data.get("status", e.response.status_code))
            if "onHostMaintenance" in data.get("message", ""):
                reason = "incompatible maintenance policy"
            raise Rejected(
                "HTTP " + str(e.response.status_code) + " " + reason[:60]
            ) from None
        raise


def _provision(j, r, pool):
    name = r["id"]
    kind = j["provider"]
    if kind == "colab":
        return colab("new", r)
    if kind == "demo":
        return name
    if kind == "run":
        url = "https://run.googleapis.com/v2/projects/{project}/locations/{zone}/jobs/{name}:run".format(
            **pool
        )
        return gcp(
            "POST",
            url,
            json={
                "overrides": {
                    "taskCount": 1,
                    "timeout": str(j["max_minutes"] * 60) + "s",
                    "containerOverrides": [
                        {
                            "env": [
                                {"name": "GCOMPUTE_JOB", "value": j["lease"]},
                                {"name": "GCOMPUTE_BUCKET", "value": pool["bucket"]},
                            ]
                        }
                    ],
                }
            },
        )["name"]
    url = base(pool)
    template = "projects/{project}/global/instanceTemplates/{name}".format(**pool)
    # Only boot-only, disposable templates are admitted. Results go to object storage.
    tp = gcp("GET", "https://compute.googleapis.com/compute/v1/" + template)
    if not tp:
        raise Rejected("template missing")
    props = tp["properties"]
    if (
        pool.get("machine_type")
        and props["machineType"].split("/")[-1] != pool["machine_type"]
    ):
        raise Rejected("template machine type changed")
    check(
        len(props["disks"]) == 1
        and props["disks"][0]["boot"]
        and props["disks"][0]["autoDelete"]
        and "initializeParams" in props["disks"][0],
        "requires disposable boot-only template",
    )
    cfg = dict(
        name=name,
        labels={"gcompute": name},
        scheduling=dict(
            onHostMaintenance=maintenance(props, pool["spot"]),
            automaticRestart=False,
            provisioningModel="SPOT" if pool["spot"] else "STANDARD",
            maxRunDuration={"seconds": str((j["max_minutes"] + 5) * 60)},
            instanceTerminationAction="DELETE",
        ),
    )
    op = gcp(
        "POST",
        url,
        params=dict(
            requestId=str(uuid.UUID(j["lease"])), sourceInstanceTemplate=template
        ),
        json=cfg,
    )
    for _ in range(45):
        if op.get("status") == "DONE":
            break
        time.sleep(2)
        op = gcp("GET", url.rsplit("/", 1)[0] + "/operations/" + op["name"])
    check(op.get("status") == "DONE", "creation unresolved")
    if op.get("error"):
        if gcp("GET", url + "/" + name) is None:
            raise Rejected(str(op["error"]["errors"][0]["code"])[:80])
        raise RuntimeError("VM status unclear")
    vm = gcp("GET", url + "/" + name)
    check(
        vm and str(op["targetId"]) == vm["id"] and vm["labels"]["gcompute"] == name,
        "VM identity mismatch",
    )
    boot = vm["disks"][0]
    check(
        boot["boot"] and boot["autoDelete"] and len(vm["disks"]) == 1, "disk identity"
    )
    disk_name = boot["source"].split("/")[-1]
    disk = gcp("GET", url.rsplit("/", 1)[0] + "/disks/" + disk_name)
    with tx() as s:
        s["resources"][name].update(
            machine_type=vm["machineType"].split("/")[-1],
            boot_id=disk["id"],
            boot_name=disk_name,
            zone=pool["zone"],
            project=pool["project"],
        )
    return vm["id"]


def cancel_run(r, pool):
    import re

    check(
        r["provider"] == "run" and not r.get("borrowed") and not r.get("protected"),
        "unmanaged",
    )
    stem = "projects/{project}/locations/{zone}/".format(**pool)
    root = "https://run.googleapis.com/v2/"
    check(
        re.fullmatch(re.escape(stem) + r"operations/[a-zA-Z0-9_.-]+", r["remote"]),
        "operation mismatch",
    )
    op = gcp("GET", root + r["remote"])
    if not op:
        return False
    name = (op.get("response") or op.get("metadata") or {}).get("name", "")
    if not re.fullmatch(
        re.escape(stem + "jobs/" + pool["name"] + "/executions/") + r"[a-z0-9-]+", name
    ):
        return False
    x = gcp("GET", root + name)
    if not x or x.get("name") != name:
        return False
    if x.get("completionTime"):
        return True
    gcp("POST", root + name + ":cancel", json={})
    for _ in range(15):
        time.sleep(2)
        x = gcp("GET", root + name)
        if x and x.get("completionTime"):
            return True
    return False


def stop(r, pool):
    if r.get("borrowed"):
        return True
    if r["provider"] == "colab":
        return colab("stop", r)
    if r["provider"] == "gce":
        url = base(pool) + "/" + r["id"]
        disk_url = base(pool).rsplit("/", 1)[0] + "/disks/" + r["boot_name"]
        vm = gcp("GET", url)
        if vm is None:
            return gcp("GET", disk_url) is None
        disk = gcp("GET", disk_url)
        check(
            vm["id"] == r["remote"]
            and vm["labels"]["gcompute"] == r["id"]
            and len(vm["disks"]) == 1
            and vm["disks"][0]["autoDelete"]
            and vm["disks"][0]["source"].endswith("/disks/" + r["boot_name"])
            and disk["id"] == r["boot_id"],
            "ownership changed",
        )
        gcp("DELETE", url, params={"requestId": str(uuid.uuid4())})
        for _ in range(12):
            time.sleep(5)
            if gcp("GET", url) is None and gcp("GET", disk_url) is None:
                return True
        return False
    return True


def colab_code(j):
    # Keep the resident dictionary in the existing kernel. Sample only during the requested execution.
    before, payload = _colab_code(j)
    return (
        "import json\n_gc_meter={}\nexec("
        + repr((ROOT / "sampling.py").read_text())
        + ",_gc_meter)\n"
        "with _gc_meter['Sampler'](capacity=48) as _gc_samples:\n"
        + "\n".join(" " + line for line in before.splitlines())
        + "\n_gc_result="
        + payload
        + "\n_gc_result['_samples']=_gc_samples.data()\n"
        "print('GCOMPUTE_RESULT '+json.dumps(_gc_result,separators=(',',':')))"
    )


def _colab_code(j):
    # No commands or code are taken from the MCP request.
    header = (
        "import json, os, subprocess, shutil\n"
        "vram=max([int(x) for x in subprocess.check_output(['nvidia-smi','--query-gpu=memory.total','--format=csv,noheader,nounits'], text=True).split()] or [0]) if shutil.which('nvidia-smi') else 0\n"
        "if vram < " + str(j["min_vram_gib"] * 1024) + ": raise RuntimeError('VRAM')\n"
    )
    source = TEMPLATES[j["template"]]
    if source.startswith("# gcompute: resident"):
        helper = (ROOT / "resident.py").read_text().split("def serve():")[0]
        scope = (j["batch"], j["code_sha"], j["cache_key"])
        return header + (
            "if '_gc_store' not in globals():\n"
            " _gc_lib={}\n"
            " exec(" + repr(helper) + ",_gc_lib)\n"
            " _gc_store=_gc_lib['Resident']()\n"
            "_gc_value=_gc_store.run("
            + repr(source)
            + ","
            + repr(scope)
            + ",json.loads("
            + repr(json.dumps(j["params"]))
            + "),"
            + repr(j["id"])
            + ")\n"
        ), "{'result':_gc_value,'vram':vram/1024}"
    return header + (
        "if '_gc_store' in globals():_gc_store.clear()\n"
        "ctx={'params':json.loads("
        + repr(json.dumps(j["params"]))
        + "), 'job_id':"
        + repr(j["id"])
        + "}\n"
        "exec(" + repr(TEMPLATES[j["template"]]) + ",ctx)\n"
    ), "{'result':ctx['result'],'vram':vram/1024}"


def remote_request(j, r, pool):
    bucket = storage(pool)
    lane = "run" if j["provider"] == "run" else r["id"]
    stem = "gcompute/" + lane + "/" + j["lease"]
    data = {
        k: j[k]
        for k in (
            "id",
            "batch",
            "slot",
            "cache_key",
            "lease",
            "params",
            "template",
            "code_sha",
            "spec_sha",
            "min_vram_gib",
            "max_minutes",
        )
    }
    data["expires"] = j["started"] + j["max_minutes"] * 60
    bucket.blob(stem + ".request").upload_from_string(
        json.dumps(data), if_generation_match=0, timeout=30
    )
    return stem


def collect_worker(j, pool, stem):
    # Metric uploads are immutable; only read the exact attempt prefix.
    from feeds import store_samples

    try:
        bucket = storage(pool)
        seen = j.setdefault("_seen_samples", set())
        for obj in bucket.list_blobs(
            prefix=stem + ".samples-",
            start_offset=max(seen, default=None),
            timeout=8,
            retry=None,
        ):
            if obj.name in seen or obj.size > 256000:
                continue
            data = json.loads(
                obj.download_as_bytes(
                    if_generation_match=obj.generation, timeout=8, retry=None
                )
            )
            if data.get("lease") != j["lease"]:
                continue
            store_samples(j["provider"], data["rows"], j)
            seen.add(obj.name)
    except Exception:
        import logging

        logging.getLogger("feeds").warning("worker metrics unavailable")


def poll(j, r, pool, stem):
    bucket = storage(pool)
    blob = bucket.blob(stem + ".receipt")
    if blob.exists():
        blob.reload()
        check(blob.size <= 65536, "oversize receipt")
        resp = json.loads(blob.download_as_bytes(if_generation_match=blob.generation))
        check(
            resp["lease"] == j["lease"] and resp["code_sha"] == j["code_sha"],
            "receipt mismatch",
        )
        if j["provider"] == "run":
            op = gcp("GET", "https://run.googleapis.com/v2/" + r["remote"])
            if not op or not op.get("done"):
                return None
            if op.get("error"):
                resp["error"] = "execution failed"
            else:
                resp["execution"] = op["response"]["name"]
        return resp
    if j["provider"] == "run":
        op = gcp("GET", "https://run.googleapis.com/v2/" + r["remote"])
        if op and "error" in op:
            raise RuntimeError("Cloud Run failed")
    return None
