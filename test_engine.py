import unittest
from engine import *
from worker import execute


class Case(unittest.TestCase):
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
            b, "a", dict(spec(self.a), lease="a", id="test", expires=now() + 20), None
        )
        self.assertIn("python", json.loads(b.d["a.receipt"])["result"])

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
