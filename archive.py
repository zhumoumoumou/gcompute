"""Optional archival of small result receipts into private, app-created Drive files."""

import hashlib, json
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials
from engine import tx, check, event, digest
from providers import unseal
from artifacts import declared, archive_artifact
from threading import Lock

archive_lock = Lock()


def run(batch, authorize_write=False):
    with archive_lock:
        return _run(batch, authorize_write)


def _run(batch, authorize_write):
    with tx(True) as s:
        grant = unseal(s["vault"]["colab"])
        check(batch in s["closed"], "close batch first")
        rows = [
            {
                "id": j["id"],
                "key": j["key"],
                "state": j["state"],
                "spec_sha": j["spec_sha"],
                "result": j.get("result"),
                "result_sha": j.get("result_sha"),
            }
            for j in s["jobs"].values()
            if j["batch"] == batch
        ]
        check(
            rows
            and all(
                x["state"] != "succeeded" or digest(x["result"]) == x["result_sha"]
                for x in rows
            ),
            "invalid result",
        )
    data = json.dumps(
        sorted(rows, key=lambda j: j["id"]), sort_keys=True, separators=(",", ":")
    ).encode()
    check(len(data) < 4 * 1024 * 1024, "receipt bundle too large")
    h = hashlib.sha256(data).hexdigest()
    files = "https://www.googleapis.com/drive/v3/files"
    credentials = Credentials.from_authorized_user_info(grant)
    if s.get("quota_project"):
        credentials = credentials.with_quota_project(s["quota_project"])
    session = AuthorizedSession(credentials)
    fields = "id,parents,shared,trashed,name,mimeType,size,sha256Checksum,ownedByMe"

    def get(url=files, **kwargs):
        r = session.get(url, timeout=30, **kwargs)
        r.raise_for_status()
        return r.json()

    def post(url, **kwargs):
        r = session.post(url, timeout=60, **kwargs)
        r.raise_for_status()
        return get(files + "/" + r.json()["id"], params={"fields": fields})

    def find(parent, name):
        res = get(
            params={
                "q": f"'{parent}' in parents and trashed=false and name='{name}'",
                "fields": f"nextPageToken,files({fields})",
            }
        )
        check(not res.get("nextPageToken") and len(res["files"]) <= 1, "duplicate name")
        if not res["files"]:
            return None
        x = res["files"][0]
        check(not x["shared"] and x["ownedByMe"] and not x["trashed"], "not private")
        return x

    folder = find("root", "gcompute")
    if not folder and authorize_write:
        folder = post(
            files,
            json={"name": "gcompute", "mimeType": "application/vnd.google-apps.folder"},
        )
    check(
        folder
        and folder["mimeType"] == "application/vnd.google-apps.folder"
        and not folder["shared"],
        "private folder unavailable",
    )
    name = batch + "-" + h[:16] + ".json"
    dest = folder["id"]
    verified = []
    for j in sorted(s["jobs"].values(), key=lambda j: j["id"]):
        if j["batch"] != batch:
            continue
        for item in declared(j):
            verified.append(
                archive_artifact(
                    j,
                    item,
                    s["pools"].get(j["pool"]),
                    dest,
                    find,
                    session,
                    get,
                    authorize_write,
                )
            )
    x = find(dest, name)
    if not x and authorize_write:
        meta = json.dumps({"name": name, "parents": [dest]}).encode()
        raw = (
            b"--gc-boundary\r\nContent-Type: application/json\r\n\r\n"
            + meta
            + b"\r\n--gc-boundary\r\nContent-Type: application/json\r\n\r\n"
            + data
            + b"\r\n--gc-boundary--\r\n"
        )
        x = post(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
            headers={"Content-Type": "multipart/related; boundary=gc-boundary"},
            data=raw,
        )
    check(
        x
        and x["name"] == name
        and x["parents"] == [dest]
        and int(x["size"]) == len(data)
        and x["sha256Checksum"] == h
        and x["ownedByMe"]
        and not x["shared"]
        and not x["trashed"],
        "Drive receipt mismatch",
    )
    rec = dict(name=name, size=len(data), sha256=h, id=x["id"], scope="receipt only")
    if verified:
        rec.update(artifacts=verified, scope="receipt and declared artifacts")
    with tx() as s:
        s.setdefault("archive", {})[batch] = rec
        event(s, batch, "Drive receipt verified")
    return rec
