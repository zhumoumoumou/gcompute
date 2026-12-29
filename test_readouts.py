import unittest
from unittest.mock import patch
from engine import initial, now, spec, submit, reserve, complete, plan
from machines import query
from costs import report, ingest


class Readouts(unittest.TestCase):
    def setUp(self):
        self.s = initial()
        self.s["policy"]["allow_create"] = True
        self.s["vault"]["colab"] = "mock"
        self.s["credits"]["cu"] = dict(at=now(), balance=100, active=0, rate=0)
        self.a = dict(
            key="test",
            batch="a",
            provider="colab",
            mode="reuse_or_create",
            devices=["L4", "T4"],
            max_cu=1,
        )

    def test_pins(self):
        s = self.s
        j = submit(s, self.a)
        r = s["resources"].get(reserve(s)["resource"])
        r.update(state="ready", remote="first")
        pin = spec(dict(self.a, resource_id=r["id"], mode="reuse_only", key="test2"))
        self.assertFalse(plan(s, pin)["ready"])
        complete(s, j, "succeeded", {})
        self.assertEqual(plan(s, pin)["reuse"], r["id"])
        r["protected"] = True
        self.assertEqual(plan(s, pin)["reason"], "pinned resource unavailable")
        r.update(protected=False, state="released")
        self.assertFalse(plan(s, pin)["ready"])
        self.assertRaises(ValueError, spec, dict(self.a, resource_id=r["id"]))
        self.assertRaises(ValueError, spec, dict(self.a, optimize="cost"))
        self.assertEqual(plan(s, spec(self.a))["device"], "L4")
        self.assertEqual(
            plan(s, spec(dict(self.a, devices=["T4", "L4"])))["device"], "T4"
        )
        rows = query(s, "machines", {"state": "released"})["rows"]
        self.assertEqual(rows[0]["refs"], 0)
        self.assertEqual(rows[0]["attempts"][0]["job_id"], j["id"])
        self.assertNotIn("remote", rows[0])

    def test_directory(self):
        s = self.s
        self.assertEqual(
            query(s, "machines", dict(view="reference", q="g4-standard-24"))["rows"][0][
                "vram_per_device_gb"
            ],
            48,
        )
        with patch("machines.providers.gcp") as get:
            s.update(cloud_project="test-project", gcp_until=now() + 50)
            self.assertRaises(ValueError, query, s, "machine_types", {"zone": "../bad"})
            self.assertRaises(
                ValueError, query, s, "machine_live", {"project": "other-project"}
            )
            get.assert_not_called()
            get.side_effect = [
                {
                    "items": [dict(name="g2-standard-4", memoryMb=16384, guestCpus=4)],
                    "nextPageToken": "next",
                },
                {"items": [dict(name="e2-micro", memoryMb=1024, guestCpus=2)]},
            ]
            res = query(s, "machine_types", {"zone": "europe-west4-a", "limit": 1})
            self.assertEqual(res["total"], 2)
            self.assertEqual(res["next_offset"], 1)
            self.assertTrue(all(x.args[0] == "GET" for x in get.call_args_list))
            self.assertNotIn("spot_usd_h", res["rows"][0])
            get.side_effect = None
            get.return_value = {
                "items": {
                    "zones/z": {
                        "instances": [
                            dict(
                                zone="z",
                                id="9",
                                name="demo",
                                machineType="e2",
                                status="RUNNING",
                                metadata={"secret": "omitted"},
                            )
                        ]
                    }
                }
            }
            self.assertNotIn("metadata", query(s, "machine_live", {})["rows"][0])

    def test_import(self):
        s = self.s
        s["resources"]["gc-1"] = dict(remote="204", boot_id="205")
        a = dict(resource="gc-1", started=100, ended=200, state="succeeded")
        s["jobs"]["one"] = dict(
            a,
            batch="aa",
            id="one",
            provider="gce",
            pool="x",
            key="a",
            history=[dict(a, state="failed")],
            max_usd=3,
        )
        lines = [
            dict(
                line_id="cpu",
                resource_id="204",
                category="cpu",
                cost_usd=2.5,
                credit_usd=1.5,
            ),
            dict(line_id="gpu", job_id="one", attempt=1, category="gpu", cost_usd=0.53),
            dict(
                line_id="net", resource_id="unknown", category="network", cost_usd=0.8
            ),
        ]
        p = ingest(s, {"rows": lines}, False)
        self.assertNotIn("bill_lines", s)
        self.assertEqual((p["shared"], p["unassigned"]), (1, 1))
        self.assertRaises(ValueError, ingest, s, {"rows": lines}, True)
        ingest(s, dict(rows=lines, preview=p["preview"]), True)
        self.assertEqual(ingest(s, {"rows": lines}, False)["duplicate"], 3)
        self.assertRaises(
            ValueError, ingest, s, {"rows": [dict(lines[0], cost_usd=5)]}, False
        )
        self.assertRaises(
            ValueError, ingest, s, {"rows": [dict(lines[1], attempt=0)]}, False
        )
        self.assertRaises(
            ValueError, ingest, s, {"rows": [dict(lines[1], currency="EUR")]}, False
        )
        self.assertEqual(report(s)["totals"]["net_usd"], 2.33)
        self.assertEqual(report(s, batch="aa")["totals"]["net_usd"], 1.53)
        self.assertEqual(report(s, job_id="one")["totals"]["net_usd"], 0.53)
        self.assertEqual(report(s)["reserved_usd"], 6)
        self.assertIsNone(report(s, batch="nothing")["totals"]["net_usd"])
        self.assertEqual(
            ingest(
                s, {"rows": "line_id,category,cost_usd\ninvoice,storage,0.1"}, False
            )["unassigned"],
            1,
        )
