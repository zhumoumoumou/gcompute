"""Stateless JSON Streamable HTTP. Uses the same typed tools as the SSH bridge."""

import asyncio, json, re
from fastapi import Request, HTTPException
from fastapi.responses import JSONResponse, Response, RedirectResponse
from urllib.parse import urlencode, parse_qs, urlsplit
import bridge, access
from engine import now, tx, check, ident
from access import sha, secret, enabled
from base64 import urlsafe_b64encode
import hashlib, secrets

EXEC = {
    "jobs.submit",
    "jobs.get",
    "jobs.explain",
    "jobs.cancel",
    "jobs.priority",
    "jobs.resume",
    "artifacts.verify",
    "usage.summary",
    "usage.profiles",
}
versions = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]


def allowed(c):
    return bridge.READ | (EXEC if c["role"] == "execute" else set())


def invoke(c, name, args):
    check(name in allowed(c), "tool not permitted")
    token = access.caller.set(c)
    try:
        return bridge.REGISTRY[name](**args)
    finally:
        access.caller.reset(token)


def endpoint(req):
    origin = req.app.state.origin
    if not origin or req.headers.get("host") != urlsplit(origin).netloc:
        raise HTTPException(404)
    return origin


def rpc_error(i, code, why):
    return JSONResponse(dict(jsonrpc="2.0", id=i, error=dict(code=code, message=why)))


def challenge(origin):
    return JSONResponse(
        dict(error="invalid_token"),
        401,
        headers={
            "WWW-Authenticate": 'Bearer resource_metadata="'
            + origin
            + '/.well-known/oauth-protected-resource/mcp"'
        },
    )


async def remote(req: Request):
    origin = endpoint(req)
    auth = req.headers.get("authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else ""
    if not token:
        return challenge(origin)
    if req.method == "POST":
        try:
            body = await req.json()
        except Exception:
            return rpc_error(None, -32700, "invalid JSON")
    else:
        body = {}
    if not isinstance(body, dict):
        return rpc_error(None, -32600, "expected an object")
    i = body.get("id")
    method = body.get("method")
    params = body.get("params", {})
    if not isinstance(params, dict):
        return rpc_error(i, -32602, "bad parameters")
    name = params.get("name", "")
    label = (
        name
        if method == "tools/call" and isinstance(name, str) and name in bridge.REGISTRY
        else method
        if method in ("tools/list", "ping", "initialize", "notifications/initialized")
        else "other"
    )
    agent = req.headers.get("user-agent", "").removeprefix("gcompute-device/")
    if agent in {"codex", "antigravity", "kimi"}:
        label = agent + " · " + label
    c = await asyncio.to_thread(access.authenticate, token, origin, label)
    if not c:
        return challenge(origin)
    if req.method != "POST":
        return Response(status_code=405, headers={"Allow": "POST"})
    if body.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return rpc_error(i, -32600, "invalid request")
    if "id" not in body:
        return Response(status_code=202)
    if method == "initialize":
        v = params.get("protocolVersion")
        result = dict(
            protocolVersion=v if v in versions else versions[0],
            serverInfo=dict(name="gcompute", version="2.0"),
            capabilities=dict(tools={}),
            instructions="Inspect costs, metrics and credits before deciding on a machine. Explicit budgets are required. Do not send credentials.",
        )
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = dict(
            tools=[
                t.model_dump(mode="json", by_alias=True, exclude_none=True)
                for t in await bridge.m.list_tools()
                if t.name in allowed(c)
            ]
        )
    elif method == "tools/call":
        args = params.get("arguments", {})
        if not isinstance(name, str) or name not in allowed(c):
            return rpc_error(i, -32601, "tool not permitted")
        if not isinstance(args, dict):
            return rpc_error(i, -32602, "bad arguments")
        try:
            obj = await asyncio.to_thread(invoke, c, name, args)
            result = dict(
                content=[dict(type="text", text=json.dumps(obj, ensure_ascii=False))],
                isError=False,
            )
            if isinstance(obj, dict):
                result["structuredContent"] = obj
        except Exception as e:
            msg = (
                str(e)
                if type(e) == ValueError and len(str(e)) < 110
                else "request rejected or provider unavailable"
            )
            result = dict(content=[dict(type="text", text=msg)], isError=True)
    else:
        return rpc_error(i, -32601, "method not found")
    return JSONResponse(dict(jsonrpc="2.0", id=i, result=result))


def invalid(error="invalid_request"):
    return JSONResponse(dict(error=error), 400)


def loopback(uri):
    return (
        isinstance(uri, str)
        and len(uri) <= 400
        and bool(
            re.fullmatch(
                r"http://(?:localhost|127\.0\.0\.1|\[::1\]):[1-9][0-9]{0,4}/[a-zA-Z0-9_./~-]*",
                uri,
            )
        )
        and int(uri.split(":")[-1].split("/")[0]) <= 65535
    )


def bounded(s, key):
    items = s.setdefault(key, {})
    for i in list(items):
        if items[i]["expires"] <= now():
            del items[i]
    if len(items) >= 500 and key != "codes":
        oldest = min(items, key=lambda k: items[k]["expires"])
        del items[oldest]
    check(len(items) < 500, "too many outstanding requests")
    return items


def consent(a):
    with tx() as s:
        key = a["request"]
        req = s.get("consents", {}).get(key)
        check(req and req["expires"] > now(), "authorization expired")
        app = s["registrations"][req["client_id"]]
        check(app["expires"] > now(), "client expired")
        if not a.get("approve"):
            return dict(
                label=app["label"], redirect=req["redirect_uri"], scope=req["scope"]
            )
        check(a["approve"] is True, "invalid confirmation")
        s["consents"].pop(key)
        code = secret()
        bounded(s, "codes")[sha(code)] = dict(
            req,
            label=app["label"],
            expires=now() + 90,
            paid=a.get("paid") is True and req["scope"] == "execute",
        )
        return dict(
            redirect=req["redirect_uri"]
            + "?"
            + urlencode(dict(code=code, state=req["state"], iss=s["origin"]))
        )


def exchange(s, a, origin):
    if a.get("resource", origin + "/mcp") != origin + "/mcp":
        return invalid("invalid_target")
    app = a.get("client_id", "")
    if a.get("grant_type") == "authorization_code":
        code = sha(a.get("code", ""))
        r = s.get("codes", {}).get(code)
        verifier = a.get("code_verifier", "")
        h = (
            urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        if (
            not r
            or r["expires"] <= now()
            or r["client_id"] != app
            or a.get("redirect_uri") != r["redirect_uri"]
            or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier)
            or not secrets.compare_digest(r["code_challenge"], h)
        ):
            return invalid("invalid_grant")
        del s["codes"][code]
        c = access.new_client(
            s, r["label"], r["scope"], r["paid"], type="oauth", app=app
        )
    elif a.get("grant_type") == "refresh_token":
        h = sha(a.get("refresh_token", ""))
        c = next(
            (
                x
                for x in s.get("clients", {}).values()
                if enabled(x) and x.get("app") == app and x.get("refresh") == h
            ),
            None,
        )
        if not c:
            return invalid("invalid_grant")
    else:
        return invalid("unsupported_grant_type")
    at = secret()
    rt = secret()
    c.update(
        access=sha(at), refresh=sha(rt), until=now() + 1800, expires=now() + 90 * 86400
    )
    return dict(
        access_token=at,
        refresh_token=rt,
        token_type="Bearer",
        expires_in=1800,
        scope=c["role"],
    )


def start_device(label):
    check(
        isinstance(label, str) and 0 < len(label.strip()) <= 64 and label.isprintable(),
        "invalid device name",
    )
    with tx() as s:
        pending = bounded(s, "pairings")
        code = secret()
        while True:
            user = "".join(
                secrets.choice("BCDFGHJKLMNPQRSTVWXZ23456789") for _ in range(8)
            )
            if not any(x["user"] == user for x in pending.values()):
                break
        pending[sha(code)] = dict(label=label, user=user, expires=now() + 600)
        return dict(
            user_code=user[:4] + "-" + user[4:],
            device_code=code,
            expires_in=600,
            interval=5,
        )


def decide_device(a):
    code = a["code"].upper().replace("-", "").strip()
    with tx() as s:
        p = next(
            (
                p
                for p in s.get("pairings", {}).values()
                if p["user"] == code and p["expires"] > now() and "decision" not in p
            ),
            None,
        )
        check(p, "invalid or expired pairing code")
        if "decision" not in a:
            return dict(label=p["label"], expires=p["expires"], budget=s.get("budget"))
        check(
            a["decision"] in ("read", "execute", "deny") and a["label"] == p["label"],
            "invalid approval",
        )
        p.update(
            decision=a["decision"],
            paid=a["decision"] == "execute" and a.get("paid") is True,
        )
        return dict(ok=True)


def poll_device(key):
    with tx() as s:
        pending = s.get("pairings", {})
        item = pending.get(sha(key))
        if not item or item["expires"] <= now():
            return dict(error="expired_token")
        if not item.get("decision"):
            return dict(error="authorization_pending")
        del pending[sha(key)]
        if item["decision"] == "deny":
            return dict(error="access_denied")
        c = access.new_client(
            s, item["label"], item["decision"], item["paid"], type="device"
        )
        return {**access.issue(c), "role": c["role"], "paid": c["paid"]}


def attach(app):
    @app.post("/device/start")
    def begin(req: Request, payload: dict):
        endpoint(req)
        try:
            return start_device(payload.get("label"))
        except ValueError:
            return invalid()

    @app.post("/device/poll")
    def poll(req: Request, payload: dict):
        endpoint(req)
        code = payload.get("device_code")
        if not isinstance(code, str) or len(code) != 48:
            return invalid()
        return poll_device(code)

    @app.post("/device/revoke")
    def logout(req: Request):
        origin = endpoint(req)
        auth = req.headers.get("authorization", "")
        c = (
            access.authenticate(auth.removeprefix("Bearer "), origin, "device.logout")
            if auth.startswith("Bearer gc_")
            else None
        )
        if not c or c["type"] != "device":
            raise HTTPException(401)
        return access.manage("revoke", dict(id=c["id"]))

    app.add_api_route("/mcp", remote, methods=["GET", "POST", "DELETE"])

    @app.get("/.well-known/oauth-protected-resource/mcp")
    @app.get("/.well-known/oauth-protected-resource")
    def metadata(req: Request):
        o = endpoint(req)
        return dict(
            resource=o + "/mcp",
            authorization_servers=[o],
            scopes_supported=["read", "execute"],
            bearer_methods_supported=["header"],
        )

    @app.get("/.well-known/oauth-authorization-server")
    def oauth(req: Request):
        o = endpoint(req)
        return dict(
            issuer=o,
            authorization_endpoint=o + "/authorize",
            token_endpoint=o + "/token",
            registration_endpoint=o + "/register",
            response_types_supported=["code"],
            token_endpoint_auth_methods_supported=["none"],
            grant_types_supported=["authorization_code", "refresh_token"],
            code_challenge_methods_supported=["S256"],
            scopes_supported=["read", "execute"],
        )

    @app.post("/register")
    def register(req: Request, a: dict):
        endpoint(req)
        uris = a.get("redirect_uris")
        if (
            not isinstance(uris, list)
            or not 1 <= len(uris) <= 8
            or not all(map(loopback, uris))
            or a.get("token_endpoint_auth_method", "none") != "none"
        ):
            return invalid("invalid_redirect_uri")
        cid = ident()
        with tx() as s:
            bounded(s, "registrations")[cid] = dict(
                label=str(a.get("client_name") or "MCP")[:60],
                uris=uris,
                expires=now() + 365 * 86400,
            )
        return JSONResponse(
            dict(
                client_id=cid,
                redirect_uris=uris,
                token_endpoint_auth_method="none",
                grant_types=["authorization_code", "refresh_token"],
                response_types=["code"],
            ),
            201,
        )

    @app.get("/authorize")
    def authorize(req: Request):
        o = endpoint(req)
        q = req.query_params
        with tx() as s:
            client = s.get("registrations", {}).get(q.get("client_id"))
            if (
                not client
                or client["expires"] <= now()
                or q.get("redirect_uri") not in client["uris"]
                or q.get("code_challenge_method") != "S256"
                or not re.fullmatch("[a-zA-Z0-9_-]{43}", q.get("code_challenge", ""))
                or q.get("response_type") != "code"
                or q.get("resource", o + "/mcp") != o + "/mcp"
                or not 1 <= len(q.get("state", "")) <= 1024
            ):
                return invalid()
            scope = q.get("scope", "read").split()
            if not set(scope) <= {"read", "execute", "offline_access"}:
                return invalid("invalid_scope")
            key = secret()
            bounded(s, "consents")[key] = dict(
                client_id=q["client_id"],
                state=q["state"],
                redirect_uri=q["redirect_uri"],
                code_challenge=q["code_challenge"],
                scope="execute" if "execute" in scope else "read",
                expires=now() + 600,
            )
        return RedirectResponse("/#oauth=" + key)

    @app.post("/token")
    async def token(req: Request):
        o = endpoint(req)
        if not req.headers.get("content-type", "").startswith(
            "application/x-www-form-urlencoded"
        ):
            return invalid()
        a = {
            k: v[0]
            for k, v in parse_qs((await req.body()).decode(), max_num_fields=24).items()
            if len(v) == 1
        }

        def process():
            with tx() as s:
                return exchange(s, a, o)

        return await asyncio.to_thread(process)
