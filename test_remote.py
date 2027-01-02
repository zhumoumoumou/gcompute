import unittest, contextlib, hashlib, base64
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
import remote, access, engine, limits


class Remote(unittest.TestCase):
    def setUp(self):
        self.s = engine.initial()
        self.s.update(origin="https://test.example", executor={"project": "example"})

        def tx(*args, **kwargs):
            return contextlib.nullcontext(self.s)

        for name in ("access.tx", "remote.tx", "control.tx"):
            p = patch(name, tx)
            p.start()
            self.addCleanup(p.stop)
        app = FastAPI()
        app.state.origin = self.s["origin"]
        remote.attach(app)
        self.http = TestClient(app, base_url=self.s["origin"])

    def request(self, key, name=None, args=None):
        return self.http.post(
            "/mcp",
            headers={"Authorization": "Bearer " + key},
            json=dict(
                jsonrpc="2.0",
                id=3,
                method="tools/call" if name else "tools/list",
                params=dict(name=name, arguments=args or {}),
            ),
        )

    def issue(self, role):
        return access.manage("issue", dict(role=role, label="demo"))

    def test_auth(self):
        read = self.issue("read")
        key = read["token"]
        self.assertEqual(self.request("unknown").status_code, 401)
        self.assertNotIn(
            "jobs.submit",
            [x["name"] for x in self.request(key).json()["result"]["tools"]],
        )
        self.assertIn("error", self.request(key, "jobs.submit").json())
        self.assertNotIn(key, str(access.manage("access", {})))
        key2 = access.manage("rotate", read)["token"]
        self.assertEqual(self.request(key).status_code, 401)
        self.assertEqual(self.request(key2).status_code, 200)
        access.manage("revoke", read)
        self.assertEqual(self.request(key2).status_code, 401)

    def test_ownership(self):
        a = self.issue("execute")
        b = self.issue("execute")
        key = a["token"]
        j = self.request(
            key, "jobs.submit", dict(spec=dict(batch="a", key="t"))
        ).json()["result"]["structuredContent"]
        self.assertTrue(
            self.request(b["token"], "jobs.cancel", dict(id=j["id"])).json()["result"][
                "isError"
            ]
        )
        self.assertTrue(
            self.request(
                key, "jobs.submit", dict(spec=dict(batch="b", key="p", provider="run"))
            ).json()["result"]["isError"]
        )
        access.manage("revoke", a)
        self.assertEqual(self.s["jobs"][j["id"]]["state"], "cancelled")

    def test_oauth(self):
        self.assertEqual(
            self.http.post(
                "/register", json=dict(redirect_uris=["https://other.example/"])
            ).status_code,
            400,
        )
        uri = "http://localhost:2424/callback"
        client = self.http.post("/register", json=dict(redirect_uris=[uri])).json()[
            "client_id"
        ]
        v = "a" * 60
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest())
            .decode()
            .rstrip("=")
        )
        opts = dict(
            client_id=client,
            redirect_uri=uri,
            response_type="code",
            code_challenge_method="S256",
            code_challenge=challenge,
            state="abc",
            scope="execute",
        )
        self.assertEqual(
            self.http.get(
                "/authorize", params=dict(opts, resource="https://other.example")
            ).status_code,
            400,
        )
        r = self.http.get("/authorize", params=opts, follow_redirects=False)
        key = r.headers["location"].split("=")[1]
        from urllib.parse import parse_qs, urlsplit

        code = parse_qs(
            urlsplit(remote.consent(dict(request=key, approve=True))["redirect"]).query
        )["code"][0]
        grant = dict(
            grant_type="authorization_code",
            client_id=client,
            code=code,
            redirect_uri=uri,
            code_verifier=v,
        )
        post = lambda a: self.http.post("/token", data=a)
        self.assertEqual(post(dict(grant, code_verifier="b" * 60)).status_code, 400)
        tokens = post(grant).json()
        self.assertEqual(post(grant).status_code, 400)
        self.assertEqual(self.request(tokens["access_token"]).status_code, 200)
        refresh = dict(
            client_id=client,
            grant_type="refresh_token",
            refresh_token=tokens["refresh_token"],
        )
        self.assertEqual(post(refresh).status_code, 200)
        self.assertEqual(post(refresh).status_code, 400)
        self.assertEqual(self.request(tokens["access_token"]).status_code, 401)

    def test_persistent(self):
        s = self.s
        s["policy"].update(allow_create=True, cloud_enabled=True)
        s["pools"]["a"] = dict(
            provider="run",
            hourly=0.5,
            overhead=0.01,
            vram=0,
            device="CPU",
            bucket="bucket",
        )
        s["budget"] = limits.limits(dict(job=2, day=3, month=10, concurrent=2))
        v = dict(
            key="one",
            batch="x",
            provider="run",
            pool="a",
            max_usd=2,
            max_minutes=120,
            mode="reuse_or_create",
        )
        j = engine.submit(s, v)
        self.assertTrue(engine.plan(s, j)["ready"])
        self.assertTrue(engine.reserve(s))
        k = engine.submit(s, dict(v, key="two"))
        self.assertEqual(engine.plan(s, k)["reason"], "reservation limit")
        self.assertEqual(limits.stats(s)["day"], 2)
        limits.halt(s)
        self.assertEqual(k["state"], "cancelled")
        self.assertEqual(j["state"], "cancel_pending")
        self.assertTrue(s["resources"][j["resource"]]["emergency"])
        self.assertTrue(s["halt_paid"])

    def test_no_identity_or_wrong_scope(self):
        self.assertEqual(self.http.post("/mcp").status_code, 401)
        self.assertEqual(
            self.http.get("/.well-known/oauth-protected-resource/mcp").json()[
                "resource"
            ],
            "https://test.example/mcp",
        )
        c = access.new_client(self.s, "Federated", "read", sub="approved", type="oidc")
        with patch("access.google_id", return_value={"sub": "unrelated"}):
            self.assertEqual(self.request("a.b.c").status_code, 401)
        with patch("access.google_id", return_value={"sub": "approved"}) as verify:
            self.assertEqual(self.request("a.b.c").status_code, 200)
            verify.assert_called_once_with("a.b.c", "https://test.example/mcp")
            access.manage("revoke", c)
            self.assertEqual(self.request("a.b.c").status_code, 401)

    def test_budget_rollover_and_protection(self):
        s = self.s
        s["budget"] = limits.limits(dict(job=5, day=15, month=100))
        c = access.new_client(
            s,
            "agent",
            "execute",
            True,
            budget=limits.limits(dict(job=1, day=1, month=1)),
        )
        v = dict(id="job", provider="run", owner=c["id"], attempt=0, max_usd=1)
        with patch("limits.now", return_value=1735689600):
            limits.charge(s, v)
            self.assertEqual(limits.blocked(s, v), "reservation limit")
        with patch("limits.now", return_value=1735776000):
            self.assertEqual(limits.stats(s)["day"], 0)
            self.assertEqual(limits.blocked(s, v), "reservation limit")
        with patch("limits.now", return_value=1738368000):
            self.assertIsNone(limits.blocked(s, v))
        s["resources"]["r"] = dict(
            id="r", provider="gce", protected=True, state="ready"
        )
        s["jobs"]["j"] = dict(resource="r", provider="gce", state="running")
        self.assertEqual(limits.halt(s)["retained"], ["r"])
        self.assertEqual(s["jobs"]["j"]["state"], "running")

    def test_cloud_adc(self):
        import cloud_client, json
        from unittest.mock import MagicMock, mock_open

        cfg = dict(
            type="external_account",
            credential_source=dict(
                url="https://proxy/oidc", format=dict(subject_token_field_name="value")
            ),
            token_url="https://proxy/sts",
            service_account_impersonation_url="https://proxy/impersonate",
            audience="example",
            subject_token_type="urn:test",
        )

        def response(obj):
            r = MagicMock()
            r.__enter__.return_value.read.return_value = json.dumps(obj)
            return r

        with (
            patch.dict(
                "os.environ",
                {"GOOGLE_APPLICATION_CREDENTIALS": "config.json", "GCOMPUTE_TOKEN": ""},
            ),
            patch("builtins.open", mock_open(read_data=json.dumps(cfg))),
        ):
            c = cloud_client.Client(
                "https://test.example/mcp", "caller@example.iam.gserviceaccount.com"
            )
            with patch.object(
                c.opener,
                "open",
                side_effect=[
                    response(dict(value="subject")),
                    response(dict(access_token="federated")),
                    response(dict(accessToken="access")),
                    response(dict(token="identity")),
                ],
            ) as op:
                self.assertEqual(c.token(), "identity")
                self.assertEqual(c.token(), "identity")
                self.assertEqual(op.call_count, 4)
                with patch.dict(
                    "os.environ", {"GCOMPUTE_TOKEN": "network-placeholder"}
                ):
                    self.assertEqual(c.token(), "network-placeholder")

    def test_device_pairing(self):
        start = self.http.post("/device/start", json=dict(label="workstation")).json()
        poll = lambda key: self.http.post(
            "/device/poll", json=dict(device_code=key)
        ).json()
        key = start["device_code"]
        self.assertEqual(poll(key)["error"], "authorization_pending")
        self.assertNotIn(key, str(self.s))
        self.assertEqual(poll("z" * 48)["error"], "expired_token")
        decision = dict(
            code=start["user_code"], label="workstation", decision="execute", paid=True
        )
        with self.assertRaises(ValueError):
            remote.decide_device(dict(decision, label="changed"))
        remote.decide_device(decision)
        with self.assertRaises(ValueError):
            remote.decide_device(decision)
        c = poll(key)
        self.assertTrue(c["paid"])
        self.assertNotIn(c["token"], str(self.s))
        self.assertEqual(poll(key)["error"], "expired_token")
        self.assertEqual(self.request(c["token"]).status_code, 200)
        self.assertEqual(
            self.http.post(
                "/device/revoke", headers={"Authorization": "Bearer " + c["token"]}
            ).status_code,
            200,
        )
        self.assertEqual(self.request(c["token"]).status_code, 401)

    def test_denial_and_timeout(self):
        for timeout in (True, False):
            r = remote.start_device("example")
            if timeout:
                with patch("remote.now", return_value=engine.now() + 601):
                    self.assertEqual(
                        remote.poll_device(r["device_code"])["error"], "expired_token"
                    )
            else:
                remote.decide_device(
                    dict(code=r["user_code"], label="example", decision="deny")
                )
                self.assertEqual(
                    remote.poll_device(r["device_code"])["error"], "access_denied"
                )
        self.assertFalse(self.s.get("clients"))
