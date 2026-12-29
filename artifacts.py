"""Archive an explicitly declared worker artifact. The source is pinned by generation."""

import re, time
from urllib.parse import urlsplit
import requests
from engine import check
import providers


def declared(j):
    if j["state"] != "succeeded" or j["provider"] not in ("gce", "run"):
        return []
    result = j.get("result", {}).get("result")
    if not isinstance(result, dict):
        return []
    artifacts = result.get("artifacts", [])
    check(isinstance(artifacts, list) and len(artifacts) <= 100, "bad artifact count")
    paths = set()
    for x in artifacts:
        name = x["name"]
        check(
            re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,150}", name)
            and name not in paths,
            "artifact name",
        )
        check(
            x["object"] == "gcompute/results/" + j["lease"] + "/" + name
            and int(x["generation"]) > 0,
            "artifact outside lease",
        )
        check(
            re.fullmatch("[0-9a-f]{64}", x["sha256"])
            and type(x["size"]) is int
            and x["size"] > 0,
            "bad manifest",
        )
        paths.add(name)
    return artifacts


def transfer(session, src, url, size):
    parsed = urlsplit(url)
    check(
        parsed.scheme == "https"
        and parsed.hostname in ("www.googleapis.com", "content.googleapis.com")
        and parsed.port in (443, None),
        "bad Drive upload location",
    )
    offset = 0
    failures = 0
    probe = False
    while failures < 6:
        if probe:
            payload = b""
            header = f"bytes */{size}"
        else:
            src.seek(offset)
            payload = src.read(min(size - offset, 8 * 1024**2))
            check(payload, "short artifact read")
            header = f"bytes {offset}-{offset + len(payload) - 1}/{size}"
        try:
            r = session.put(
                url,
                data=payload,
                headers={"Content-Range": header},
                timeout=90,
                allow_redirects=False,
            )
        except (requests.Timeout, requests.ConnectionError):
            r = None
        if r is None or r.status_code == 429 or r.status_code >= 500:
            failures += 1
            probe = True
            time.sleep(min(8, 2**failures))
            continue
        if r.status_code in (200, 201):
            return r.json()["id"]
        check(r.status_code == 308, "Drive upload session invalid")
        current = (
            int(r.headers["Range"].split("-")[-1]) + 1 if r.headers.get("Range") else 0
        )
        check(0 <= current < size, "invalid offset")
        failures = failures + 1 if current <= offset else 0
        offset = current
        probe = False
    raise RuntimeError("Drive upload retry limit")


def archive_artifact(j, x, pool, folder, find, session, get, write):
    name = j["id"] + "-" + x["name"]
    row = find(folder, name)
    if not row and write:
        check(
            pool and pool["bucket"] == j.get("artifact_bucket"), "source pool changed"
        )
        blob = providers.storage(pool).blob(
            x["object"], generation=int(x["generation"])
        )
        blob.reload()
        check(blob.size == x["size"], "source size changed")
        r = session.post(
            "https://www.googleapis.com/upload/drive/v3/files",
            params={"uploadType": "resumable", "fields": "id"},
            headers={"X-Upload-Content-Length": str(x["size"])},
            json={"name": name, "parents": [folder]},
            timeout=30,
        )
        r.raise_for_status()
        with blob.open("rb", chunk_size=8 * 1024**2) as stream:
            transfer(session, stream, r.headers["Location"], x["size"])
        row = find(folder, name)
    check(
        row
        and row["name"] == name
        and row["parents"] == [folder]
        and int(row["size"]) == x["size"]
        and row["sha256Checksum"] == x["sha256"]
        and row["ownedByMe"]
        and not row["shared"]
        and not row["trashed"],
        "unverified artifact",
    )
    return {"id": row["id"], "name": name, "size": x["size"], "sha256": x["sha256"]}
