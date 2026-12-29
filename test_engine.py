import unittest
from engine import *
from worker import execute


class Case(unittest.TestCase):
    def test_colab_payload_scoping(self):
        from providers import colab_code

        j = submit(self.s, dict(self.a, provider="colab", template="resident"))
        compile(colab_code(j), "colab", "exec")
        other = submit(self.s, dict(self.a, key="plain", provider="colab"))
        compile(colab_code(other), "colab", "exec")

    def test_readonly_preflight(self):
        from unittest.mock import patch
        from providers import preflight

        cfg = dict(provider="run", project="example", zone="region", name="worker")
        with patch("providers.gcp") as get, patch("providers.storage") as storage:
            get.return_value = {
                "terminalCondition": {"state": "CONDITION_SUCCEEDED"},
                "template": {"template": {"containers": [{}]}},
            }
            storage.return_value.test_iam_permissions.return_value = [
                "storage.objects.get",
                "storage.objects.list",
            ]
            self.assertEqual(
                preflight(cfg)["missing_permissions"], ["storage.objects.create"]
            )
            self.assertEqual(get.call_args.args[0], "GET")

    def test_checkpoint(self):
        from checkpoints import Checkpoints
        from unittest.mock import Mock
        from google.api_core.exceptions import PreconditionFailed

        bucket = Mock()
        store = Checkpoints(bucket, "a" * 32, "b" * 64)
        bucket.list_blobs.return_value = []
        self.assertIsNone(store.restore())
        store.save(2, {"sum": 3})
        blob = bucket.blob.return_value
        blob.name = bucket.blob.call_args.args[0]
        blob.generation = 5
        saved = blob.upload_from_string.call_args.args[0]
        blob.size = len(saved)
        bucket.list_blobs.return_value = [blob]
        blob.download_as_bytes.return_value = saved
        self.assertEqual(store.restore()["progress"]["sum"], 3)
        blob.upload_from_string.side_effect = PreconditionFailed("exists")
        store.save(2, {"sum": 3})
        self.assertRaises(ValueError, store.save, 2, {"sum": 4})
        blob.download_as_bytes.return_value = saved.replace(b'"sum":3', b'"sum":4')
        self.assertRaises(ValueError, store.restore)

    def test_archive_lease(self):
        from artifacts import declared

        j = dict(
            provider="run",
            state="succeeded",
            lease="a",
            result=dict(
                result=dict(
                    artifacts=[
                        dict(
                            name="out.bin",
                            size=4,
                            object="gcompute/results/b/out.bin",
                            generation=1,
                            sha256="a" * 64,
                        )
                    ]
                )
            ),
        )
        self.assertRaises(ValueError, declared, j)
        j["lease"] = "b"
        self.assertEqual(len(declared(j)), 1)

    def test_resumable(self):
        from artifacts import transfer
        import io
        from unittest.mock import Mock, patch

        session = Mock()
        final = Mock(status_code=200)
        final.json.return_value = {"id": "ok"}
        session.put.side_effect = [
            Mock(status_code=503),
            Mock(status_code=308, headers={}),
            Mock(status_code=308, headers={"Range": "bytes=0-1"}),
            final,
        ]
        with patch("artifacts.time.sleep"):
            self.assertEqual(
                transfer(
                    session, io.BytesIO(b"abcd"), "https://www.googleapis.com/upload", 4
                ),
                "ok",
            )
        self.assertEqual(session.put.call_args_list[-1].kwargs["data"], b"cd")
        self.assertRaises(
            ValueError,
            transfer,
            session,
            io.BytesIO(b"abcd"),
            "https://example.org/upload",
            4,
        )

    def test_maintenance(self):
        from providers import maintenance

        self.assertEqual(maintenance({"machineType": "e2-small"}, False), "MIGRATE")
        self.assertEqual(maintenance({"machineType": "e2-small"}, True), "TERMINATE")
        self.assertEqual(
            maintenance({"machineType": "g4-standard-48"}, False), "TERMINATE"
        )
        self.assertEqual(
            maintenance(
                {"machineType": "n1-standard-8", "guestAccelerators": [{}]}, False
            ),
            "TERMINATE",
        )

    def setUp(self):
        self.s = initial()
        self.a = {"key": "a", "batch": "checks"}

    def run_one(self):
        j = reserve(self.s)
        r = self.s["resources"][j["resource"]]
        r.update(state="ready", remote=r["id"])
        return self.s["jobs"][j["id"]]

    def test_single(self):
        j = submit(self.s, self.a)
        self.assertEqual(j, submit(self.s, self.a))
        with self.assertRaises(ValueError):
            submit(self.s, dict(self.a, priority=7))

    def test_refcounts(self):
        submit(self.s, self.a)
        j = self.run_one()
        r = j["resource"]
        submit(self.s, dict(self.a, key="b"))
        other = self.run_one()
        self.assertNotEqual(j["slot"], other["slot"])
        self.assertEqual(len(refs(self.s, r)), 2)
        complete(self.s, other, "cancelled")
        self.assertEqual(refs(self.s, r), [j])
        complete(self.s, j, "succeeded", {"ok": True})
        self.assertEqual(len(refs(self.s, r)), 0)

    def test_dependencies(self):
        j = submit(self.s, self.a)
        b = submit(self.s, dict(self.a, key="b", depends=[j["id"]], priority=9))
        self.assertFalse(plan(self.s, b)["ready"])
        complete(self.s, self.run_one(), "succeeded", {})
        self.assertTrue(plan(self.s, b)["ready"])

    def test_uncertain(self):
        submit(self.s, self.a)
        j = self.run_one()
        complete(self.s, j, "unknown")
        self.assertEqual(refs(self.s, j["resource"]), [j])
        self.assertNotIn(j["state"], FINAL)

    def test_no_paid_fallback(self):
        for kind in ["gce", "run", "colab"]:
            self.assertFalse(
                plan(self.s, spec(dict(self.a, provider=kind, mode="reuse_or_create")))[
                    "ready"
                ]
            )

    def test_cu(self):
        s = self.s
        s["vault"]["colab"] = "mock"
        s["policy"]["allow_create"] = True
        v = spec(dict(self.a, provider="colab", max_cu=11, mode="reuse_or_create"))
        s["credits"]["cu"] = dict(at=now(), balance=20, active=0, rate=0)
        self.assertEqual(plan(s, v)["reason"], "CU reserve")
        s["credits"]["cu"]["balance"] = 21
        self.assertTrue(plan(s, v)["ready"])
        s["credits"]["cu"]["at"] -= 200
        self.assertFalse(plan(s, v)["ready"])

    def test_real_worker_local(self):
        class Bucket:
            def __init__(self):
                self.d = {}

            def blob(self, name):
                class Blob:
                    def upload_from_string(b, v, **kw):
                        self.d[name] = v

                    def exists(b):
                        return name in self.d

                return Blob()

        b = Bucket()
        execute(
            b, "a", dict(submit(self.s, self.a), lease="a", expires=now() + 20), None
        )
        receipt = json.loads(b.d["a.receipt"])
        metrics = [json.loads(v) for k, v in b.d.items() if k.startswith("a.samples-")]
        self.assertEqual(metrics[0]["lease"], "a")
        self.assertGreaterEqual(len(metrics[0]["rows"]), 2)
        self.assertNotIn("error", receipt)
        self.assertIn("python", receipt["result"])

    def test_temporary_policy(self):
        from control import start_check
        from scheduler import expire_windows

        s = self.s
        s["vault"]["colab"] = "mock"
        s["credits"]["cu"] = dict(at=now(), balance=35, rate=0, active=0)
        old = s["policy"].copy()
        test = start_check(s, "colab")
        self.assertEqual(plan(s, spec(self.a))["reason"], "exclusive check")
        self.assertTrue(plan(s, s["jobs"][test["id"]])["ready"])
        s["test_window"]["until"] = now() - 1
        expire_windows(s)
        self.assertEqual(old, s["policy"])
        self.assertEqual(s["jobs"][test["id"]]["state"], "cancelled")

    def test_no_admission_without_credit(self):
        from control import start_check

        s = self.s
        s["pools"]["one"] = dict(provider="run", vram=0, device="CPU")
        with self.assertRaisesRegex(ValueError, "refresh confirmed credit"):
            start_check(s, "run", "one")

    def test_scope(self):
        submit(self.s, self.a)
        j = self.run_one()
        b = submit(self.s, dict(self.a, batch="other"))
        self.assertIsNone(plan(self.s, b)["reuse"])
        self.assertRaises(ValueError, spec, dict(self.a, params={"token": "x"}))


if __name__ == "__main__":
    unittest.main()
