import os, secrets, json, logging, hashlib
from importlib.resources import files
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.responses import FileResponse
import uvicorn
from google_auth_oauthlib.flow import InstalledAppFlow
from engine import init, tx, ROOT, now, event, check
import providers as api
from control import action
import scheduler

ORIGIN = "http://127.0.0.1:18792"
SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/colaboratory",
    "https://www.googleapis.com/auth/drive.file",
]
tickets = {}
flows = {}


@asynccontextmanager
async def lifespan(app):
    init()
    import feeds

    feeds.init()
    with tx(True) as s:
        app.state.origin = s.get("origin", "")
        app.state.google_client = s.get("web_client", "")
    scheduler.launch(feeds.periodic)
    scheduler.launch(feeds.collect)
    (ROOT / "index.html").read_text()
    os.makedirs("/tmp/gcompute", mode=0o700, exist_ok=True)
    key = secrets.token_urlsafe(36)
    with open("/tmp/gcompute/internal", "w") as f:
        f.write(key)
    app.state.key = key
    scheduler.launch(scheduler.loop)
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


import remote

remote.attach(app)


@app.middleware("http")
async def guard(req: Request, next):
    host = req.headers.get("host", "")
    public = bool(app.state.origin) and "https://" + host == app.state.origin
    req.state.public = public
    expected = app.state.origin if public else ORIGIN
    if (
        (not public and host not in ("127.0.0.1:18792", "127.0.0.1:8080"))
        or req.headers.get("origin", expected) != expected
        or (public and req.url.path in ("/ticket", "/google", "/callback"))
    ):
        return JSONResponse({"error": "origin"}, 403)
    try:
        res = await next(req)
    except Exception as e:
        logging.warning("request failed: %s", type(e).__name__)
        return JSONResponse(
            {"error": "request failed, check credentials and provider status"}, 502
        )
    res.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; script-src 'self' https://accounts.google.com/gsi/client; connect-src 'self' https://accounts.google.com; frame-src https://accounts.google.com; style-src 'self' 'unsafe-inline' https://accounts.google.com; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
        }
    )
    return res


def local(req):
    return (
        not req.state.public
        and req.client.host == "127.0.0.1"
        and secrets.compare_digest(req.headers.get("x-internal", ""), app.state.key)
    )


def browser(req):
    token = req.cookies.get("__Host-gc" if req.state.public else "gc", "")
    if not token:
        return False
    with tx(True) as s:
        return (
            s.get("web_sessions", {}).get(hashlib.sha256(token.encode()).hexdigest(), 0)
            > now()
        )


@app.get("/")
def page():
    return HTMLResponse((ROOT / "index.html").read_text())


@app.get("/ui.js")
def javascript():
    return FileResponse(ROOT / "ui.js", media_type="text/javascript")


@app.get("/ui.css")
def stylesheet():
    return FileResponse(ROOT / "ui.css", media_type="text/css")


@app.get("/identity")
def login_config(req: Request):
    remote.endpoint(req)
    nonce = secrets.token_urlsafe(32)
    r = JSONResponse(dict(client=app.state.google_client, nonce=nonce))
    r.set_cookie(
        "__Host-nonce",
        nonce,
        max_age=300,
        secure=True,
        httponly=True,
        samesite="strict",
    )
    return r


@app.get("/cloud_client.py")
def remote_client(req: Request):
    remote.endpoint(req)
    return FileResponse(
        ROOT / "cloud_client.py", media_type="text/plain", filename="cloud_client.py"
    )


@app.get("/health")
def health():
    with tx(True):
        return {"ok": True, "revision": os.getenv("REVISION", "local")}


@app.post("/ticket")
def ticket(req: Request):
    if not local(req):
        raise HTTPException(403)
    for table in [tickets]:
        for k in list(table):
            if table.get(k, 0) < now():
                table.pop(k, None)
    value = secrets.token_urlsafe(32)
    tickets[value] = now() + 60
    return {"ticket": value}


@app.post("/login")
def login(req: Request, payload: dict):
    import access

    ticket = payload.get("ticket", "")
    if req.state.public:
        if req.headers.get("x-gc") != "1":
            raise HTTPException(403)
        if payload.get("credential"):
            try:
                claims = access.google_id(
                    payload["credential"], app.state.google_client
                )
                with tx(True) as s:
                    check(
                        s.get("owner_sub")
                        and claims["sub"] == s["owner_sub"]
                        and claims.get("nonce")
                        and secrets.compare_digest(
                            claims["nonce"], req.cookies.get("__Host-nonce", "")
                        ),
                        "owner only",
                    )
            except Exception:
                raise HTTPException(403)
        else:
            with tx() as s:
                if (
                    not ticket
                    or s.setdefault("entry", {}).pop(access.sha(ticket), 0) < now()
                ):
                    raise HTTPException(403)
    elif tickets.pop(ticket, 0) < now():
        raise HTTPException(403)
    key = secrets.token_urlsafe(32)
    with tx() as s:
        table = s.setdefault("web_sessions", {})
        for k, v in list(table.items()):
            if v <= now():
                table.pop(k)
        table[hashlib.sha256(key.encode()).hexdigest()] = now() + 28800
    res = JSONResponse({"ok": True})
    res.set_cookie(
        "__Host-gc" if req.state.public else "gc",
        key,
        secure=req.state.public,
        httponly=True,
        samesite="lax",
        max_age=28800,
    )
    if req.state.public:
        res.delete_cookie("__Host-nonce", secure=True)
    return res


@app.post("/logout")
def logout(req: Request):
    if req.headers.get("x-gc") != "1":
        raise HTTPException(403)
    token = req.cookies.get("__Host-gc" if req.state.public else "gc", "")
    flows.pop(token, None)
    with tx() as s:
        s.setdefault("web_sessions", {}).pop(
            hashlib.sha256(token.encode()).hexdigest(), None
        )
    return {"ok": True}


@app.post("/google")
def google(req: Request):
    if not browser(req) or req.headers.get("x-gc") != "1":
        raise HTTPException(403)
    with tx(True) as s:
        check(
            not any(
                r["provider"] == "colab" and r["state"] != "released"
                for r in s["resources"].values()
            ),
            "busy",
        )
    config = json.loads(files("colab_cli").joinpath("oauth_config.json").read_text())
    flow = InstalledAppFlow.from_client_config(
        config, SCOPES, autogenerate_code_verifier=True
    )
    flow.redirect_uri = ORIGIN + "/callback"
    url, state = flow.authorization_url(access_type="offline", prompt="consent")
    flows[req.cookies["gc"]] = (now() + 600, state, flow)
    return {"url": url}


@app.get("/callback")
def callback(req: Request, state: str = "", code: str = ""):
    if not browser(req):
        raise HTTPException(403)
    item = flows.pop(req.cookies["gc"], None)
    if (
        not item
        or item[0] < now()
        or not secrets.compare_digest(item[1], state)
        or not code
    ):
        return RedirectResponse("/#denied")
    flow = item[2]
    flow.fetch_token(code=code)
    cred = flow.credentials
    check(cred.refresh_token and cred.has_scopes(SCOPES), "grant incomplete")
    with tx() as s:
        check(
            not any(
                r["provider"] == "colab" and r["state"] != "released"
                for r in s["resources"].values()
            ),
            "busy",
        )
        s["vault"]["colab"] = api.seal(json.loads(cred.to_json()))
        s.pop("uploads", None)
        s["credits"].pop("cu", None)
        s["inventory"] = [x for x in s["inventory"] if x["provider"] != "colab"]
        event(s, "admin", "Google linked")
    scheduler.launch(api.refresh)
    return RedirectResponse("/#connected")


@app.post("/api/{op}")
def call(req: Request, op: str, payload: dict):
    ssh = local(req)
    user = browser(req) and req.headers.get("x-gc") == "1"
    if not (ssh or user):
        raise HTTPException(403)
    try:
        if op == "pair_device" and user:
            return remote.decide_device(payload)
        if op == "consent" and user:
            return remote.consent(payload)
        if req.state.public and op == "cloud_login":
            raise HTTPException(403)
        return action(op, payload, admin=user or (ssh and op == "cloud_login"))
    except (ValueError, KeyError, TypeError) as e:
        msg = (
            str(e)
            if type(e) is ValueError and len(str(e)) < 100
            else "invalid arguments"
        )
        return JSONResponse({"error": msg}, 400)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080, access_log=False)
