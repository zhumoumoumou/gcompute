"""Remote access. No remote token grants dashboard administration."""

import hashlib, secrets, time
from contextvars import ContextVar
from engine import tx, check, now, event, ident
import limits

caller = ContextVar("caller", default=None)


def sha(x):
    return hashlib.sha256(x.encode()).hexdigest()


def secret():
    return secrets.token_urlsafe(36)


def enabled(c):
    return bool(c and not c.get("revoked") and c.get("expires", 2**40) > now())


def new_client(s, label, role, paid=False, **extra):
    check(
        role in ("read", "execute")
        and isinstance(label, str)
        and 1 <= len(label.strip()) <= 64,
        "invalid client",
    )
    check(not paid or role == "execute", "read-only client")
    cid = ident()
    c = dict(id=cid, label=label, role=role, paid=paid, created=now(), **extra)
    s.setdefault("clients", {})[cid] = c
    event(s, cid, "client registered " + role)
    return c


def issue(c):
    key = "gc_" + secret()
    c.update(key_hash=sha(key), rotated=now())
    return dict(id=c["id"], token=key)


def sanitized(s, c):
    return {
        **{
            k: c[k]
            for k in (
                "id",
                "label",
                "role",
                "paid",
                "type",
                "created",
                "expires",
                "last",
                "last_tool",
                "revoked",
                "budget",
                "rotated",
            )
            if k in c
        },
        "reserved": limits.stats(s, c["id"]),
    }


def revoke(s, c):
    c["revoked"] = now()
    for k in ("key_hash", "access", "refresh"):
        c.pop(k, None)
    for j in s["jobs"].values():
        if j.get("owner") == c["id"] and j["state"] == "queued":
            j.update(state="cancelled", ended=now())
    event(s, c["id"], "client revoked")


def manage(op, a):
    with tx(op == "access") as s:
        clients = s.setdefault("clients", {})
        if op == "access":
            return dict(
                origin=s.get("origin"),
                renewable=bool(s.get("executor")),
                clients=[sanitized(s, c) for c in clients.values()],
                budget=s.get("budget"),
                usage=limits.stats(s),
                halted=s.get("halt_paid", False),
                audit=s.get("access_log", [])[-40:][::-1],
            )
        if op == "set_budget":
            s["budget"] = limits.limits(a)
            event(s, "admin", "updated recurring USD limits")
            return s["budget"]
        if op == "halt":
            return limits.halt(s)
        if op == "clear_halt":
            s["halt_paid"] = False
            event(s, "admin", "emergency latch cleared")
            return dict(halted=False)
        if op == "issue":
            c = new_client(
                s, a["label"], a["role"], a.get("paid") is True, type="bearer"
            )
            if a.get("budget"):
                c["budget"] = limits.limits(a["budget"])
            return issue(c)
        if op == "login_ticket":
            t = secret()
            s["entry"] = {sha(t): now() + 90}
            event(s, "admin", "issued single-use console ticket")
            return dict(url=s["origin"] + "/#ticket=" + t)
        c = clients[a["id"]]
        if op == "revoke":
            revoke(s, c)
            return dict(ok=True)
        check(enabled(c), "disabled client")
        if op == "rotate":
            check(c.get("type") == "bearer", "rotate bearer tokens only")
            event(s, c["id"], "token rotated")
            return issue(c)
        if op == "set_client":
            check(a["role"] in ("read", "execute"), "bad role")
            check(
                c.get("type") != "oauth" or a["role"] == c["role"],
                "reconnect OAuth to change scope",
            )
            c.update(
                role=a["role"], paid=a.get("paid") is True and a["role"] == "execute"
            )
            if a.get("budget"):
                c["budget"] = limits.limits(a["budget"])
            else:
                c.pop("budget", None)
            event(s, c["id"], "client limits updated")
            return sanitized(s, c)
        raise ValueError("unsupported action")


def audit(s, c, method):
    c.update(last=now(), last_tool=method)
    log = s.setdefault("access_log", [])
    log.append(dict(at=now(), id=c["id"], tool=method))
    del log[:-500]


class CachedKeys:
    """Cache Google's public certificates briefly. Never follow caller-supplied key URLs."""

    expires = 0
    cached = None

    def __call__(self, url, **kwargs):
        from google.auth.transport.requests import Request

        if not self.cached or self.expires < time.time():
            result = Request()(url, timeout=8)
            if result.status != 200:
                raise ValueError("issuer unavailable")
            self.cached = result
            self.expires = time.time() + 600
        return self.cached


keys = CachedKeys()


def google_id(token, aud):
    from google.oauth2.id_token import verify_oauth2_token

    check(
        aud and isinstance(token, str) and token.count(".") == 2 and len(token) <= 8192,
        "invalid credential",
    )
    return verify_oauth2_token(token, keys, aud)


def authenticate(token, origin, method):
    if not token or len(token) > 8192:
        return None
    claims = None
    if token.count(".") == 2:
        try:
            claims = google_id(token, origin + "/mcp")
        except Exception:
            return None
    h = sha(token)
    with tx(True) as snapshot:
        if not any(
            enabled(x)
            and (
                (claims and x.get("sub") and x["sub"] == claims.get("sub"))
                or h in (x.get("key_hash"), x.get("access"))
            )
            for x in snapshot.get("clients", {}).values()
        ):
            return None
    with tx() as s:
        for c in s.get("clients", {}).values():
            if not enabled(c):
                continue
            kind = c.get("type")
            ok = (
                (
                    kind == "oidc"
                    and claims
                    and c.get("sub") == claims.get("sub")
                    and c.get("sub")
                )
                or (
                    kind in ("bearer", "device")
                    and secrets.compare_digest(c.get("key_hash", ""), h)
                )
                or (
                    kind == "oauth"
                    and secrets.compare_digest(c.get("access", ""), h)
                    and c.get("until", 0) > now()
                )
            )
            if ok:
                audit(s, c, method)
                return c
    return None
