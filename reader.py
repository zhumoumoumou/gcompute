"""Separate reader and executor credentials, with independent token caches."""

import secrets, threading
from google.auth import crypt, jwt
import requests
from engine import tx, now, check
from providers import unseal

_mutex = threading.Lock()
_tokens = {}


def identity(execution=False, force=False):
    with _mutex:
        with tx(True) as s:
            cfg = s.get("executor" if execution else "reader")
            if not cfg:
                check(
                    s.get("cloud_project") or execution, "No reader or temporary grant"
                )
                check(s.get("gcp_until", 0) > now(), "No reader or temporary grant")
                return {"project": s.get("cloud_project")}, unseal(s["vault"]["gcp"])
            key = s["vault"]["executor_identity" if execution else "meter_identity"]
        _token = _tokens.get(execution)
        if not force and _token and _token[0] == cfg["audience"] and now() < _token[1]:
            return cfg, _token[2]
        signer = crypt.RSASigner.from_string(
            unseal(key).encode(), key_id="gc-exec-1" if execution else "gc-reader-1"
        )
        payload = dict(
            iss=cfg["issuer"],
            sub="gcompute-executor" if execution else "usage-reader",
            aud=cfg["audience"],
            iat=now(),
            exp=now() + 300,
            jti=secrets.token_hex(16),
        )
        assertion = jwt.encode(signer, payload).decode()
        r = requests.post(
            "https://sts.googleapis.com/v1/token",
            json={
                "audience": cfg["audience"],
                "grantType": "urn:ietf:params:oauth:grant-type:token-exchange",
                "requestedTokenType": "urn:ietf:params:oauth:token-type:access_token",
                "scope": "https://www.googleapis.com/auth/cloud-platform",
                "subjectTokenType": "urn:ietf:params:oauth:token-type:jwt",
                "subjectToken": assertion,
            },
            timeout=20,
            allow_redirects=False,
        )
        r.raise_for_status()
        data = r.json()
        if cfg.get("account"):
            r = requests.post(
                "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
                + cfg["account"]
                + ":generateAccessToken",
                headers={"Authorization": "Bearer " + data["access_token"]},
                json={
                    "scope": ["https://www.googleapis.com/auth/cloud-platform"],
                    "lifetime": "1800s",
                },
                timeout=20,
                allow_redirects=False,
            )
            r.raise_for_status()
            data = dict(access_token=r.json()["accessToken"], expires_in=1800)
        _tokens[execution] = (
            cfg["audience"],
            now() + int(data["expires_in"]) - 120,
            data["access_token"],
        )
        return cfg, _tokens[execution][2]


def request(method, url, **kw):
    cfg, token = identity()
    try:
        r = requests.request(
            method,
            url,
            headers={
                "Authorization": "Bearer " + token,
                "x-goog-user-project": cfg["project"],
            },
            timeout=45,
            allow_redirects=False,
            **kw,
        )
        r.raise_for_status()
    except requests.RequestException as e:
        code = getattr(e.response, "status_code", None)
        raise ValueError(
            f"Google API HTTP {code}" if code else "Google API connection failed"
        ) from None
    return r.json()
