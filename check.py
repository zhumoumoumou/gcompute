"""Post-deploy checks from the app container. Does not grant consent or allocate cloud compute."""

import requests
from pathlib import Path
from urllib.parse import urlparse, parse_qs

base = "http://127.0.0.1:8080"
for asset in ("ui.js", "ui.css"):
    r = requests.get(base + "/" + asset, timeout=5)
    assert r.ok and len(r.content) > 1000
s = requests.Session()
s.headers["x-gc"] = "1"
assert s.post(base + "/api/snapshot", json={}).status_code == 403
a = s.post(
    base + "/ticket", headers={"x-internal": Path("/tmp/gcompute/internal").read_text()}
).json()
assert s.post(base + "/login", json=a).ok
assert not s.post(base + "/login", json=a).ok
assert s.post(base + "/api/snapshot", json={}).ok
for op in (
    "feed_status",
    "price_rows",
    "metric_rows",
    "metric_jobs",
    "billing_rows",
    "costs",
):
    r = s.post(base + "/api/" + op, json={})
    assert r.ok and "vault" not in r.json(), op
assert not s.post(
    base + "/api/snapshot", json={}, headers={"origin": "https://invalid.example"}
).ok
if not s.post(base + "/api/snapshot", json={}).json()["colab_connected"]:
    url = urlparse(s.post(base + "/google").json()["url"])
    q = parse_qs(url.query)
    assert url.hostname == "accounts.google.com" and q["code_challenge_method"] == [
        "S256"
    ]
    assert q["redirect_uri"] == ["http://127.0.0.1:18792/callback"]
    assert (
        s.get(base + "/callback?state=wrong", allow_redirects=False).headers["Location"]
        == "/#denied"
    )
assert s.post(base + "/logout").ok
assert not s.post(base + "/api/snapshot", json={}).ok
print(
    "PASS unauthenticated request, ticket, replay, origin, OAuth start/state (if disconnected), logout"
)
