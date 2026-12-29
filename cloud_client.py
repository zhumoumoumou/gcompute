"""HTTPS MCP relay and one-shot CLI for ephemeral Cloud tasks, stdlib only."""

import argparse, json, sys, os, urllib.parse, urllib.request, urllib.error, subprocess, time, re


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def access_token(opener):
    """Codex Cloud can expose Google external_account ADC via an HTTPS credential broker."""
    path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if path:
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
        if (
            config.get("type") == "external_account"
            and urllib.parse.urlsplit(config["token_url"]).hostname == "proxy"
        ):
            src = config["credential_source"]
            endpoints = (
                src["url"],
                config["token_url"],
                config["service_account_impersonation_url"],
            )
            for endpoint in endpoints:
                u = urllib.parse.urlsplit(endpoint)
                if (
                    u.scheme != "https"
                    or u.hostname != "proxy"
                    or u.username
                    or u.password
                ):
                    raise ValueError("unexpected ADC broker")

            def request(req):
                with opener.open(req, timeout=20) as r:
                    return json.load(r)

            subject = request(
                urllib.request.Request(src["url"], headers=src.get("headers", {}))
            )[src["format"]["subject_token_field_name"]]
            payload = dict(
                grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
                audience=config["audience"],
                subject_token_type=config["subject_token_type"],
                subject_token=subject,
                requested_token_type="urn:ietf:params:oauth:token-type:access_token",
                scope="https://www.googleapis.com/auth/iam",
            )
            sts = request(
                urllib.request.Request(
                    endpoints[1], data=urllib.parse.urlencode(payload).encode()
                )
            )["access_token"]
            body = json.dumps(
                dict(
                    scope=["https://www.googleapis.com/auth/cloud-platform"],
                    lifetime="3600s",
                )
            ).encode()
            return request(
                urllib.request.Request(
                    endpoints[2],
                    data=body,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + sts,
                    },
                )
            )["accessToken"]
    try:
        return subprocess.check_output(
            ["gcloud", "auth", "print-access-token"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except FileNotFoundError:
        raise ValueError(
            "Need a Cloud ADC connection, gcloud or a scoped HTTP secret"
        ) from None


class Client:
    def __init__(self, endpoint, account=None):
        url = urllib.parse.urlsplit(endpoint)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.path != "/mcp"
            or url.port not in (None, 443)
            or url.query
            or url.fragment
        ):
            raise ValueError("expected https://host/mcp")
        self.url = endpoint
        self.account = account
        self.opener = urllib.request.build_opener(NoRedirect)
        self.exp = 0
        self.credential = None

    def token(self):
        if os.getenv("GCOMPUTE_TOKEN"):
            return os.environ["GCOMPUTE_TOKEN"]
        if self.exp > time.time():
            return self.credential
        if not self.account or not re.fullmatch(
            r"[a-z0-9-]+@[a-z0-9-]+\.iam\.gserviceaccount\.com", self.account
        ):
            raise ValueError("configure GCOMPUTE_TOKEN or GCOMPUTE_CALLER")
        # ADC on a federated Cloud environment can mint an audience-bound ID token.
        bearer = access_token(self.opener)
        url = (
            "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
            + self.account
            + ":generateIdToken"
        )
        req = urllib.request.Request(
            url,
            data=json.dumps(dict(audience=self.url, includeEmail=True)).encode(),
            headers={
                "Authorization": "Bearer " + bearer,
                "Content-Type": "application/json",
            },
        )
        with self.opener.open(req, timeout=20) as r:
            self.credential = json.load(r)["token"]
        self.exp = time.time() + 2700
        return self.credential

    def rpc(self, payload):
        for n in range(2):
            req = urllib.request.Request(
                self.url,
                data=json.dumps(payload).encode(),
                headers={
                    "Authorization": "Bearer " + self.token(),
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
            )
            try:
                with self.opener.open(req, timeout=155) as r:
                    return None if r.status == 202 else json.load(r)
            except urllib.error.HTTPError as e:
                if e.code != 401 or n or os.getenv("GCOMPUTE_TOKEN"):
                    raise
                self.exp = 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tool", nargs="?", default="tools/list")
    ap.add_argument("arguments", nargs="?", default="{}")
    ap.add_argument("--stdio", action="store_true")
    opts = ap.parse_args()
    c = Client(os.environ["GCOMPUTE_URL"], os.getenv("GCOMPUTE_CALLER"))
    if opts.stdio:
        for line in sys.stdin:
            msg = json.loads(line)
            try:
                out = c.rpc(msg)
            except Exception:
                out = dict(
                    jsonrpc="2.0",
                    id=msg.get("id"),
                    error=dict(
                        code=-32001, message="HTTPS transport or authorization failed"
                    ),
                )
            if out is not None:
                print(json.dumps(out), flush=True)
        return

    def call(i, method, params):
        data = c.rpc(dict(jsonrpc="2.0", id=i, method=method, params=params))
        if data.get("error"):
            raise ValueError(data["error"]["message"])
        return data["result"]

    call(
        1,
        "initialize",
        dict(
            protocolVersion="2025-06-18",
            capabilities={},
            clientInfo=dict(name="gcompute-cli", version="1"),
        ),
    )
    c.rpc(dict(jsonrpc="2.0", method="notifications/initialized"))
    if opts.tool == "tools/list":
        out = [t["name"] for t in call(2, "tools/list", {})["tools"]]
    else:
        args = (
            json.load(sys.stdin)
            if opts.arguments == "-"
            else json.loads(opts.arguments)
        )
        r = call(2, "tools/call", dict(name=opts.tool, arguments=args))
        if r.get("isError"):
            raise ValueError(r["content"][0]["text"])
        out = r.get("structuredContent") or json.loads(r["content"][0]["text"])
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as e:
        raise SystemExit(f"HTTP {e.code} from {urllib.parse.urlsplit(e.url).hostname}")
    except urllib.error.URLError:
        raise SystemExit(
            "HTTPS connection failed. Check the cloud domain allowlist and proxy."
        )
    except subprocess.CalledProcessError:
        raise SystemExit("Cloud identity unavailable")
    except (ValueError, KeyError) as e:
        raise SystemExit(str(e)[:160])
